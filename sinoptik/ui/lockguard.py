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

The program as a whole (second code review of v0.157.0, fix group 6, third C: LK1, LK2, UR1):

- register(win, owner=None): every top-level window says which window owns it (the reporting window owns the
  Administrator's BI-RADS, Ginekologija, Nuklearna medicina windows and boards; the board owns „Spoljašnji
  materijal” and „Makroskopija”). owned(owner) lists them; close_owned(owner, mode) closes them (theirs first);
  lock_owned(owner) / unlock_owned(owner) keep them in place, unusable, while the owner is locked.
- program_state(): one answer to "is the program locked, closing or restarting" – QUIET_LOCK, QUIET_CLOSE,
  QUIET_RESTART or None. set_program_state(state) is called by the reporting window (closing) and the update
  watcher (restarting); a lock is read from the windows themselves.
- keep_or_refuse(win, mode, save): the one rule of a quiet close for a window with an unsaved draft – saved to the
  database, or else kept in the drafts file of this PC (offered back at the next sign-in); at a forced restart the
  window closes in any case, at a lock or a close it refuses only when the draft could be kept nowhere.
"""
from __future__ import annotations

import weakref

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication, QDialog

QUIET_LOCK = "lock"          # the parent is locking: save a draft quietly; if that fails, refuse to close
QUIET_RESTART = "restart"    # the parent restarts for a forced update: save a draft quietly, then close anyway
QUIET_CLOSE = "close"        # the program closes (its reporting window closed after its own questions)

_state: dict = {"program": None}
_owners: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()   # window -> (order, weak ref to its owner)
_order = [0]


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


# ---------------------------------------------------------------- the program as a whole (LK1, LK2, UR1)
def set_program_state(state: str | None) -> None:
    """QUIET_RESTART (a forced update started the new program), QUIET_CLOSE (the program is ending) or None."""
    _state["program"] = state


def program_state() -> str | None:
    """Is the program restarting, closing or locked: QUIET_RESTART, QUIET_CLOSE, QUIET_LOCK, or None while it works
    normally. A restart wins over a close, a close over a lock."""
    state = _state["program"]
    if state:
        return state
    return QUIET_LOCK if any_locked() else None


def register(win, owner=None) -> None:
    """The window `win` belongs to `owner` (None: a window of the program itself). Asked again it only updates the
    owner; a window that is gone drops out by itself."""
    if win is None or not _alive(win):
        return
    old = _owners.get(win)
    order = old[0] if old is not None else _order[0]
    if old is None:
        _order[0] += 1
    _owners[win] = (order, weakref.ref(owner) if owner is not None else None)


def owner_of(win):
    entry = _owners.get(win) if win is not None else None
    if entry is None or entry[1] is None:
        return None
    o = entry[1]()
    return o if o is not None and _alive(o) else None


def owned(owner) -> list:
    """The windows registered as owned by `owner`, in the order they were first registered, that still exist."""
    out = []
    for w, (order, ref) in list(_owners.items()):
        if ref is not None and ref() is owner and _alive(w):
            out.append((order, w))
    return [w for _, w in sorted(out, key=lambda x: x[0])]


def adopt(owner) -> list:
    """Registers as owned by `owner` every open top-level window whose Qt parent is `owner` (or a window it owns),
    so a window another part of the program opened with the owner as parent locks and closes with it too ("any
    other child window"). Modal dialogs are left alone: they end with their own exec(). Returns the owned windows."""
    app = QApplication.instance()
    if app is None or owner is None or not _alive(owner):
        return []
    for w in app.topLevelWidgets():
        if w is owner or not _alive(w) or w in _owners or w.isModal():
            continue
        p = w.parentWidget()
        while p is not None:
            if p is owner:
                register(w, owner)
                break
            p = p.parentWidget()
    return owned(owner)


def _owned_all(owner, seen=None) -> list:
    """Every window owned by `owner`, directly or through another owned window (each once)."""
    seen = set() if seen is None else seen
    out = []
    for w in owned(owner):
        if id(w) in seen:
            continue
        seen.add(id(w))
        out.extend(_owned_all(w, seen))
        out.append(w)
    return out


def quiet_mode(win) -> str | None:
    """How the window must close now: QUIET_LOCK, QUIET_RESTART, QUIET_CLOSE or None (normally, with its questions).
    Its own state first (closed quietly by its owner, locked itself, its update watcher restarting), then the
    program's (restarting, closing, locked), then that of the window that owns it."""
    mode = getattr(win, "_quiet_close", None)
    if mode:
        return mode
    if is_locked(win):
        return QUIET_LOCK
    watcher = getattr(win, "_update_watcher", None)
    if watcher is not None and getattr(watcher, "restarting", False):
        return QUIET_RESTART
    state = program_state()
    if state:
        return state
    owner, hops = owner_of(win), 0
    while owner is not None and hops < 8:
        mode = getattr(owner, "_quiet_close", None) or (QUIET_LOCK if is_locked(owner) else None)
        if mode:
            return mode
        owner, hops = owner_of(owner), hops + 1
    return None


def close_child(child, mode: str | None) -> bool:
    """Closes a child window; with a mode (the parent is locking, closing or restarting) without questions. True when
    it is closed (or was not open), False when it refused (an unsaved draft that could be kept nowhere). A window
    kept in place by a lock (suspend) is let go for this close and held again if it refuses."""
    if child is None or not _alive(child):
        return True
    try:
        if not child.isVisible():
            return True
        held = suspended(child)
        if held:
            resume(child)
        child._quiet_close = mode
        try:
            closed = child.close()
        finally:
            if _alive(child):
                child._quiet_close = None
        done = bool(closed) or not child.isVisible()
        if not done and held:
            suspend(child)
        return done
    except RuntimeError:          # deleted while closing (WA_DeleteOnClose)
        return True


def close_owned(owner, mode: str | None) -> bool:
    """Closes every window `owner` owns, the windows they own first, all with the same mode (quiet when there is
    one). True when all are closed; False at the first that refused (the rest stay open)."""
    adopt(owner)
    for w in _owned_all(owner):
        if not close_child(w, mode):
            return False
    return True


def lock_owned(owner) -> list:
    """The owner locks: every window it owns stays on the screen as it is, takes no input and cannot be closed by
    anyone at the PC (LK1, LK2). Returns the windows held, for unlock_owned."""
    held = []
    adopt(owner)
    for w in _owned_all(owner):
        if _alive(w) and w.isVisible() and not suspended(w):
            suspend(w)
            held.append(w)
    owner._lock_held = held
    return held


def unlock_owned(owner) -> None:
    """The owner was unlocked by its user: the windows it held work as before."""
    for w in getattr(owner, "_lock_held", None) or []:
        if _alive(w):
            resume(w)
    owner._lock_held = []


def keep_or_refuse(win, mode: str | None, save) -> bool:
    """A quiet close of a window with an unsaved draft: save() (to the database, no question) or else the draft is
    kept in this PC's drafts file and offered back at the next sign-in (update_ui.rescue). True: the window may close
    (its `dirty` is cleared when the draft went to the file). False only when the draft could be kept nowhere and the
    mode is not a forced restart – the window then stays with what was typed."""
    try:
        if save():
            return True
    except Exception:  # noqa: BLE001 - a failed save is a draft to keep, not a reason to stay open
        pass
    from . import update_ui
    kept = update_ui.rescue(win, last_resort=mode == QUIET_RESTART)
    if kept or mode == QUIET_RESTART:
        try:
            win.dirty = False
        except RuntimeError:
            pass
        return True
    return False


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
