"""Backups in a worker thread: the start-of-day copy (PR B of the speed review, 6 Dec 2026) and, since group 7
(24 Dec 2026), "Napravi kopiju sada" too.

Before PR B the reporting window made the day's first backup on its own thread 1.5 s after it opened: on the
computer that holds the department database the window froze for the whole copy, and the one-step copy held the
database's read lock, so other computers' saves waited (and failed after 15 s on a big database). Now the copy runs
in BackupManager.start_background (own connection, copied in small steps); the result comes back here on the
window's thread.

Group 7 (coordinator's design): a daytime copy is best effort. One that could not be made (colleagues kept saving,
or a fault) is tried once more backup.RETRY_MINUTES later, at most backup.AUTO_TRIES times a day – never in a loop.
"Could not be made because work was in progress" is not an error while the last good copy is younger than 24 h; the
status line says it. When the Administrator must act (a real fault, or no good copy for 24 h) he gets one warning
per problem (BackupManager.warn_once). "Napravi kopiju sada" runs in the same worker with a progress display.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from ..backup import RETRY_MINUTES, BackupBusy, BackupError

BUSY_TEXT = "Rezervna kopija se pravi u pozadini…"
RETRY_MS = RETRY_MINUTES * 60_000


class _Bridge(QObject):
    """Lives on the window's thread: the worker emits, Qt delivers it here (queued) on the window's thread."""
    done = Signal(object)                    # backup record (dict) or the exception, from the worker thread
    step = Signal(str, int, int)             # progress: text, done, total

    def __init__(self, win, finished=None, progress=None):
        super().__init__()                   # no parent: it may outlive the window
        self.win, self._after, self._progress = win, finished, progress
        self.done.connect(self._finished)
        self.step.connect(self._step)

    @Slot(object)
    def _finished(self, result) -> None:
        if self in _bridges:
            _bridges.remove(self)
        self.deleteLater()
        if not _valid(self.win):
            return
        if self._after is not None:
            self._after(self.win, result)

    @Slot(str, int, int)
    def _step(self, text: str, done: int, total: int) -> None:
        if self._progress is not None and _valid(self.win):
            self._progress(self.win, text, done, total)


_bridges: list[_Bridge] = []                 # kept alive until the worker answers


def _valid(win) -> bool:
    try:
        import shiboken6
        return shiboken6.isValid(win)
    except Exception:                        # noqa: BLE001
        return True


def _is_admin(win) -> bool:
    user = getattr(win, "user", None)
    try:
        return user is not None and user.can("manage")
    except Exception:                        # noqa: BLE001
        return False


def warn_admin(win) -> str | None:
    """One warning per backup problem for the Administrator signed in on this window (BackupManager.warn_once)."""
    if not _is_admin(win):
        return None
    text = win.backups.warn_once()
    if text:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.warning(win, "Rezervne kopije",
                            f"{text}\n\nRad se nastavlja. Proverite Podešavanja → Rezervne kopije (kopija se može "
                            "napraviti i ručno, najbolje kada manje ljudi radi).")
    return text


def _auto_done(win, result) -> None:
    b = win.backups
    if isinstance(result, Exception):
        again = b.auto_allowed()
        if isinstance(result, BackupBusy):
            text = "Dnevna rezervna kopija nije napravljena jer se radi u bazi"
        else:
            text = str(result)
        win.statusBar().showMessage(text + (f" – ponovo za {RETRY_MINUTES} min." if again else "."), 8000)
        if again and isinstance(win, QObject):       # one more try later, never a loop (AUTO_TRIES a day)
            QTimer.singleShot(RETRY_MS, win, lambda: run_auto(win))
    win._update_backup_label()
    if isinstance(result, Exception) and not b.auto_allowed():
        warn_admin(win)


def run_auto(win) -> bool:
    """MainWindow.auto_backup: starts the day's backup in the background when this computer makes the copies, the
    last good one is older than 24 h and it was not tried AUTO_TRIES times today. True when a copy was started."""
    b = win.backups
    if not (b.active and b.folder and b.auto_allowed()):
        win._update_backup_label()
        if b.active:
            warn_admin(win)
        return False
    bridge = _Bridge(win, _auto_done)
    if not b.start_background("auto", on_done=bridge.done.emit):
        bridge.deleteLater()
        return False
    _bridges.append(bridge)
    win.backup_label.setText(BUSY_TEXT)
    return True


def run_manual(dialog, finished, progress) -> bool:
    """„Napravi kopiju sada” (group 7, F2): the same stepped copy in the worker thread, with progress, instead of a
    one-step copy on the window's thread. finished(dialog, result) and progress(dialog, text, done, total) are called on the
    window's thread. False when a copy is running already."""
    b = dialog.bm
    bridge = _Bridge(dialog, finished, progress)
    if not b.start_background("manual", on_done=bridge.done.emit, on_progress=bridge.step.emit):
        bridge.deleteLater()
        return False
    _bridges.append(bridge)
    return True


__all__ = ["run_auto", "run_manual", "warn_admin", "BUSY_TEXT", "RETRY_MS", "BackupError"]
