"""The liver diagram of the LI-RADS window (v0.144.0, plan step 7): the Couinaud segments, front view, painted from
theme tokens (the technique of the O-RADS and thyroid diagrams).

Front view as the doctor faces the patient: the patient's right lobe on the viewer's left. A schematic drawing, our
own: the right, middle and left hepatic vein planes (the umbilical fissure for the left one) divide the liver from
left to right into the posterior right (VII above, VI below), the anterior right (VIII, V), the medial left (IVa,
IVb) and the lateral left sector (II, III); the portal plane divides upper from lower. Segment I (caudate) lies behind
and is drawn dashed near the hilum.

A click places the selected observation and sets its segment (a segment already ticked keeps the other ticked
segments, so an observation over several segments is only moved). A click on a marker selects that observation.
Markers are numbered as the observations and coloured by the category group (the mk_* tokens of the badges); the
place (obs["pos"], drawing units) is kept in the report data for the screen only: it is never printed. The same
diagram serves all three report kinds (CT/MR, ultrasound surveillance, treatment response).
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from .. import lirads as LR
from . import theme

W, H = 440, 300                       # drawing units; the painter scales them to the widget
PORTAL_Y = 140                        # the portal plane: upper segments above, lower below
LEFT_SPLIT_Y = 104                    # II above III in the lateral left sector
RHV = ((150, 20), (110, 290))         # vein planes as lines (top, bottom) in drawing units
MHV = ((205, 20), (199, 290))
FISSURE = ((277, 20), (293, 200))     # the umbilical fissure (falciform ligament)
CAUDATE = QRectF(208, 98, 48, 30)     # segment I, behind, drawn dashed
GALLBLADDER = QRectF(186, 200, 40, 22)
LABEL = {"I": (220, 113), "II": (310, 86), "III": (318, 124), "IVa": (230, 62), "IVb": (226, 152),
         "V": (150, 175), "VI": (78, 180), "VII": (72, 92), "VIII": (160, 66)}         # the segment names
HOME = {"I": (242, 113), "II": (350, 84), "III": (360, 122), "IVa": (262, 78), "IVb": (256, 164),
        "V": (172, 202), "VI": (96, 212), "VII": (112, 100), "VIII": (182, 102)}       # an unplaced marker, beside it


def outline() -> QPainterPath:
    """The liver outline: the dome of the right lobe, the tapering left lobe, the inferior edge with the notch of the
    gallbladder."""
    p = QPainterPath(QPointF(36, 118))
    p.cubicTo(QPointF(30, 70), QPointF(90, 40), QPointF(160, 38))
    p.cubicTo(QPointF(215, 36), QPointF(250, 44), QPointF(290, 56))
    p.cubicTo(QPointF(345, 70), QPointF(400, 84), QPointF(424, 104))
    p.cubicTo(QPointF(410, 120), QPointF(370, 140), QPointF(320, 156))
    p.cubicTo(QPointF(290, 166), QPointF(262, 176), QPointF(240, 190))
    p.cubicTo(QPointF(215, 204), QPointF(190, 232), QPointF(150, 252))
    p.cubicTo(QPointF(110, 270), QPointF(62, 262), QPointF(46, 228))
    p.cubicTo(QPointF(36, 200), QPointF(34, 160), QPointF(36, 118))
    p.closeSubpath()
    return p


_OUTLINE = outline()


def _x_on(line, y: float) -> float:
    (x1, y1), (x2, y2) = line
    return x1 + (x2 - x1) * (y - y1) / (y2 - y1)


def segment_at(x: float, y: float) -> str | None:
    """The Couinaud segment a point of the drawing lies in; None outside the liver."""
    if not _OUTLINE.contains(QPointF(x, y)):
        return None
    c = CAUDATE.center()
    if ((x - c.x()) / (CAUDATE.width() / 2)) ** 2 + ((y - c.y()) / (CAUDATE.height() / 2)) ** 2 <= 1:
        return "I"
    if x < _x_on(RHV, y):
        return "VII" if y < PORTAL_Y else "VI"
    if x < _x_on(MHV, y):
        return "VIII" if y < PORTAL_Y else "V"
    if x < _x_on(FISSURE, y):
        return "IVa" if y < PORTAL_Y else "IVb"
    return "II" if y < LEFT_SPLIT_Y else "III"


def obs_category(report: dict, ev: dict, n) -> str | None:
    """The category an observation's marker is coloured by: the final category (CT/MR, treatment response) or what
    the observation adds to the examination's category (ultrasound surveillance)."""
    if LR.kind_of(report) == LR.KIND_US:
        cw = (ev.get("obs") or {}).get(n)
        return cw[0] if cw else None
    e = ev.get(n)
    return e.get("final") if isinstance(e, dict) else None


def obs_point(report: dict, obs: dict, ev: dict, result: str = "") -> dict | None:
    """An observation as a marker: {n, seg, pos or None, size, group, result}; None while it has no segment. result:
    the pathology result line(s) of the observation (v0.145.0), '' while no case is signed. The clicked place counts
    only while it lies in one of the observation's segments (a segment changed in the form moves the marker)."""
    v = obs.get("values") or {}
    segs = [s for s in LR.as_list(v.get("segments")) if s in HOME]
    if not segs:
        return None
    pos = obs.get("pos")
    try:
        x, y = float(pos[0]), float(pos[1])
        pos = (x, y) if segment_at(x, y) in segs else None
    except (TypeError, ValueError, IndexError):
        pos = None
    size = LR.number(v.get("size_mm") or v.get("mass_mm"))
    return {"n": obs.get("n"), "seg": segs[0], "pos": pos, "size": size,
            "group": LR.group(obs_category(report, ev, obs.get("n"))), "result": result or ""}


class LiverMap(QWidget):
    """set_points(list of obs_point dicts, selected n). placed(x, y, segment): a click on the liver in placing mode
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
        self.setMinimumSize(260, 180)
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
        return max(10.0, min(16.0, 8 + size / 8))

    def _layout(self) -> None:
        """Where each marker sits (drawing units): the clicked place, or the home of its first segment with a small
        step for each further observation there, so markers do not cover each other."""
        self._hits = []
        seen: dict[str, int] = {}
        for p in self.points:
            if p.get("pos"):
                c = QPointF(*p["pos"])
            else:
                i = seen.get(p["seg"], 0)
                seen[p["seg"]] = i + 1
                x, y = HOME[p["seg"]]
                step = (0, 22, -22)[i % 3]
                c = QPointF(x + step, y + (i // 3) * 22)
            self._hits.append((p.get("n"), c, self.radius(p)))

    def marker_at(self, x: float, y: float) -> int | None:
        for n, c, r in reversed(self._hits):
            if (x - c.x()) ** 2 + (y - c.y()) ** 2 <= (r + 3) ** 2:
                return n
        return None

    # ---------------------------------------------------------------- events
    def tip_at(self, x: float, y: float) -> str:
        """The tooltip of the marker at (x, y) drawing units: the observation and its pathology result, if any."""
        n = self.marker_at(x, y)
        if n is None:
            return ""
        pt = next((p for p in self.points if p.get("n") == n), {})
        return f"Opservacija {n}" + (f"\n{pt['result']}" if pt.get("result") else "")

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
        seg = segment_at(x, y)
        if self.placing and seg is not None:
            self.placed.emit(round(x, 1), round(y, 1), seg)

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
        p.drawText(QRectF(0, 4, 200, 18), Qt.AlignCenter, "Desno (pacijent)")
        p.drawText(QRectF(W - 160, 4, 160, 18), Qt.AlignCenter, "Levo")
        liver = _OUTLINE
        p.setPen(QPen(theme.color("map_line"), 2))
        p.setBrush(QBrush(theme.color("map_skin")))
        p.drawPath(liver)
        p.setPen(QPen(theme.color("map_grid"), 1.2, Qt.DashLine))       # the gallbladder under the inferior edge
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(GALLBLADDER)
        p.save()
        p.setClipPath(liver)
        p.setPen(QPen(theme.color("map_grid"), 1.4))                     # the vein planes and the portal plane
        for (x1, y1), (x2, y2) in (RHV, MHV, FISSURE):
            p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
        p.drawLine(QPointF(0, PORTAL_Y), QPointF(_x_on(FISSURE, PORTAL_Y), PORTAL_Y))
        p.drawLine(QPointF(_x_on(FISSURE, LEFT_SPLIT_Y), LEFT_SPLIT_Y), QPointF(W, LEFT_SPLIT_Y))
        p.restore()
        p.setPen(QPen(theme.color("map_line"), 1.2, Qt.DashLine))       # segment I, behind
        p.drawEllipse(CAUDATE)
        p.setPen(theme.color("muted"))
        bold = QFont(p.font())
        bold.setBold(True)
        p.setFont(bold)
        for seg, (x, y) in LABEL.items():
            p.drawText(QRectF(x - 24, y - 9, 48, 18), Qt.AlignCenter, seg)
        p.setFont(QFont(p.font().family(), 8))
        p.drawText(QRectF(GALLBLADDER.right() + 6, GALLBLADDER.top() + 8, 90, 16), Qt.AlignLeft, "žučna kesa")
        p.drawText(QRectF(0, H - 40, W, 16), Qt.AlignCenter, "I – kaudatni režanj (iza, isprekidano)")
        if self.placing:
            p.setPen(theme.color("accent"))
            p.drawText(QRectF(0, H - 22, W, 18), Qt.AlignCenter, "Kliknite na mesto izabrane opservacije")

    def _markers(self, p: QPainter):
        self._layout()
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
            if pt.get("result"):                                       # v0.145.0: a signed pathology case
                tag = QRectF(c.x() + r * 0.55, c.y() - r - 6, 13, 13)
                p.setPen(QPen(theme.color("map_line"), 1))
                p.setBrush(QBrush(theme.color("base")))
                p.drawRoundedRect(tag, 3, 3)
                p.setPen(theme.color("accent"))
                p.drawText(tag, Qt.AlignCenter, "P")
