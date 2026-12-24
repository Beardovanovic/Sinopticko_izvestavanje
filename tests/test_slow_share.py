"""Fix group 7, third C (v0.159.0): the program stays quick on a slow network share.

SU2  a start against a database this program version has already set up does one read instead of running every
     schema script (the ten-PC stress test of v0.157.0: 3-18 s on a slowed share); a new version, a missing mark or
     a restored older copy runs them again, one PC at a time (the upgrade lock).
SL2  a case lock whose release failed on a stalled share is released again in the background, never a lock that is
     really held again, and the user does not wait for it.
SL3  background reads made cheaper: the update watcher, the server set-up window, the spelling refresh, the research
     window's count while a date is typed, the dictation copies at sign-in, the board's tracking counter.
"""
import functools
import sqlite3
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from sinoptik import dblock, lockretry, storage
from sinoptik import db as dbmod
from sinoptik.db import CaseDB, NewerSchemaError
from sinoptik.engine import load_all

ROOT = Path(__file__).resolve().parents[1]
PW = "lozinka-1234"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture()
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _count_upgrades(monkeypatch) -> list:
    ran = []
    real = CaseDB.upgrade

    def counted(self, *a, **k):
        ran.append(threading.get_ident())
        return real(self, *a, **k)
    monkeypatch.setattr(CaseDB, "upgrade", counted)
    return ran


# ================================================================ SU2: start-up
def test_a_current_database_starts_with_one_read_and_no_scripts(tmp_path, protocols, monkeypatch):
    first = CaseDB(tmp_path / "a.db", protocols)
    assert not first.started_quick
    assert first.setting(CaseDB.start_mark()) is not None          # written by upgrade(), last
    u = first.users.create("pat", "Pat", "pathologist", PW, must_change=False)
    first.conn.close()
    ran = _count_upgrades(monkeypatch)
    statements = []
    real_connect = storage.connect

    def traced(*a, **k):
        conn = real_connect(*a, **k)
        conn.set_trace_callback(statements.append)
        return conn
    monkeypatch.setattr(storage, "connect", traced)
    db = CaseDB(tmp_path / "a.db", protocols, create=False)
    assert db.started_quick and ran == []
    assert not [s for s in statements if s.lstrip().upper().startswith(("CREATE", "ALTER", "INSERT", "UPDATE",
                                                                           "DELETE", "DROP"))]
    assert len([s for s in statements if s.lstrip().upper().startswith("SELECT")]) <= 2   # connect's + the one
    assert db.users.get("pat").id == u.id and db.lab is not None                         # the stores work
    assert db.save(None, {"case_number": "1/26", "patient_id": "P1"}, protocols["breast_invasive_res"], {},
                   "tekst", "draft", user=db.users.get("pat"))
    db.conn.close()


def test_a_new_program_version_or_a_missing_mark_runs_the_scripts_again(tmp_path, protocols, monkeypatch):
    CaseDB(tmp_path / "b.db", protocols).conn.close()
    ran = _count_upgrades(monkeypatch)
    monkeypatch.setattr(CaseDB, "start_mark", staticmethod(lambda: "start_ok:22:9.9.9"))   # an update
    db = CaseDB(tmp_path / "b.db", protocols, create=False)
    assert not db.started_quick and len(ran) == 1 and db.setting("start_ok:22:9.9.9")
    # a table lost (an older copy put back by hand) and no mark: it comes back at the next start
    with db.conn:
        db.conn.execute("DROP TABLE spell_words")
        db.conn.execute("DELETE FROM settings WHERE key LIKE 'start_ok:%'")
    db.conn.close()
    db = CaseDB(tmp_path / "b.db", protocols, create=False)
    assert not db.started_quick and len(ran) == 2
    assert db.conn.execute("SELECT name FROM sqlite_master WHERE name='spell_words'").fetchone()
    db.conn.close()
    assert CaseDB(tmp_path / "b.db", protocols, create=False).started_quick and len(ran) == 2


def test_an_older_schema_version_is_never_taken_for_current(tmp_path, protocols, monkeypatch):
    db = CaseDB(tmp_path / "c.db", protocols)
    db.conn.execute(f"PRAGMA user_version = {dbmod.SCHEMA_VERSION - 1}")     # the mark alone is not enough
    db.conn.commit()
    db.conn.close()
    ran = _count_upgrades(monkeypatch)
    db = CaseDB(tmp_path / "c.db", protocols, create=False)
    assert not db.started_quick and len(ran) == 1
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == dbmod.SCHEMA_VERSION
    db.conn.close()


def test_a_database_of_a_newer_program_is_refused_on_the_quick_path_too(tmp_path, protocols):
    db = CaseDB(tmp_path / "d.db", protocols)
    db.conn.execute(f"PRAGMA user_version = {dbmod.SCHEMA_VERSION + 1}")
    db.conn.commit()
    db.conn.close()
    with pytest.raises(NewerSchemaError):
        CaseDB(tmp_path / "d.db", protocols, create=False)


def test_the_dictionary_is_written_again_when_it_changed_also_on_a_quick_start(tmp_path, protocols):
    db = CaseDB(tmp_path / "e.db", protocols)
    db.set_setting("dictionary_sig", "staro")                       # as after a change of the variables
    db.conn.close()
    db = CaseDB(tmp_path / "e.db", protocols, create=False)
    assert db.started_quick and db.setting("dictionary_sig") != "staro"
    db.conn.close()


def test_ten_pcs_starting_together_after_an_update_run_the_scripts_once(tmp_path, protocols, monkeypatch):
    """The forced update restarts every PC at once: one runs the scripts under the upgrade lock, the others wait in
    the queue and then find the mark (and never see a half-done set-up)."""
    path = tmp_path / "f.db"
    CaseDB(path, protocols).conn.close()
    monkeypatch.setattr(CaseDB, "start_mark", staticmethod(lambda: "start_ok:22:9.9.10"))
    monkeypatch.setattr(dblock, "UpgradeLock", functools.partial(dblock.UpgradeLock, poll_s=0.05))
    ran = _count_upgrades(monkeypatch)
    results, errors = [], []

    def pc():
        try:
            d = CaseDB(path, protocols, create=False)
            results.append(d.started_quick)
            d.conn.close()
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    threads = [threading.Thread(target=pc) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(120)
    assert errors == [] and len(results) == 10
    assert len(ran) == 1 and results.count(False) == 1
    assert not dblock.lock_path(path).exists()


def test_an_encrypted_database_starts_quickly_too(tmp_path, protocols):
    key = storage.new_key()
    CaseDB(tmp_path / "g.db", protocols, key=key).conn.close()
    db = CaseDB(tmp_path / "g.db", protocols, key=key, create=False)
    assert db.started_quick
    db.conn.close()


# ================================================================ SL2: case locks
def _lock_db(tmp_path, protocols):
    db = CaseDB(tmp_path / "l.db", protocols)
    u = db.users.create("pat", "Pat", "pathologist", PW, must_change=False)
    cid = db.save(None, {"case_number": "5/26", "patient_id": "P5"}, protocols["breast_invasive_res"], {}, "t",
                  "draft", user=u)
    return db, u, cid


def _hold_write_lock(path):
    """Another PC in the middle of a long write: every writer here waits (the share stalls)."""
    other = sqlite3.connect(path, timeout=0.1, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    return other


def _row(db, cid):
    return db.conn.execute("SELECT username, host FROM case_locks WHERE case_id=?", (cid,)).fetchone()


@pytest.fixture()
def quick_retry(monkeypatch):
    monkeypatch.setattr(dbmod, "RELEASE_BUSY_MS", 100)
    monkeypatch.setattr(lockretry, "DELAYS", (0.2, 0.3, 0.5))
    monkeypatch.setattr(lockretry, "BUSY_MS", 100)
    yield
    lockretry.wait(5)


def test_a_failed_release_is_done_in_the_background_without_holding_the_user(tmp_path, protocols, quick_retry):
    db, u, cid = _lock_db(tmp_path, protocols)
    assert db.acquire_lock(cid, u) is None
    other = _hold_write_lock(db.path)
    t0 = time.monotonic()
    assert db.release_lock(cid, u) is False                       # not now: the retry has it
    assert time.monotonic() - t0 < 2.0                            # the user did not wait 15 s
    assert lockretry.pending() == 1 and _row(db, cid) is not None
    assert db.conn.execute("PRAGMA busy_timeout").fetchone()[0] == storage.BUSY_MS   # the normal wait is back
    other.execute("ROLLBACK")                                     # the share answers again
    other.close()
    assert lockretry.wait(5)
    assert _row(db, cid) is None                                  # colleagues can open the case now
    db.conn.close()


def test_a_case_taken_again_meanwhile_is_never_released_by_the_retry(tmp_path, protocols, quick_retry):
    db, u, cid = _lock_db(tmp_path, protocols)
    db.acquire_lock(cid, u)
    other = _hold_write_lock(db.path)
    assert db.release_lock(cid, u) is False
    other.execute("ROLLBACK")
    other.close()
    assert db.acquire_lock(cid, u) is None                       # the user opened the case again at once
    assert lockretry.wait(5)
    assert _row(db, cid) is not None                             # still held: no other PC may take it
    db.conn.close()


def test_the_retry_deletes_only_the_lock_that_was_let_go(tmp_path, protocols):
    db, u, cid = _lock_db(tmp_path, protocols)
    now = CaseDB._utc()
    with db.conn:
        db.conn.execute("INSERT INTO case_locks (case_id, username, display, host, since, heartbeat)"
                        " VALUES (?,?,?,?,?,?)", (cid, "drugi", "Drugi", db.host, now, now))
    later = "9999-01-01T00:00:00"
    for who, host in (("pat", db.host), ("drugi", "DRUGI-PC")):   # another user here, the same user elsewhere
        assert lockretry.attempt(lockretry._Entry(str(db.path), None, cid, who, host, later))
    assert _row(db, cid)["username"] == "drugi"
    # kept alive after the failure (a newer heartbeat): stays
    assert lockretry.attempt(lockretry._Entry(str(db.path), None, cid, "drugi", db.host, "2000-01-01T00:00:00"))
    assert _row(db, cid) is not None
    assert lockretry.attempt(lockretry._Entry(str(db.path), None, cid, "drugi", db.host, later))
    assert _row(db, cid) is None
    db.conn.close()


def test_a_retry_that_keeps_failing_gives_up_and_leaves_the_lock_to_go_stale(tmp_path, protocols, quick_retry,
                                                                             monkeypatch):
    db, u, cid = _lock_db(tmp_path, protocols)
    db.acquire_lock(cid, u)
    lines = []
    monkeypatch.setattr(lockretry, "log", lines.append)
    other = _hold_write_lock(db.path)
    try:
        assert db.release_lock(cid, u) is False
        assert lockretry.wait(8)
    finally:
        other.execute("ROLLBACK")
        other.close()
    assert _row(db, cid) is not None and any("ističe" in x for x in lines)
    db.conn.close()


# ================================================================ SL3: the update watcher
def test_the_update_watcher_looks_at_most_every_30_s_and_reads_the_schema_every_minute(qapp, monkeypatch):
    from sinoptik.ui import update_ui
    watcher = update_ui.UpdateWatcher(None, None, None, ROOT, start=False)
    clock = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    looks = []
    monkeypatch.setattr(watcher, "check", lambda schema=True: looks.append(schema))
    for t in (0, 15, 30, 45, 60, 75, 90, 105, 120):              # the live refresh's 15 s tick
        clock[0] = 1000.0 + t
        watcher._on_paced()
    assert looks == [True, False, True, False, True]            # 0, 30, 60, 90, 120 s: within about a minute
    watcher.deleteLater()


def test_a_folder_without_a_published_version_is_looked_at_once_per_check(qapp, tmp_path, monkeypatch):
    from sinoptik import update
    from sinoptik.ui import update_ui
    watcher = update_ui.UpdateWatcher(None, None, None, ROOT, start=False)
    watcher.folder = tmp_path
    reads = []
    real = update.read_manifest
    monkeypatch.setattr(update, "read_manifest", lambda f: reads.append(f) or real(f))
    assert watcher.check() is None and [f for f in reads if f is not None] == []
    watcher.deleteLater()


def test_a_forced_update_is_still_found_by_the_paced_look(qapp, tmp_path, monkeypatch):
    from sinoptik import update
    from sinoptik.ui import update_ui
    watcher = update_ui.UpdateWatcher(None, None, None, ROOT, start=False)
    watcher.folder = tmp_path
    found = []
    monkeypatch.setattr(update, "check", lambda folder, *a, m=None, **k: found.append(m) or None)
    watcher._on_paced()
    (tmp_path / update.MANIFEST).write_text("{}", encoding="utf-8")
    watcher._looked_at -= update_ui.LOOK_EVERY_S                  # half a minute later
    monkeypatch.setattr(update, "read_manifest", lambda f: "objava")
    watcher._on_paced()
    assert found == [None, "objava"]
    watcher.deleteLater()


# ================================================================ SL3: the server set-up window
def test_the_server_window_timer_reuses_the_windows_task_query(qapp, tmp_path, protocols, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from sinoptik import serverdb
    from sinoptik.ui import server_setup
    db = CaseDB(tmp_path / "s.db", protocols)
    u = db.users.create("admin", "Admin", "admin", PW, must_change=False)
    queries = []
    monkeypatch.setattr(serverdb, "task_present", lambda: queries.append(1) or True)
    host = QWidget()
    host.db, host.user, host.backups = db, u, None
    host.config = storage.Config(db.path, server=True)
    d = server_setup.ServerSetupDialog(host)
    try:
        assert len(queries) == 1 and d.rows["task"][2].text() == "zadatak postoji"
        assert d.timer.interval() == server_setup.REFRESH_MS >= 15_000
        for _ in range(3):
            d._tick()
        assert len(queries) == 1 and d.rows["task"][2].text() == "zadatak postoji"
        d.refresh()                                              # a button of the window: read again
        assert len(queries) == 2
    finally:
        d.timer.stop()
        d.close()
        d.deleteLater()
        host.deleteLater()
        db.conn.close()


# ================================================================ SL3: the spelling refresh
def test_the_spelling_refresh_is_one_read_and_nothing_with_this_pc_off(qapp, tmp_path, protocols, monkeypatch):
    from sinoptik import spell as S
    from sinoptik.ui import spell as U
    db = CaseDB(tmp_path / "sp.db", protocols)
    c = S.Checker(loader=lambda name: None, dictionaries=())
    monkeypatch.setattr(S, "_CHECKER", c)
    monkeypatch.setattr(U, "_state", {**U._state, "db": db, "master": True, "pc": True})
    monkeypatch.setattr(U, "rehighlight_all", lambda: None)
    statements = []
    db.conn.set_trace_callback(statements.append)
    U.refresh()
    assert len(statements) == 2                                 # the one read + the list (first time)
    statements.clear()
    U.refresh()
    assert len(statements) == 1                                 # nothing changed: one read
    S.add_word(db.conn, "karcinmo")
    statements.clear()
    U.refresh()
    assert "karcinmo" in c.dept
    S.set_enabled(db.conn, False)
    U.refresh()
    assert U._state["master"] is False
    U._state["pc"] = False
    statements.clear()
    U.refresh()
    assert statements == []                                     # this PC's switch is off: nothing read
    db.conn.set_trace_callback(None)
    db.conn.close()


# ================================================================ SL3: the research window
def test_the_research_count_waits_for_the_last_typed_digit(qapp, tmp_path, protocols, monkeypatch):
    from PySide6.QtCore import QDate
    from sinoptik import research as R
    from sinoptik.ui.research import ResearchDialog
    db = CaseDB(tmp_path / "r.db", protocols)
    admin = db.users.create("admin", "Admin", "admin", PW, must_change=False)
    db.save(None, {"case_number": "8/26", "patient_id": "P8"}, protocols["breast_invasive_res"], {}, "t", "final",
            user=admin)
    counts = []
    real = R.count
    monkeypatch.setattr(R, "count", lambda *a, **k: counts.append(1) or real(*a, **k))
    d = ResearchDialog(db, protocols, admin, start_dir=str(tmp_path))
    try:
        counts.clear()
        for day in (1, 12, 2):                                  # every digit typed is a new date
            d.d_from.setDate(QDate(2020, 1, day))
        assert counts == [] and d._dates_typed.pending
        d._dates_typed.flush()
        assert counts == [1] and d.count_label.text() == "Slučajeva za izvoz: 1"
        d.marker.setCurrentIndex(d.marker.count() - 1)          # a list choice counts at once
        assert counts == [1, 1]
    finally:
        d.close()
        d.deleteLater()
        db.conn.close()


# ================================================================ SL3: the board's tracking counter
def test_the_tracking_counter_reads_nothing_while_the_program_rests(qapp, monkeypatch):
    from PySide6.QtGui import QAction
    from sinoptik.ui import dbguard
    from sinoptik.ui import track as TU
    board = SimpleNamespace(a_track=QAction("x"), user=None, db=None)
    looked = []
    monkeypatch.setattr(TU, "_shown", lambda b: looked.append(1) or False)
    monkeypatch.setattr(dbguard, "resting", lambda: True)
    TU.update_board(board)
    assert looked == []
    TU.update_board(board, force=True)                          # the user's own action still reads
    assert looked == [1]
    monkeypatch.setattr(dbguard, "resting", lambda: False)
    monkeypatch.setattr(dbguard, "server_away", lambda: True)
    TU.update_board(board)
    assert looked == [1]


def test_the_tracking_counter_logs_a_store_error(qapp, monkeypatch):
    from PySide6.QtGui import QAction
    from sinoptik import track as T
    from sinoptik.ui import dbguard
    from sinoptik.ui import track as TU
    board = SimpleNamespace(a_track=QAction("x"), user=None, db=SimpleNamespace(conn=None))
    monkeypatch.setattr(TU, "_shown", lambda b: True)
    monkeypatch.setattr(dbguard, "resting", lambda: False)
    monkeypatch.setattr(dbguard, "server_away", lambda: False)

    def away(conn):
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(T, "unseen_state", away)
    noted = []
    monkeypatch.setattr(dbguard, "note", lambda e, where="", *a, **k: noted.append(where))
    TU.update_board(board)
    assert noted and "Praćenje" in noted[0]


# ================================================================ SL3: dictation copies at sign-in
def test_the_dictation_copies_at_sign_in_run_off_the_windows_thread(qapp, tmp_path, protocols, monkeypatch):
    from sinoptik import dictation_learn as L
    from sinoptik.ui import dbguard
    from sinoptik.ui import dictation_learning as UL
    db = CaseDB(tmp_path / "dl.db", protocols)
    where = []

    def flush(own):
        where.append((threading.current_thread() is threading.main_thread(), own.conn is db.conn,
                      own.path == db.path))
        own.conn.execute("SELECT COUNT(*) FROM dictation_clips").fetchone()   # its own connection works there
        return 0
    monkeypatch.setattr(L, "flush_local", flush)
    monkeypatch.setattr(L, "expire_unused", lambda own: where.append("expire") or 0)
    token = UL.upkeep(db)
    assert token is not None
    assert dbguard.wait(10)
    assert where == [(False, False, True), "expire"]
    db.conn.close()


def test_a_pc_waiting_in_the_upgrade_queue_goes_on_once_the_work_is_done(tmp_path):
    """SU2: a waiting PC does not take the lock in turn only to find the work done; it goes on as soon as ready()
    says so, and leaves the holder's lock alone."""
    path = tmp_path / "q.db"
    holder = dblock.UpgradeLock(path, "PC-1", beat_s=0.05).acquire()
    done = []
    t0 = time.monotonic()
    waiter = dblock.UpgradeLock(path, "PC-2", poll_s=0.05)
    assert waiter.acquire(ready=lambda: done.append(1) or len(done) >= 3) is None
    assert time.monotonic() - t0 < 2 and dblock.holder(path)["host"] == "PC-1"
    flaky = dblock.UpgradeLock(path, "PC-3", poll_s=0.05, wait_s=0.3)
    with pytest.raises(dblock.LockTimeout):                     # a read that fails is "not yet", never an error
        flaky.acquire(ready=lambda: 1 / 0)
    holder.release()
    assert not dblock.lock_path(path).exists()
