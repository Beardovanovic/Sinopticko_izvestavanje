"""Opening a slide in SlideViewer or a photo in its program: once per click, and how long the start took.

Bojan, 2 Dec 2026: slides opened from Sinoptik no longer open in SlideViewer as fast as before. One double click
in a Qt list sends both itemDoubleClicked and itemActivated, and both were connected, so SlideViewer was started
twice on the same slide and both read it from the Storage PC at once. The lists now open on itemActivated only,
and RecentOpens makes sure the same slide or photo is not started again within GUARD_SECONDS whichever way it
was asked for (list, menu, preview window). How long Sinoptik took from the click to SlideViewer's start goes to
%PROGRAMDATA%\\Sinoptik\\sinoptik.log (the slide's file name only), so a slow opening can be measured there.
"""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime
from pathlib import Path

GUARD_SECONDS = 2.0
LOG_NAME = "sinoptik.log"


class RecentOpens:
    """Which files were opened in the last `seconds`: first(path) is True for a path not opened in that time
    (and notes it), False for a repeat. The path is compared as Windows compares it (case, / and \\)."""

    def __init__(self, seconds: float = GUARD_SECONDS, clock=time.monotonic):
        self.seconds, self.clock = seconds, clock
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()

    @staticmethod
    def key(path: str | Path) -> str:
        return os.path.normcase(os.path.normpath(str(path)))

    def first(self, path: str | Path) -> bool:
        k, now = self.key(path), self.clock()
        with self._lock:
            self._seen = {p: t for p, t in self._seen.items() if now - t < self.seconds}
            if k in self._seen:
                return False
            self._seen[k] = now
            return True


def log(line: str) -> None:
    """One line in the program's log on this computer (the same file the update and the nightly backup use)."""
    from . import storage
    try:
        p = storage.machine_dir() / LOG_NAME
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {line}\n")
    except OSError:
        pass


def ms_since(start: float) -> int:
    return int(round((time.perf_counter() - start) * 1000))
