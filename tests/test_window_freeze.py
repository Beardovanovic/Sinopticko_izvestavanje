"""Fix group 4, third B (code review of v0.152.1): work on the window's thread and database errors in windows.

L1  the reporting window no longer freezes again and again when the server is unreachable;
C8b one shared guard (ui/dbguard.py): a database away for a moment is the ordinary quiet message, not
    "Neočekivana greška", and a fault of the program is not hidden behind it (B1, EXT1);
H1, SU1, TE1, IW3  search fields wait for the typing to stop, user names are read once per window;
UI1 the share and database parts of the regular ticks do not hold the window.

Two CaseDB objects on one file stand for two PCs; an unreachable share is simulated by a look at the file that
does not come back (as a dead SMB server would) or by a database error of the kind a dropped share gives."""
import os
import sqlite3
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import errorhook, gross, live, storage  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def two_pcs(protocols, tmp_path):
    path = tmp_path / "shared.db"
    a = CaseDB(path, protocols)
    admin = a.users.create("admin", "Admin", "admin", "lozinka-1234", title="dr", must_change=False)
    a.users.create("pat", "Pat", "pathologist", "lozinka-1234", title="dr", must_change=False)
    b = CaseDB(path, protocols)
    return a, b, admin, b.users.get("pat")


@pytest.fixture
def boxes(monkeypatch):
    """Every message box the code under test opens (none may block a test)."""
    from PySide6.QtWidgets import QMessageBox
    seen = []
    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(
            lambda *a, _n=name, **k: seen.append((_n, a[1] if len(a) > 1 else "", a[2] if len(a) > 2 else ""))
            or QMessageBox.Ok))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.No))
    errorhook._reset_for_tests()
    errorhook._S.show_box = lambda text: seen.append(("hook", errorhook.TITLE, text))
    yield seen
    errorhook._reset_for_tests()


def _proto(protocols):
    return next(p for k, p in protocols.items() if k.startswith("colorectal_res") and gross.applies(p))


class _Share:
    """Stands for the network: while `dead`, a look at the database file never comes back (until released)."""

    def __init__(self, monkeypatch):
        from sinoptik.ui import live as live_ui
        self.dead = False
        self.release = threading.Event()
        self.looks = 0
        real = live_ui._Probe._run

        def run(probe):
            self.looks += 1
            if self.dead:
                self.release.wait(20)
                probe.ok = False
                probe.done.set()
                return
            real(probe)
        monkeypatch.setattr(live_ui._Probe, "_run", run)

    def cut(self):
        self.dead = True
        self.release.clear()

    def back(self):
        self.dead = False
        self.release.set()


# ---------------------------------------------------------------- L1: the live refresh
def test_an_unreachable_share_holds_the_window_once_and_shortly_then_never(two_pcs, qapp, monkeypatch, tmp_path):
    from sinoptik.ui import live as live_ui
    monkeypatch.setenv("SINOPTIK_LOG_DIR", str(tmp_path / "log"))
    a, b, admin, pat = two_pcs
    share = _Share(monkeypatch)
    r = live_ui._shared["refresh"] = live_ui.LiveRefresh(a)
    states = []
    r.availability.connect(states.append)
    assert r.tick() == set() and not r.away
    share.cut()
    t0 = time.perf_counter()
    assert r.tick() == set()
    first = time.perf_counter() - t0
    assert r.away and states == [False] and live_ui.away()
    assert first < live_ui.GATE_MS / 1000 + 1.0, first          # waited the short gate, not a network time-out
    # from now on the window's thread does not touch the database at all
    looks = share.looks
    real_check, real_reconnect = r.watch.check, a.reconnect
    r.watch.check = lambda: pytest.fail("checked the database while it is away")
    a.reconnect = lambda: pytest.fail("reconnected on the window's thread while away")
    for _ in range(20):
        t0 = time.perf_counter()
        r.tick()
        assert time.perf_counter() - t0 < 0.2
    assert share.looks == looks                                   # the hanging look is not repeated meanwhile
    assert "nije dostupna" in live_ui.log_path().read_text(encoding="utf-8")
    r.watch.check, a.reconnect = real_check, real_reconnect
    share.back()
    r._probe.done.wait(5)
    live.bump(b.conn, live.PHOTOS)                                # a colleague's change while this PC was away
    r._next_probe = 0                                             # (the back-off step is over)
    r.tick()                                                      # starts the full look in a worker
    r._probe.done.wait(5)
    areas = r.tick()                                              # the look answered: reconnect and check
    assert not r.away and states == [False, True] and not live_ui.away()
    assert live.PHOTOS in areas                                   # what changed meanwhile is shown as always
    r.stop()


def test_looks_while_away_come_less_and_less_often(two_pcs, qapp, monkeypatch, tmp_path):
    from sinoptik.ui import live as live_ui
    monkeypatch.setenv("SINOPTIK_LOG_DIR", str(tmp_path / "log"))
    a, b, admin, pat = two_pcs
    r = live_ui.LiveRefresh(a)
    monkeypatch.setattr(r.watch, "check", lambda: (_ for _ in ()).throw(sqlite3.OperationalError("disk I/O error")))
    reconnects = []
    monkeypatch.setattr(a, "reconnect", lambda: reconnects.append(1))
    r.tick()
    assert r.away and reconnects == []                            # no reconnect on the window's thread
    monkeypatch.setattr(storage, "connect", lambda *a, **k: (_ for _ in ()).throw(storage.StorageError("x")))
    gaps = []
    for _ in range(4):
        before = r._next_probe - time.monotonic()
        gaps.append(round(before))
        r._next_probe = 0
        r.tick()                                                  # a full look in the worker ...
        r._probe.done.wait(5)
        assert r._probe.ok is False
        r.tick()                                                  # ... that failed: wait longer next time
    assert gaps[0] == live_ui.PROBE_STEPS[0] and gaps == sorted(gaps) and gaps[-1] > gaps[0]
    assert reconnects == [] and r.away
    r.stop()


def test_a_busy_colleague_is_not_an_unreachable_share(two_pcs, qapp, monkeypatch, tmp_path):
    from sinoptik.ui import live as live_ui
    monkeypatch.setenv("SINOPTIK_LOG_DIR", str(tmp_path / "log"))
    a, b, admin, pat = two_pcs
    r = live_ui.LiveRefresh(a)
    b.conn.execute("BEGIN EXCLUSIVE")
    assert r.tick() == set()
    b.conn.rollback()
    assert not r.away and r.failures == 1
    r.stop()


def test_a_failed_workplace_read_opens_no_box(two_pcs, qapp, monkeypatch, tmp_path, boxes):
    from sinoptik import workplace as W
    from sinoptik.ui import live as live_ui
    monkeypatch.setenv("SINOPTIK_LOG_DIR", str(tmp_path / "log"))
    a, b, admin, pat = two_pcs
    r = live_ui.LiveRefresh(a)
    W.set_role(b.conn, "PC-X", W.MAKROSKOP, admin)
    monkeypatch.setattr(W, "load", lambda conn: (_ for _ in ()).throw(sqlite3.OperationalError("disk I/O error")))
    assert live.WORKPLACE in r.tick()
    assert boxes == []
    r.stop()


def test_the_reporting_window_shows_one_quiet_line_and_keeps_the_typed_text(two_pcs, protocols, qapp, monkeypatch,
                                                                           tmp_path, boxes):
    from PySide6.QtCore import QSettings
    from sinoptik.ui import live as live_ui
    from sinoptik.ui.main_window import MainWindow, _ActivityFilter
    monkeypatch.setenv("SINOPTIK_LOG_DIR", str(tmp_path / "log"))
    a, b, admin, pat = two_pcs
    cid = b.save(None, {"case_number": "801/26", "patient_id": "P-8", "pathologist": "", "assigned_to": "pat"},
                 _proto(protocols), {"gross_description": "Prvi opis."}, "t", user=pat)
    live_ui._shared.pop("refresh", None)
    share = _Share(monkeypatch)
    w = MainWindow(protocols, a, admin)
    w.settings = QSettings(str(tmp_path / "w.ini"), QSettings.IniFormat)
    w.show()
    try:
        w.open_case(cid)
        w.live.tick()
        lab = w._away_label
        assert not lab.isVisible()
        w.answers["gross_description"] = "Moj nesačuvan tekst."
        w.dirty = True
        share.cut()
        w.live.tick()
        assert lab.isVisible() and "nije dostupna" in lab.text()
        for _ in range(5):
            w.live.tick()
        assert w.answers["gross_description"] == "Moj nesačuvan tekst." and w.dirty
        assert [x for x in boxes if x[0] in ("critical", "hook")] == []
        share.back()
        w.live._probe.done.wait(5)
        w.live._next_probe = 0
        w.live.tick()
        w.live._probe.done.wait(5)
        w.live.tick()
        assert not w.live.away and not lab.isVisible()
        assert w.answers["gross_description"] == "Moj nesačuvan tekst." and w.dirty
    finally:
        w.dirty = False
        w.close()
        for f in w.findChildren(_ActivityFilter):
            qapp.removeEventFilter(f)
        w.live.stop()
