"""Fix group 6, third B (second code review, of v0.157.0): the connection and background work.

RCN1 a reconnect strands nobody: every store, window and slide index holds the one db.SharedConnection, and a
     reconnect swaps the real connection inside it; a transaction cut by a swap is never half-applied; the windows
     reconnect only through ui.live.reconnect.
H1S  the windows' own timers do not read while the server is away (or the program rests), and a tick that fails is
     told in the status line instead of being swallowed.
GC1  Python's collector runs only on the window's thread (ui/collector.py); the spelling checker's threads stop.
DW1  the technician's "Makroskopija" is one reused window and leaves no listener behind; every QTimer.singleShot
     has an owner, so it never runs after its window is gone.
OP1  a dialog that could not open because the database was away is not kept ("Pretraga" works again).
EH1  the error box shows again for every user action; a failing timer shows it once, with a status bar line.
"""
import ast
import gc
import os
import sqlite3
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import errorhook, live, spell, storage  # noqa: E402
from sinoptik.db import CaseDB, SharedConnection  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PW = "lozinka-1234"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def db(tmp_path):
    return CaseDB(tmp_path / "s.db", {})


@pytest.fixture
def boxes(monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    seen = []
    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(
            lambda *a, _n=name, **k: seen.append((_n, a[1] if len(a) > 1 else "", a[2] if len(a) > 2 else ""))
            or QMessageBox.Ok))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    return seen


@pytest.fixture
def no_live():
    """No live refresh of an earlier test: ui.live.reconnect then reconnects by itself."""
    from sinoptik.ui import live as live_ui
    r = live_ui._shared.pop("refresh", None)
    if r is not None:
        r.stop()
    yield
    r = live_ui._shared.pop("refresh", None)
    if r is not None:
        r.stop()


def _drain(qapp):
    from PySide6.QtCore import QCoreApplication, QEvent
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    qapp.processEvents()


# ================================================================ RCN1
def test_the_database_keeps_one_stand_in_and_a_reconnect_swaps_inside_it(db):
    conn = db.conn
    assert isinstance(conn, SharedConnection)
    assert db.users.conn is conn and db.lab.conn is conn
    old = conn.raw
    db.reconnect()
    assert db.conn is conn and conn.raw is not old and conn.swaps == 1
    with pytest.raises(storage.Errors):
        old.execute("SELECT 1")                                  # the old one is closed ...
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1   # ... the stand-in works on the new one
    assert db.conn.row_factory is not None and conn.execute("SELECT 1 AS x").fetchone()["x"] == 1


def test_a_failed_reconnect_changes_nothing(db, monkeypatch):
    raw = db.conn.raw

    def away(*a, **k):
        raise storage.StorageError("Baza nije dostupna")
    monkeypatch.setattr(storage, "connect", away)
    with pytest.raises(storage.StorageError):
        db.reconnect()
    assert db.conn.raw is raw and db.conn.execute("SELECT 1").fetchone()[0] == 1


def test_a_transaction_cut_by_a_reconnect_is_never_half_applied(db):
    db.conn.execute("INSERT INTO settings (key, value) VALUES ('rcn1-a', '1')")     # no commit yet
    assert db.conn.in_transaction
    db.reconnect()                                               # the share dropped in the middle
    with pytest.raises(storage.Errors, match="ponovo otvorena"):
        db.conn.execute("INSERT INTO settings (key, value) VALUES ('rcn1-b', '2')")
    db.conn.commit()                                             # nothing left to commit
    keys = {r[0] for r in db.conn.execute("SELECT key FROM settings WHERE key LIKE 'rcn1-%'")}
    assert keys == set()                                         # neither half was written
    with db.conn:                                                # and the connection is usable again
        db.conn.execute("INSERT INTO settings (key, value) VALUES ('rcn1-c', '3')")
    assert db.conn.execute("SELECT value FROM settings WHERE key='rcn1-c'").fetchone()[0] == "3"


def test_a_with_block_cut_by_a_reconnect_fails_at_its_end(db):
    with pytest.raises(storage.Errors):
        with db.conn:
            db.conn.execute("INSERT INTO settings (key, value) VALUES ('rcn1-d', '1')")
            db.reconnect()                                       # e.g. while a dialog of the save was open
    assert db.conn.execute("SELECT COUNT(*) FROM settings WHERE key='rcn1-d'").fetchone()[0] == 0
    assert not db.conn.in_transaction


def test_a_reconnect_without_an_open_transaction_costs_nothing(db):
    db.reconnect()
    with db.conn:
        db.conn.execute("INSERT INTO settings (key, value) VALUES ('rcn1-e', '1')")
    assert db.conn.execute("SELECT value FROM settings WHERE key='rcn1-e'").fetchone()[0] == "1"


def test_backups_and_copies_go_through_the_stand_in(db, tmp_path):
    with db.conn:
        db.conn.execute("INSERT INTO settings (key, value) VALUES ('rcn1-f', 'x')")
    storage.copy_database(db.conn, tmp_path / "kopija.db")
    c = sqlite3.connect(tmp_path / "kopija.db")
    assert c.execute("SELECT value FROM settings WHERE key='rcn1-f'").fetchone()[0] == "x"
    c.close()
    out = sqlite3.connect(tmp_path / "druga.db")
    storage.backup_into(db.conn, out, pages=5)
    assert out.execute("SELECT value FROM settings WHERE key='rcn1-f'").fetchone()[0] == "x"
    out.close()
    assert storage.raw(db.conn) is db.conn.raw and storage.raw(out) is out


def test_the_rads_windows_save_again_after_a_reconnect(qapp, tmp_path, boxes, no_live):
    from tests.test_imaging import _complete, _users
    from sinoptik.ui.imaging_window import ImagingWindow
    from sinoptik.ui.lirads_window import LiradsWindow
    from sinoptik.ui.orads_window import OradsWindow
    from sinoptik.ui.thyroid_window import ThyroidWindow
    db = CaseDB(tmp_path / "rads.db", {})
    u = _users(db)
    win = ImagingWindow(db, u["rad"], standalone=True)
    others = [cls(db, u["admin"], standalone=True) for cls in (ThyroidWindow, OradsWindow)] + \
        [LiradsWindow(db, u["admin"])]
    win.load(_complete())
    win.dirty = True
    assert win.save()
    db.reconnect()                                               # what the live refresh does when the share is back
    for w in [win, *others]:
        assert w.store.conn is db.conn                           # nobody keeps a closed connection
        w.status_label.setText("")
        w.refresh_list()
        assert "nije dostupna" not in w.status_label.text()
    boxes.clear()
    win.dirty = True
    assert win.save() and not win.dirty and boxes == []          # saves without a restart
    assert db.conn.execute("SELECT COUNT(*) FROM imaging_reports").fetchone()[0] == 1
    for w in [win, *others]:
        w.dirty = False
        w.close()
        w.deleteLater()
    _drain(qapp)


def test_the_slide_index_follows_a_reconnect(db, tmp_path):
    from sinoptik import localindex, slides
    idx = slides.SlideIndex(localindex.connect(localindex.SLIDES), shared=db.conn)
    db.reconnect()
    assert idx.shared is db.conn
    assert idx.sync_manual() == 0                                # reads through the new connection, no error


def test_with_a_live_refresh_the_window_only_asks_it_to_check(qapp, db, no_live):
    from sinoptik.ui import live as live_ui
    r = live_ui.shared(db)
    raw = db.conn.raw
    assert live_ui.reconnect(db) is False and db.conn.raw is raw    # the refresh reconnects off the thread
    r.stop()
    assert live_ui.reconnect(db) is True and db.conn.raw is not raw


def test_the_windows_reconnect_only_through_ui_live():
    """One way to reconnect: db.reconnect is called only by ui.live (and the live refresh's probe)."""
    callers = []
    for p in (ROOT / "sinoptik").rglob("*.py"):
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "reconnect" \
                    and ast.unparse(n.func.value).split(".")[-1] == "db":
                callers.append(p.relative_to(ROOT).as_posix())
    assert set(callers) == {"sinoptik/ui/live.py"}, callers


# ================================================================ H1S
def test_a_rads_tick_rests_while_away_and_tells_a_failed_read(qapp, tmp_path, monkeypatch, no_live):
    from tests.test_imaging import _users
    from sinoptik.ui import dbguard
    from sinoptik.ui.imaging_window import ImagingWindow
    db = CaseDB(tmp_path / "tick.db", {})
    win = ImagingWindow(db, _users(db)["rad"], standalone=True)
    calls = []

    def stamp():
        calls.append(1)
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(win.store, "stamp", stamp)
    monkeypatch.setattr(dbguard, "server_away", lambda: True)
    win._tick()
    assert calls == []                                           # away: nothing read on the window's thread
    monkeypatch.setattr(dbguard, "server_away", lambda: False)
    win.status_label.setText("")
    win._tick()
    assert calls == [1] and "nije dostupna" in win.status_label.text()   # told, not swallowed
    win.close()
    win.deleteLater()
    _drain(qapp)


def test_the_listed_timers_rest_while_the_server_is_away():
    """H1S: the timers the review listed are connected through dbguard.unless_away."""
    wanted = {"track.py", "archive.py", "reagent_rotation.py", "nonconformance.py", "phrases.py",
              "gross_activity.py", "photo_duty.py", "imaging_orders.py", "scanner_board.py"}
    for name in wanted:
        src = (ROOT / "sinoptik" / "ui" / name).read_text(encoding="utf-8")
        assert "timeout.connect(dbguard.unless_away(" in src, name


def test_unless_away_rests_while_the_program_closes(monkeypatch):
    from sinoptik.ui import dbguard, lockguard
    ran = []
    tick = dbguard.unless_away(lambda: ran.append(1))
    monkeypatch.setattr(dbguard, "server_away", lambda: False)
    monkeypatch.setattr(lockguard, "program_state", lambda: "close")
    tick()
    monkeypatch.setattr(lockguard, "program_state", lambda: None)
    tick()
    assert ran == [1]


def test_the_update_watchers_own_timer_rests_while_away_or_restarting(qapp, monkeypatch):
    """H1S: without a live refresh the update watcher's 15 s timer reads nothing while the server is away or the
    program closes or restarts; on the lock screen it still looks, so a forced update reaches a locked PC."""
    from sinoptik.ui import dbguard, lockguard, update_ui
    watcher = update_ui.UpdateWatcher(None, None, None, ROOT, start=False)
    ran = []
    monkeypatch.setattr(watcher, "check", lambda: ran.append(lockguard.program_state()))
    monkeypatch.setattr(dbguard, "server_away", lambda: True)
    monkeypatch.setattr(lockguard, "program_state", lambda: None)
    watcher._tick()
    monkeypatch.setattr(dbguard, "server_away", lambda: False)
    for state in (lockguard.QUIET_RESTART, lockguard.QUIET_CLOSE, lockguard.QUIET_LOCK, None):
        monkeypatch.setattr(lockguard, "program_state", lambda s=state: s)
        watcher._tick()
    assert ran == [lockguard.QUIET_LOCK, None]
    watcher.deleteLater()


def test_closing_a_locked_reporting_window_leaves_no_program_state(qapp, tmp_path, protocols, boxes, no_live):
    """Integration of group 6: the reporting window closed from its lock screen sets "closing" only while it closes;
    the lock is never stored as the program's state (every resting timer would rest for good after it)."""
    from tests.test_technician_gross import _users
    from sinoptik.ui import lockguard
    from sinoptik.ui.main_window import MainWindow
    db = CaseDB(tmp_path / "ps.db", protocols)
    admin = _users(db)[0]
    win = MainWindow(protocols, db, admin)
    win.show()
    win._locked = True
    assert lockguard.program_state() == lockguard.QUIET_LOCK
    win.close()
    _drain(qapp)
    assert not win.isVisible() and lockguard.program_state() is None
    win.deleteLater()
    _drain(qapp)


# ================================================================ GC1
def test_the_collector_runs_only_on_the_windows_thread(qapp, monkeypatch):
    from sinoptik.ui import collector
    monkeypatch.setattr(collector, "YOUNG", 1)
    was = gc.isenabled()
    c = collector.Collector(qapp, tick_ms=60_000)
    try:
        assert not gc.isenabled()                                # no background thread ever collects
        where = []
        real = gc.collect

        def spy(*a):
            where.append(threading.current_thread() is threading.main_thread())
            return real(*a)
        monkeypatch.setattr(collector.gc, "collect", spy)
        # Python 3.14 also counts freed objects down, so the young count is set here rather than made with garbage
        monkeypatch.setattr(collector.gc, "get_count", lambda: (collector.YOUNG, 0, 0))
        c.last_full = c.last_input = time.monotonic()            # a full collection is not due yet
        c.tick()
        long_ago = time.monotonic() - collector.FULL_SECONDS - 1
        c.last_full, c.last_input = long_ago, long_ago           # a full collection is due
        c.tick()
        assert where == [True, True] and c.young == 1 and c.full == 1
    finally:
        c.stop()
        c.deleteLater()
    assert gc.isenabled() == was


def test_a_crash_leaves_a_trace_beside_the_log(tmp_path, monkeypatch):
    from sinoptik.ui import collector
    got = []
    monkeypatch.setattr(collector.faulthandler, "enable", lambda **k: got.append(k))
    path = collector.crash_trace(tmp_path / "Sinoptik")
    try:
        assert path == tmp_path / "Sinoptik" / "pad.log" and path.exists()
        assert got and got[0]["all_threads"] is True and got[0]["file"].name == str(path)
    finally:
        fh = collector._STATE.pop("crash_file", None)
        if fh is not None:
            fh.close()


def test_main_switches_the_collector_and_the_trace_on():
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "collector.install(app)" in src and "collector.crash_trace(" in src


def test_the_spelling_checker_threads_stop_at_the_end(monkeypatch):
    loaded = []

    def slow(name):
        loaded.append(name)
        time.sleep(0.3)
        return None
    c = spell.Checker(loader=slow, dictionaries=("a", "b", "c", "d", "e", "f"))
    monkeypatch.setattr(spell, "template_words", lambda p: set())
    c.start({})
    c.request(["reč"])                                           # a lookup thread waiting for the dictionaries
    time.sleep(0.1)
    assert c.stop(timeout=5) is True                             # both threads have ended
    assert len(loaded) < 6 and not c.ready                       # it stopped after the dictionary it was reading


# ================================================================ DW1
def test_makroskopija_is_one_window_and_leaves_no_listener(qapp, tmp_path, protocols, boxes, no_live, monkeypatch):
    import sys
    from tests.test_technician_gross import _users
    from sinoptik.ui import live as live_ui
    from sinoptik.ui.lab_window import LabWindow
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda t, v, tb: errors.append(v))
    db = CaseDB(tmp_path / "g.db", protocols)
    *_, teh = _users(db)
    board = LabWindow(db, teh, standalone=True)
    board.show()
    r = live_ui.shared(db)
    counts, wins = [], []
    for _ in range(3):
        board.show_grossing()
        g = board._gross_win
        wins.append(g)
        qapp.processEvents()
        assert g.isVisible()
        g.dirty = False
        g.close()
        _drain(qapp)
        assert not g.isVisible()
        assert not any(t.isActive() and not t.isSingleShot() for t in g.findChildren(type(g._heartbeat_timer)))
        counts.append(r.receivers("2changed(PyObject)"))
    assert wins[0] is wins[1] is wins[2]                         # one window, reused
    assert counts[0] == counts[1] == counts[2]                   # no listener left behind
    r.changed.emit({live.CASES})                                 # another PC saved a case
    qapp.processEvents()
    assert errors == []
    board.show_grossing()                                        # opened again: its timers run again
    assert board._gross_win._heartbeat_timer.isActive()
    board._gross_win.dirty = False
    board._gross_win.close()
    board.close()
    board.deleteLater()
    wins[0].deleteLater()
    _drain(qapp)


def _gross_board(qapp, tmp_path, protocols):
    from tests.test_technician_gross import _users
    from sinoptik.ui.lab_window import LabWindow
    db = CaseDB(tmp_path / "g2.db", protocols)
    *_, teh = _users(db)
    board = LabWindow(db, teh, standalone=True)
    board.show()
    board.show_grossing()
    qapp.processEvents()
    return board, board._gross_win


def test_makroskopija_closed_quietly_keeps_the_unsaved_entry(qapp, tmp_path, protocols, boxes, no_live, monkeypatch):
    board, g = _gross_board(qapp, tmp_path, protocols)
    g.f_case.setText("1234/26")
    g.dirty = True
    g._quiet_close = "lock"                                      # what a lock of the program does (third C)
    monkeypatch.setattr(g, "_confirm_discard", lambda: True)
    g.close()
    _drain(qapp)
    assert not g.isVisible() and g._gross_rest.kept
    g._quiet_close = None
    board.show_grossing()
    assert board._gross_win is g and g.isVisible() and not g._locked
    assert g.f_case.text() == "1234/26"                          # offered back as it was, never dropped:
    assert g.case_id is not None or g.dirty                      # saved as a draft by the quiet close, or unsaved
    g.dirty = False
    g.close()
    board.close()
    board.deleteLater()
    g.deleteLater()
    _drain(qapp)


def test_makroskopija_closed_by_the_user_opens_empty(qapp, tmp_path, protocols, boxes, no_live, monkeypatch):
    board, g = _gross_board(qapp, tmp_path, protocols)
    g.f_case.setText("1234/26")
    g.dirty = True
    monkeypatch.setattr(g, "_confirm_discard", lambda: True)    # the user answered "Odbaci"
    g.close()
    _drain(qapp)
    assert not g._gross_rest.kept
    board.show_grossing()
    assert board._gross_win is g and g.f_case.text() == "" and not g.dirty
    g.close()
    board.close()
    board.deleteLater()
    g.deleteLater()
    _drain(qapp)


def _single_shots_without_owner() -> list[str]:
    found = []
    files = [p for p in (ROOT / "sinoptik").rglob("*.py") if "vendor" not in p.parts] + [ROOT / "main.py"]
    for p in files:
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "singleShot" \
                    and len(n.args) < 3:
                found.append(f"{p.relative_to(ROOT).as_posix()}:{n.lineno}")
    return found


def test_every_single_shot_timer_has_an_owner():
    """DW1: QTimer.singleShot(ms, owner, fn) is dropped when its owner is gone; without one it runs anyway."""
    assert _single_shots_without_owner() == []


def test_a_single_shot_with_an_owner_never_runs_after_its_window(qapp):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QWidget
    ran = []
    w = QWidget()
    QTimer.singleShot(0, w, lambda: ran.append(1))
    w.deleteLater()
    _drain(qapp)
    qapp.processEvents()
    assert ran == []


# ================================================================ OP1
def test_search_opens_again_after_the_database_was_away(qapp, tmp_path, protocols, boxes, monkeypatch, no_live):
    from sinoptik.backup import BackupManager
    from sinoptik.ui import main_window as MW
    from sinoptik.ui import search as S
    db = CaseDB(tmp_path / "op1.db", protocols)
    admin = db.users.create("admin", "Ana Admin", "admin", PW, must_change=False)
    win = MW.MainWindow(protocols, db, admin, BackupManager(db, active=False))
    win.show()
    real = S._variable_combo

    def away(*a, **k):
        raise storage.OperationalErrors[0]("unable to open database file")
    monkeypatch.setattr(S, "_variable_combo", away)
    win.show_search()
    assert getattr(win, "_search_win", None) is None and any("nije dostupna" in b[2] for b in boxes)
    _drain(qapp)
    monkeypatch.setattr(S, "_variable_combo", real)
    win.show_search()
    assert win._search_win.isVisible()
    win.show_search()                                            # and again: the same window, no error
    assert win._search_win.isVisible()
    win._search_win.close()
    win.dirty = False
    win.close()
    win.deleteLater()
    _drain(qapp)


def test_opened_tells_a_dialog_that_did_not_open(qapp, boxes):
    from PySide6.QtWidgets import QDialog
    from sinoptik.ui import dbguard

    class D(QDialog):
        @dbguard.opening("Probni")
        def __init__(self, fail):
            super().__init__()
            if fail:
                raise sqlite3.OperationalError("disk I/O error")
    ok, bad = D(False), D(True)
    assert dbguard.opened(ok) and not dbguard.opened(bad) and not dbguard.opened(None)
    ok.deleteLater()
    _drain(qapp)
    assert not dbguard.opened(bad)


# ================================================================ EH1
@pytest.fixture
def hook(qapp):
    import sys
    saved = (sys.excepthook, threading.excepthook)
    errorhook._reset_for_tests()
    lines, shown, said = [], [], []
    errorhook.install(qapp, log=lines.append)
    errorhook._S.show_box = shown.append
    errorhook._S.show_line = said.append
    yield shown, said
    sys.excepthook, threading.excepthook = saved
    errorhook._reset_for_tests()


def test_a_failing_user_action_shows_its_box_every_time(qapp, hook):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QPushButton
    shown, said = hook
    b = QPushButton("Sačuvaj")

    def broken():
        raise KeyError("answers")
    b.clicked.connect(broken)
    b.show()
    for _ in range(3):
        QTest.mouseClick(b, Qt.LeftButton)
        qapp.processEvents()
    assert len(shown) == 3 and said == []                        # never silent after the first press
    b.deleteLater()
    _drain(qapp)


def test_a_failing_timer_shows_one_box_and_a_line_at_every_tick(qapp, hook):
    from PySide6.QtCore import QTimer
    shown, said = hook
    ticks = []

    def tick():
        ticks.append(1)
        raise KeyError("tick")
    t = QTimer()
    t.timeout.connect(tick)
    t.start(5)
    end = time.monotonic() + 10
    while len(ticks) < 5 and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.01)
    t.stop()
    assert len(shown) == 1 and len(said) == len(ticks) >= 5
    assert said[0] == errorhook.REPEAT_LINE


def test_a_user_action_that_asked_a_question_first_is_still_a_user_action(qapp, hook):
    """The timers that ran while the action's own dialog was open (a deeper event loop) do not count."""
    from PySide6.QtCore import QEventLoop, Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QPushButton
    shown, said = hook
    b = QPushButton("Potpiši")

    def action():
        loop = QEventLoop()                                      # stands for a question box's exec()
        QTimer.singleShot(30, loop, loop.quit)
        QTimer.singleShot(5, loop, lambda: None)                 # a timer inside the dialog's loop
        loop.exec()
        raise KeyError("posle pitanja")
    b.clicked.connect(action)
    b.show()
    for _ in range(2):
        QTest.mouseClick(b, Qt.LeftButton)
        qapp.processEvents()
    assert len(shown) == 2
    b.deleteLater()
    _drain(qapp)
