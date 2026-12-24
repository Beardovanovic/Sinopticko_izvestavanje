"""One PC at a time upgrades the shared database (v0.54, Bojan 27 Nov 2026: "only one at a time with a queue").

When a new version changes the schema, the first PC that opens the database takes the lock file
``<baza>.nadogradnja`` beside it (created exclusively; it names the PC and the start time) for the backup and the
schema step, and refreshes its time stamp every few seconds while it works. Every other PC waits in the queue
("Baza se nadograđuje na računaru X od 14:02, sačekajte…"), then opens the database, which is by then at the new
schema, so it only checks and goes on. A lock whose stamp has not moved for STALE_S is left by a PC that was
switched off mid-way and is taken over (the backup made before the step is still there).
"""
from __future__ import annotations

import json
import os
import random
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

SUFFIX = ".nadogradnja"
BEAT_S = 5.0
STALE_S = 120.0
WAIT_S = 30 * 60

# The window sets a waiting display: fn(host, since, waited_s) -> False to give up. Without one: just wait.
on_wait: Callable[[str, str, float], bool] | None = None
on_done: Callable[[], None] | None = None


class LockTimeout(Exception):
    pass


def lock_path(db_path: Path) -> Path:
    p = Path(db_path)
    return p.with_name(p.name + SUFFIX)


def holder(db_path: Path) -> dict | None:
    """Who holds the lock now ({'host', 'since', 'age'}), or None."""
    p = lock_path(db_path)
    try:
        st = p.stat()
        data = json.loads(p.read_text(encoding="utf-8") or "{}")
    except (OSError, ValueError):
        try:
            st = p.stat()
        except OSError:
            return None
        data = {}
    return {"host": str(data.get("host", "?")), "since": str(data.get("since", "")),
            "age": max(0.0, time.time() - st.st_mtime)}


class UpgradeLock:
    def __init__(self, db_path: Path, host: str, beat_s: float = BEAT_S, stale_s: float = STALE_S,
                 wait_s: float = WAIT_S, poll_s: float = 1.0):
        self.path = lock_path(db_path)
        self.db_path = Path(db_path)
        self.host = host
        self.beat_s, self.stale_s, self.wait_s, self.poll_s = beat_s, stale_s, wait_s, poll_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.waited = False

    def _try(self) -> bool:
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return False
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"host": self.host, "since": datetime.now().isoformat(timespec="seconds"),
                       "pid": os.getpid()}, fh)
        return True

    def acquire(self, ready: Callable[[], bool] | None = None) -> UpgradeLock | None:
        """Waits for the lock and takes it. ready (SU2): asked while waiting – when it says the work is already
        done (the PC holding the lock has finished it), nothing is taken and None is returned. The waits are a
        little different on each PC, so PCs that started together do not all knock at the same moment."""
        start = time.monotonic()
        try:
            while not self._try():
                if ready is not None and _ready(ready):
                    return None
                h = holder(self.db_path)
                if h is None:
                    continue                          # released between the two calls
                if h["age"] > self.stale_s:          # the PC that held it stopped (switched off mid-way)
                    try:
                        self.path.unlink()
                    except OSError:
                        pass
                    continue
                self.waited = True
                waited = time.monotonic() - start
                if waited > self.wait_s or (on_wait is not None and on_wait(h["host"], h["since"], waited) is False):
                    raise LockTimeout(f"Baza se nadograđuje na računaru {h['host']} (od {_hm(h['since'])}); "
                                      "sačekajte da se završi pa pokrenite program ponovo.")
                time.sleep(self.poll_s * random.uniform(0.5, 1.0))
        finally:
            if self.waited and on_done is not None:
                on_done()
        self._thread = threading.Thread(target=self._beat, daemon=True)
        self._thread.start()
        return self

    def _beat(self):
        while not self._stop.wait(self.beat_s):
            try:
                os.utime(self.path)
            except OSError:
                pass

    def release(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        try:
            self.path.unlink()
        except OSError:
            pass

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()
        return False


def _ready(ready) -> bool:
    try:
        return bool(ready())
    except Exception:  # noqa: BLE001 - the database busy or away for a moment: keep waiting
        return False


def _hm(since: str) -> str:
    try:
        return datetime.fromisoformat(since).strftime("%H:%M")
    except ValueError:
        return since or "?"
