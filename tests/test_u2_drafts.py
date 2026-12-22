"""Code review of 22 Dec 2026, fix group 2, third C – U2: a draft of the imaging, O-RADS, Ginekologija, LI-RADS and
thyroid windows is never dropped silently. When the quiet save of a forced update, of „Zatvori program” on the lock
screen or of an account change cannot be done (no patient ID yet, database busy), the report is kept on this PC
and comes back, unsaved, at the next start of the same user. The review's proof script was u2_demo.py.

Made-up data only."""
import os
import sqlite3

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.ui import update_ui as U  # noqa: E402

PW = "lozinka12345"


@pytest.fixture
def db(tmp_path):
    d = CaseDB(tmp_path / "u2.db", {})
    yield d
    d.conn.close()


@pytest.fixture
def users(db):
    u = db.users
    return {"rad": u.create("rad", "Rada Radić", "radiologist", PW, title="dr", must_change=False),
            "gin": u.create("gin", "Gina Ginić", "gynecologist", PW, title="dr", must_change=False),
            "nm": u.create("nm", "Nina Nuklearna", "nuclear", PW, title="dr", must_change=False)}


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def said(monkeypatch, tmp_path):
    from PySide6.QtWidgets import QMessageBox
    out = []
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: out.append("question") or QMessageBox.Cancel))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: out.append(("warning", a[2]))))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: out.append(("info", a[2]))))
    monkeypatch.setattr(QMessageBox, "exec", lambda self: out.append(("box", self.text())) or 0)
    monkeypatch.setattr(U, "_log", lambda line: None)
    U.set_draft_dir(tmp_path / "podaci")
    yield out
    U.set_draft_dir(None)


class Restarting:                        # UpdateWatcher.restart has begun
    restarting = True
    ddir = None


def _busy(win):
    def locked(*_a, **_k):
        raise sqlite3.OperationalError("database is locked")
    win.store.save = locked


def _make(kind, db, users, parent=None):
    if kind == "imaging":
        from sinoptik.ui.imaging_window import ImagingWindow
        return ImagingWindow(db, users["rad"], standalone=True)
    if kind == "orads":
        from sinoptik.ui.orads_window import OradsWindow
        return OradsWindow(db, users["rad"], standalone=True)
    if kind == "gyn":
        from sinoptik.ui.gyn_window import GynWindow
        return GynWindow(db, users["gin"], standalone=True)
    if kind == "lirads":
        from sinoptik.ui.lirads_window import LiradsWindow
        return LiradsWindow(db, users["rad"], parent)
    from sinoptik.ui.thyroid_window import ThyroidWindow
    return ThyroidWindow(db, users["nm"], standalone=True)


KINDS = ["imaging", "orads", "gyn", "lirads", "thyroid"]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("why", ["busy", "no_patient"])
def test_forced_update_keeps_a_draft_that_cannot_be_saved(kind, why, db, users, qapp, said, tmp_path):
    win = _make(kind, db, users)
    win.show()
    win.f_patient.setText("" if why == "no_patient" else "104242")
    if why == "busy":
        _busy(win)
    win.dirty = True
    win._update_watcher = Restarting()
    before = U.load_drafts(tmp_path / "podaci")
    assert win.close() is True
    assert not [s for s in said if s == "question" or (isinstance(s, tuple) and s[0] == "box")]
    kept = [d for d in U.load_drafts(tmp_path / "podaci") if d not in before]
    assert len(kept) == 1 and kept[0]["kind"] == win.RESCUE_KIND and kept[0]["user"] == win.user.username
    assert kept[0]["report"].get("patient_id", "") == ("" if why == "no_patient" else "104242")
    win.deleteLater()

    # the next start of the same user: the draft is back, unsaved, and the file no longer holds it
    win2 = _make(kind, db, users)
    win2.show()
    lines = U.restore_drafts(win2, tmp_path / "podaci")
    assert len(lines) == 1 and "Vraćen je nesačuvan" in lines[0]
    assert win2.dirty is True and win2.f_patient.text() == ("" if why == "no_patient" else "104242")
    assert U.load_drafts(tmp_path / "podaci") == []
    win2.dirty = False
    win2.close()
    win2.deleteLater()


def test_draft_saved_to_the_database_is_not_kept_locally(db, users, qapp, said, tmp_path):
    win = _make("imaging", db, users)
    win.show()
    win.f_patient.setText("104243")
    win.dirty = True
    win._update_watcher = Restarting()
    n = db.conn.execute("SELECT COUNT(*) FROM imaging_reports").fetchone()[0]
    assert win.close() is True
    assert db.conn.execute("SELECT COUNT(*) FROM imaging_reports").fetchone()[0] == n + 1
    assert U.load_drafts(tmp_path / "podaci") == []
    win.deleteLater()


def test_lirads_draft_comes_back_through_its_imaging_window(db, users, qapp, said, tmp_path):
    img = _make("imaging", db, users)
    img.show()
    lw = img.open_lirads()
    lw.f_patient.setText("104250")
    _busy(lw)
    lw.dirty = True
    lw._update_watcher = Restarting()
    assert lw.close() is True
    img.close()
    img2 = _make("imaging", db, users)
    img2.show()
    lines = U.restore_drafts(img2, tmp_path / "podaci")
    lw2 = img2._lirads_window
    assert lines and lw2.dirty and lw2.f_patient.text() == "104250"
    lw2.dirty = False
    img2.close()


def test_draft_of_another_user_or_window_stays_kept(db, users, qapp, said, tmp_path):
    win = _make("thyroid", db, users)
    win.show()
    win.f_patient.setText("104260")
    _busy(win)
    win.dirty = True
    win._update_watcher = Restarting()
    assert win.close() is True
    other = _make("gyn", db, users)            # Ginekologija opens no thyroid window
    other.show()
    assert U.restore_drafts(other, tmp_path / "podaci") == []
    assert [d["kind"] for d in U.load_drafts(tmp_path / "podaci")] == ["thyroid"]
    other.close()


def test_thyroid_lock_close_keeps_the_draft(db, users, qapp, said, tmp_path, monkeypatch):
    """Left open by fix group 1: „Zatvori program” on the thyroid window's lock screen dropped a draft whose quiet
    save failed."""
    from sinoptik.ui import thyroid_window as TW

    class Refused:
        def __init__(self, *a, **k):
            pass

        def exec(self):
            return 0
    monkeypatch.setattr(TW, "LoginDialog", Refused)
    win = _make("thyroid", db, users)
    win.show()
    win.f_patient.setText("")                  # no patient ID yet: cannot be saved
    win.dirty = True
    win.lock()
    assert not win.isVisible()
    kept = U.load_drafts(tmp_path / "podaci")
    assert [d["kind"] for d in kept] == ["thyroid"] and kept[0]["user"] == "nm"


@pytest.mark.parametrize("kind", ["imaging", "orads", "thyroid"])
def test_account_change_keeps_the_draft(kind, db, users, qapp, said, tmp_path, monkeypatch):
    win = _make(kind, db, users)
    win.show()
    win.f_patient.setText("104270")
    _busy(win)
    win.dirty = True
    monkeypatch.setattr(db.users, "by_id", lambda _i: None)   # the account was switched off meanwhile
    win._check_account()
    assert not win.isVisible()
    kept = U.load_drafts(tmp_path / "podaci")
    assert len(kept) == 1 and kept[0]["report"]["patient_id"] == "104270"


def test_thyroid_conflict_asks_nothing_when_quiet(db, users, qapp, said):
    from sinoptik import thyroid as T
    win = _make("thyroid", db, users)

    def conflict(*_a, **_k):
        raise T.ConflictError("izmenjeno na drugom računaru")
    win.store.save = conflict
    win.f_patient.setText("104280")
    assert win.save(quiet=True) is False
    assert not [s for s in said if isinstance(s, tuple) and s[0] == "box"]
    win.dirty = False
    win.close()


def test_reporting_window_draft_does_not_push_out_a_kept_rads_draft(tmp_path):
    ddir = tmp_path / "d"
    ddir.mkdir()
    (ddir / U.DRAFT_FILE).write_text(
        '{"drafts": [{"kind": "imaging", "user": "rad", "saved": "%s", "report": {"patient_id": "1"}}]}'
        % __import__("datetime").datetime.now().isoformat(timespec="seconds"), encoding="utf-8")

    class Win:
        dirty = True
        status = "draft"
        grossing = False
        case_id = None
        case_row = {}
        answers = {}

        class user:
            username = "rad"

        class f_protocol:
            @staticmethod
            def currentData(*_a):
                return "p"

        class _T:
            def __init__(self, t):
                self.t = t

            def text(self):
                return self.t
        f_case, f_pid, f_path = _T("1/26"), _T("2"), _T("")

        class f_assign:
            @staticmethod
            def currentData():
                return None
    assert U.keep_drafts(ddir, [Win()]) == 1
    assert sorted(d["kind"] for d in U.load_drafts(ddir)) == ["imaging", "report"]
