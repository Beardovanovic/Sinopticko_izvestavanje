"""One guard for every window that reads or writes the database (code review of v0.152.1, findings C8 and C8b,
fix group 4).

When the shared folder is away for a moment (the server restarts, the network drops, another PC holds the file),
a read in a dialog used to raise to the program's error hook and show the general "Neočekivana greška" box, and a
repeating timer showed it again at every tick. With this module:

- a store error (storage.Errors, storage.StorageError) in a dialog becomes the ordinary, quiet message
  "Baza trenutno nije dostupna" – one box at a time, never a second box while one is open; the dialog stays open
  with what was typed;
- a timer or a refresh logs the error (errorhook: the first one of its kind with its traceback, repeats shortened)
  and shows at most a line of text, never a box;
- any OTHER error is a fault of the program, not of the network: it is not hidden behind "the database is away"
  (B1, EXT1) but goes on to the error hook, which logs it and shows it once;
- work that may take long (a long list, a file on the share) can run in a worker thread with run(): its result
  comes back to the window's thread by a queued signal, its errors as above, never a box from the worker (C61).

The box functions are looked up at call time (QMessageBox.information), so tests can replace them as usual.
"""
from __future__ import annotations

import functools
import sys
import threading

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal, Slot
from PySide6.QtWidgets import QMessageBox

from .. import errorhook, storage

AWAY = "Baza trenutno nije dostupna. Pokušajte ponovo za nekoliko trenutaka."
AWAY_SAVE = "Baza trenutno nije dostupna, pa izmena nije sačuvana. Pokušajte ponovo za nekoliko trenutaka."
AWAY_LINE = "Baza trenutno nije dostupna – prikaz nije osvežen."
TITLE = "Baza podataka"
DEBOUNCE_MS = 300                 # a search field: wait this long after the last key before reading


def errors() -> tuple:
    """Store errors: the database (or the shared folder that holds it) is away or busy."""
    return (*storage.Errors, storage.StorageError)


def is_away(e: BaseException) -> bool:
    return isinstance(e, errors())


_box = {"open": False}


def tell(parent, title: str | None = None, text: str = AWAY) -> None:
    """The ordinary message, one box at a time (a second failure while a box is open is only logged)."""
    if _box["open"]:
        return
    _box["open"] = True
    try:
        QMessageBox.information(parent, title or _title(parent), text)
    finally:
        _box["open"] = False


def _title(parent) -> str:
    try:
        return parent.windowTitle() or TITLE
    except (AttributeError, RuntimeError):
        return TITLE


def _log(e: BaseException, where: str) -> None:
    try:
        errorhook.log_exception(e, where)
    except Exception:                          # noqa: BLE001 - logging never breaks the window
        pass


def call(parent, title: str | None, fn, *args, text: str = AWAY, **kw) -> tuple[bool, object]:
    """Runs fn for a dialog: (True, its result), or (False, None) after the user was told that the database is
    away. Any other error is not caught here (it is a fault of the program: the error hook shows it)."""
    try:
        return True, fn(*args, **kw)
    except errors() as e:
        _log(e, f"baza nije dostupna ({title or _title(parent)})")
        tell(parent, title, text)
        return False, None


def read(parent, fn, *args, default=None, title: str | None = None, text: str = AWAY, **kw):
    """A read for a dialog: its result, or `default` after the ordinary message."""
    ok, value = call(parent, title, fn, *args, text=text, **kw)
    return value if ok else default


def quiet(fn, *args, default=None, where: str = "osvežavanje", show=None, line: str = AWAY_LINE, **kw):
    """A read for a timer or a refresh: its result, or `default`; the failure goes to the log and, when `show` is
    given (a status label's setText, a status bar), as one line of text – never a box."""
    try:
        return fn(*args, **kw)
    except errors() as e:
        note(e, where, show, line)
        return default


def note(e: BaseException, where: str = "osvežavanje", show=None, line: str = AWAY_LINE) -> None:
    """A store error that a timer or a refresh caught itself: logged and, when `show` is given, shown as one line
    of text (never a box, never swallowed without a trace; RCN1)."""
    _log(e, f"baza nije dostupna ({where})")
    if show is not None:
        try:
            show(line)
        except RuntimeError:                   # the label of a window that is closing
            pass


def guard(title: str | None = None, text: str = AWAY, default=None):
    """Decorator for a slot of a dialog (a method): a store error shows the ordinary message and the slot
    returns `default`."""
    def deco(method):
        @functools.wraps(method)
        def wrapper(self, *args, **kw):
            try:
                return method(self, *args, **kw)
            except errors() as e:
                _log(e, f"baza nije dostupna ({title or _title(self)})")
                tell(self if hasattr(self, "windowTitle") else getattr(self, "win", None), title, text)
                return default
        return wrapper
    return deco


def guard_fn(title: str | None = None, text: str = AWAY, default=None):
    """Decorator for a plain function whose first argument is the window (show_…_dialog(window))."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(parent, *args, **kw):
            try:
                return fn(parent, *args, **kw)
            except errors() as e:
                _log(e, f"baza nije dostupna ({title or _title(parent)})")
                tell(parent, title, text)
                return default
        return wrapper
    return deco


def opening(title: str | None = None, text: str = AWAY):
    """Decorator for the __init__ of a dialog or window that reads the database while it is built: when the
    database is away the user gets the ordinary message and the half-built dialog never shows – exec() returns
    0 (Rejected) at once and show() does nothing – so the caller goes on as after "Otkaži". `away` is True then."""
    def deco(init):
        @functools.wraps(init)
        def wrapper(self, *args, **kw):
            try:
                init(self, *args, **kw)
                self.db_away = False
            except errors() as e:
                try:
                    parent = self.parentWidget()
                except RuntimeError:           # the Qt part was never made: nothing to hide, let it go up
                    raise e from None
                _log(e, f"baza nije dostupna ({title or _title(self)})")
                self.db_away = True
                self.exec = lambda *a, **k: 0
                self.show = self.open = lambda *a, **k: None
                self.deleteLater()
                tell(parent if parent is not None else None, title or _title(self), text)
        return wrapper
    return deco


def opened(dialog) -> bool:
    """OP1: whether a dialog built under opening() really opened. False when the database was away while it was
    being built (the user was told; the half-built dialog is going away): the caller must not keep it nor read
    anything from it, and goes on as after "Otkaži"."""
    if dialog is None or getattr(dialog, "db_away", False):
        return False
    try:
        dialog.objectName()
    except RuntimeError:                       # its Qt part is gone
        return False
    return True


def server_away() -> bool:
    """True while the live refresh finds the shared database unreachable (L1); a timer then does not read."""
    try:
        from . import live as live_ui
        return live_ui.away()
    except Exception:                          # noqa: BLE001 - no live refresh (tests, tools): never away
        return False


def resting() -> bool:
    """True while the program is locked, closing or restarting (third C's one answer, lockguard.program_state):
    a window's timer then does not read the database."""
    try:
        from . import lockguard
        state = getattr(lockguard, "program_state", None)
        return bool(state()) if state is not None else False
    except Exception:                          # noqa: BLE001 - no answer: not resting
        return False


def unless_away(fn):
    """For a window's own timer (H1, UI1, H1S): fn() runs only while the shared database answers and the program
    is not locked, closing or restarting, so an unreachable server does not hold the window at every tick; the next
    tick after the server is back reads again."""
    @functools.wraps(fn)
    def tick(*args, **kw):
        if server_away() or resting():
            return None
        return fn(*args, **kw)
    return tick


def quietly(where: str = "osvežavanje", default=None):
    """Decorator for a timer slot or a refresh method: a store error is only logged."""
    def deco(method):
        @functools.wraps(method)
        def wrapper(*args, **kw):
            try:
                return method(*args, **kw)
            except errors() as e:
                _log(e, f"baza nije dostupna ({where})")
                return default
        return wrapper
    return deco


class Debounce(QObject):
    """Calls fn once, DEBOUNCE_MS after the last of a burst of calls (key presses in a search field)."""

    def __init__(self, parent, fn, ms: int = DEBOUNCE_MS):
        super().__init__(parent)
        self.fn = fn
        self.timer = QTimer(self, singleShot=True, interval=ms)
        self.timer.timeout.connect(self._fire)

    def __call__(self, *_args) -> None:
        self.timer.start()

    def flush(self) -> None:
        """Run now if a call is waiting (Enter in the field, a test)."""
        if self.timer.isActive():
            self.timer.stop()
            self._fire()

    @property
    def pending(self) -> bool:
        return self.timer.isActive()

    def _fire(self) -> None:
        self.fn()


def on_typing(owner, edit, fn, ms: int = DEBOUNCE_MS) -> Debounce:
    """H1, SU1, TE1: a search field reads the database once, `ms` after the last key, instead of at every key.
    Enter reads at once. The Debounce is kept on the owner as `_typed` (tests call flush())."""
    deb = Debounce(owner, lambda: fn(), ms)
    edit.textChanged.connect(deb)
    if hasattr(edit, "returnPressed"):
        edit.returnPressed.connect(deb.flush)
    owner._typed = deb
    return deb


def settle(owner) -> None:
    """At the start of a read that a debounced field may also start: a waiting read is now this one."""
    deb = getattr(owner, "_typed", None)
    if deb is not None and deb.pending:
        deb.timer.stop()


NAMES_SECONDS = 60                # IW3: a window reads the users' display names at most this often


def user_names(window, seconds: float = NAMES_SECONDS) -> dict:
    """{username: display name}, read from the database at most once per `seconds` for one window (IW3: the four
    imaging windows read the whole users table at every key press). While the database is away the names read
    last are kept (empty before the first read)."""
    import time
    now = time.monotonic()
    cached = getattr(window, "_user_names", None)
    if cached is not None and now - cached[0] < seconds:
        return cached[1]
    try:
        names = {u.username: u.display for u in window.db.users.all()}
    except errors():
        return cached[1] if cached is not None else {}
    window._user_names = (now, names)
    return names


# ---------------------------------------------------------------- work off the window's thread
class _Relay(QObject):
    finished = Signal(object, bool, object)      # (token, ok, result or error text)

    def __init__(self):
        super().__init__()
        self.finished.connect(self._done)
        self.calls: dict = {}

    @Slot(object, bool, object)
    def _done(self, token, ok, value):
        cb = self.calls.pop(token, None)
        if cb is None:
            return
        done, failed = cb
        if ok:
            done(value)
        elif failed is not None:
            failed(value)


class _Job(QRunnable):
    def __init__(self, relay, token, fn, where):
        super().__init__()
        self.relay, self.token, self.fn, self.where = relay, token, fn, where

    def run(self):
        try:
            value = self.fn()
        except errors() as e:
            _log(e, f"baza nije dostupna ({self.where})")
            self._emit(False, AWAY)
            return
        except Exception:                      # noqa: BLE001 - a fault of the program: the hook logs and shows it
            errorhook.handle(*sys.exc_info(), where=self.where)
            self._emit(False, None)
            return
        self._emit(True, value)

    def _emit(self, ok, value):
        try:
            self.relay.finished.emit(self.token, ok, value)
        except RuntimeError:                   # the program is closing
            pass


_RELAY: dict = {}
_TOKENS = [0]
_LOCK = threading.Lock()


def _relay() -> _Relay:
    r = _RELAY.get("r")
    if r is None:
        r = _RELAY["r"] = _Relay()            # made in the window's thread (run() is called from there)
    return r


def pool() -> QThreadPool:
    return QThreadPool.globalInstance()


def run(fn, done, failed=None, where: str = "posao u pozadini") -> int:
    """Runs fn() in a worker thread; done(result) or failed(text or None) are called in the window's thread.
    `fn` must not touch widgets, and must open its own database connection when it reads the database (a
    connection belongs to the thread that made it). Returns a token (wait() in tests)."""
    relay = _relay()
    with _LOCK:
        _TOKENS[0] += 1
        token = _TOKENS[0]
    relay.calls[token] = (done, failed)
    pool().start(_Job(relay, token, fn, where))
    return token


def pending() -> int:
    """How many results of run() have not come back yet (tests)."""
    r = _RELAY.get("r")
    return len(r.calls) if r is not None else 0


def wait(ms: int = 5000) -> bool:
    """Tests: waits until every job of run() delivered its result. True when none is left."""
    from PySide6.QtCore import QCoreApplication, QDeadlineTimer
    deadline = QDeadlineTimer(ms)
    while pending() and not deadline.hasExpired():
        pool().waitForDone(20)
        QCoreApplication.processEvents()
    return not pending()
