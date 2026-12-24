"""Python's memory clean-up only on the window's thread, and a trace when the program crashes (GC1, code review of
v0.157.0).

Python's cycle collector runs in whichever thread happens to allocate memory. When that is a background thread
(the spelling check loading its dictionaries, dictation, indexing, the third reading of slide labels), it destroys
there the Qt objects of the window's thread that sit in a reference cycle – a closed dialog, a timer without a
parent. Destroying a Qt object from the wrong thread while the window's thread uses it is not a Python error but a
crash of the whole program, with nothing in the log.

So, for the program with a window (main.py):
- the automatic collector is switched off, and one timer of the window's thread collects instead: the young
  objects when enough have piled up, everything every few minutes when nobody has touched the keyboard or the
  mouse for a moment. No background thread ever collects: a worker that has just let go of something big (the
  dictation model, unloaded after idle time or between two models of a comparison) asks for a full collection with
  collect_on_window_thread(), and this timer makes it at its next tick.
- faulthandler writes the traceback of every thread into pad.log in the program's log folder (beside
  sinoptik.log) when the program crashes, so "the program closed by itself" leaves a trace.

The tests follow the same rule without this timer: tests/conftest.py switches the automatic collector off and
collects on the main thread after every test (install() is called only by main.py and by its own tests).
"""
from __future__ import annotations

import faulthandler
import gc
import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer

from . import appfilter

TICK_MS = 1000                   # how often the window's thread looks whether to collect
YOUNG = 700                      # collect the young objects once this many were made since the last collection
FULL_SECONDS = 5 * 60            # a full collection at most this often ...
QUIET_SECONDS = 3                # ... and only after this long without a key or mouse press
CRASH_FILE = "pad.log"
CRASH_MAX_BYTES = 1_000_000      # a bigger trace file is moved to pad.old.log at the start


class Collector(QObject):
    """The one timer that collects on the window's thread. stop() switches the automatic collector on again."""

    def __init__(self, app, tick_ms: int = TICK_MS):
        super().__init__(app)
        self.was_enabled = gc.isenabled()
        self.last_input = time.monotonic()
        self.last_full = time.monotonic()
        self.young = 0                           # collections made (Provera, tests)
        self.full = 0
        self.full_wanted = False                 # a worker asked for a full collection (collect_on_window_thread)
        gc.disable()
        self.timer = QTimer(self, interval=tick_ms)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        appfilter.install(self, appfilter.ACTIVITY, app)

    def eventFilter(self, obj, ev):  # noqa: N802 - Qt's name; called only for the ACTIVITY kinds
        self.last_input = time.monotonic()
        return False

    def tick(self) -> None:
        now = time.monotonic()
        wanted = self.full_wanted
        if wanted or (now - self.last_full >= FULL_SECONDS and now - self.last_input >= QUIET_SECONDS):
            self.full_wanted = False             # before collecting: a new ask while it runs waits for the next tick
            gc.collect()
            self.full += 1
            self.last_full = now
        elif gc.get_count()[0] >= YOUNG:
            gc.collect(0)
            self.young += 1

    def stop(self) -> None:
        self.timer.stop()
        appfilter.uninstall(self)
        if self.was_enabled:
            gc.enable()


_STATE: dict = {}


def install(app) -> Collector:
    """For the program with a window: the collector on the window's thread only (call from that thread)."""
    c = _STATE.get("collector")
    if c is None:
        c = _STATE["collector"] = Collector(app)
        app.aboutToQuit.connect(_final)
    return c


def collect_on_window_thread() -> bool:
    """Called from any thread: a full collection is made by the window's thread at its next tick (the model's
    memory is freed without the collector ever running in a background thread). False when no collector runs (no
    window, the tests): then the caller may collect in place. Setting one attribute is safe from any thread."""
    c = _STATE.get("collector")
    if c is None:
        return False
    c.full_wanted = True
    return True


def _final() -> None:
    """At the end of the program: one last collection on the window's thread, before Qt's objects are taken
    down; after it the automatic collector does not run again in a thread that may be finishing."""
    c = _STATE.get("collector")
    if c is not None:
        c.timer.stop()
        gc.collect()


def uninstall() -> None:
    c = _STATE.pop("collector", None)
    if c is not None:
        c.stop()


def crash_trace(folder: Path) -> Path | None:
    """faulthandler into folder/pad.log (appended; moved to pad.old.log once it is big). Returns its path, or None
    when the folder cannot be written."""
    path = Path(folder) / CRASH_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > CRASH_MAX_BYTES:
            path.replace(path.with_name("pad.old.log"))
        fh = open(path, "a", encoding="utf-8")       # noqa: SIM115 - must stay open for the life of the program
    except OSError:
        return None
    _STATE["crash_file"] = fh
    faulthandler.enable(file=fh, all_threads=True)
    return path
