"""What a locked window may still do, in one place (code review of v0.152.1, fix group 1, third C: LOCK1, HB1, B5).

Two kinds of lock exist in BRPIS. The reporting window and the RADS windows show the sign-in dialog over everything
and mark themselves `_locked`; the laboratory board, the reception of outside material and the Skener board stay
readable, show a banner and mark themselves `locked` (their buttons wait for a sign-in). Code that must obey "a
lock" asks this module, so that it knows both names:

- is_locked(win) / any_locked(): is this window, or any window of the program, locked now.
- guarded(slot, win): a slot that does nothing while the window (or the program) is locked – „Pomoć ▾” and the
  entries other features add to it, the toolbar actions of the board add-ons.
- close_child(child, mode): closes a child window of a window that is locking (or restarting for an update)
  without any question to whoever is at the PC: an unsaved draft is saved quietly first. If it cannot be saved,
  the child refuses to close and keeps the work; the caller then keeps the lock up (LOCK1).
- suspend(win) / resume(win): a window opened from a locked board stays on the screen with what was typed, but
  takes no input and cannot be closed (its closing question would be answered by somebody else) until the user
  who left signs in again (B5).
- force_reject(dialog): closes a modal dialog of a locked board without the "Save the changes?" question that the
  dialog's own reject() asks; nothing of it is written (B5).
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication, QDialog

QUIET_LOCK = "lock"          # the parent is locking: save a draft quietly; if that fails, refuse to close
QUIET_RESTART = "restart"    # the parent restarts for a forced update: save a draft quietly, then close anyway


def _alive(w) -> bool:
    try:
        w.objectName()
        return True
    except RuntimeError:          # its C++ object is gone
        return False


def is_locked(win) -> bool:
    """Whether the window is locked now: `_locked` (reporting window, RADS windows) or `locked` (laboratory board,
    reception of outside material, Skener board)."""
    if win is None or not _alive(win):
        return False
    return bool(getattr(win, "_locked", False) or getattr(win, "locked", False) is True)


def any_locked() -> bool:
    """Whether any open window of the program is locked now (one lock covers the PC: the program is one session).
    A window that was closed (hidden, not yet deleted) does not count."""
    app = QApplication.instance()
    if app is None:
        return False
    return any(is_locked(w) and w.isVisible() for w in app.topLevelWidgets())


def blocked(win=None) -> bool:
    """A user action must not run: the window or any window of the program is locked."""
    return is_locked(win) or any_locked()


def guarded(slot, win=None):
    """The slot, run only while neither the window nor the program is locked."""
    def run(*args, **kwargs):
        if blocked(win):
            return None
        return slot(*args, **kwargs)
    return run


def quiet_mode(win) -> str | None:
    """How the window must close now: QUIET_LOCK, QUIET_RESTART or None (normally, with its questions)."""
    mode = getattr(win, "_quiet_close", None)
    if mode:
        return mode
    if getattr(win, "_locked", False):
        return QUIET_LOCK
    watcher = getattr(win, "_update_watcher", None)
    if watcher is not None and getattr(watcher, "restarting", False):
        return QUIET_RESTART
    return None


def close_child(child, mode: str | None) -> bool:
    """Closes a child window; with a mode (the parent is locking or restarting) without questions. True when it is
    closed (or was not open), False when it refused (an unsaved draft that could not be saved quietly)."""
    if child is None or not _alive(child):
        return True
    try:
        if not child.isVisible():
            return True
        child._quiet_close = mode
        try:
            closed = child.close()
        finally:
            if _alive(child):
                child._quiet_close = None
        return bool(closed) or not child.isVisible()
    except RuntimeError:          # deleted while closing (WA_DeleteOnClose)
        return True


class _CloseBlocker(QObject):
    """Refuses every close of a suspended window (the window manager's ×, Alt+F4, a close() of another part)."""

    def eventFilter(self, obj, event):   # noqa: N802 - Qt's name
        if event.type() == QEvent.Close:
            event.ignore()
            return True
        return False


def suspend(win) -> None:
    """A window opened from a board that locked: kept as it is, takes no input and cannot be closed."""
    if win is None or not _alive(win) or getattr(win, "_lock_suspended", None) is not None:
        return
    blocker = _CloseBlocker(win)
    win.installEventFilter(blocker)
    win._lock_suspended = blocker
    win.setEnabled(False)


def resume(win) -> None:
    """The user who left signed in again: the window works as before."""
    if win is None or not _alive(win):
        return
    blocker = getattr(win, "_lock_suspended", None)
    if blocker is None:
        return
    win.removeEventFilter(blocker)
    blocker.deleteLater()
    win._lock_suspended = None
    win.setEnabled(True)


def suspended(win) -> bool:
    return win is not None and _alive(win) and getattr(win, "_lock_suspended", None) is not None


def force_reject(dialog) -> None:
    """Closes a dialog as Cancel without its own reject() (which may ask "Sačuvati izmene?" and save on Yes)."""
    if dialog is None or not _alive(dialog):
        return
    if isinstance(dialog, QDialog):
        QDialog.done(dialog, QDialog.Rejected)
    else:
        dialog.hide()
