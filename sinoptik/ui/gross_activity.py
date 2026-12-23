"""The case open at the grossing table (v0.63.0, point B of photo_assign).

On a PC whose workplace role is Makroskopija (sto za uzorkovanje), every case that is opened, or saved for the
first time, is written to the department database (photo_store.gross_activity) with when it was opened; it ends
when another case or a new blank case is opened, when the window closes, or 20 minutes after the last input on
the PC (keyboard or mouse anywhere on the computer, so photographing in the camera's own program counts too).
Any user counts (a pathologist grossing there as well). A PC without that role records nothing.

Range PR 4: in a range case (11123-11128/26) every number has its own Makroskopski opis box. The box last worked
in (the keyboard focus entering one of its fields) is the number at the table: a new stretch of activity starts
with that number, so the photos taken meanwhile go to that number only, not to the whole range. Before any box is
used they go to every number, as before.
"""
from __future__ import annotations

import time

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QApplication

from .. import gross, photo_store, workplace
from . import dbguard

CHECK_MS = 60_000


TICK_WRAP = 0x1_0000_0000                    # GetTickCount and LASTINPUTINFO.dwTime are 32-bit, unsigned (ms)


def idle_ms(tick: int, last_input: int) -> int:
    """GA1 (v0.154.0): milliseconds from the last input to now, both as 32-bit millisecond counters since Windows
    started. They wrap after 49.7 days, and Windows „fast startup” keeps them across Shut down, so weeks of uptime
    are normal: the difference is taken modulo 2**32 (it was negative from 24.9 days of uptime on, read as
    „0 seconds idle”, and the 20-minute end of an open case never came)."""
    return (int(tick) - int(last_input)) % TICK_WRAP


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
        tick = ctypes.windll.kernel32.GetTickCount
        tick.restype = wintypes.DWORD              # GA1: ctypes' default return type is a signed int
        tick.argtypes = []
        return idle_ms(tick(), info.dwTime) / 1000.0
    except Exception:
        return None


class GrossActivity(QObject):
    def __init__(self, window, check_ms: int = CHECK_MS):
        super().__init__(window)
        self.window = window
        self.row_id: int | None = None
        self.case_number = ""
        self.num = ""                           # range PR 4: the number of the range whose box is in use
        self._written = 0.0
        self.timer = QTimer(self, interval=check_ms)
        self.timer.timeout.connect(dbguard.unless_away(self.tick))     # H1S: not while the server is away
        self.timer.start()
        app = QApplication.instance()
        if app is not None:
            app.focusChanged.connect(self._focus)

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
        self.num = ""
        self._written = time.time()

    def box_used(self, num: str) -> None:
        """The box of this number of the open range case is in use now: from now on the photos go to it."""
        if self.row_id is None or not num or num == self.num:
            return
        user = getattr(self.window, "user", None)
        try:
            row = photo_store.start(self._conn(), self.window.db.host, self.case_number,
                                    user.username if user is not None else None, num=num)
        except Exception:                      # the network went away: the stretch of the whole case goes on
            return
        if row is not None:
            self.row_id, self.num = row, num
            self._written = time.time()

    def box_of(self, widget) -> str:
        """The number of the range whose Makroskopski opis box holds this widget; "" for anything else (a field
        written once for the whole range, another section, another window)."""
        from .form import ItemWidget
        form = getattr(self.window, "form", None)
        protocol = getattr(form, "protocol", None)
        if widget is None or protocol is None or not self.case_number:
            return ""
        w = widget
        while w is not None and not isinstance(w, ItemWidget):
            w = w.parentWidget()
        if w is None or not form.isAncestorOf(w):
            return ""
        item_id, pos = gross.split_box_key(w.key)
        if item_id not in gross.part_ids(protocol):
            return ""
        numbers = gross.range_numbers(protocol, self.case_number)
        return numbers[pos - 1] if pos <= len(numbers) else ""

    def _focus(self, _old, new) -> None:
        if self.row_id is None:
            return
        try:
            num = self.box_of(new)
        except RuntimeError:                   # a widget already deleted
            return
        if num:
            self.box_used(num)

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
        self.row_id, self.case_number, self.num = None, "", ""
