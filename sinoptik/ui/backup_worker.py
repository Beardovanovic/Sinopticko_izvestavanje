"""The start-of-day backup in a worker thread (PR B of the speed review, 6 Dec 2026).

Before PR B the reporting window made the day's first backup on its own thread 1.5 s after it opened: on the
computer that holds the department database the window froze for the whole copy, and the one-step copy held the
database's read lock, so other computers' saves waited (and failed after 15 s on a big database). Now the copy runs
in BackupManager.start_background (own connection, copied in steps); the result comes back here on the window's
thread and is shown as before: a failure in the status bar for 8 seconds, then the backup label is brought up to
date.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal, Slot

from ..backup import BackupError

BUSY_TEXT = "Rezervna kopija se pravi u pozadini…"


class _Bridge(QObject):
    """Lives on the window's thread: the worker emits done, Qt delivers it here (queued) on the window's thread."""
    done = Signal(object)                    # backup record (dict) or the exception, from the worker thread

    def __init__(self, win):
        super().__init__()                   # no parent: it may outlive the window
        self.win = win
        self.done.connect(self._finished)

    @Slot(object)
    def _finished(self, result) -> None:
        if self in _bridges:
            _bridges.remove(self)
        self.deleteLater()
        win = self.win
        if not _valid(win):
            return
        if isinstance(result, Exception):
            win.statusBar().showMessage(str(result), 8000)
        win._update_backup_label()


_bridges: list[_Bridge] = []                 # kept alive until the worker answers


def _valid(win) -> bool:
    try:
        import shiboken6
        return shiboken6.isValid(win)
    except Exception:                        # noqa: BLE001
        return True


def run_auto(win) -> bool:
    """MainWindow.auto_backup: starts the day's backup in the background when this computer makes the copies and
    the last good one is older than 24 h. True when a copy was started."""
    b = win.backups
    if not (b.active and b.folder and b.needed()):
        win._update_backup_label()
        return False
    bridge = _Bridge(win)
    if not b.start_background("auto", on_done=bridge.done.emit):
        bridge.deleteLater()
        return False
    _bridges.append(bridge)
    win.backup_label.setText(BUSY_TEXT)
    return True


__all__ = ["run_auto", "BUSY_TEXT", "BackupError"]
