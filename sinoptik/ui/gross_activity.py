"""The case open at the grossing table (v0.63.0, point B of photo_assign).

On a PC whose workplace role is Makroskopija (sto za uzorkovanje), every case that is opened, or saved for the
first time, is written to the department database (photo_store.gross_activity) with when it was opened; it ends
when another case or a new blank case is opened, when the window closes, or 20 minutes after the last input on
the PC (keyboard or mouse anywhere on the computer, so photographing in the camera's own program counts too).
Any user counts (a pathologist grossing there as well). A PC without that role records nothing.
"""
from __future__ import annotations

import time

from PySide6.QtCore import QObject, QTimer

from .. import photo_store, workplace

CHECK_MS = 60_000


def system_idle_seconds() -> float | None:
    """Seconds since the last keyboard or mouse input anywhere on this Windows PC; None elsewhere."""
    try:
        import ctypes
        from ctypes import wintypes

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return None
        return max(0.0, (ctypes.windll.kernel32.GetTickCount() - info.dwTime) / 1000.0)
    except Exception:
        return None


class GrossActivity(QObject):
    def __init__(self, window, check_ms: int = CHECK_MS):
        super().__init__(window)
        self.window = window
        self.row_id: int | None = None
        self.case_number = ""
        self._written = 0.0
        self.timer = QTimer(self, interval=check_ms)
        self.timer.timeout.connect(self.tick)
        self.timer.start()

    @staticmethod
    def records() -> bool:
        return workplace.current_role() == workplace.GROSSING

    def _conn(self):
        return self.window.db.conn

    def case_shown(self, case_number: str | None) -> None:
        """The window shows this case now ('' or None: a new blank case)."""
        number = (case_number or "").strip()
        if number == self.case_number and self.row_id is not None:
            return
        self.stop()
        if not number or not self.records():
            return
        user = getattr(self.window, "user", None)
        try:
            self.row_id = photo_store.start(self._conn(), self.window.db.host, number,
                                            user.username if user is not None else None)
        except Exception:                      # the network went away: photos still have their other evidence
            self.row_id = None
        self.case_number = number if self.row_id is not None else ""
        self._written = time.time()

    def last_input(self) -> float:
        own = getattr(self.window, "last_activity", None)
        t = own.timestamp() if own is not None else 0.0
        idle = system_idle_seconds()
        if idle is not None:
            t = max(t, time.time() - idle)
        return t

    def tick(self) -> None:
        if self.row_id is None:
            return
        t = self.last_input()
        if t - self._written >= photo_store.SEEN_EVERY:
            try:
                photo_store.seen(self._conn(), self.row_id, t)
                self._written = t
            except Exception:
                pass

    def stop(self) -> None:
        if self.row_id is None:
            return
        try:
            photo_store.seen(self._conn(), self.row_id, self.last_input())
            photo_store.end(self._conn(), self.row_id)
        except Exception:
            pass
        self.row_id, self.case_number = None, ""
