"""A case lock whose release failed is released again in the background (SL2, slow network share).

When the shared folder stalls at the moment a case is closed, the DELETE of its edit lock fails ("database is
locked" after the busy wait, or the share is away). The lock used to stay until it went stale
(db.LOCK_STALE_SECONDS, 3 minutes), and colleagues saw "otvoren kod …" for a case nobody had open. Now the release
is tried again a few times in a worker thread with its own connection (a connection belongs to the thread that
made it), so the user never waits for it.

The retry deletes only a lock that is certainly the one that was let go:
- the same case, the same user and the same computer (another user, another PC or the Administrator's takeover
  is never touched), and
- not taken again since: taking the case again on this PC first cancels the retry (db.CaseDB.acquire_lock); an
  attempt already running is waited for and the lock written again after it, so a lock that is really held is
  never left deleted. As a second guard the retry deletes only a lock whose heartbeat is not newer than the moment
  the release failed.
After the last attempt the lock is left to go stale as before.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

from . import storage

DELAYS = (5.0, 15.0, 40.0, 90.0)   # seconds after the failure; all within db.LOCK_STALE_SECONDS (180 s)
BUSY_MS = 2_000                    # a retry waits this long for a colleague's write, then tries again later

_SQL = "DELETE FROM case_locks WHERE case_id=? AND username=? AND host=? AND heartbeat <= ?"


@dataclass
class _Entry:
    path: str
    key: bytes | None
    case_id: int
    username: str
    host: str
    before: str                    # UTC, as db.CaseDB._utc(): the moment the release failed
    delays: list = field(default_factory=list)
    due: float = 0.0
    cancelled: bool = False


_cond = threading.Condition()
_queue: dict[tuple, _Entry] = {}
_busy: dict[tuple, _Entry] = {}    # being tried right now (tests: wait())
_thread: list = [None]
log = None                         # fn(text) for a log line; set by the window (tests: a list's append)


def _ident(path, case_id, username, host) -> tuple:
    return (str(path), int(case_id), username or "", host or "")


def schedule(path, key, case_id: int, username: str, host: str, before: str, delays=None) -> None:
    """Try the release again after each of `delays` seconds (default DELAYS) until it succeeds."""
    delays = [float(d) for d in (DELAYS if delays is None else delays)]
    if not delays:
        return
    ident = _ident(path, case_id, username, host)
    with _cond:
        _queue[ident] = _Entry(str(path), key, int(case_id), username or "", host or "", before, delays[1:],
                               time.monotonic() + delays[0])
        if _thread[0] is None or not _thread[0].is_alive():
            _thread[0] = threading.Thread(target=_work, name="BRPIS-otpustanje-slucaja", daemon=True)
            _thread[0].start()
        _cond.notify_all()


def cancel(path, case_id: int, username: str, host: str) -> bool:
    """This PC takes the case again: nothing to release any more. True when an attempt is running right now
    (the caller writes its lock again after settle())."""
    ident = _ident(path, case_id, username, host)
    with _cond:
        _queue.pop(ident, None)
        if ident in _busy:
            _busy[ident].cancelled = True
            return True
    return False


def settle(path, case_id: int, username: str, host: str, timeout: float = 10.0) -> None:
    """Waits until a running attempt for this lock has finished (at most BUSY_MS and a connect)."""
    ident = _ident(path, case_id, username, host)
    end = time.monotonic() + timeout
    with _cond:
        while ident in _busy and time.monotonic() < end:
            _cond.wait(0.05)


def pending() -> int:
    with _cond:
        return len(_queue) + len(_busy)


def wait(timeout: float = 5.0) -> bool:
    """Tests: until nothing is waiting or being tried. True when the queue is empty."""
    end = time.monotonic() + timeout
    while pending() and time.monotonic() < end:
        time.sleep(0.02)
    return not pending()


def attempt(e: _Entry) -> bool:
    """One try with a connection of its own: True when the lock is gone (or was not there to release)."""
    try:
        conn = storage.connect(e.path, e.key)
    except storage.StorageError:
        return False
    try:
        conn.execute(f"PRAGMA busy_timeout = {BUSY_MS}")
        with conn:
            conn.execute(_SQL, (e.case_id, e.username, e.host, e.before))
        return True
    except storage.Errors:
        return False
    finally:
        try:
            conn.close()
        except storage.Errors:
            pass


def _work() -> None:
    while True:
        with _cond:
            while True:
                if not _queue:
                    _cond.wait(60)
                    if not _queue:
                        _thread[0] = None
                        return
                    continue
                ident, e = min(_queue.items(), key=lambda kv: kv[1].due)
                left = e.due - time.monotonic()
                if left <= 0:
                    del _queue[ident]
                    _busy[ident] = e
                    break
                _cond.wait(left)
        try:
            ok = attempt(e)
        except Exception:  # noqa: BLE001 - a retry never brings the program down
            ok = False
        with _cond:
            _busy.pop(ident, None)
            _cond.notify_all()
            if not ok and e.delays and not e.cancelled and ident not in _queue:
                e.due = time.monotonic() + e.delays.pop(0)
                _queue[ident] = e
        _note(e, ok)


def _note(e: _Entry, ok: bool) -> None:
    if log is None:
        return
    try:
        if ok:
            log(f"zaključavanje slučaja {e.case_id} otpušteno u pozadini")
        elif not e.delays:
            log(f"zaključavanje slučaja {e.case_id} nije otpušteno; ističe samo posle 3 minuta")
    except Exception:  # noqa: BLE001 - only a log line
        pass
