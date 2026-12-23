"""The shared base of the LI-RADS liver diagram and the O-RADS diagram (TH2 and THEME1, code review of v0.152.1).

LiverMap (ui/lirads_map.py) and OradsMap (ui/orads_map.py) were the same widget twice: numbered markers coloured by
the category group (the mk_* tokens of the badges), a click that places the selected observation or lesion, a click on
a marker that selects it, the „P” tag of a signed pathology case with its diagnosis line as the tooltip. What differs
is the drawing and how a point of it maps to a place (a Couinaud segment, a side); a subclass gives that.

The widget follows a change of look through its own bound slot (_retheme), so Qt drops the connection when the
widget is deleted: a closed window no longer raises „Internal C++ object already deleted” at the next change of look
(THEME1). Painted from theme tokens only, on screen only: the diagram is never printed.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QFont, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from . import theme


class MarkerMap(QWidget):
    """set_points(list of point dicts, selected n). placed(x, y, place): a click on the drawing in placing mode
    (drawing units); picked(n): a click on marker n (always, also on a signed report). A point is {n, <KEY>, pos or
    None, size, group, result}."""
    placed = Signal(float, float, str)
    picked = Signal(int)

    W, H = 440, 300                    # drawing units; the painter scales them to the widget
    MIN_SIZE = (260, 180)
    KEY = "seg"                        # the point's place key: the segment, the side …
    MAX_R = 16.0                       # the largest marker radius
    STEP = 22                          # how far apart unplaced markers of one place sit
    TIP_WORD = "Opservacija"
    MARKER_BOLD = True                 # the number in the marker in bold 9 pt (else the drawing's font)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.points: list[dict] = []
        self.selected: int | None = None
        self.placing = False
        self._k, self._ox, self._oy = 1.0, 0.0, 0.0
        self._hits: list[tuple[int, QPointF, float]] = []
        self.setMinimumSize(*self.MIN_SIZE)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        theme.notifier().changed.connect(self._retheme)      # THEME1: a bound slot, dropped with the widget

    def _retheme(self, _scheme: str = "") -> None:
        self.update()

    # ---------------------------------------------------------------- what a subclass gives
    def home(self, place: str) -> QPointF:
        """Where an unplaced marker of this place sits (drawing units)."""
        raise NotImplementedError

    def place_at(self, x: float, y: float) -> str | None:
        """The place a point of the drawing gives; None outside."""
        raise NotImplementedError

    def _drawing(self, p: QPainter) -> None:
        raise NotImplementedError

    # ---------------------------------------------------------------- state
    def set_points(self, points: list[dict], selected: int | None = None) -> None:
        self.points = [p for p in points if p]
        self.selected = selected
        self._layout()
        self.update()

    def set_placing(self, on: bool) -> None:
        self.placing = on
        self.setCursor(Qt.CrossCursor if on else Qt.ArrowCursor)
        self.update()

    # ---------------------------------------------------------------- geometry
    def _fit(self) -> None:
        self._k = min(self.width() / self.W, self.height() / self.H) or 1.0
        self._ox, self._oy = (self.width() - self.W * self._k) / 2, (self.height() - self.H * self._k) / 2

    def to_design(self, pos) -> tuple[float, float]:
        self._fit()
        return (pos.x() - self._ox) / self._k, (pos.y() - self._oy) / self._k

    def to_widget(self, x: float, y: float) -> QPointF:
        self._fit()
        return QPointF(self._ox + x * self._k, self._oy + y * self._k)

    def radius(self, p: dict) -> float:
        size = p.get("size") or 0
        return max(10.0, min(self.MAX_R, 8 + size / 8))

    def _layout(self) -> None:
        """Where each marker sits (drawing units): the clicked place, or the home of its place with a small step for
        each further point there, so markers do not cover each other."""
        self._hits = []
        seen: dict[str, int] = {}
        for p in self.points:
            if p.get("pos"):
                c = QPointF(*p["pos"])
            else:
                key = p[self.KEY]
                i = seen.get(key, 0)
                seen[key] = i + 1
                h = self.home(key)
                step = (0, self.STEP, -self.STEP)[i % 3]
                c = QPointF(h.x() + step, h.y() + (i // 3) * self.STEP)
            self._hits.append((p.get("n"), c, self.radius(p)))

    def marker_at(self, x: float, y: float) -> int | None:
        for n, c, r in reversed(self._hits):
            if (x - c.x()) ** 2 + (y - c.y()) ** 2 <= (r + 3) ** 2:
                return n
        return None

    # ---------------------------------------------------------------- events
    def tip_at(self, x: float, y: float) -> str:
        """The tooltip of the marker at (x, y) drawing units: the point and its pathology result, if any."""
        n = self.marker_at(x, y)
        if n is None:
            return ""
        pt = next((p for p in self.points if p.get("n") == n), {})
        return f"{self.TIP_WORD} {n}" + (f"\n{pt['result']}" if pt.get("result") else "")

    def event(self, e):
        if e.type() == QEvent.ToolTip:
            tip = self.tip_at(*self.to_design(e.pos()))
            if tip:
                QToolTip.showText(e.globalPos(), tip, self)
            else:
                QToolTip.hideText()
                e.ignore()
            return True
        return super().event(e)

    def mousePressEvent(self, e):
        x, y = self.to_design(e.position())
        n = self.marker_at(x, y)
        if n is not None:
            self.picked.emit(n)
            return
        place = self.place_at(x, y)
        if self.placing and place is not None:
            self.placed.emit(round(x, 1), round(y, 1), place)

    # ---------------------------------------------------------------- painting
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), theme.color("base"))
        self._fit()
        p.translate(self._ox, self._oy)
        p.scale(self._k, self._k)
        f = QFont()
        f.setPointSizeF(9)
        p.setFont(f)
        self._drawing(p)
        self._markers(p)
        p.end()

    def _markers(self, p: QPainter):
        self._layout()
        if self.MARKER_BOLD:
            f = QFont(p.font().family(), 9)
            f.setBold(True)
            p.setFont(f)
        for pt, (n, c, r) in zip(self.points, self._hits):
            color = theme.color(f"mk_{pt.get('group') or 'none'}")
            if n == self.selected:
                p.setPen(QPen(theme.color("map_select"), 3))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(c, r + 4, r + 4)
            p.setPen(QPen(theme.color("map_line"), 1))
            p.setBrush(QBrush(color))
            p.drawEllipse(c, r, r)
            p.setPen(theme.color("mk_text"))
            p.drawText(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), Qt.AlignCenter, str(n))
            if pt.get("result"):                                       # a signed pathology case
                tag = QRectF(c.x() + r * 0.55, c.y() - r - 6, 13, 13)
                p.setPen(QPen(theme.color("map_line"), 1))
                p.setBrush(QBrush(theme.color("base")))
                p.drawRoundedRect(tag, 3, 3)
                p.setPen(theme.color("accent"))
                p.drawText(tag, Qt.AlignCenter, "P")
