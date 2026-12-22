"""Unexpected errors of the program: always in the log, shown to the user from the window's own thread, one box
at a time and each kind of error once (code review of v0.152.1, findings C61, C8 and C7).

- C61: an error in a background job (a QRunnable of the thread pool, a threading.Thread) used to reach the hook in
  that job's thread, and a message box opened there could close the program ("Recursive repaint detected", then a
  crash) with an unsaved report on screen. Now a thread other than the window's only writes the log and hands the
  message to the window's thread by a queued signal; the box is opened there.
- C8: a repeating timer that fails (the shared folder away for a moment) opened one box per tick, each inside the
  one before. Now only one box is open at a time, the same error (kind and place in the code) is shown once per
  program run, and its repeats go to the log as one short line at most every REPEAT_LOG_SECONDS.
- C7: the modes without a window (--backup, --indeksiranje, …) and their threads log every unexpected error with
  its traceback (install_headless and run_windowless).

No Qt at import: the window parts are imported only when install() is called with a QApplication.
"""
from __future__ import annotations

import sys
import threading
import time
import traceback

TITLE = "Neočekivana greška"
ADVICE = ("Ako ste menjali slučaj, proverite da li je sačuvan. "
          "Detalji su u C:\\ProgramData\\Sinoptik\\sinoptik.log.")
TRACE_CHARS = 4000                 # the end of a traceback kept in the log (the newest frames)
REPEAT_LOG_SECONDS = 600           # a repeated error: one short line in the log at most this often


def _default_log(line: str) -> None:
    from . import opening
    opening.log(line)


class _State:
    def __init__(self):
        self.lock = threading.Lock()
        self.log = _default_log
        self.gui_ident: int | None = None    # the window's thread (None: no window, nothing is shown)
        self.relay = None                    # QObject living in the window's thread (queued signal)
        self.box_open = False
        self.shown: set[tuple] = set()       # kinds of error already shown in a box
        self.seen: dict[tuple, list] = {}    # kind -> [times seen, last time logged (monotonic), repeats unlogged]
        self.show_box = None                 # callable(text) -> None, replaceable in tests


_S = _State()


def signature(etype, tb) -> tuple:
    """The kind of an error: its class and the innermost place in the code where it was raised. The message is
    left out (it can carry a time or a number that changes at every tick)."""
    where = ("", 0)
    frames = traceback.extract_tb(tb) if tb is not None else []
    if frames:
        where = (frames[-1].filename, frames[-1].lineno)
    return (getattr(etype, "__name__", str(etype)), *where)


def _write(line: str) -> None:
    try:
        _S.log(line)
    except Exception:                      # noqa: BLE001 - the log itself must never raise from here
        pass


def record(etype, value, tb, where: str = "program") -> bool:
    """Writes an unexpected error to the log. Returns True when it is the first of its kind in this run (the
    full traceback was logged); a repeat is counted and logged as one short line now and then."""
    sig = signature(etype, tb)
    now = time.monotonic()
    with _S.lock:
        entry = _S.seen.get(sig)
        first = entry is None
        if first:
            _S.seen[sig] = [1, now, 0]
            line = None
        else:
            entry[0] += 1
            entry[2] += 1
            if now - entry[1] >= REPEAT_LOG_SECONDS:
                line = (f"GREŠKA ({where}) ponovljena {entry[2]} put(a) od poslednjeg zapisa, ukupno {entry[0]}: "
                        f"{getattr(etype, '__name__', etype)}: {value}")
                entry[1], entry[2] = now, 0
            else:
                line = ""
    if first:
        text = "".join(traceback.format_exception(etype, value, tb))
        _write(f"GREŠKA ({where}): " + text[-TRACE_CHARS:])
    elif line:
        _write(line)
    return first


def log_exception(e: BaseException, where: str) -> bool:
    """For a job that caught an error itself and goes on: the error with its traceback in the log (repeats
    shortened as in record). Nothing is shown."""
    return record(type(e), e, e.__traceback__, where)


_ONCE: set = set()
_ONCE_LOCK = threading.Lock()


def log_once(key, line: str) -> bool:
    """One line in the log the first time `key` is seen in this run (for example a damaged slide that every
    pass tries again). Returns True when it was written."""
    with _ONCE_LOCK:
        if key in _ONCE:
            return False
        _ONCE.add(key)
    _write(line)
    return True


def _in_gui_thread() -> bool:
    return _S.gui_ident is not None and threading.get_ident() == _S.gui_ident


def _message(value) -> str:
    return f"{value}\n\n{ADVICE}"


def _show(sig: tuple, text: str) -> None:
    """In the window's thread: one box at a time, each kind of error once."""
    with _S.lock:
        if _S.box_open or sig in _S.shown:
            return
        _S.box_open = True
        _S.shown.add(sig)
    try:
        if _S.show_box is not None:
            _S.show_box(text)
    finally:
        with _S.lock:
            _S.box_open = False


def handle(etype, value, tb, where: str = "program") -> None:
    """The hook: log, then show (from the window's thread only)."""
    if etype is not None and issubclass(etype, KeyboardInterrupt):
        sys.__excepthook__(etype, value, tb)
        return
    record(etype, value, tb, where)
    if _S.gui_ident is None:
        return
    sig = signature(etype, tb)
    text = _message(value)
    if _in_gui_thread():
        _show(sig, text)
    elif _S.relay is not None:
        try:
            _S.relay.show.emit(sig, text)      # queued: the box opens in the window's thread
        except Exception:                      # noqa: BLE001 - the window is gone; the log has it
            pass


def _thread_hook(args) -> None:
    if args.exc_type is SystemExit:
        return
    name = getattr(args.thread, "name", "") or "nit"
    handle(args.exc_type, args.exc_value, args.exc_traceback, where=f"nit {name}")


def install(app=None, log=None) -> None:
    """For the program with a window: call from the window's thread after the QApplication is made."""
    if log is not None:
        _S.log = log
    _S.gui_ident = threading.get_ident()
    from PySide6.QtCore import QCoreApplication, QObject, Signal, Slot
    from PySide6.QtWidgets import QMessageBox

    class _Relay(QObject):
        show = Signal(object, str)

        def __init__(self):
            super().__init__()
            self.show.connect(self._on_show)   # emitted from another thread: queued into this object's thread

        @Slot(object, str)
        def _on_show(self, sig, text):
            _show(tuple(sig), text)

    relay = _Relay()
    qapp = app or QCoreApplication.instance()
    if qapp is not None and relay.thread() is not qapp.thread():
        relay.moveToThread(qapp.thread())
    _S.relay = relay
    if _S.show_box is None:
        _S.show_box = lambda text: QMessageBox.critical(None, TITLE, text)
    sys.excepthook = lambda t, v, tb: handle(t, v, tb)
    threading.excepthook = _thread_hook


def install_headless(log=None, where: str = "bez prozora") -> None:
    """For a mode without a window: every unexpected error, in any thread, goes to the log with its traceback."""
    if log is not None:
        _S.log = log
    _S.gui_ident = None
    _S.relay = None
    sys.excepthook = lambda t, v, tb: handle(t, v, tb, where)
    threading.excepthook = _thread_hook


def run_windowless(fn, where: str, log=None, code: int = 4) -> int:
    """Runs one mode without a window (C7): an unexpected error is written to the log with its traceback and the
    mode ends with `code` instead of a traceback nobody sees. SystemExit passes through."""
    install_headless(log, where)
    try:
        rc = fn()
    except (SystemExit, KeyboardInterrupt):
        raise
    except BaseException as e:                 # noqa: BLE001 - the whole point: nothing ends unlogged
        record(type(e), e, e.__traceback__, where)
        return code
    return rc if isinstance(rc, int) else (0 if rc is None else code)


def _reset_for_tests() -> None:
    global _S
    _S = _State()
    with _ONCE_LOCK:
        _ONCE.clear()
