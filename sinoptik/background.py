"""Background work that gives way to the work people wait for (PR B of the speed review, 6 Dec 2026).

The Storage PC serves the scanned slides (.mrxs) to every SlideViewer in the department and, at the same time,
reads the labels of newly scanned slides. Indexing keeps running at every hour (Bojan rejected pausing it in
working hours); it only stops taking the processor and the disk away from the file sharing:

- the program without a window (``--indeksiranje``) puts its whole process into Windows background mode
  (PROCESS_MODE_BACKGROUND_BEGIN: lower CPU, disk I/O and memory priority in one call);
- inside the open program, the thread that reads slide labels runs in thread background mode for as long as it
  reads (THREAD_MODE_BACKGROUND_BEGIN ... END: thread-pool threads are reused, so it is always switched back);
- Tesseract starts below normal priority, as the GLM-OCR server already does (ocr3.py).

On other systems (the tests run on Linux) every call here does nothing.
"""
from __future__ import annotations

import os
import subprocess
from contextlib import contextmanager

PROCESS_MODE_BACKGROUND_BEGIN = 0x00100000
THREAD_MODE_BACKGROUND_BEGIN = 0x00010000
THREAD_MODE_BACKGROUND_END = 0x00020000

state = {"process": False}                  # what this process asked for (the tests and the log read it)


def _kernel32():
    if os.name != "nt":
        return None
    try:
        import ctypes
        return ctypes.windll.kernel32
    except (ImportError, AttributeError, OSError):
        return None


def process_background() -> bool:
    """The whole process in background mode (the program without a window). True when Windows took it."""
    k = _kernel32()
    if k is None:
        return False
    try:
        ok = bool(k.SetPriorityClass(k.GetCurrentProcess(), PROCESS_MODE_BACKGROUND_BEGIN))
    except Exception:                           # noqa: BLE001 - never in the way of indexing
        return False
    state["process"] = ok
    return ok


@contextmanager
def thread_background():
    """The calling thread in background mode while the block runs, then back to normal."""
    k = _kernel32()
    on = False
    if k is not None:
        try:
            on = bool(k.SetThreadPriority(k.GetCurrentThread(), THREAD_MODE_BACKGROUND_BEGIN))
        except Exception:                       # noqa: BLE001
            on = False
    try:
        yield on
    finally:
        if on:
            try:
                k.SetThreadPriority(k.GetCurrentThread(), THREAD_MODE_BACKGROUND_END)
            except Exception:                   # noqa: BLE001
                pass


def low_priority_flags() -> int:
    """creationflags for a helper program that works in the background: no console window, below normal priority
    (both are 0 outside Windows)."""
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)


def slide_times_line(who: str, n: int, seconds: float, longest: float = 0.0) -> str:
    """The log line of one pass that read slide labels: how long a slide took, to be seen on the real Storage PC."""
    each = seconds / n if n else 0.0
    text = f"Nalepnice preparata ({who}): pročitano {n} za {seconds:.1f} s, {each:.1f} s po preparatu"
    if longest:
        text += f" (najduže {longest:.1f} s)"
    return text
