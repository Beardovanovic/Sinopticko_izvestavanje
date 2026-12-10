"""The diagram of the O-RADS window (v0.140.0, plan step 7): the uterus with the right and left adnexa, front view,
painted from theme tokens (the technique of the thyroid diagram, thyroid_map.ThyroidMap).

Front view as the doctor faces the patient: the patient's right adnexa on the viewer's left (the same convention as
the breast and thyroid diagrams). A click places the selected lesion and sets its side: the right adnexal zone gives
„Desno”, the left one „Levo”, the middle (the uterus) „Središnje / nejasno”. A click on a marker selects that lesion.
Markers are numbered as the lesions and coloured by the category group (the mk_* tokens of the badges); the place
(lesion["pos"], drawing units) is kept in the report data for the screen only: it is never printed. The same diagram
serves the ultrasound and the MRI report.

v0.143.0: a lesion whose order to pathology has a signed case carries a small „P” tag at its marker; the tooltip of
the marker gives the case's diagnosis line (orads_orders.result_line, no interpretation).
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from .. import orads as O
from . import theme

W, H = 440, 330                        # drawing units; the painter scales them to the widget
MID_X = (160, 280)                     # the middle zone (the uterus) between the two adnexal zones
ZONES = {"R": QRectF(14, 62, 146, 206), "L": QRectF(280, 62, 146, 206)}     # the patient's right on the viewer's left
OVARY = {"R": QRectF(55, 136, 80, 50), "L": QRectF(305, 136, 80, 50)}
HOME = {"R": QPointF(95, 161), "L": QPointF(345, 161), "mid": QPointF(220, 150)}   # a lesion with a side, not placed
TOP, BOTTOM = 34, H - 30               # clicks above or below the drawing place nothing


def side_at(x: float, y: float) -> str | None:
    """The side a point of the drawing gives: R (patient's right, viewer's left), L, or mid; None outside."""
    if not (0 <= x <= W and TOP <= y <= BOTTOM):
        return None
    if x < MID_X[0]:
        return "R"
    if x > MID_X[1]:
        return "L"
    return "mid"


def lesion_point(report: dict, lesion: dict, result: str = "") -> dict | None:
    """A lesion as a marker: {n, side, pos or None, size, group, result}; None while it has no side. result: the
    pathology result line(s) of the lesion (v0.143.0), '' while no case is signed. The clicked place counts
    only while it still lies on the lesion's side (the side changed in the form moves the marker to that side)."""
    v = lesion.get("values") or {}
    side = v.get("side")
    if side not in HOME:
        return None
    pos = lesion.get("pos")
    try:
        x, y = float(pos[0]), float(pos[1])
        pos = (x, y) if side_at(x, y) == side else None
    except (TypeError, ValueError, IndexError):
        pos = None
    try:
        size = float(str(v.get("size_mm") or "").replace(",", "."))
    except ValueError:
        size = None
    return {"n": lesion.get("n"), "side": side, "pos": pos, "size": size,
            "group": O.group(O.final_category(lesion, report)), "result": result or ""}


class OradsMap(QWidget):
    """set_points(list of lesion_point dicts, selected n). placed(x, y, side): a click on the drawing in placing mode
    (drawing units); picked(n): a click on marker n (always, also on a signed report)."""
    placed = Signal(float, float, str)
    picked = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.points: list[dict] = []
        self.selected: int | None = None
        self.placing = False
        self._k, self._ox, self._oy = 1.0, 0.0, 0.0
        self._hits: list[tuple[int, QPointF, float]] = []
        self.setMinimumSize(260, 200)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        theme.notifier().changed.connect(lambda _s: self.update())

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
        self._k = min(self.width() / W, self.height() / H) or 1.0
        self._ox, self._oy = (self.width() - W * self._k) / 2, (self.height() - H * self._k) / 2

    def to_design(self, pos) -> tuple[float, float]:
        self._fit()
        return (pos.x() - self._ox) / self._k, (pos.y() - self._oy) / self._k

    def to_widget(self, x: float, y: float) -> QPointF:
        self._fit()
        return QPointF(self._ox + x * self._k, self._oy + y * self._k)

    @staticmethod
    def radius(p: dict) -> float:
        size = p.get("size") or 0
        return max(10.0, min(18.0, 8 + size / 8))

    def _layout(self) -> None:
        """Where each marker sits (drawing units): the clicked place, or the home of its side with a small step for
        each further lesion there, so markers of one side do not cover each other."""
        self._hits = []
        seen: dict[str, int] = {}
        for p in self.points:
            if p.get("pos"):
                c = QPointF(*p["pos"])
            else:
                i = seen.get(p["side"], 0)
                seen[p["side"]] = i + 1
                h = HOME[p["side"]]
                step = (0, 26, -26)[i % 3]
                c = QPointF(h.x() + step, h.y() + (i // 3) * 26)
            self._hits.append((p.get("n"), c, self.radius(p)))

    def marker_at(self, x: float, y: float) -> int | None:
        for n, c, r in reversed(self._hits):
            if (x - c.x()) ** 2 + (y - c.y()) ** 2 <= (r + 3) ** 2:
                return n
        return None

    # ---------------------------------------------------------------- events
    def tip_at(self, x: float, y: float) -> str:
        """The tooltip of the marker at (x, y) drawing units: the lesion and its pathology result, if any."""
        n = self.marker_at(x, y)
        if n is None:
            return ""
        pt = next((p for p in self.points if p.get("n") == n), {})
        return f"Promena {n}" + (f"\n{pt['result']}" if pt.get("result") else "")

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
        side = side_at(x, y)
        if self.placing and side is not None:
            self.placed.emit(round(x, 1), round(y, 1), side)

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

    def _drawing(self, p: QPainter):
        p.setPen(theme.color("muted"))
        p.drawText(QRectF(0, 6, MID_X[0] + 20, 20), Qt.AlignCenter, "Desno (pacijentkinja)")
        p.drawText(QRectF(MID_X[1] - 20, 6, W - MID_X[1] + 20, 20), Qt.AlignCenter, "Levo")
        p.setPen(QPen(theme.color("map_grid"), 1.0, Qt.DashLine))       # the adnexal zones a click gives a side in
        p.setBrush(Qt.NoBrush)
        for r in ZONES.values():
            p.drawRoundedRect(r, 18, 18)
        p.setPen(QPen(theme.color("map_line"), 2))                       # the tubes, from the cornua to the ovaries
        for sx, sign in ((168, -1), (272, 1)):
            t = QPainterPath(QPointF(sx, 100))
            t.cubicTo(QPointF(sx + sign * 40, 76), QPointF(sx + sign * 100, 74), QPointF(sx + sign * 118, 118))
            p.drawPath(t)
            end = QPointF(sx + sign * 118, 118)
            for dx, dy in ((-7, 9), (0, 11), (7, 9)):                    # fimbriae
                p.drawLine(end, QPointF(end.x() + dx, end.y() + dy))
        p.setPen(QPen(theme.color("map_grid"), 1.4))                     # the ovarian ligaments
        p.drawLine(QPointF(OVARY["R"].right(), OVARY["R"].center().y()), QPointF(172, 138))
        p.drawLine(QPointF(OVARY["L"].left(), OVARY["L"].center().y()), QPointF(268, 138))
        body = QPainterPath(QPointF(165, 105))                           # the uterus: fundus, body, cervix
        body.cubicTo(QPointF(165, 68), QPointF(275, 68), QPointF(275, 105))
        body.cubicTo(QPointF(275, 160), QPointF(250, 200), QPointF(245, 225))
        body.lineTo(QPointF(245, 272))
        body.quadTo(QPointF(220, 284), QPointF(195, 272))
        body.lineTo(QPointF(195, 225))
        body.cubicTo(QPointF(190, 200), QPointF(165, 160), QPointF(165, 105))
        p.setPen(QPen(theme.color("map_line"), 2))
        p.setBrush(QBrush(theme.color("map_skin")))
        p.drawPath(body)
        for r in OVARY.values():
            p.drawEllipse(r)
        cavity = QPainterPath(QPointF(192, 104))                         # the cavity and the cervical canal
        cavity.quadTo(QPointF(220, 112), QPointF(248, 104))
        cavity.quadTo(QPointF(232, 150), QPointF(220, 196))
        cavity.quadTo(QPointF(208, 150), QPointF(192, 104))
        p.setPen(QPen(theme.color("map_grid"), 1.2, Qt.DashLine))
        p.setBrush(Qt.NoBrush)
        p.drawPath(cavity)
        p.drawLine(QPointF(220, 200), QPointF(220, 268))
        p.setPen(theme.color("muted"))
        for side, r in OVARY.items():
            p.drawText(QRectF(r.left() - 10, r.bottom() + 4, r.width() + 20, 16), Qt.AlignHCenter, "jajnik")
        for side, r in ZONES.items():
            p.drawText(QRectF(r.left(), r.bottom() - 22, r.width(), 16), Qt.AlignHCenter,
                       "desne adnekse" if side == "R" else "leve adnekse")
        p.drawText(QRectF(160, 284, 120, 16), Qt.AlignHCenter, "materica")
        if self.placing:
            p.setPen(theme.color("accent"))
            p.drawText(QRectF(0, H - 24, W, 20), Qt.AlignCenter, "Kliknite na mesto izabrane promene")

    def _markers(self, p: QPainter):
        self._layout()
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
            if pt.get("result"):                                       # v0.143.0: a signed pathology case
                tag = QRectF(c.x() + r * 0.55, c.y() - r - 6, 13, 13)
                p.setPen(QPen(theme.color("map_line"), 1))
                p.setBrush(QBrush(theme.color("base")))
                p.drawRoundedRect(tag, 3, 3)
                p.setPen(theme.color("accent"))
                p.drawText(tag, Qt.AlignCenter, "P")
