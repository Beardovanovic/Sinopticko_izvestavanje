"""„Oglasna tabla” (L14): notices with an audience, „obavezno pročitati”, read receipts, withdraw and correct
(append-only), the archive with search and filters, who read with Excel export, the counter on the toolbar, the
non-modal box after the sign-in and the live refresh of the counter."""
import os
from datetime import date, timedelta
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import auth, live, workplace  # noqa: E402
from sinoptik import board as B  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def _users(db):
    def mk(n, full, role, **k):
        return db.users.create(n, full, role, "lozinka-1234", title="dr", must_change=False, **k)
    return {"admin": mk("admin", "Ana Admin", "admin"), "pat": mk("pat", "Petar Patolog", "pathologist"),
            "rez": mk("rez", "Rade Rezident", "resident"),
            "teh": mk("teh", "Tea Tehničar", "technician", lab="histo"),
            "rad": mk("rad", "Rina Radiolog", "radiologist")}


@pytest.fixture()
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "b.db", protocols)
    return db, _users(db)


def _post(db, user, **kw):
    kw.setdefault("title", "Sastanak odeljenja")
    kw.setdefault("body", "U petak u 9 h sastanak u biblioteci.")
    return B.post(db.conn, user=user, **kw)


# ---------------------------------------------------------------- the core (no Qt)
def test_tables_without_a_new_schema_number(env):
    db, _ = env
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 22
    names = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master")}
    assert {"board_notices", "board_reads", "live_board_notices_insert", "live_board_reads_insert"} <= names
    assert live.BOARD in live.AREAS and live.BOARD in live.counters(db.conn)


def test_only_the_administrator_posts(env):
    db, u = env
    assert auth.PERMISSIONS[B.PERM] == {"admin"} and auth.UI_OPTIONS[B.PERM] == (B.PERM,)
    for who in ("pat", "rez", "teh", "rad"):
        with pytest.raises(PermissionError):
            _post(db, u[who])
    nid = _post(db, u["admin"], must_read=True)
    n = B.get(db.conn, nid)
    assert n["author"] == "admin" and n["author_name"] == "dr Ana Admin" and n["must_read"] == 1
    assert n["audience_levels"] == n["audience_places"] == "" and B.audience_text(n) == "Svi"


def test_post_checks_what_the_window_must_ask_again(env):
    db, u = env
    with pytest.raises(ValueError, match="naslov"):
        _post(db, u["admin"], title="   ")
    with pytest.raises(ValueError, match="tekst"):
        _post(db, u["admin"], body="  \n ")
    with pytest.raises(ValueError, match="prošlosti"):
        _post(db, u["admin"], valid_until=(date.today() - timedelta(days=1)).isoformat())
    with pytest.raises(ValueError, match="publike"):
        _post(db, u["admin"], levels=["nobody"])
    with pytest.raises(ValueError, match="publike"):
        _post(db, u["admin"], places=["kitchen"])
    assert db.conn.execute("SELECT COUNT(*) FROM board_notices").fetchone()[0] == 0


def test_audience_by_level_and_by_workplace(env):
    db, u = env
    lab = _post(db, u["admin"], title="Za laboratoriju", levels=["technician"])
    gross = _post(db, u["admin"], title="Za makroskopiju", places=[workplace.GROSSING])
    both = _post(db, u["admin"], title="Patolozi ili skener", levels=["pathologist"], places=[workplace.SCANNER])
    n = {i: B.get(db.conn, i) for i in (lab, gross, both)}
    assert B.in_audience(n[lab], u["teh"], None) and not B.in_audience(n[lab], u["pat"], None)
    assert not B.in_audience(n[gross], u["pat"], None) and B.in_audience(n[gross], u["pat"], workplace.GROSSING)
    assert B.in_audience(n[both], u["pat"], None) and B.in_audience(n[both], u["teh"], workplace.SCANNER)
    assert not B.in_audience(n[both], u["teh"], workplace.LAB)
    assert B.audience_text(n[both]) == "nivoi: Patolog; radna mesta: Skener"
    # this PC's role is the default place
    workplace.set_current(workplace.GROSSING)
    assert B.in_audience(n[gross], u["rez"])
    titles = {r["title"] for r in B.notices(db.conn, u["rez"])}
    assert titles == {"Za makroskopiju"}
    workplace.set_current(None)
    # the archive: the audience and the authors (who may post) – the radiologist sees none of these
    assert B.notices(db.conn, u["rad"]) == []
    assert len(B.notices(db.conn, u["admin"])) == 3


def test_read_receipt_and_counts(env):
    db, u = env
    a = _post(db, u["admin"], title="Obavezno", must_read=True)
    _post(db, u["admin"], title="Obično")
    assert B.unread_count(db.conn, u["pat"]) == (2, 1)
    assert [n["title"] for n in B.must_read_unread(db.conn, u["pat"])] == ["Obavezno"]
    assert B.mark_read(db.conn, a, u["pat"]) is True
    assert B.mark_read(db.conn, a, u["pat"]) is False          # once
    first = B.read_at(db.conn, a, "pat")
    assert first and B.unread_count(db.conn, u["pat"]) == (1, 0)
    assert B.must_read_unread(db.conn, u["pat"]) == []
    assert B.unread_count(db.conn, u["rez"]) == (2, 1)         # per user
    assert B.read_at(db.conn, a, "pat") == first


def test_expired_and_withdrawn_are_never_unread(env):
    db, u = env
    nid = _post(db, u["admin"], must_read=True, valid_until=date.today().isoformat())
    assert B.unread_count(db.conn, u["pat"]) == (1, 1)
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    assert B.unread_count(db.conn, u["pat"], today=tomorrow) == (0, 0)
    assert B.state_text(B.get(db.conn, nid), tomorrow) == "isteklo"
    assert len(B.notices(db.conn, u["pat"], today=tomorrow)) == 1      # stays in the archive
    with pytest.raises(ValueError, match="razlog"):
        B.withdraw(db.conn, nid, u["admin"], "  ")
    B.withdraw(db.conn, nid, u["admin"], "Greška u datumu")
    n = B.get(db.conn, nid)
    assert n["withdrawn_by"] == "admin" and n["withdrawn_reason"] == "Greška u datumu"
    assert B.state_text(n) == "povučeno" and B.unread_count(db.conn, u["pat"]) == (0, 0)
    assert [r["id"] for r in B.notices(db.conn, u["pat"])] == [nid]
    with pytest.raises(ValueError, match="već povučeno"):
        B.withdraw(db.conn, nid, u["admin"], "opet")
    with pytest.raises(ValueError, match="povučeno"):
        B.mark_read(db.conn, nid, u["pat"])


def test_correction_is_a_new_notice_and_text_is_never_changed(env):
    db, u = env
    old = _post(db, u["admin"], title="Sastanak u 9", body="Sastanak u 9 h.", must_read=True, levels=["pathologist"])
    B.mark_read(db.conn, old, u["pat"])
    new = _post(db, u["admin"], title="Sastanak u 10", body="Sastanak je u 10 h.", replaces=old, must_read=True,
                levels=["pathologist"])
    o, n = B.get(db.conn, old), B.get(db.conn, new)
    assert o["title"] == "Sastanak u 9" and o["body"] == "Sastanak u 9 h."          # kept as written
    assert o["withdrawn_at"] and o["withdrawn_reason"].startswith(B.REPLACED_REASON)
    assert str(new) in o["withdrawn_reason"]
    assert n["replaces"] == old and not n["withdrawn_at"]
    assert B.read_at(db.conn, old, "pat") is not None                    # the old receipt stays
    assert [r["title"] for r in B.unread(db.conn, u["pat"])] == ["Sastanak u 10"]
    with pytest.raises(ValueError, match="već povučeno"):
        _post(db, u["admin"], replaces=old)


def test_only_the_author_or_the_administrator_manages(env):
    db, u = env
    nid = _post(db, u["admin"])
    for who in ("pat", "teh"):
        with pytest.raises(PermissionError):
            B.withdraw(db.conn, nid, u[who], "ne")
        with pytest.raises(PermissionError):
            B.readers(db.conn, nid, u[who])
    n = B.get(db.conn, nid)
    assert B.may_manage(u["admin"], n) and not B.may_manage(u["pat"], n)
    # the author while he may post (a test level with board_post), not someone else who may post
    auth.PERMISSIONS[B.PERM].add("pathologist")
    try:
        mine = _post(db, u["pat"], title="Patologov")
        assert B.may_manage(u["pat"], B.get(db.conn, mine)) and not B.may_manage(u["pat"], n)
        assert [r["title"] for r in B.notices(db.conn, u["pat"], mine_only=True)] == ["Patologov"]
        B.withdraw(db.conn, mine, u["pat"], "Nije više potrebno")
    finally:
        auth.PERMISSIONS[B.PERM].discard("pathologist")


def test_archive_search_and_filters(env):
    db, u = env
    a = _post(db, u["admin"], title="Novi stainer", body="Od ponedeljka radi novi Ventana aparat.", must_read=True)
    _post(db, u["admin"], title="Godišnji odmori", body="Plan odmora predati do 15. decembra.")
    assert [r["id"] for r in B.notices(db.conn, u["pat"], text="ventana")] == [a]
    assert [r["id"] for r in B.notices(db.conn, u["pat"], text="APARAT novi")] == [a]
    assert B.notices(db.conn, u["pat"], text="ventana odmor") == []
    assert len(B.notices(db.conn, u["pat"], text="admin")) == 2          # the author's name too
    assert [r["id"] for r in B.notices(db.conn, u["pat"], must_read_only=True)] == [a]
    B.mark_read(db.conn, a, u["pat"])
    assert [r["title"] for r in B.notices(db.conn, u["pat"], unread_only=True)] == ["Godišnji odmori"]
    rows = B.notices(db.conn, u["pat"])
    assert rows[0]["title"] == "Godišnji odmori"                         # newest first
    assert rows[1]["read_at"] and not rows[1]["unread"] and rows[0]["unread"]


def test_who_read_and_excel(env, tmp_path):
    from openpyxl import load_workbook
    db, u = env
    nid = _post(db, u["admin"], title="Za lekare", levels=["pathologist", "resident"], must_read=True)
    B.mark_read(db.conn, nid, u["rez"])
    rows = B.readers(db.conn, nid, u["admin"])
    assert [(r["username"], bool(r["read_at"])) for r in rows] == [("rez", True), ("pat", False)]
    assert rows[1]["level"] == "Patolog"
    # someone outside the audience who read it (an Administrator) is listed too
    B.mark_read(db.conn, nid, u["admin"])
    assert {r["username"] for r in B.readers(db.conn, nid, u["admin"]) if r["read_at"]} == {"rez", "admin"}
    # a deactivated user who never read it is not expected
    db.users.update(u["pat"].id, active=0)
    assert "pat" not in {r["username"] for r in B.readers(db.conn, nid, u["admin"])}
    db.users.update(u["pat"].id, active=1)
    path = tmp_path / "procitali.xlsx"
    rows = B.readers(db.conn, nid, u["admin"])
    B.to_xlsx(path, B.get(db.conn, nid), rows)
    wb = load_workbook(path)
    ws = wb["Pročitali"]
    assert [c.value for c in ws[1]] == B.HEADER
    got = {ws.cell(i, 1).value: ws.cell(i, 3).value for i in range(2, ws.max_row + 1)}
    assert got == {"dr Rade Rezident": "Da", "dr Ana Admin": "Da", "dr Petar Patolog": "Ne"}
    info = {r[0].value: r[1].value for r in wb["Obaveštenje"].iter_rows()}
    assert info["Naslov"] == "Za lekare" and info["Pročitalo"] == 2 and info["Nije pročitalo"] == 1


def test_workplace_audience_expects_the_levels_that_work_there(env):
    db, u = env
    nid = _post(db, u["admin"], places=[workplace.MAKROSKOP])
    assert [r["username"] for r in B.readers(db.conn, nid, u["admin"])] == ["teh"]
    everyone = _post(db, u["admin"], title="Svima")
    assert {r["username"] for r in B.readers(db.conn, everyone, u["admin"])} == set(u)


def test_live_counter_moves_on_post_and_read(env):
    db, u = env
    before = live.counters(db.conn)[live.BOARD]
    nid = _post(db, u["admin"])
    mid = live.counters(db.conn)[live.BOARD]
    B.mark_read(db.conn, nid, u["pat"])
    assert before < mid < live.counters(db.conn)[live.BOARD]


def test_editor_hint_and_no_patient_data_parsing(env):
    db, u = env
    # the text is not parsed: anything is stored as written
    nid = _post(db, u["admin"], body="Slučaj PH 12345/26 – revizija.")
    assert B.get(db.conn, nid)["body"] == "Slučaj PH 12345/26 – revizija."
    assert "PH broj" in B.PRIVACY_HINT and "ime i prezime pacijenta" in B.PRIVACY_HINT


# ---------------------------------------------------------------- the windows (Qt)
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def ui(qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui import board as UI
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    UI.warned = warned
    yield UI
    UI.uninstall()


def _main(qapp):
    from PySide6.QtWidgets import QMainWindow, QToolBar
    w = QMainWindow()
    w.toolbar = QToolBar("Glavna")
    w.addToolBar(w.toolbar)
    return w


def test_button_counter_and_tone(env, qapp, ui):
    db, u = env
    w = _main(qapp)
    w.user = u["pat"]
    btn = ui.install(w, db, box=False)
    assert btn is w.board_button and btn.text() == "Oglasna tabla" and (btn.property("tone") or "") == ""
    assert ui.attach(w, db, lambda: u["pat"]) is btn                    # once
    _post(db, u["admin"], must_read=True)
    _post(db, u["admin"], title="Drugo")
    ui.refresh_all()
    assert btn.text() == "Oglasna tabla (2)" and btn.property("tone") == "warn"
    w.close()


def test_live_refresh_updates_the_counter(env, qapp, ui):
    db, u = env
    w = _main(qapp)
    w.user = u["rez"]
    btn = ui.install(w, db, box=False)
    _post(db, u["admin"])
    ui._on_live({live.CASES})
    assert btn.text() == "Oglasna tabla"
    ui._on_live({live.BOARD})
    assert btn.text() == "Oglasna tabla (1)"
    from sinoptik.ui import live as live_ui
    r = live_ui.shared(db)
    r.watch.check()                         # what a tick does: the counters read again, the windows told
    nid = _post(db, u["admin"], title="Još jedno")
    changed = r.watch.check()
    assert live.BOARD in changed
    r.changed.emit(changed)
    assert btn.text() == "Oglasna tabla (2)"
    B.mark_read(db.conn, nid, u["rez"])
    r.changed.emit(r.watch.check())
    assert btn.text() == "Oglasna tabla (1)"
    w.close()


def test_help_menu_entry_when_the_window_has_one(env, qapp, ui):
    from PySide6.QtWidgets import QMenu
    db, u = env

    class Help:                              # the hook of „Pomoć ▾” (bugreport.HelpButton.add_action)
        def __init__(self):
            self.menu = QMenu()
            self.calls = []

        def add_action(self, text, slot, before_reports=False):
            self.calls.append((text, before_reports))
            return self.menu.addAction(text, slot)

    w = _main(qapp)
    w.user = u["pat"]
    w.help_button = Help()
    btn = ui.install(w, db, box=False)
    assert w.help_button.calls == [(B.MENU_TEXT, True)]
    _post(db, u["admin"])
    ui.refresh_all()
    assert btn.help_action.text() == "Oglasna tabla (1)…"
    btn.help_action.trigger()
    assert btn.window_ is not None and btn.window_.isVisible()
    btn.window_.close()
    w.close()


def test_box_after_sign_in_lists_must_read_and_never_blocks(env, qapp, ui):
    db, u = env
    w = _main(qapp)
    w.user = u["pat"]
    btn = ui.install(w, db, box=False)
    w.show()
    assert ui.must_read_box(btn) is None                                 # nothing to read: no box
    _post(db, u["admin"], title="Obično")
    assert ui.must_read_box(btn) is None                                 # only must-read
    _post(db, u["admin"], title="Novi protokol fiksacije", must_read=True)
    box = ui.must_read_box(btn)
    assert box is not None and not box.isModal() and box.isVisible()
    assert box.list.count() == 1 and "Novi protokol fiksacije" in box.list.item(0).text()
    box.open_btn.click()
    assert btn.window_ is not None and btn.window_.isVisible() and not btn.window_.isModal()
    btn.window_.close()
    w.close()


def test_board_window_read_withdraw_correct_and_readers(env, qapp, ui, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QDialog, QInputDialog
    db, u = env
    a = _post(db, u["admin"], title="Prvo", must_read=True, levels=["pathologist"])
    _post(db, u["admin"], title="Drugo")
    # the pathologist reads
    w = ui.BoardWindow(db, lambda: u["pat"])
    assert not w.new_btn.isVisibleTo(w) and w.list.count() == 2
    w.list.setCurrentRow([r["id"] for r in w.rows].index(a))
    assert w.read_btn.isVisibleTo(w) and not w.withdraw_btn.isVisibleTo(w) and not w.readers_btn.isVisibleTo(w)
    w.read_btn.click()
    assert B.read_at(db.conn, a, "pat") and not w.read_btn.isVisibleTo(w)
    assert "Pročitali ste" in w.status.text()
    w.f_unread.setChecked(True)
    assert [r["title"] for r in w.rows] == ["Drugo"]
    w.f_unread.setChecked(False)
    w.search.setText("prvo")
    w._typed.flush()                                     # SU1: read once the typing stops
    assert [r["title"] for r in w.rows] == ["Prvo"]
    w.close()
    # the Administrator: who read, withdraw, correct, a new notice
    w = ui.BoardWindow(db, lambda: u["admin"])
    assert w.new_btn.isVisibleTo(w)
    w.list.setCurrentRow([r["id"] for r in w.rows].index(a))
    assert w.readers_btn.isVisibleTo(w) and w.withdraw_btn.isVisibleTo(w) and w.fix_btn.isVisibleTo(w)
    seen = {}
    monkeypatch.setattr(ui.ReadersDialog, "exec", lambda d: seen.update(rows=d.rows, path=d.export(
        str(tmp_path / "r.xlsx"))) or 0)
    w.readers_btn.click()
    assert [(r["username"], bool(r["read_at"])) for r in seen["rows"]] == [("pat", True)]
    assert Path(seen["path"]).is_file()

    def fill(d, **v):
        d.title.setText(v.get("title", d.title.text()))
        d.body.setPlainText(v.get("body", d.body.toPlainText()))
        if "levels" in v:
            d.chosen.setChecked(True)
            for k, c in d.level_boxes.items():
                c.setChecked(k in v["levels"])
        d._check()
        return QDialog.Accepted if d.result() == QDialog.Accepted else QDialog.Rejected
    fills = [dict(title="Prvo, ispravljeno")]
    monkeypatch.setattr(ui.NoticeEditor, "exec", lambda d: fill(d, **fills.pop(0)))
    new = w.correct()
    assert new and B.get(db.conn, new)["replaces"] == a and B.get(db.conn, a)["withdrawn_at"]
    assert B.get(db.conn, new)["audience_levels"] == "pathologist" and B.get(db.conn, new)["must_read"] == 1
    assert w.current()["id"] == new
    # the editor refuses an empty choice of the audience
    fills.append(dict(title="Niko", body="Tekst.", levels=[]))
    assert w.new_notice() is None and "bar jedan" in ui.warned[-1]
    fills.append(dict(title="Novo", body="Tekst.", levels=["technician"]))
    nid = w.new_notice()
    assert B.get(db.conn, nid)["audience_levels"] == "technician"
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Pogrešno", True))
    w.withdraw()
    assert B.get(db.conn, nid)["withdrawn_reason"] == "Pogrešno"
    assert "Povučeno" in w.status.text() and not w.withdraw_btn.isVisibleTo(w)
    w.close()


def test_editor_shows_the_privacy_hint_and_prefills_a_correction(env, qapp, ui):
    db, u = env
    nid = _post(db, u["admin"], must_read=True, places=[workplace.GROSSING],
                valid_until=(date.today() + timedelta(days=3)).isoformat())
    d = ui.NoticeEditor(B.get(db.conn, nid))
    texts = " ".join(lbl.text() for lbl in d.findChildren(ui.QLabel))
    assert B.PRIVACY_HINT in texts
    v = d.values()
    assert v["must_read"] and v["places"] == [workplace.GROSSING] and v["levels"] == []
    assert v["valid_until"] == (date.today() + timedelta(days=3)).isoformat()
    d.everyone.setChecked(True)
    assert d.values()["places"] == []
    d.close()


def test_entry_in_the_real_help_menu_of_bug_reports(env, qapp, ui):
    from sinoptik.ui import bugreport as bugreport_ui
    db, u = env
    w = _main(qapp)
    w.user = u["pat"]
    help_btn = bugreport_ui.attach(w, db, lambda: u["pat"])
    btn = ui.install(w, db, box=False)
    texts = [a.text() for a in help_btn.menu_.actions()]
    assert texts.index(B.MENU_TEXT) < texts.index(help_btn.a_report.text())     # before „Prijavi grešku…”
    _post(db, u["admin"])
    ui.refresh_all()
    assert btn.help_action.text() == "Oglasna tabla (1)…"
    w.close()
