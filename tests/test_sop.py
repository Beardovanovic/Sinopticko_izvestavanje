"""„Procedure (SOP)” (L10): procedures with versions, the document kept in the database, the audience, read-and-sign
with the user's own password (append-only), „zamenjena” versions in the archive, who signed / per user with Excel
export, the counter on the toolbar, the non-modal box after the sign-in and the live refresh of the counter."""
import os
import stat
from datetime import date, timedelta
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import auth, live, workplace  # noqa: E402
from sinoptik import sop as S  # noqa: E402
from sinoptik.auth import AuthError  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PW = "lozinka-1234"
PDF = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\ntrailer << >>\n%%EOF\n"
DOCX = b"PK\x03\x04" + b"\x00" * 60


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def _users(db):
    def mk(n, full, role, **k):
        return db.users.create(n, full, role, PW, title="dr", must_change=False, **k)
    return {"admin": mk("admin", "Ana Admin", "admin"), "pat": mk("pat", "Petar Patolog", "pathologist"),
            "rez": mk("rez", "Rade Rezident", "resident"),
            "teh": mk("teh", "Tea Tehničar", "technician", lab="histo"),
            "rad": mk("rad", "Rina Radiolog", "radiologist")}


@pytest.fixture()
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "s.db", protocols)
    return db, _users(db)


def _proc(db, user, code="SOP-HIS-01", title="Fiksacija tkiva", area="histologija"):
    return S.add_procedure(db.conn, code=code, title=title, area=area, user=user)


def _ver(db, user, pid, number="1", data=PDF, name="fiksacija.pdf", **kw):
    kw.setdefault("valid_from", date.today().isoformat())
    return S.add_version(db.conn, pid, number=number, file_name=name, data=data, user=user, **kw)


# ---------------------------------------------------------------- the core (no Qt)
def test_tables_without_a_new_schema_number(env):
    db, _ = env
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 22
    names = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master")}
    assert {"sop_procedures", "sop_versions", "sop_files", "sop_signs", "live_sop_versions_insert",
            "live_sop_signs_insert", "sop_signs_no_delete"} <= names
    assert live.SOP in live.AREAS and live.SOP in live.counters(db.conn)


def test_only_the_administrator_adds_procedures_and_versions(env):
    db, u = env
    assert auth.PERMISSIONS[S.PERM] == {"admin"} and auth.UI_OPTIONS[S.PERM] == (S.PERM,)
    for who in ("pat", "rez", "teh", "rad"):
        with pytest.raises(PermissionError):
            _proc(db, u[who])
    pid = _proc(db, u["admin"])
    for who in ("pat", "teh"):
        with pytest.raises(PermissionError):
            _ver(db, u[who], pid)
    vid = _ver(db, u["admin"], pid, whats_new="Prva verzija.")
    v = S.version(db.conn, vid)
    assert v["code"] == "SOP-HIS-01" and v["created_by_name"] == "dr Ana Admin" and v["file_ext"] == ".pdf"
    assert v["file_size"] == len(PDF) and S.document(db.conn, vid) == PDF and len(v["sha256"]) == 64
    assert S.audience_text(v) == "Svi" and S.state_text(v) == S.CURRENT


def test_checks_what_the_window_must_ask_again(env):
    db, u = env
    a = u["admin"]
    with pytest.raises(ValueError, match="šifru"):
        _proc(db, a, code="  ")
    with pytest.raises(ValueError, match="naziv"):
        _proc(db, a, title="")
    with pytest.raises(ValueError, match="oblast"):
        _proc(db, a, area="kuhinja")
    pid = _proc(db, a)
    with pytest.raises(ValueError, match="već postoji"):
        _proc(db, a, code="sop-his-01")                         # the code is unique whatever the case
    with pytest.raises(ValueError, match="PDF ili DOCX"):
        _ver(db, a, pid, name="fiksacija.txt")
    with pytest.raises(ValueError, match="ispravan PDF"):
        _ver(db, a, pid, data=b"nije pdf")
    with pytest.raises(ValueError, match="prazan"):
        _ver(db, a, pid, data=b"")
    with pytest.raises(ValueError, match="prevelik"):
        _ver(db, a, pid, data=b"%PDF" + b"0" * S.MAX_BYTES)
    with pytest.raises(ValueError, match="broj verzije"):
        _ver(db, a, pid, number=" ")
    with pytest.raises(ValueError, match="važi od"):
        _ver(db, a, pid, valid_from="31.12.")
    with pytest.raises(ValueError, match="publike"):
        _ver(db, a, pid, levels=["nobody"])
    with pytest.raises(ValueError, match="publike"):
        _ver(db, a, pid, places=["kitchen"])
    assert db.conn.execute("SELECT COUNT(*) FROM sop_versions").fetchone()[0] == 0
    assert db.conn.execute("SELECT COUNT(*) FROM sop_files").fetchone()[0] == 0
    _ver(db, a, pid, data=DOCX, name="Fiksacija.DOCX")
    with pytest.raises(ValueError, match="već postoji"):
        _ver(db, a, pid, data=DOCX, name="x.docx")               # the same number twice


def test_a_new_version_supersedes_the_old_one_which_stays_in_the_archive(env):
    db, u = env
    pid = _proc(db, u["admin"])
    v1 = _ver(db, u["admin"], pid, number="1")
    S.sign(db.conn, v1, u["pat"], PW)
    later = (date.today() + timedelta(days=10)).isoformat()
    v2 = _ver(db, u["admin"], pid, number="2", data=PDF + b"% v2\n", valid_from=later, whats_new="Novo vreme.")
    old, new = S.version(db.conn, v1), S.version(db.conn, v2)
    assert old["superseded_by"] == v2 and old["superseded_at"] and S.state_text(old) == S.SUPERSEDED
    assert new["superseded_at"] is None and new["valid_from"] == later
    assert [v["number"] for v in S.versions(db.conn, pid)] == ["2", "1"]
    assert S.document(db.conn, v1) == PDF                         # the old document can still be opened
    # the earlier signature does not count for the new version: it is outstanding again (also before „važi od”)
    assert [p["id"] for p in S.outstanding(db.conn, u["pat"])] == [pid]
    with pytest.raises(ValueError, match="zamenjena"):
        S.sign(db.conn, v1, u["rez"], PW)


def test_the_database_refuses_edits_and_deletes(env):
    from sinoptik import storage
    db, u = env
    pid = _proc(db, u["admin"])
    v1 = _ver(db, u["admin"], pid)
    S.sign(db.conn, v1, u["pat"], PW)
    bad = (
        "UPDATE sop_signs SET signed_at='2020-01-01T00:00:00'",
        "DELETE FROM sop_signs",
        "DELETE FROM sop_versions",
        "UPDATE sop_versions SET whats_new='izmena'",
        "UPDATE sop_versions SET audience_levels='admin'",
        "UPDATE sop_files SET data=x'00'",
        "DELETE FROM sop_files",
    )
    for sql in bad:
        with pytest.raises(storage.Errors):
            with db.conn:
                db.conn.execute(sql)
    _ver(db, u["admin"], pid, number="2")
    with pytest.raises(storage.Errors):                           # a superseded version never changes again
        with db.conn:
            db.conn.execute("UPDATE sop_versions SET superseded_at='x' WHERE id=?", (v1,))
    assert S.signed_at(db.conn, v1, "pat") and S.document(db.conn, v1) == PDF


def test_sign_needs_the_users_own_password_and_is_stored_once(env):
    db, u = env
    pid = _proc(db, u["admin"])
    vid = _ver(db, u["admin"], pid)
    with pytest.raises(AuthError):
        S.sign(db.conn, vid, u["pat"], "pogrešna")
    with pytest.raises(AuthError):
        S.sign(db.conn, vid, u["pat"], "")
    with pytest.raises(AuthError):
        S.sign(db.conn, vid, u["pat"], PW + "x")
    assert S.signed_at(db.conn, vid, "pat") is None
    at = S.sign(db.conn, vid, u["pat"], PW, host="PAT-PC")
    r = dict(db.conn.execute("SELECT * FROM sop_signs").fetchone())
    assert r == {"version_id": vid, "username": "pat", "user_name": "dr Petar Patolog", "level": "Patolog",
                 "signed_at": at, "host": "PAT-PC"}
    with pytest.raises(ValueError, match="već potpisali"):
        S.sign(db.conn, vid, u["pat"], PW)
    with pytest.raises(ValueError):
        S.sign(db.conn, vid, None, PW)


def test_audience_by_level_and_workplace(env, monkeypatch):
    db, u = env
    a = u["admin"]
    p_all = _proc(db, a, code="A-1", title="Za sve", area="bezbednost")
    _ver(db, a, p_all)
    p_lab = _proc(db, a, code="L-1", title="Za tehničare", area="ihh")
    _ver(db, a, p_lab, levels=["technician"])
    p_gross = _proc(db, a, code="G-1", title="Makroskopija", area="makroskopija")
    _ver(db, a, p_gross, places=[workplace.GROSSING])
    _proc(db, a, code="N-1", title="Bez dokumenta", area="opste")
    monkeypatch.setattr(workplace, "current_role", lambda: None)

    def codes(user, place=...):
        return [p["code"] for p in S.outstanding(db.conn, user, place)]
    assert codes(u["teh"]) == ["G-1", "L-1", "A-1"]          # a technician works at the grossing table too
    assert codes(u["pat"]) == ["G-1", "A-1"]
    assert codes(u["rad"]) == ["A-1"]
    assert codes(u["rad"], workplace.GROSSING) == ["G-1", "A-1"]      # signed in on the grossing PC
    # who sees what in the list: the Administrator all four, others only what is meant for them
    assert len(S.procedures(db.conn, a)) == 4
    assert [p["code"] for p in S.procedures(db.conn, u["rad"])] == ["A-1"]
    assert [p["code"] for p in S.procedures(db.conn, a, area="ihh")] == ["L-1"]
    assert [p["code"] for p in S.procedures(db.conn, a, text="tehnič")] == ["L-1"]
    assert S.procedures(db.conn, a, text="dokumenta")[0]["version"] is None
    v = S.procedures(db.conn, a, area="makroskopija")[0]["version"]
    assert S.audience_text(v) == "radna mesta: Makroskopija"


def test_signers_by_user_and_excel(env, tmp_path):
    from openpyxl import load_workbook
    db, u = env
    a = u["admin"]
    p1 = _proc(db, a, code="H-1", title="HE bojenje")
    v1 = _ver(db, a, p1, levels=["pathologist", "technician"])
    p2 = _proc(db, a, code="I-1", title="IHH kontrole", area="ihh")
    v2 = _ver(db, a, p2, levels=["technician"])
    S.sign(db.conn, v1, u["teh"], PW)
    S.sign(db.conn, v1, u["rez"], PW)          # not in the audience, but he read it: shown as signed
    for who in ("pat", "teh"):
        with pytest.raises(PermissionError):
            S.signers(db.conn, v1, u[who])
        with pytest.raises(PermissionError):
            S.by_user(db.conn, u[who])
    rows = S.signers(db.conn, v1, a)
    assert [(r["username"], bool(r["signed_at"])) for r in rows] == [("teh", True), ("rez", True), ("pat", False)]
    by = {r["username"]: r for r in S.by_user(db.conn, a)}
    assert [v["code"] for v in by["pat"]["missing"]] == ["H-1"] and by["pat"]["signed"] == 0
    assert [v["code"] for v in by["teh"]["missing"]] == ["I-1"] and by["teh"]["signed"] == 1
    assert by["rad"]["missing"] == [] and by["admin"]["missing"] == []
    ov = {p["code"]: (p["n_signed"], p["n_missing"]) for p in S.overview(db.conn, a)}
    assert ov == {"H-1": (2, 1), "I-1": (0, 1)}
    path = tmp_path / "v.xlsx"
    S.version_to_xlsx(path, S.version(db.conn, v1), rows)
    wb = load_workbook(path)
    assert wb.sheetnames == ["Potpisi", "Verzija"]
    assert [c.value for c in wb["Potpisi"][1]] == S.SIGN_HEADER and wb["Potpisi"].max_row == 4
    path = tmp_path / "all.xlsx"
    S.all_to_xlsx(path, db.conn, a)
    wb = load_workbook(path)
    assert wb.sheetnames == ["Pregled", "Nepotpisano"]
    missing = [[c.value for c in r] for r in wb["Nepotpisano"].iter_rows(min_row=2)]
    assert sorted((m[0], m[2]) for m in missing) == [("dr Petar Patolog", "H-1"), ("dr Tea Tehničar", "I-1")]
    assert v2


def test_temp_copy_is_read_only_and_survives_a_locked_old_copy(env, tmp_path):
    db, u = env
    pid = _proc(db, u["admin"], code="SOP/HIS 01")
    vid = _ver(db, u["admin"], pid)
    p = S.temp_copy(db.conn, vid, tmp_path)
    assert p.parent == tmp_path and p.suffix == ".pdf" and p.read_bytes() == PDF and "/" not in p.name[:-4]
    assert not (p.stat().st_mode & stat.S_IWRITE)
    assert S.temp_copy(db.conn, vid, tmp_path) == p                 # the same document: the same copy
    v2 = _ver(db, u["admin"], pid, number="2", data=PDF + b"%2\n")
    p2 = S.temp_copy(db.conn, v2, tmp_path)
    assert p2 != p and p2.read_bytes() == PDF + b"%2\n"


def test_live_counter_moves_on_add_and_sign(env):
    db, u = env
    before = live.counters(db.conn)[live.SOP]
    pid = _proc(db, u["admin"])
    vid = _ver(db, u["admin"], pid)
    mid = live.counters(db.conn)[live.SOP]
    S.sign(db.conn, vid, u["pat"], PW)
    assert before < mid < live.counters(db.conn)[live.SOP]


def test_no_patient_fields_anywhere(env):
    db, _ = env
    cols = set()
    for t in ("sop_procedures", "sop_versions", "sop_files", "sop_signs"):
        cols |= {r[1] for r in db.conn.execute(f"PRAGMA table_info({t})")}
    assert not cols & {"case_id", "case_number", "patient_id", "patient", "jmbg"}


# ---------------------------------------------------------------- the windows (Qt)
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def ui(qapp, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui import sop as UI
    warned, opened = [], []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(str(a[2])))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: warned.append(str(a[2])))
    monkeypatch.setattr(UI, "open_path", lambda p: opened.append(p) or True)
    monkeypatch.setattr(S, "temp_root", lambda: tmp_path / "tmp")
    UI.warned, UI.opened = warned, opened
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
    assert btn is w.sop_button and btn.text() == "Procedure" and (btn.property("tone") or "") == ""
    assert ui.attach(w, db, lambda: u["pat"]) is btn                    # once
    _ver(db, u["admin"], _proc(db, u["admin"]))
    _ver(db, u["admin"], _proc(db, u["admin"], code="X-2"), levels=["technician"])
    ui.refresh_all()
    assert btn.text() == "Procedure (1)" and btn.property("tone") == "warn"
    w.close()


def test_live_refresh_updates_the_counter(env, qapp, ui):
    db, u = env
    w = _main(qapp)
    w.user = u["rez"]
    btn = ui.install(w, db, box=False)
    pid = _proc(db, u["admin"])
    _ver(db, u["admin"], pid)
    ui._on_live({live.CASES})
    assert btn.text() == "Procedure"
    ui._on_live({live.SOP})
    assert btn.text() == "Procedure (1)"
    from sinoptik.ui import live as live_ui
    r = live_ui.shared(db)
    r.watch.check()
    vid = _ver(db, u["admin"], _proc(db, u["admin"], code="X-2"))
    changed = r.watch.check()
    assert live.SOP in changed
    r.changed.emit(changed)
    assert btn.text() == "Procedure (2)"
    S.sign(db.conn, vid, u["rez"], PW)
    r.changed.emit(r.watch.check())
    assert btn.text() == "Procedure (1)"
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
    assert w.help_button.calls == [(S.MENU_TEXT, True)]
    _ver(db, u["admin"], _proc(db, u["admin"]))
    ui.refresh_all()
    assert btn.help_action.text() == "Procedure (SOP) (1)…"
    btn.help_action.trigger()
    assert btn.window_ is not None and btn.window_.isVisible() and btn.window_.f_out.isChecked()
    btn.window_.close()
    w.close()


def test_box_after_sign_in_lists_outstanding_and_never_blocks(env, qapp, ui):
    db, u = env
    w = _main(qapp)
    w.user = u["pat"]
    btn = ui.install(w, db, box=False)
    w.show()
    assert ui.outstanding_box(btn) is None                               # nothing to sign: no box
    _ver(db, u["admin"], _proc(db, u["admin"], code="T-1"), levels=["technician"])
    assert ui.outstanding_box(btn) is None                               # not meant for a pathologist
    _ver(db, u["admin"], _proc(db, u["admin"], code="P-1", title="Ex tempore", area="ex_tempore"))
    box = ui.outstanding_box(btn)
    assert box is not None and not box.isModal() and box.isVisible()
    assert box.list.count() == 1 and "P-1 – Ex tempore" in box.list.item(0).text()
    box.open_btn.click()
    assert btn.window_ is not None and btn.window_.isVisible() and not btn.window_.isModal()
    btn.window_.close()
    w.close()


def test_window_open_then_sign_with_password(env, qapp, ui, monkeypatch):
    db, u = env
    pid = _proc(db, u["admin"])
    v1 = _ver(db, u["admin"], pid, number="1")
    v2 = _ver(db, u["admin"], pid, number="2", data=PDF + b"%2\n", whats_new="Promenjeno vreme fiksacije.")
    w = ui.SopWindow(db, lambda: u["pat"])
    assert not w.new_proc_btn.isVisibleTo(w) and not w.new_ver_btn.isVisibleTo(w)
    assert not w.signers_btn.isVisibleTo(w) and w.list.count() == 1
    assert w.arch.rowCount() == 2 and w.selected_version()["id"] == v2
    assert "Promenjeno vreme" in w.news.toPlainText()
    assert w.sign_btn.isVisibleTo(w) and not w.sign_btn.isEnabled()      # first the document
    assert "Otvorite dokument" in w.status.text()
    path = w.open_document()
    assert ui.opened == [path] and path.read_bytes() == PDF + b"%2\n" and w.sign_btn.isEnabled()
    answers = ["pogrešna", PW]
    monkeypatch.setattr(ui.SopWindow, "ask_password", lambda self: answers.pop(0))
    assert w.sign()
    assert any("lozinka" in m for m in ui.warned)
    assert S.signed_at(db.conn, v2, "pat") and not w.sign_btn.isVisibleTo(w)
    assert "Potpisali ste" in w.status.text()
    # the archive: the old version opens, cannot be signed
    w.arch.selectRow(1)
    assert w.selected_version()["id"] == v1 and S.SUPERSEDED.capitalize()[:6] in w.status.text()
    assert not w.sign_btn.isVisibleTo(w)
    assert w.open_document().read_bytes() == PDF
    # cancel at the password: nothing stored
    pid2 = _proc(db, u["admin"], code="X-2")
    v3 = _ver(db, u["admin"], pid2)
    w.reload(keep=pid2)
    w.open_document()
    monkeypatch.setattr(ui.SopWindow, "ask_password", lambda self: None)
    assert not w.sign() and S.signed_at(db.conn, v3, "pat") is None
    w.f_out.setChecked(True)
    assert [p["code"] for p in w.rows] == ["X-2"]
    w.close()


def test_window_for_the_administrator(env, qapp, ui, monkeypatch, tmp_path):
    db, u = env
    w = ui.SopWindow(db, lambda: u["admin"])
    assert w.new_proc_btn.isVisibleTo(w) and w.empty.isVisibleTo(w)

    def fill_proc(d):
        d.code.setText("SOP-CIT-01")
        d.title.setText("Bojenje po Papanikolau")
        d.area.setCurrentIndex(list(S.AREAS).index("citologija"))
        d._check()
        return d.result()
    monkeypatch.setattr(ui.ProcedureDialog, "exec", fill_proc)
    pid = w.new_procedure()
    assert pid and w.current()["id"] == pid and "još nema dokument" in w.status.text()
    assert S.procedure(db.conn, pid)["area"] == "citologija"
    doc = tmp_path / "pap.pdf"
    doc.write_bytes(PDF)
    bad = tmp_path / "pap.txt"
    bad.write_bytes(b"x")

    def fill_ver(d):
        assert d.number.text() == ("1" if d.data is None and not S.versions(db.conn, pid) else "2")
        d._check()
        assert "dokument" in d.err.text()                     # no document yet
        d.pick_file(str(bad))
        assert "PDF ili DOCX" in d.err.text() and d.data is None
        d.pick_file(str(doc))
        d.news.setPlainText("Prva verzija.")
        d.level_boxes["technician"].setChecked(True)
        d.place_boxes[workplace.LAB].setChecked(True)
        d._check()
        return d.result()
    monkeypatch.setattr(ui.VersionDialog, "exec", fill_ver)
    v1 = w.new_version()
    v = S.version(db.conn, v1)
    assert v["audience_levels"] == "technician" and v["audience_places"] == workplace.LAB
    assert v["whats_new"] == "Prva verzija." and v["file_name"] == "pap.pdf"
    seen = {}

    def keep_audience(d):
        seen["levels"] = [k for k, c in d.level_boxes.items() if c.isChecked()]
        seen["number"] = d.number.text()
        d.pick_file(str(doc))
        d._check()
        return d.result()
    monkeypatch.setattr(ui.VersionDialog, "exec", keep_audience)
    v2 = w.new_version()
    assert seen == {"levels": ["technician"], "number": "2"} and S.version(db.conn, v1)["superseded_by"] == v2
    S.sign(db.conn, v2, u["teh"], PW)
    w.reload()
    monkeypatch.setattr(ui.SignersDialog, "exec", lambda d: seen.update(
        rows=d.rows, path=d.export(str(tmp_path / "s.xlsx"))) or 0)
    w.signers_btn.click()
    assert [(r["username"], bool(r["signed_at"])) for r in seen["rows"]] == [("teh", True)]
    assert seen["path"] and Path(seen["path"]).is_file(), ui.warned
    monkeypatch.setattr(ui.ByUserDialog, "exec", lambda d: seen.update(
        by=d.rows, shown=(d.only_missing.setChecked(True), d.shown())[1], bpath=d.export(str(tmp_path / "b.xlsx")))
        or 0)
    w.by_user_btn.click()
    assert {r["username"] for r in seen["shown"]} == set() and Path(seen["bpath"]).is_file()
    assert w.export(str(tmp_path / "all.xlsx")) and (tmp_path / "all.xlsx").is_file()


def test_next_number():
    from sinoptik.ui.sop import _next_number
    assert _next_number("1") == "2" and _next_number("2.0") == "3.0" and _next_number("A") == ""
