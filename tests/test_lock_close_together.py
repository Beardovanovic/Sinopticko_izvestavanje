"""Second code review of v0.157.0, fix group 6, third C: every window of the program locks and closes together.

LK1 the Administrator's Nuklearna medicina window, LK2 „Spoljašnji materijal” of the Administrator's board, UR1 a
forced restart never stops at a child window's question, UR1b an Administrator's kept RADS draft is offered back
(no expiry, an old one with its age), SG1 the HL7 export of a signed report is the signed text, SD2 and PW1 the
password helpers, C42S two registers refuse an overwrite, DA2S learning of wording never blocks a signature, C20S
the dictionary tool creates no database, DM1 the import names research_exports. Made-up data only."""
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.ui import lockguard  # noqa: E402
from sinoptik.ui import update_ui as U  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PW = "lozinka12345"


@pytest.fixture(scope="module")
def protocols():
    from sinoptik.engine import load_all
    return load_all(ROOT / "protocols")


@pytest.fixture
def db(tmp_path, protocols):
    d = CaseDB(tmp_path / "x.db", protocols)
    yield d
    d.conn.close()


@pytest.fixture
def admin(db):
    return db.users.create("admin", "Ana Admin", "admin", PW, must_change=False)


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def said(monkeypatch, tmp_path):
    """Every question is answered Cancel and written down; drafts go to tmp_path/podaci; no log file."""
    from PySide6.QtWidgets import QMessageBox
    out = []
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: out.append(("question", a[2]))
                                                              or QMessageBox.Cancel))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: out.append(("warning", a[2]))))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: out.append(("info", a[2]))))
    monkeypatch.setattr(QMessageBox, "exec", lambda self: out.append(("box", self.text())) or 0)
    monkeypatch.setattr(U, "_log", lambda line: None)
    monkeypatch.setattr(U, "fallback_file", lambda: tmp_path / "temp" / U.DRAFT_FILE)
    U.set_draft_dir(tmp_path / "podaci")
    yield out
    U.set_draft_dir(None)
    lockguard.set_program_state(None)


def _questions(said):
    return [s for s in said if s[0] in ("question", "box")]


class _Lock:
    """The lock screen, answered in turn from `answers` (0 = „Zatvori program”, 1 = the right password).
    `during` is called while the lock screen is up."""

    def __init__(self, answers, during=None):
        self.answers, self.shown, self.notes, self.during = list(answers), 0, [], during

    def __call__(self, *a, **k):
        outer = self
        outer.shown += 1
        outer.notes.append(k.get("note", ""))

        class D:
            def exec(self):
                if outer.during is not None:
                    outer.during()
                return outer.answers.pop(0) if outer.answers else 1
        return D()


def _main(db, user, protocols):
    from sinoptik.backup import BackupManager
    from sinoptik.ui.main_window import MainWindow
    win = MainWindow(protocols, db, user, BackupManager(db, active=False))
    win.show()
    return win


def _dirty(child, patient=""):
    child.f_patient.setText(patient)          # no patient ID: the quiet save cannot store it, the draft is kept
    child.dirty = True


# ================================================================ LK1
def test_nuclear_window_closes_with_the_locked_reporting_window_and_comes_back(db, admin, protocols, qapp, said,
                                                                               tmp_path, monkeypatch):
    from sinoptik.ui import main_window as MW
    lock = _Lock([0])
    monkeypatch.setattr(MW, "LoginDialog", lock)
    win = _main(db, admin, protocols)
    win.show_nuclear()
    child = win._nuclear_win
    assert lockguard.owned(win) == [child]
    _dirty(child)
    win.lock()                                        # „Zatvori program” on the lock screen
    assert _questions(said) == []                     # nobody at the PC is asked anything
    assert lock.shown == 1 and not win.isVisible() and not child.isVisible()
    kept = U.load_drafts(tmp_path / "podaci")
    assert [(d["kind"], d["user"]) for d in kept] == [("thyroid", "admin")]

    # UR1b: the Administrator signs in again – the draft opens in the Nuklearna medicina window, unsaved
    win2 = _main(db, admin, protocols)
    lines = U.restore_drafts(win2, tmp_path / "podaci")
    assert len(lines) == 1 and "štitaste" in lines[0]
    assert win2._nuclear_win.isVisible() and win2._nuclear_win.dirty
    assert U.load_drafts(tmp_path / "podaci") == []
    win2._nuclear_win.dirty = False
    win2.close()


def test_child_windows_are_held_in_place_while_the_reporting_window_is_locked(db, admin, protocols, qapp, said,
                                                                              monkeypatch):
    from sinoptik.ui import main_window as MW
    seen = {}
    win_box = {}

    def during():
        w = win_box["win"]
        seen["enabled"] = [c.isEnabled() for c in (w._nuclear_win, w._imaging_win)]
        seen["closed"] = w._nuclear_win.close()       # whoever is at the PC cannot close it (nor answer its question)
        seen["visible"] = w._nuclear_win.isVisible()
    monkeypatch.setattr(MW, "LoginDialog", _Lock([1], during))
    win = win_box["win"] = _main(db, admin, protocols)
    win.show_nuclear()
    win.show_imaging()
    _dirty(win._nuclear_win, "104242")
    win.lock()                                        # the right password
    assert seen == {"enabled": [False, False], "closed": False, "visible": True}
    assert _questions(said) == []
    assert not win._locked and win._nuclear_win.isEnabled() and win._imaging_win.isEnabled()
    assert win._nuclear_win.isVisible() and win._nuclear_win.dirty    # what was typed is still there
    win._nuclear_win.dirty = False
    win.close()


def test_a_draft_kept_nowhere_keeps_the_lock_up(db, admin, protocols, qapp, said, monkeypatch, tmp_path):
    from sinoptik.ui import main_window as MW
    lock = _Lock([0, 1])
    monkeypatch.setattr(MW, "LoginDialog", lock)
    U.set_draft_dir(None)                             # no drafts folder (and a lock is not a forced restart)
    win = _main(db, admin, protocols)
    win.show_nuclear()
    child = win._nuclear_win
    _dirty(child)
    win.lock()
    assert lock.shown == 2 and "nije zatvoren" in lock.notes[1]
    assert win.isVisible() and child.isVisible() and child.dirty and child.isEnabled()
    assert not (tmp_path / "temp").exists()
    child.dirty = False
    win.close()


# ================================================================ LK2
@pytest.mark.parametrize("how", ["lock", "close"])
def test_external_material_closes_with_the_reporting_window(how, db, admin, protocols, qapp, said, monkeypatch):
    from sinoptik.ui import main_window as MW
    monkeypatch.setattr(MW, "LoginDialog", _Lock([0]))
    win = _main(db, admin, protocols)
    win.show_lab_board()
    board = win._lab_board
    board.show_external()
    ext = board._external_win
    assert ext.isVisible() and lockguard.owner_of(ext) is board and lockguard.owner_of(board) is win
    if how == "lock":
        win.lock()
    else:
        assert win.close()
    from PySide6.QtWidgets import QApplication
    QApplication.processEvents()
    assert not win.isVisible() and not board.isVisible()
    assert not lockguard._alive(ext) or not ext.isVisible()           # it never outlives the reporting window
    assert _questions(said) == []


def test_external_material_takes_no_input_while_held(db, admin, protocols, qapp, said, monkeypatch):
    from sinoptik.ui import main_window as MW
    seen = {}

    def during():
        seen["can_act"] = ext_box["ext"].can_act
    ext_box = {}
    monkeypatch.setattr(MW, "LoginDialog", _Lock([1], during))
    win = _main(db, admin, protocols)
    win.show_lab_board()
    win._lab_board.show_external()
    ext_box["ext"] = win._lab_board._external_win
    win.lock()
    assert seen == {"can_act": False} and ext_box["ext"].can_act
    win.close()


def test_a_board_window_that_stays_keeps_the_reporting_window_open(db, admin, protocols, qapp, said):
    from PySide6.QtWidgets import QMainWindow

    class Stays(QMainWindow):                         # e.g. „Makroskopija” whose technician chose to stay
        def closeEvent(self, e):
            e.ignore()
    win = _main(db, admin, protocols)
    win.show_lab_board()
    board = win._lab_board
    stays = Stays()
    stays.show()
    lockguard.register(stays, board)
    assert win.close() is False
    assert win.isVisible() and board.isVisible() and stays.isVisible()
    lockguard.register(stays, None)
    stays.hide()
    assert win.close()


# ================================================================ UR1
@pytest.mark.parametrize("order", ["program-first", "children-first"])
def test_forced_restart_closes_every_window_without_a_question(order, db, admin, protocols, qapp, said, tmp_path):
    win = _main(db, admin, protocols)
    win.show_nuclear()
    win.show_imaging()
    win.show_gynecology()
    kids = [win._nuclear_win, win._imaging_win, win._gyn_win]
    for k in kids:
        _dirty(k)
    if order == "children-first":
        lockguard.set_program_state(lockguard.QUIET_RESTART)          # UpdateWatcher.restart()
        for k in kids:
            assert k.close()
    U.UpdateWatcher._finish(SimpleNamespace(window=win, forced_dialog=None))
    assert _questions(said) == []
    assert not win.isVisible() and not any(k.isVisible() for k in kids)
    kept = sorted(d["kind"] for d in U.load_drafts(tmp_path / "podaci"))
    assert kept == ["gyn", "imaging", "thyroid"]
    assert lockguard.program_state() is None          # nothing of the restart is left behind


def test_forced_restart_keeps_a_draft_in_the_temp_folder_as_a_last_resort(db, admin, protocols, qapp, said,
                                                                           tmp_path):
    U.set_draft_dir(None)                             # the drafts folder is unknown
    win = _main(db, admin, protocols)
    win.show_nuclear()
    _dirty(win._nuclear_win)
    U.UpdateWatcher._finish(SimpleNamespace(window=win, forced_dialog=None))
    assert not win.isVisible() and not win._nuclear_win.isVisible() and _questions(said) == []
    last = tmp_path / "temp" / U.DRAFT_FILE
    assert [d["kind"] for d in json.loads(last.read_text(encoding="utf-8"))["drafts"]] == ["thyroid"]
    ddir = tmp_path / "podaci"                        # the next start reads it with the others ...
    assert [d["kind"] for d in U.load_drafts(ddir)] == ["thyroid"]
    win2 = _main(db, admin, protocols)
    assert len(U.restore_drafts(win2, ddir)) == 1     # ... offers it back, and the last-resort file is emptied
    assert not last.exists() and U.load_drafts(ddir) == []
    win2._nuclear_win.dirty = False
    win2.close()


# ================================================================ UR1b
@pytest.mark.parametrize("kind", ["imaging", "gyn", "thyroid", "orads", "lirads"])
def test_an_administrators_kept_draft_of_every_kind_is_offered_back(kind, db, admin, protocols, qapp, said,
                                                                    tmp_path):
    win = _main(db, admin, protocols)
    opener = {"imaging": win.show_imaging, "gyn": win.show_gynecology, "thyroid": win.show_nuclear}
    if kind in opener:
        opener[kind]()
        child = getattr(win, {"imaging": "_imaging_win", "gyn": "_gyn_win", "thyroid": "_nuclear_win"}[kind])
    else:
        win.show_imaging()
        child = U._rescue_target(win._imaging_win, kind)
    _dirty(child, "104242")
    report = child.collect()
    child.dirty = False
    win.close()
    ddir = tmp_path / "podaci"
    old = (datetime.now() - timedelta(days=12)).isoformat(timespec="seconds")
    U._store_drafts(ddir, [{"kind": kind, "user": "admin", "saved": old, "report": report}])
    assert len(U.load_drafts(ddir)) == 1              # twelve days old: never dropped
    win2 = _main(db, admin, protocols)
    lines = U.restore_drafts(win2, ddir)
    assert len(lines) == 1 and "pre 12 dana" in lines[0]
    target = U._rescue_target(win2, kind)
    assert target.isVisible() and target.dirty and target.f_patient.text() == "104242"
    assert U.load_drafts(ddir) == []
    for w in (target, getattr(win2, "_imaging_win", None)):
        if w is not None:
            w.dirty = False
    win2.close()


def test_a_fresh_draft_has_no_age_note():
    now = datetime.now().isoformat(timespec="seconds")
    assert U.draft_age_note({"saved": now}) == ""
    assert "pre 7 dana" in U.draft_age_note({"saved": (datetime.now() - timedelta(days=7)).isoformat()})


# ================================================================ SG1
def test_hl7_of_a_signed_report_is_the_signed_text(db, protocols, qapp, said):
    from sinoptik import cyto, engine
    from sinoptik.backup import BackupManager
    from sinoptik.ui.main_window import MainWindow
    doc = db.users.create("pat", "Petar Patolog", "pathologist", PW, title="dr", must_change=False)
    p = protocols["cy_thyroid"]
    cyto.set_enabled(db, cyto.ROM_KEY, True, protocols)
    cyto.set_enabled(db, cyto.ICD10_KEY, True, protocols)
    answers = {}
    for s in p.sections:
        for it in s.items:
            if getattr(it, "options", None):
                answers[it.id] = (it.options[min(3, len(it.options) - 1)].id if it.type != engine.MULTI
                                  else [it.options[0].id])
            elif it.type == engine.TEXT:
                answers[it.id] = "tekst"
    meta = {"case_number": "501/26", "patient_id": "104242", "pathologist": doc.display, "assigned_to": doc.username,
            "signature": "Elektronski potpisao: dr Petar Patolog, 23.12.2026 10:00"}
    signed = p.render_text(answers, {**meta, "status": "final"})
    cid = db.save(None, meta, p, answers, signed, "final", user=doc)
    cyto.set_enabled(db, cyto.ROM_KEY, False, protocols)       # the Administrator turns both switches off again
    cyto.set_enabled(db, cyto.ICD10_KEY, False, protocols)
    assert p.render_text(answers, {**meta, "status": "final"}) != signed
    win = MainWindow(protocols, db, doc, BackupManager(db, active=False))
    win.open_case(cid)
    got = {}
    win._export = lambda ext, content: got.__setitem__(ext, content)
    win.export_hl7()
    win.export_json()
    obx = [seg for seg in got[".hl7"].split("\r") if "|REPORT^" in seg][0]
    body = obx.split("|")[5].replace("\\.br\\", "\n")
    assert [ln for ln in signed.splitlines() if ln.strip() and ln.strip() not in body] == []
    assert json.loads(got[".json"])["report_text"].strip() == body.strip()
    win.close()


# ================================================================ SD2, PW1
class _Users:
    def __init__(self, error=None):
        self.tried, self.error = [], error

    def authenticate(self, username, pw):
        self.tried.append(pw)
        if self.error:
            from sinoptik.auth import AuthError
            raise AuthError(self.error)


def test_one_password_helper_empty_is_no_attempt_and_a_locked_account_stops(qapp, said, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    from sinoptik.ui import auth_dialogs as AD
    typed = iter([("", True), ("tajna", True)])
    titles = []
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda parent, title, *a, **k: titles.append(title)
                                                              or next(typed)))
    users, me = _Users(), SimpleNamespace(username="admin", display="Ana Admin")
    assert AD.confirm_admin(None, users, me, "Premeštanje baze.")
    assert users.tried == ["tajna"] and titles == [AD.ADMIN_CONFIRM_TITLE] * 2      # the empty one was never tried
    locked = _Users("Previše pogrešnih pokušaja – nalog je zaključan 15 minuta.")
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("pogresno", True)))
    assert AD.confirm_password(None, locked, me, "Potpis.") is False      # signing too: it stops asking
    assert locked.tried == ["pogresno"]


def test_database_actions_ask_through_the_administrators_helper(monkeypatch):
    from sinoptik.ui import auth_dialogs as AD
    from sinoptik.ui import storage_dialogs as SD
    asked = []
    monkeypatch.setattr(AD, "confirm_admin", lambda parent, users, user, purpose: asked.append(purpose) or True)
    monkeypatch.setattr(AD, "confirm_password", lambda *a, **k: pytest.fail("not the signature's box"))
    me = SimpleNamespace(db=SimpleNamespace(users=None), user=SimpleNamespace(username="admin"))
    assert SD.DatabaseDialog._password(me, "Šifrovanje baze.")
    assert asked == ["Šifrovanje baze."]


# ================================================================ C42S
def test_two_registers_refuse_to_overwrite_a_change_of_another_pc(db, admin):
    from sinoptik import chemicals as C
    from sinoptik import eqa as E
    iid = C.save_item(db.conn, admin, name="Probna hemikalija G6", unit="L")
    opened = C.item(db.conn, iid)                     # PC 1 opens it
    C.save_item(db.conn, admin, iid, opened=dict(opened), name="Probna hemikalija G6", unit="L", notes="PC 2")   # PC 2 saves
    with pytest.raises(C.ChemError, match="u međuvremenu"):
        C.save_item(db.conn, admin, iid, opened=opened, name="Probna hemikalija G6", unit="L", notes="PC 1")
    assert C.item(db.conn, iid)["notes"] == "PC 2"
    C.save_item(db.conn, admin, iid, opened=C.item(db.conn, iid), name="Probna hemikalija G6", unit="L", notes="PC 1")
    assert C.item(db.conn, iid)["notes"] == "PC 1"    # opened again: saved

    sid = E.add_scheme(db.conn, admin, name="NordiQC", provider="NordiQC", area="ihh")
    rid = E.save_round(db.conn, admin, scheme_id=sid, round_code="Run 72")
    opened = E.get_round(db.conn, rid)
    E.save_round(db.conn, admin, rid, opened=dict(opened), topic="HER2")
    with pytest.raises(E.EqaError, match="u međuvremenu"):
        E.save_round(db.conn, admin, rid, opened=opened, topic="ER")
    assert E.get_round(db.conn, rid)["topic"] == "HER2"


# ================================================================ DA2S
def test_an_error_in_learning_of_wording_never_blocks_a_signature(db, protocols, monkeypatch):
    from sinoptik import wording
    doc = db.users.create("pat", "Petar Patolog", "pathologist", PW, title="dr", must_change=False)
    p = protocols["cy_thyroid"]

    def broken(conn, protocols_, case_id):
        raise RuntimeError("neočekivano")
    monkeypatch.setattr(wording, "learn_case", broken)
    meta = {"case_number": "502/26", "patient_id": "104243", "pathologist": doc.display, "assigned_to": doc.username}
    cid = db.save(None, meta, p, {}, "tekst", "final", user=doc)
    assert db.get(cid)["status"] == "final"


# ================================================================ C20S
def test_dictionary_tool_never_creates_a_database(tmp_path):
    missing = tmp_path / "nema" / "sinoptik.db"
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "export_dictionary.py"), "--reindex", str(missing)],
                       capture_output=True, text=True, cwd=str(ROOT), timeout=300)
    assert r.returncode != 0 and "nije pronađena" in r.stderr
    assert not missing.exists()


# ================================================================ DM1
def test_import_names_the_research_export_log(tmp_path, db, admin):
    from sinoptik import dbmerge
    assert dbmerge.labels()["research_exports"] == "zapis izvoza za istraživanje"
