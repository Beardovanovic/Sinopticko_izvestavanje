"""„Prijavi grešku…”: a bug report written inside the program – the report with what the program adds by itself, its
picture kept as a JPEG BLOB, the Administrator's status, note, count and export (by default without pictures), the
user's own reports; the „Pomoć ▾” button, Ctrl+Shift+G and the windows."""
import os
import zipfile
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import bugreport as B  # noqa: E402
from sinoptik import live  # noqa: E402
from sinoptik.auth import AuthError  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def _users(db):
    mk = lambda n, full, role: db.users.create(n, full, role, "lozinka-1234", title="dr", must_change=False)
    return {"admin": mk("admin", "Ana Admin", "admin"), "pat": mk("pat", "Petar Patolog", "pathologist"),
            "teh": db.users.create("teh", "Tina Tehničar", "technician", "lozinka-1234", must_change=False,
                                   lab="histo")}


@pytest.fixture()
def env(protocols, tmp_path, monkeypatch):
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "pd"))       # the program log of this test
    db = CaseDB(tmp_path / "c.db", protocols)
    return db, _users(db)


JPEG = b"\xff\xd8\xff\xe0" + b"slika" * 50 + b"\xff\xd9"


# ---------------------------------------------------------------- the core (no Qt)
def test_tables_and_trigger_without_a_new_schema_number(env):
    db, _ = env
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 22
    tables = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"bug_reports", "bug_report_shots"} <= tables
    triggers = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert {"live_bug_reports_insert", "live_bug_reports_update", "live_bug_reports_delete"} <= triggers
    assert live.BUGS in live.AREAS and live.BUGS in live.counters(db.conn)


def test_upgrade_of_an_older_database_adds_the_tables_and_the_counter(env, protocols, tmp_path):
    db, _ = env
    db.conn.executescript("DROP TABLE bug_report_shots; DROP TABLE bug_reports;")
    db.conn.execute("DELETE FROM changes WHERE area='bugs'")
    db.conn.execute("DELETE FROM settings WHERE key LIKE 'start_ok:%'")   # SU2: an older program left no mark
    db.conn.commit()
    db.conn.close()
    db2 = CaseDB(tmp_path / "c.db", protocols)
    assert B.new_count(db2.conn) == 0 and live.BUGS in live.counters(db2.conn)


def test_a_report_keeps_what_the_program_adds(env, tmp_path):
    db, u = env
    log = B.log_path()
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("".join(f"2026-12-04 18:{i:02d}:00  red {i}\n" for i in range(60)), encoding="utf-8")
    before = live.counters(db.conn)[live.BUGS]
    rid = B.add(db.conn, what="  Posle „Finalizuj” poruka o grešci.\r\nIzveštaj nije potpisan.  ",
                doing="Otvorio sam slučaj 900/26.", user=u["pat"], window="BRPIS (MainWindow)", shot=JPEG)
    r = B.get(db.conn, rid)
    assert r["what"] == "Posle „Finalizuj” poruka o grešci.\nIzveštaj nije potpisan."
    assert r["doing"] == "Otvorio sam slučaj 900/26."
    assert r["username"] == "pat" and r["user_name"] == "dr Petar Patolog" and r["level"] == "Patolog"
    from sinoptik import __version__, storage
    assert r["version"] == __version__ and r["host"] == storage.hostname()
    assert r["window"] == "MainWindow" and r["workplace"] is None                # BR2: the kind only; no role
    from datetime import datetime
    assert abs((datetime.fromisoformat(r["created_at"]) - datetime.now()).total_seconds()) < 60   # local time
    assert r["status"] == B.NEW and r["has_shot"] == 1 and r["admin_note"] is None
    lines = r["log_tail"].split("\n")
    assert len(lines) == B.LOG_LINES and lines[-1].endswith("red 59") and lines[0].endswith("red 20")
    assert B.shot(db.conn, rid) == JPEG
    assert "image" not in B.reports(db.conn)[0]                                 # lists never load pictures
    assert live.counters(db.conn)[live.BUGS] == before + 1                     # every PC's count follows
    assert B.new_count(db.conn) == 1


def test_workplace_role_is_kept(env):
    from sinoptik import workplace
    db, u = env
    workplace.set_current(workplace.LAB, "LAB-PC")
    rid = B.add(db.conn, what="Tabla se ne osvežava.", user=u["teh"], log="")
    r = B.get(db.conn, rid)
    assert r["workplace"] == workplace.ROLES[workplace.LAB] and r["level"].startswith("Laboratorijski")
    assert r["log_tail"] is None and r["has_shot"] == 0 and B.shot(db.conn, rid) is None


def test_the_description_is_required_and_sizes_are_limited(env):
    db, u = env
    with pytest.raises(ValueError, match="Opišite"):
        B.add(db.conn, what="   \n ", user=u["pat"])
    rid = B.add(db.conn, what="x" * 10_000, doing="y" * 10_000, user=u["pat"], window="w" * 500,
                shot=b"z" * (B.MAX_SHOT_BYTES + 1), log="l" * 20_000)
    r = B.get(db.conn, rid)
    assert len(r["what"]) == B.MAX_WHAT and len(r["doing"]) == B.MAX_DOING and r["window"] is None   # not a kind
    assert len(r["log_tail"]) == B.LOG_MAX_CHARS and r["has_shot"] == 0       # a too large picture is not kept
    assert B.add(db.conn, what="a", shot=b"", user=None) and B.reports(db.conn)[0]["has_shot"] == 0


def test_no_log_file_is_no_problem(env, tmp_path):
    assert B.log_tail(tmp_path / "nema.log") == ""
    empty = tmp_path / "prazan.log"
    empty.write_text("", encoding="utf-8")
    assert B.log_tail(empty) == ""


def test_status_and_note_only_by_the_administrator(env):
    db, u = env
    rid = B.add(db.conn, what="Greška.", user=u["pat"], log="")
    with pytest.raises(AuthError):
        B.set_status(db.conn, rid, B.IN_WORK, "radim", user=u["pat"])
    with pytest.raises(ValueError):
        B.set_status(db.conn, rid, "nepoznat", user=u["admin"])
    with pytest.raises(ValueError):
        B.set_status(db.conn, 9999, B.SOLVED, user=u["admin"])
    before = live.counters(db.conn)[live.BUGS]
    assert B.set_status(db.conn, rid, B.IN_WORK, "  Proveravam.  ", user=u["admin"]) is True
    r = B.get(db.conn, rid)
    assert r["status"] == B.IN_WORK and r["admin_note"] == "Proveravam." and r["status_by"] == "admin"
    assert r["status_at"] and live.counters(db.conn)[live.BUGS] == before + 1
    assert B.new_count(db.conn) == 0
    assert B.set_status(db.conn, rid, B.IN_WORK, "Proveravam.", user=u["admin"]) is False   # nothing changed
    assert B.set_status(db.conn, rid, B.SOLVED, user=u["admin"]) is True                  # note kept
    assert B.get(db.conn, rid)["admin_note"] == "Proveravam."
    assert B.set_status(db.conn, rid, B.SOLVED, "", user=u["admin"]) is True             # note cleared
    assert B.get(db.conn, rid)["admin_note"] is None


def test_lists_filter_and_own_reports(env):
    db, u = env
    a = B.add(db.conn, what="Prva.", user=u["pat"], log="")
    b = B.add(db.conn, what="Druga.", user=u["teh"], log="")
    c = B.add(db.conn, what="Treća.", user=u["pat"], log="")
    B.set_status(db.conn, b, B.REJECTED, "Nije greška.", user=u["admin"])
    assert [r["id"] for r in B.reports(db.conn)] == [c, b, a]                  # the newest first
    assert [r["id"] for r in B.reports(db.conn, B.NEW)] == [c, a]
    assert [r["id"] for r in B.reports(db.conn, B.REJECTED)] == [b]
    assert [r["id"] for r in B.mine(db.conn, u["pat"])] == [c, a]
    assert [(r["status"], r["admin_note"]) for r in B.mine(db.conn, u["teh"])] == [(B.REJECTED, "Nije greška.")]
    assert B.mine(db.conn, None) == [] and B.new_count(db.conn) == 2
    text = B.describe(B.get(db.conn, b))
    assert "Prijava greške br." in text and "Status: Odbijeno" in text and "Nije greška." in text


def test_export_without_and_with_pictures(env, tmp_path):
    db, u = env
    a = B.add(db.conn, what="Prva greška.", doing="Štampa.", user=u["pat"], window="BRPIS", shot=JPEG, log="red")
    b = B.add(db.conn, what="Druga greška.", user=u["teh"], log="")
    with pytest.raises(AuthError):
        B.export(db.conn, [a], tmp_path / "x.zip", user=u["pat"])
    with pytest.raises(ValueError):
        B.export(db.conn, [], tmp_path / "x.zip", user=u["admin"])
    out = B.export(db.conn, [a, b], tmp_path / "izvoz" / "prijave.zip", user=u["admin"])
    with zipfile.ZipFile(out) as z:
        names = set(z.namelist())
        assert names == {"pregled.txt", f"prijava-{a:04d}.txt", f"prijava-{b:04d}.txt"}   # no picture by default
        one = z.read(f"prijava-{a:04d}.txt").decode("utf-8")
        assert "Prva greška." in one and "Štampa." in one and "Verzija programa:" in one and "red" in one
        assert "nisu priložene" in z.read("pregled.txt").decode("utf-8")
    out2 = B.export(db.conn, [a, b], tmp_path / "folder", with_shots=True, user=u["admin"])
    assert out2.is_dir() and (out2 / f"prijava-{a:04d}.jpg").read_bytes() == JPEG
    assert not (out2 / f"prijava-{b:04d}.jpg").exists()                      # b had no picture
    assert "priložene" in (out2 / "pregled.txt").read_text(encoding="utf-8")


# ---------------------------------------------------------------- BR2: what leaves the hospital
def test_only_the_kind_of_window_is_stored(env):
    db, u = env
    for given, kept in (("160/26 – dr Petar Patolog (MainWindow)", "MainWindow"), ("LabWindow", "LabWindow"),
                        ("Tabla laboratorije (LabWindow)", "LabWindow"), ("160/26", None), ("", None)):
        rid = B.add(db.conn, what="x", user=u["pat"], window=given, log="")
        assert B.get(db.conn, rid)["window"] == kept, given
    assert B.context(u["pat"], "160/26 (MainWindow)")["window"] == "MainWindow"


def test_scrub_removes_case_numbers_patient_ids_and_file_names():
    log = ("2026-12-23 16:11:41  GREŠKA: otvaranje 160/26 nije uspelo; 2026-12-23T16:11\n"
           '  File "C:\\BRPIS\\sinoptik\\ui\\form.py", line 1234, in load\n'
           "  D:\\Foto\\2026\\160-26_2.jpg ne postoji; \\\\SERVER\\Preparati\\4521\\slide 7.mrxs\n"
           "  slučaj 110-114/26, 1234/2026, PH 77_26 i 160 - 26; verzija 0.156.0, Python 3.14, "
           "23/12/2026, 23.12.2026.\n"
           "  ID pacijenta: 4521; patient_id=98765; pacijent 333; broj 98765, 12 i line 4521\n")
    out = B.scrub(log, {"4521", "98765"})
    R = B.REMOVED
    for gone in ("160/26", "160-26", "110-114/26", "1234/2026", "77_26", "160 - 26", "4521\\", "98765", "333",
                 "slide 7"):
        assert gone not in out, gone
    for kept in ("2026-12-23 16:11:41", "2026-12-23T16:11", "form.py", "line 1234", "verzija 0.156.0",
                 "Python 3.14", "23/12/2026", "23.12.2026.", "line 4521", ", 12 i"):
        assert kept in out, kept
    assert f"{R}.jpg" in out and f"{R}.mrxs" in out and f"ID pacijenta: {R}" in out and f"patient_id={R}" in out
    assert B.scrub("", {"1"}) == "" and B.scrub(None) == ""
    assert B.scrub("broj 4521 i 98765") == "broj 4521 i 98765"            # bare numbers only when known IDs


def _case_row(db, number: str, patient: str) -> None:
    db.conn.execute("INSERT INTO cases (case_number, patient_id, protocol_id, protocol_version, status, answers, "
                    "created_at, updated_at) VALUES (?, ?, 'x', '1', 'draft', '{}', '2026-12-23', '2026-12-23')",
                    (number, patient))
    db.conn.commit()


def test_known_patient_ids_come_from_the_cases(env):
    db, u = env
    _case_row(db, "900/26", "004521")
    _case_row(db, "901/26", "12")
    assert B.known_patient_ids(db.conn) == {"4521"}                          # 12: too short to tell from a count


def test_export_text_leaves_without_case_numbers(env, tmp_path):
    db, u = env
    _case_row(db, "900/26", "4521")
    log = "2026-12-23 10:00:00  GREŠKA: D:\\Foto\\900-26_1.jpg (pacijent 4521)"
    rid = B.add(db.conn, what="Slučaj 900/26 ne može da se potpiše.", doing="Otvorio 900/26, pacijent 4521.",
                user=u["pat"], log=log)
    # a report written before v0.157.0 still holds the window title with the PH number
    db.conn.execute("UPDATE bug_reports SET window='900/26 – dr Petar Patolog (MainWindow)' WHERE id=?", (rid,))
    db.conn.commit()
    B.set_status(db.conn, rid, B.IN_WORK, "Vidi 900/26.", user=u["admin"])
    out = B.export(db.conn, [rid], tmp_path / "p.zip", user=u["admin"])
    with zipfile.ZipFile(out) as z:
        text = "".join(z.read(n).decode("utf-8") for n in z.namelist())
    assert "900" not in text and "4521" not in text
    assert "Otvoren prozor: MainWindow" in text and f"Slučaj {B.REMOVED} ne može" in text
    assert f"{B.REMOVED}.jpg" in text and f"Vidi {B.REMOVED}." in text and B.REMOVED in text
    stored = B.get(db.conn, rid)                                             # the database is not rewritten
    assert "900/26" in stored["window"] and "900/26" in stored["what"] and "900-26_1.jpg" in stored["log_tail"]


# ---------------------------------------------------------------- the windows (Qt)
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def ui(qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui import bugreport as UI
    said = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: said.append(a[2]))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: said.append(a[2]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: said.append(a[2]))
    UI.said = said
    yield UI
    UI.uninstall()


def _picture(w=400, h=300):
    from PySide6.QtGui import QPixmap
    pm = QPixmap(w, h)
    pm.fill()
    return pm


def test_jpeg_is_scaled_down(ui):
    from PySide6.QtGui import QPixmap
    data = ui.jpeg_bytes(_picture(3200, 1000))
    assert data[:2] == b"\xff\xd8"
    pm = QPixmap()
    assert pm.loadFromData(data) and pm.width() == ui.SHOT_MAX_SIDE and pm.height() == 500
    assert ui.jpeg_bytes(None) is None and ui.jpeg_bytes(QPixmap()) is None


def test_report_dialog_sends_with_and_without_picture(ui, env):
    db, u = env
    d = ui.BugReportDialog(db.conn, u["pat"], "BRPIS (MainWindow)", _picture())
    assert d.shot_box.isChecked() and d.shot_box.isEnabled()                # on by default
    d.send()                                                                 # nothing written: it stays open
    assert d.saved_id is None and "Opišite" in ui.said[-1] and B.reports(db.conn) == []
    d.what.setPlainText("Program se zamrzao.")
    d.doing.setPlainText("Štampao sam nalepnice.")
    d.send()
    r = B.get(db.conn, d.saved_id)
    assert r["what"] == "Program se zamrzao." and r["window"] == "MainWindow" and r["has_shot"] == 1
    assert B.shot(db.conn, d.saved_id)[:2] == b"\xff\xd8" and f"br. {d.saved_id}" in ui.said[-1]
    d2 = ui.BugReportDialog(db.conn, u["pat"], "x", _picture())
    d2.shot_box.setChecked(False)                                           # the user unticks the picture
    d2.what.setPlainText("Bez slike.")
    d2.send()
    assert B.get(db.conn, d2.saved_id)["has_shot"] == 0
    d3 = ui.BugReportDialog(db.conn, u["pat"], "x", None)                   # no picture to offer
    assert not d3.shot_box.isChecked() and not d3.shot_box.isEnabled()


def _main(protocols, db, user):
    import sinoptik.ui.main_window as MW
    return MW.MainWindow(protocols, db, user)


def _close(w):
    from PySide6.QtWidgets import QApplication
    import sinoptik.ui.main_window as MW
    w.dirty = False
    w.close()
    for f in w.findChildren(MW._ActivityFilter):
        QApplication.instance().removeEventFilter(f)


def test_help_button_badge_and_menus(ui, env, protocols, monkeypatch):
    db, u = env
    w = _main(protocols, db, u["admin"])
    try:
        btn = ui.install(w, db, u["admin"])
        assert btn is w.help_button and ui.install(w, db, u["admin"]) is btn          # once
        assert btn.text() == "Pomoć ▾" and btn.a_admin.isVisible() and btn.a_mine.isVisible()
        assert "Ctrl+Shift+G" in btn.a_report.text()
        B.add(db.conn, what="Nova.", user=u["pat"], log="")
        ui._on_live({live.BUGS})                                                     # the live refresh
        assert btn.text() == "Pomoć (1) ▾" and btn.property("tone") == "alarm" and "(1)" in btn.a_admin.text()
        assert btn.status_badge is not None and not btn.status_badge.isHidden()      # visible when » hides it
        assert btn.status_badge.text() == "Nove prijave grešaka: 1"
        extra = btn.add_action("Oglasna tabla…", lambda: None, before_reports=True)  # the message board, later
        assert btn.menu_.actions()[0] is extra
        opened = []
        monkeypatch.setattr(ui.BugAdminDialog, "exec", lambda d: opened.append(d) or 0)
        btn.show_admin()
        assert opened and opened[0].recs[0]["what"] == "Nova."
    finally:
        _close(w)
    w2 = _main(protocols, db, u["pat"])
    try:
        btn2 = ui.attach(w2, db, lambda: u["pat"])
        assert btn2.text() == "Pomoć ▾" and not btn2.a_admin.isVisible()        # no count, no list for others
        assert btn2.status_badge.isHidden()
        shown = []
        monkeypatch.setattr(ui.BugAdminDialog, "exec", lambda d: shown.append(d) or 0)
        btn2.show_admin()
        assert shown == []
        mine = []
        monkeypatch.setattr(ui.MyReportsDialog, "exec", lambda d: mine.append(d) or 0)
        btn2.show_mine()
        assert mine[0].table.rowCount() == 1 and mine[0].table.item(0, 2).text() == "Nova"
    finally:
        _close(w2)


def test_shortcut_opens_the_report_with_a_picture_of_the_window(ui, env, protocols, monkeypatch):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication
    db, u = env
    w = _main(protocols, db, u["pat"])
    try:
        ui.install(w, db, u["pat"])
        seen = []

        def exec_(d):
            seen.append(d)
            d.what.setPlainText("Prečica radi.")
            d.send()
            return 1
        monkeypatch.setattr(ui.BugReportDialog, "exec", exec_)
        monkeypatch.setattr(QApplication, "activeWindow", staticmethod(lambda: w))
        ev = QKeyEvent(QEvent.KeyPress, Qt.Key_G, Qt.ControlModifier | Qt.ShiftModifier)
        assert ui._state["filter"].eventFilter(w, ev) is True
        assert len(seen) == 1 and seen[0].picture is not None and seen[0].shot_box.isChecked()
        r = B.reports(db.conn)[0]
        assert r["what"] == "Prečica radi." and r["username"] == "pat" and r["window"] == "MainWindow"   # BR2
        other = QKeyEvent(QEvent.KeyPress, Qt.Key_G, Qt.ControlModifier)
        assert ui._state["filter"].eventFilter(w, other) is False and len(seen) == 1
        w._locked = True                                                     # the screen lock: nothing opens
        assert ui._state["filter"].eventFilter(w, ev) is False and len(seen) == 1
    finally:
        _close(w)


def test_later_main_windows_get_the_button_when_shown(ui, env, protocols):
    from PySide6.QtWidgets import QMainWindow, QToolBar
    db, u = env
    w = _main(protocols, db, u["admin"])
    try:
        ui.install(w, db, u["admin"])
        other = QMainWindow()
        other.addToolBar(QToolBar("Druga"))
        other.show()
        assert isinstance(getattr(other, "help_button", None), ui.HelpButton)
        assert other.help_button.admin()
        bare = QMainWindow()                                                 # no toolbar: only the shortcut
        bare.show()
        assert getattr(bare, "help_button", None) is None
        other.close()
        bare.close()
    finally:
        _close(w)


def test_admin_window_status_note_and_export(ui, env, monkeypatch, tmp_path):
    db, u = env
    a = B.add(db.conn, what="Prva.", user=u["pat"], shot=ui.jpeg_bytes(_picture()), log="")
    b = B.add(db.conn, what="Druga.", user=u["teh"], log="")
    d = ui.BugAdminDialog(db, u["admin"])
    assert d.table.rowCount() == 2 and "novih: 2" in d.count.text()
    assert not d.save_btn.isEnabled() and not d.export_btn.isEnabled()
    d.table.selectRow(1)                                                     # the older one: a, with a picture
    assert d.current()["id"] == a and "Prva." in d.text.toPlainText() and d.big_btn.isEnabled()
    d.status.setCurrentIndex(d.status.findData(B.SOLVED))
    d.note.setPlainText("Ispravljeno u sledećoj verziji.")
    d.save_btn.click()
    assert B.get(db.conn, a)["status"] == B.SOLVED and B.get(db.conn, a)["admin_note"].startswith("Ispravljeno")
    assert d.current()["id"] == a                                            # still chosen after reload
    d.filter.setCurrentIndex(d.filter.findData(B.NEW))
    assert [r["id"] for r in d.recs] == [b]
    d.filter.setCurrentIndex(0)
    d.table.selectAll()
    assert sorted(d.selected_ids()) == [a, b] and d.current() is None and d.export_btn.isEnabled()
    out = d.export(target=tmp_path / "p.zip", with_shots=False)
    with zipfile.ZipFile(out) as z:
        assert not any(n.endswith(".jpg") for n in z.namelist())
    # through the export dialog: the default is without pictures
    monkeypatch.setattr(ui.ExportDialog, "exec", lambda dlg: (setattr(d, "seen_default", dlg.no_shots.isChecked())
                                                              or 1))
    from PySide6.QtWidgets import QFileDialog
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(tmp_path / "q"), "")))
    out2 = d.export()
    assert d.seen_default is True and out2 == tmp_path / "q.zip" and out2.exists()
    with zipfile.ZipFile(out2) as z:
        assert not any(n.endswith(".jpg") for n in z.namelist())
    B.add(db.conn, what="Treća.", user=u["pat"], log="")
    d.show()
    d._changed({live.BUGS})                                                  # a colleague's report appears
    assert d.table.rowCount() == 3
    d.close()


def test_window_name_is_the_kind_and_export_dialog_says_what_the_text_holds(ui):
    from PySide6.QtWidgets import QMainWindow
    w = QMainWindow()
    w.setWindowTitle("160/26 – dr Petar Patolog")
    assert ui.window_name(w) == "QMainWindow" and ui.window_name(None) == ""     # BR2: never the title
    d = ui.ExportDialog(2)
    assert d.texts_note.text() == B.EXPORT_TEXT_NOTE and B.REMOVED in B.EXPORT_TEXT_NOTE
    assert "PH brojevi" in B.EXPORT_TEXT_NOTE and d.no_shots.isChecked()
