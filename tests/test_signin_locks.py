"""Sign-in and locks (code review of v0.152.1, fix group 1, third C): C23 Windows sign-in from Windows itself,
LOCK1 a cancelled lock never leaves a window usable, HB1 „Pomoć ▾” obeys the lock, B5 windows opened from a locked
board, SD1 the Administrator's password again for sensitive actions, C24 the stores check who signs, deletes,
amends and takes over. Made-up data only."""
import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import auth  # noqa: E402
from sinoptik.auth import AuthError, signature_line  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PW = "lozinka12345"


@pytest.fixture
def db(tmp_path):
    d = CaseDB(tmp_path / "x.db", {})
    yield d
    d.conn.close()


def _users(db):
    u = db.users
    return {"admin": u.create("admin", "Ana Admin", "admin", PW, windows_account="a.admin", must_change=False),
            "pat": u.create("pat", "Petar Patolog", "pathologist", PW, title="dr", must_change=False),
            "pat2": u.create("pat2", "Pera Drugi", "pathologist", PW, title="dr", must_change=False),
            "rez": u.create("rez", "Rade Rezident", "resident", PW, title="dr", must_change=False),
            "teh": u.create("teh", "Tea Tehnić", "technician", PW, must_change=False, lab="histo"),
            "rad": u.create("rad", "Ivana Ivić", "radiologist", PW, title="dr", must_change=False)}


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def quiet(monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    said = []
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: said.append(("warning", a[2]))))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: said.append(("info", a[2]))))
    return said


class _Lock:
    """The lock screen, answered in turn from `answers` (0 = „Zatvori program”, 1 = the right password)."""

    def __init__(self, answers):
        self.answers, self.shown, self.notes = list(answers), 0, []

    def __call__(self, *a, **k):
        outer = self
        outer.shown += 1
        outer.notes.append(k.get("note", ""))

        class D:
            def exec(self):
                return outer.answers.pop(0) if outer.answers else 1
        return D()


# ================================================================ C23
def test_windows_sign_in_never_trusts_an_environment_variable(db, monkeypatch):
    u = _users(db)
    for k in ("USERNAME", "USER", "LOGNAME", "LNAME"):
        monkeypatch.setenv(k, "a.admin")             # what `set USERNAME=a.admin` does before the program starts
    names = auth.windows_accounts()
    assert names and all(n.casefold() != "a.admin" for n in names)
    assert auth.windows_account().casefold() != "a.admin"
    assert db.users.windows_signin() is None          # the Administrator is NOT signed in without a password
    me = db.users.create("ja", "Ja Sam", "pathologist", PW, windows_account=auth.windows_account(), must_change=False)
    assert db.users.windows_signin().id == me.id      # the account Windows says this program runs under
    assert db.users.windows_signin("A.ADMIN").id == u["admin"].id   # explicit name (tests), case-insensitive


def test_a_link_with_the_domain_matches_only_that_domain(db):
    u = _users(db)
    db.users.update(u["pat"].id, windows_account="BOLNICA\\pperic")
    assert db.users.by_windows(["BOLNICA\\pperic", "pperic"]).id == u["pat"].id
    assert db.users.by_windows(["DRUGI\\pperic", "pperic"]) is None
    db.users.update(u["pat2"].id, windows_account="pdrugi")
    assert db.users.by_windows(["BOLNICA\\pdrugi", "pdrugi"]).id == u["pat2"].id
    assert db.users.by_windows([]) is None and db.users.by_windows("") is None


# ================================================================ LOCK1: the imaging window and its O-RADS window
def _imaging(db, rad, monkeypatch, answers):
    from sinoptik.ui import imaging_window as IW
    lock = _Lock(answers)
    monkeypatch.setattr(IW, "LoginDialog", lock)
    win = IW.ImagingWindow(db, rad, standalone=True)
    win.show()
    win.show_orads()
    child = win._orads_win
    child.f_patient.setText("104242")
    child._changed()
    return win, child, lock


def test_closing_from_the_lock_screen_saves_the_child_draft_and_closes_everything(db, qapp, quiet, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    u = _users(db)
    asked = []
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: asked.append(a[2]) or QMessageBox.Cancel))
    win, child, lock = _imaging(db, u["rad"], monkeypatch, [0])
    assert child.dirty
    win.lock()
    assert asked == []                                # nobody at the PC is asked „Sačuvati ih?”
    assert not win.isVisible() and not child.isVisible() and lock.shown == 1
    assert [r["patient_id"] for r in child.store.list()] == ["104242"]     # the draft is in the database


def test_a_child_that_cannot_save_keeps_the_lock_up_until_the_password(db, qapp, quiet, monkeypatch):
    u = _users(db)
    win, child, lock = _imaging(db, u["rad"], monkeypatch, [0, 0, 1])
    monkeypatch.setattr(child, "save", lambda quiet=False: False)          # e.g. the database is away
    from sinoptik.ui import update_ui
    monkeypatch.setattr(update_ui, "_DRAFT_DIR", None)   # fix group 6: and it cannot be kept on this PC either
    win.lock()
    assert lock.shown == 3                            # „Zatvori program” twice: the lock came back each time
    assert lock.notes[1] and lock.notes[2] and "nije zatvoren" in lock.notes[1]
    assert win.isVisible() and child.isVisible() and child.dirty           # nothing typed was thrown away
    assert not win._locked                            # the right password unlocked it ...
    win.lock()                                        # ... and it locks again (it used to never lock again)
    assert lock.shown == 4 and not win._locked
    win.last_activity = datetime.now() - timedelta(hours=3)
    win._check_idle()
    assert lock.shown == 5
    child.dirty = False
    win.dirty = False
    win.close()


# ================================================================ LOCK1: the Administrator's reporting window
def test_reporting_window_lock_with_an_unsaved_bi_rads_child(db, qapp, quiet, monkeypatch, tmp_path):
    from sinoptik.engine import load_all
    from sinoptik.ui import main_window as MW
    protocols = load_all(ROOT / "protocols")
    d = CaseDB(tmp_path / "m.db", protocols)
    admin = d.users.create("admin", "Ana Admin", "admin", PW, must_change=False)
    lock = _Lock([0, 1, 0])
    monkeypatch.setattr(MW, "LoginDialog", lock)
    win = MW.MainWindow(protocols, d, admin)
    win.show()
    win.show_imaging()
    child = win._imaging_win
    child.f_patient.setText("104242")
    child._changed()
    saves = []
    monkeypatch.setattr(child, "save", lambda quiet=False: saves.append(quiet) and False)   # cannot be saved
    from sinoptik.ui import update_ui
    monkeypatch.setattr(update_ui, "_DRAFT_DIR", None)   # fix group 6: nor kept on this PC (no drafts folder)
    win.lock()
    assert lock.shown == 2 and lock.notes[1]          # „Zatvori program” refused: the lock came back
    assert win.isVisible() and child.isVisible() and not win._locked and child.dirty
    monkeypatch.undo()                                # the child can save again
    monkeypatch.setattr(MW, "LoginDialog", lock)
    win.lock()                                        # 0: „Zatvori program” – now everything closes, draft saved
    assert not win.isVisible() and not child.isVisible()
    assert [r["patient_id"] for r in child.store.list()] == ["104242"]
    d.conn.close()


# ================================================================ HB1: „Pomoć ▾” on a locked lab board
def test_help_on_a_locked_board_does_nothing(db, qapp, quiet, monkeypatch):
    from sinoptik import bugreport as B
    from sinoptik.ui import bugreport as BU
    from sinoptik.ui import lab_window as LW
    u = _users(db)
    B.add(db.conn, user=u["teh"], what="PH 1234/26 pogrešna kaseta", doing="štampala nalepnice")
    opened = []
    monkeypatch.setattr(BU.BugAdminDialog, "exec", lambda self: opened.append("admin") or 0)
    monkeypatch.setattr(BU.MyReportsDialog, "exec", lambda self: opened.append("mine") or 0)
    monkeypatch.setattr(BU.BugReportDialog, "exec", lambda self: opened.append("report") or 0)
    win = LW.LabWindow(db, u["admin"], standalone=True)
    try:
        btn = BU.install(win, db, u["admin"])
        win.show()
        assert btn.admin()                             # unlocked: the Administrator's list is there
        entry = []
        extra = btn.add_action("Oglasna tabla…", lambda: entry.append(1))
        win.lock()
        assert win.locked and not btn.admin()
        btn.show_admin()
        btn.show_mine()
        btn.show_report()
        extra.trigger()
        assert BU.report(win, db.conn, u["admin"]) is None
        assert opened == [] and entry == []
        btn.refresh()
        assert not btn.a_admin.isVisible() and all(not a.isEnabled() for a in btn.menu_.actions())
        win._set_user(u["admin"])                       # the user signs in again
        btn.refresh()
        btn.show_mine()
        extra.trigger()
        assert opened == ["mine"] and entry == [1]
    finally:
        BU.uninstall()
        win.close()


# ================================================================ B5: windows opened from a locked board
def test_board_lock_suspends_its_windows_and_closes_its_dialogs(db, qapp, quiet, monkeypatch):
    from PySide6.QtWidgets import QDialog
    from sinoptik.ui import lab_window as LW
    from sinoptik.ui import lockguard
    u = _users(db)
    win = LW.LabWindow(db, u["admin"], standalone=True)
    win.show()
    win.show_external()                                # „Spoljašnji materijal” from the board
    ext = win._external_win
    asked = []

    class Register(QDialog):                           # a register whose reject() asks „Sačuvati izmene?”
        def reject(self):
            asked.append(1)
            super().reject()
    reg = Register(win)
    reg.setWindowTitle("Registar")
    reg.show()
    win.lock()
    assert asked == [] and not reg.isVisible()         # closed without its question, nothing saved
    assert lockguard.suspended(ext) and not ext.isEnabled()
    assert not ext.close() and ext.isVisible()         # the next person cannot close (or answer) it
    win._set_user(u["admin"])                          # the same user back: the window works on
    assert ext.isEnabled() and not lockguard.suspended(ext) and ext.isVisible()
    win.lock()
    win._set_user(u["teh"])                            # another user: it never works under the other name
    assert not ext.isVisible() or not lockguard._alive(ext)
    win.close()


def test_sop_document_opened_by_one_user_does_not_count_for_the_next(db, qapp, quiet):
    from sinoptik.ui import sop as SU
    u = _users(db)
    who = {"u": u["teh"]}
    w = SU.SopWindow(db, lambda: who["u"])
    w._was_opened(1)
    w.opened.add(1)
    assert w._was_opened(1)
    who["u"] = u["admin"]                              # somebody else signed in at the board
    assert not w._was_opened(1)
    w.close()


def test_force_reject_skips_the_dialogs_own_question(qapp):
    from PySide6.QtWidgets import QDialog
    from sinoptik.ui import lockguard
    asked = []

    class D(QDialog):
        def reject(self):
            asked.append(1)
    d = D()
    d.show()
    lockguard.force_reject(d)
    assert asked == [] and not d.isVisible() and d.result() == QDialog.Rejected


# ================================================================ SD1: the Administrator's password again
def test_user_management_asks_the_administrators_password(db, qapp, quiet, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    from sinoptik.ui import auth_dialogs as AD
    u = _users(db)
    typed = []
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: typed.pop(0)))
    # a new user: the password is asked; Cancel creates nothing
    d = AD.UserEditDialog(db.users, None, actor=u["admin"])
    d.username.setText("novi")
    d.full.setText("Novi Korisnik")
    d.p1.setText(PW)
    typed[:] = [("", False)]
    d._ok()
    assert db.users.get("novi") is None and d.result() != 1
    typed[:] = [("pogresna-lozinka", True), (PW, True)]
    d._ok()
    assert db.users.get("novi") is not None and d.result() == 1
    # a change of level or of the linked Windows account asks it; the name alone does not
    e = AD.UserEditDialog(db.users, u["pat"], actor=u["admin"])
    e.full.setText("Petar Patolog Ispravljen")
    typed[:] = []
    e._ok()
    assert db.users.get("pat").full_name == "Petar Patolog Ispravljen"
    e = AD.UserEditDialog(db.users, db.users.get("pat"), actor=u["admin"])
    e.win.setText("a.admin2")
    typed[:] = [("", False)]
    e._ok()
    assert db.users.get("pat").windows_account == ""
    # a password reset: the new password, then the Administrator's own
    users = AD.UsersDialog(db.users, db, actor=u["admin"])
    users.table.setCurrentCell([x.username for x in users._rows].index("pat2"), 0)
    typed[:] = [("nova-privremena-1", True), ("", False)]
    users.reset()
    assert db.users.authenticate("pat2", PW)            # unchanged
    typed[:] = [("nova-privremena-1", True), (PW, True)]
    users.reset()
    assert db.users.authenticate("pat2", "nova-privremena-1") and db.users.get("pat2").must_change
    # turning on the sign-in without a password asks it too; off never does
    users.win_signin.setChecked(False)
    assert db.setting("windows_signin") == "0"
    typed[:] = [("", False)]
    users.win_signin.setChecked(True)
    assert db.setting("windows_signin") == "0" and not users.win_signin.isChecked()
    for x in (d, e, users):
        x.close()


def test_restore_asks_the_password_and_the_recovery_code_leaves_the_clipboard(db, qapp, quiet, monkeypatch):
    from PySide6.QtGui import QGuiApplication
    from sinoptik.ui import auth_dialogs as AD
    from sinoptik.ui.storage_dialogs import RecoveryCodeDialog
    u = _users(db)
    asked = []
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: QMessageBox.Yes))   # „Zameniti?”: Yes
    monkeypatch.setattr(AD, "confirm_admin", lambda parent, users, user, purpose: asked.append(purpose) or False)

    class BM:                                          # a stand-in backup manager with one copy
        folder, mirror_folder, active = None, None, True

        def __init__(self):
            self.db, self.restored = db, []

        def mirror_problem(self):
            return None

        def status(self):
            return "ok", ""

        def list(self):
            return [{"at": datetime(2026, 12, 1, 8, 0), "cases": 1, "size": 1024, "file": "k.zip"}]

        def restore(self, f):
            self.restored.append(f)
            return 1
    bm = BM()
    d = AD.BackupDialog(bm, u["admin"])
    d.table.setCurrentCell(0, 0)
    d.restore()
    assert asked and bm.restored == [] and not d.restored
    d.close()
    r = RecoveryCodeDialog("AAAA-BBBB-CCCC", confirm=False)
    QGuiApplication.clipboard().setText("AAAA-BBBB-CCCC")
    r.reject()
    assert QGuiApplication.clipboard().text() != "AAAA-BBBB-CCCC"


# ================================================================ C24: the stores check it too
def test_stores_refuse_what_the_level_may_not_do(tmp_path):
    from sinoptik import communications as COM
    from sinoptik import raniji_nalazi as RN
    from sinoptik import reminders as REM
    from sinoptik.engine import load_all
    protocols = load_all(ROOT / "protocols")
    d = CaseDB(tmp_path / "c.db", protocols)
    u = _users(d)
    p = protocols["anus"]
    cid = d.save(None, {"case_number": "5/26"}, p, {}, "nacrt", "draft", user=u["rez"])
    with pytest.raises(AuthError):
        d.save(cid, {"case_number": "5/26"}, p, {}, "potpisan", "final", user=u["rez"])     # a resident signs not
    with pytest.raises(AuthError):
        d.delete(cid, u["rez"])                                                           # nor deletes
    with pytest.raises(AuthError):
        d.delete(cid, u["pat2"])                                         # a colleague's case: the Administrator
    d.save(cid, {"case_number": "5/26", "signature": signature_line(u["pat"])}, p, {}, "potpisan", "final",
           user=u["pat"])
    with pytest.raises(AuthError):
        d.add_addendum(cid, "dodatak", u["rez"], "")
    with pytest.raises(AuthError):
        d.reopen(cid, u["pat2"], "nije njegov")                          # only who signed (or the Administrator)
    with pytest.raises(AuthError):
        d.amend(cid, u["pat2"], "nije njegov")
    with pytest.raises(AuthError):
        d.delete(cid, u["pat"])                                          # a signed case: the Administrator only
    old = (datetime.now() - timedelta(days=auth.REOPEN_DAYS + 1)).isoformat(timespec="seconds")
    d.conn.execute("UPDATE cases SET finalized_at=? WHERE id=?", (old, cid))
    d.conn.commit()
    with pytest.raises(AuthError):
        d.amend(cid, u["pat"], "kasno")                                  # after REOPEN_DAYS days: the Administrator
    with pytest.raises(AuthError):
        d.acquire_lock(cid, u["pat2"], force=True)                       # taking over: the Administrator
    with pytest.raises(AuthError):
        COM.add(d.conn, cid, kind=next(iter(COM.KINDS)), told_to="Hirurgija", channel=next(iter(COM.CHANNELS)),
                user=u["teh"])
    with pytest.raises(AuthError):
        REM.answer(d.conn, cid, "x", "vec_uradjeno", u["teh"])
    with pytest.raises(AuthError):
        RN.mark(d.conn, cid, {}, user=u["teh"])
    # what each level may do still works
    assert d.add_addendum(cid, "dodatak", u["pat"], signature_line(u["pat"]))
    assert d.amend(cid, u["admin"], "ispravka") == 2
    assert d.acquire_lock(cid, u["admin"], force=True) is None
    d.delete(cid, u["admin"])
    assert d.get(cid) is None
    d.conn.close()
