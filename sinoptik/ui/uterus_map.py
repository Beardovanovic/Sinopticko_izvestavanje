"""The uterus and adnexa diagram of the Ginekologija window (v0.151.0): a stylised coronal (front) view painted from
theme tokens, our own drawing (the technique of the O-RADS and liver diagrams, orads_map.py and lirads_map.py).

Front view as the doctor faces the patient: the patient's right on the viewer's left, marked „D”, the left „L” (the
same convention as the breast, thyroid, O-RADS and liver diagrams). Drawn: the uterus with the fundus (above the line
between the cornua), the corpus and the cervix (below the isthmus) with the cavity and the canal dashed, the upper
vagina, both tubes with the fimbriae, both ovaries with their ligaments, the adnexal area beside each ovary (dashed)
and the pouch of Douglas below (dashed, it lies behind the cervix and the upper vagina).

A marker is a dict {id, site, x, y, lesion_no} with x and y as fractions 0..1 of the drawing and site one of SITES,
worked out from where the click lands (site_at). Optional keys: group (benign / probably / suspicious / malignant /
known / none: the mk_* colour of the O-RADS badges; without it grey) and signed (true: a small „P” tag, a pathology
case of this lesion is signed, as on the O-RADS diagram).

Mouse and keys: a click on an empty place of a site places a new numbered marker (markerPlaced) and selects it; a click
on a marker selects it (markerSelected); a drag moves it and its site follows the place (markerMoved when let go);
Delete removes the selected one (markerRemoved). Read only: a click still selects, nothing is placed, moved or removed.

render(painter, rect, markers, printing=False) draws the same picture without a widget; printing=True puts it on
paper in the light look on white, without the selection (what is printed is never themed). site_label(site) gives
the Serbian name, site_side(site) the side as the O-RADS form keeps it (R / L / mid); from_orads_position(x, y) ->
(site, fx, fy) puts a place of the O-RADS diagram (its drawing units) on this drawing, so that older reports can be
shown here, and to_orads_position(site, fx, fy) -> (x, y) the other way, so that a marker placed here also shows on
the O-RADS diagram of the imaging window.
"""
from __future__ import annotations

import uuid

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from . import theme

W, H = 440, 380                         # drawing units; the painter scales them to the widget or the paper
SITES = ("uterus_fundus", "uterus_corpus", "cervix", "tube_r", "tube_l", "ovary_r", "ovary_l",
         "adnexa_r", "adnexa_l", "cul_de_sac")
LABELS = {
    "uterus_fundus": "Dno materice", "uterus_corpus": "Telo materice", "cervix": "Grlić materice",
    "tube_r": "Desni jajovod", "tube_l": "Levi jajovod", "ovary_r": "Desni jajnik", "ovary_l": "Levi jajnik",
    "adnexa_r": "Desne adnekse", "adnexa_l": "Leve adnekse", "cul_de_sac": "Duglasov prostor",
}
GROUPS = ("benign", "probably", "suspicious", "malignant", "known", "none")
R_MARK = 11.0                           # marker radius, drawing units
FUNDUS_Y = 104                          # the line between the cornua: the fundus above it
ISTHMUS_Y = 208                         # the isthmus: the cervix below it
CORNU = {"R": QPointF(170, 104), "L": QPointF(270, 104)}
OVARY = {"R": QRectF(52, 148, 76, 46), "L": QRectF(312, 148, 76, 46)}
ZONES = {"R": QRectF(12, 60, 154, 196), "L": QRectF(274, 60, 154, 196)}   # the adnexal areas, dashed
POUCH = QRectF(118, 262, 204, 76)       # the pouch of Douglas, behind the cervix and the upper vagina
TOP, BOTTOM = 36, H - 20                # a click above or below the drawing places nothing
TUBE_TOL = 9.0                          # how near the tube line a click counts as the tube
SITE_HOME = {                           # the middle of each site (drawing units): where a marker without a place goes
    "uterus_fundus": (220, 86), "uterus_corpus": (220, 150), "cervix": (220, 238),
    "tube_r": (98, 80), "tube_l": (342, 80), "ovary_r": (90, 171), "ovary_l": (350, 171),
    "adnexa_r": (60, 222), "adnexa_l": (380, 222), "cul_de_sac": (290, 300),
}


def site_label(site: str) -> str:
    """The Serbian name of a site ('' for an unknown one)."""
    return LABELS.get(site, "")


def site_side(site: str) -> str | None:
    """The side of a site as the O-RADS form keeps it: R (patient's right), L, or mid (the uterus, the cervix and the
    pouch of Douglas, „Središnje / nejasno”); None for an unknown site. Matches orads_map.side_at."""
    if site not in LABELS:
        return None
    return "R" if site.endswith("_r") else "L" if site.endswith("_l") else "mid"


def site_home(site: str) -> tuple[float, float] | None:
    """The middle of a site as fractions (x, y) of the drawing; None for an unknown site."""
    if site not in SITE_HOME:
        return None
    x, y = SITE_HOME[site]
    return x / W, y / H


# ------------------------------------------------------------------------------------------------ geometry
def _mirror(pt: QPointF) -> QPointF:
    return QPointF(W - pt.x(), pt.y())


def uterus_path() -> QPainterPath:
    """The outline of the uterus: the fundus dome between the cornua, the corpus narrowing to the isthmus, the
    cervix with its rounded external end."""
    p = QPainterPath(CORNU["R"])
    p.cubicTo(QPointF(168, 52), QPointF(272, 52), CORNU["L"])
    p.cubicTo(QPointF(270, 150), QPointF(250, 188), QPointF(246, ISTHMUS_Y))
    p.lineTo(QPointF(244, 262))
    p.quadTo(QPointF(220, 274), QPointF(196, 262))
    p.lineTo(QPointF(194, ISTHMUS_Y))
    p.cubicTo(QPointF(190, 188), QPointF(170, 150), CORNU["R"])
    p.closeSubpath()
    return p


def tube_path(side: str) -> QPainterPath:
    """The tube from the cornu, arching over the ovary, to the fimbrial end beside it."""
    a, b, c, d = CORNU["R"], QPointF(130, 70), QPointF(62, 70), QPointF(48, 130)
    if side == "L":
        a, b, c, d = CORNU["L"], _mirror(b), _mirror(c), _mirror(d)
    p = QPainterPath(a)
    p.cubicTo(b, c, d)
    return p


def pouch_path() -> QPainterPath:
    p = QPainterPath()
    p.addRoundedRect(POUCH, 34, 34)
    return p


_UTERUS = uterus_path()
_TUBES = {s: tube_path(s) for s in ("R", "L")}
_TUBE_PTS = {s: [_TUBES[s].pointAtPercent(i / 60) for i in range(61)] for s in ("R", "L")}
_POUCH = pouch_path()


def _ellipse_has(r: QRectF, x: float, y: float) -> bool:
    c = r.center()
    return ((x - c.x()) / (r.width() / 2)) ** 2 + ((y - c.y()) / (r.height() / 2)) ** 2 <= 1.0


def _near_tube(side: str, x: float, y: float) -> bool:
    return any((x - q.x()) ** 2 + (y - q.y()) ** 2 <= TUBE_TOL ** 2 for q in _TUBE_PTS[side])


def site_at(x: float, y: float) -> str | None:
    """The site a point of the drawing (drawing units) lies on; None where nothing is (above the drawing, between
    the zones, on the lower vagina below the pouch). Ovaries and tubes come before the adnexal area around them, the
    uterus before the pouch of Douglas behind it."""
    if not (0 <= x <= W and TOP <= y <= BOTTOM):
        return None
    pt = QPointF(x, y)
    for s in ("R", "L"):
        if _ellipse_has(OVARY[s], x, y):
            return f"ovary_{s.lower()}"
    for s in ("R", "L"):
        if _near_tube(s, x, y):
            return f"tube_{s.lower()}"
    if _UTERUS.contains(pt):
        return "uterus_fundus" if y < FUNDUS_Y else "cervix" if y > ISTHMUS_Y else "uterus_corpus"
    if _POUCH.contains(pt):
        return "cul_de_sac"
    for s in ("R", "L"):
        if ZONES[s].contains(pt):
            return f"adnexa_{s.lower()}"
    return None


def site_at_fraction(fx: float, fy: float) -> str | None:
    return site_at(fx * W, fy * H)


# the O-RADS diagram (orads_map.py, 440 x 330 units) has the same width and the same columns; its heights are put on
# this drawing piece by piece: the fundus top, the ovaries' middle, the cervix end, the bottom.
_ORADS_H = 330
_ORADS_Y = ((0, 0), (72, 66), (161, 171), (272, 266), (_ORADS_H, H - 30))
_ORADS_MID = (160, 280)                 # orads_map.MID_X: left of it R, right of it L
_ORADS_TOP, _ORADS_BOTTOM = 34, _ORADS_H - 30


def _piecewise(v: float, pairs, src: int) -> float:
    dst = 1 - src
    lo, hi = pairs[0][src], pairs[-1][src]
    v = min(max(v, lo), hi)
    for a, b in zip(pairs, pairs[1:]):
        if a[src] <= v <= b[src]:
            return a[dst] + (b[dst] - a[dst]) * (v - a[src]) / ((b[src] - a[src]) or 1)
    return pairs[-1][dst]


def from_orads_position(x: float, y: float) -> tuple[str, float, float]:
    """A place of the O-RADS diagram (orads_map.py drawing units) on this drawing: (site, fx, fy). Where the place
    lands on no site here, the site follows the O-RADS side (R → right adnexa, L → left adnexa, mid → corpus) and
    the marker goes to the middle of that site."""
    x = min(max(float(x), 0.0), float(W))
    ny = _piecewise(float(y), _ORADS_Y, 0)
    site = site_at(x, ny)
    if site is None:
        side = "R" if x < _ORADS_MID[0] else "L" if x > _ORADS_MID[1] else "mid"
        site = {"R": "adnexa_r", "L": "adnexa_l", "mid": "uterus_corpus"}[side]
        x, ny = SITE_HOME[site]
    return site, round(x / W, 4), round(ny / H, 4)


def to_orads_position(site: str, fx: float, fy: float) -> tuple[float, float]:
    """The place of a marker of this drawing on the O-RADS diagram (its drawing units), always inside the zone of
    the site's side there (orads_map.side_at gives site_side(site)), so the O-RADS diagram keeps it."""
    side = site_side(site) or "mid"
    try:
        x, y = float(fx) * W, float(fy) * H
    except (TypeError, ValueError):
        x, y = SITE_HOME.get(site, (W / 2, H / 2))
    oy = _piecewise(y, _ORADS_Y, 1)
    if side == "R":
        x = min(max(x, 1.0), _ORADS_MID[0] - 1.0)
    elif side == "L":
        x = min(max(x, _ORADS_MID[1] + 1.0), W - 1.0)
    else:
        x = min(max(x, _ORADS_MID[0] + 1.0), _ORADS_MID[1] - 1.0)
    oy = min(max(oy, _ORADS_TOP + 1.0), _ORADS_BOTTOM - 1.0)
    return round(x, 1), round(oy, 1)


# ------------------------------------------------------------------------------------------------ painting
def _palette(printing: bool):
    """The colour of a token: the light look on paper (never themed), the look on screen otherwise."""
    if printing:
        light = theme.TOKENS[theme.LIGHT]
        return lambda t: QColor(light[t])
    return theme.color


def _font(px: float, bold: bool = False) -> QFont:
    """A font sized in drawing units, so that the text keeps its size to the drawing on screen and on paper."""
    f = QFont()
    f.setPixelSize(max(1, round(px)))
    f.setBold(bold)
    return f


def _marker_xy(m: dict) -> QPointF:
    try:
        fx, fy = float(m.get("x")), float(m.get("y"))
    except (TypeError, ValueError):
        fx, fy = site_home(m.get("site")) or (0.5, 0.5)
    return QPointF(min(max(fx, 0.0), 1.0) * W, min(max(fy, 0.0), 1.0) * H)


def _draw_drawing(p: QPainter, c, hint: str = "") -> None:
    line, grid, skin, muted = c("map_line"), c("map_grid"), c("map_skin"), c("muted")
    p.setFont(_font(22, bold=True))                                   # D and L: the patient's sides
    p.setPen(c("text"))
    p.drawText(QRectF(8, 4, 40, 30), Qt.AlignCenter, "D")
    p.drawText(QRectF(W - 48, 4, 40, 30), Qt.AlignCenter, "L")
    p.setFont(_font(11))
    p.setPen(QPen(grid, 1.0, Qt.DashLine))                            # the adnexal areas and the pouch of Douglas
    p.setBrush(Qt.NoBrush)
    for r in ZONES.values():
        p.drawRoundedRect(r, 18, 18)
    p.drawPath(_POUCH)
    vagina = QPainterPath(QPointF(186, 236))                          # the upper vagina around the cervix
    vagina.lineTo(QPointF(192, 352))
    vagina.lineTo(QPointF(248, 352))
    vagina.lineTo(QPointF(254, 236))
    vagina.quadTo(QPointF(220, 222), QPointF(186, 236))
    p.setPen(QPen(line, 1.6))
    p.setBrush(QBrush(skin))
    p.drawPath(vagina)
    p.setPen(QPen(line, 2))                                           # the tubes and their fimbriae
    p.setBrush(Qt.NoBrush)
    for s in ("R", "L"):
        p.drawPath(_TUBES[s])
        end = _TUBES[s].pointAtPercent(1.0)
        for dx, dy in ((-7, 9), (0, 11), (7, 9)):
            p.drawLine(end, QPointF(end.x() + dx, end.y() + dy))
    p.setPen(QPen(grid, 1.4))                                         # the ovarian ligaments
    p.drawLine(QPointF(OVARY["R"].right(), OVARY["R"].center().y()), QPointF(178, 150))
    p.drawLine(QPointF(OVARY["L"].left(), OVARY["L"].center().y()), QPointF(262, 150))
    p.setPen(QPen(line, 2))                                           # the uterus and the ovaries
    p.setBrush(QBrush(skin))
    p.drawPath(_UTERUS)
    for r in OVARY.values():
        p.drawEllipse(r)
    cavity = QPainterPath(QPointF(192, 106))                          # the cavity and the cervical canal, dashed
    cavity.quadTo(QPointF(220, 114), QPointF(248, 106))
    cavity.quadTo(QPointF(232, 156), QPointF(220, 204))
    cavity.quadTo(QPointF(208, 156), QPointF(192, 106))
    p.setPen(QPen(grid, 1.2, Qt.DashLine))
    p.setBrush(Qt.NoBrush)
    p.drawPath(cavity)
    p.drawLine(QPointF(220, 206), QPointF(220, 264))
    p.setPen(QPen(grid, 1.0, Qt.DotLine))                             # the borders of the three uterine parts
    p.drawLine(CORNU["R"], CORNU["L"])
    p.drawLine(QPointF(196, ISTHMUS_Y), QPointF(244, ISTHMUS_Y))
    p.setPen(muted)                                                   # the names
    p.drawText(QRectF(176, 66, 88, 16), Qt.AlignHCenter, "dno")
    p.drawText(QRectF(118, 186, 52, 16), Qt.AlignRight, "telo")
    p.drawText(QRectF(150, 220, 42, 16), Qt.AlignRight, "grlić")
    p.drawText(QRectF(258, 318, 70, 16), Qt.AlignLeft, "vagina")
    p.drawText(QRectF(122, 282, 64, 34), Qt.AlignCenter, "Duglasov\nprostor")
    for s, r in OVARY.items():
        p.drawText(QRectF(r.left() - 10, r.bottom() + 3, r.width() + 20, 16), Qt.AlignHCenter, "jajnik")
    p.drawText(QRectF(62, 44, 80, 16), Qt.AlignHCenter, "jajovod")
    p.drawText(QRectF(W - 142, 44, 80, 16), Qt.AlignHCenter, "jajovod")
    for s, r in ZONES.items():
        p.drawText(QRectF(r.left(), r.bottom() - 20, r.width(), 16), Qt.AlignHCenter,
                   "desne adnekse" if s == "R" else "leve adnekse")
    if hint:
        p.setPen(c("accent"))
        p.drawText(QRectF(0, H - 18, W, 16), Qt.AlignCenter, hint)


def _draw_markers(p: QPainter, c, markers: list[dict], selected: str | None = None) -> None:
    p.setFont(_font(12, bold=True))
    for m in markers:
        pt = _marker_xy(m)
        group = m.get("group") if m.get("group") in GROUPS else "none"
        if selected is not None and m.get("id") == selected:
            p.setPen(QPen(c("map_select"), 3))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(pt, R_MARK + 4, R_MARK + 4)
        p.setPen(QPen(c("map_line"), 1))
        p.setBrush(QBrush(c(f"mk_{group}")))
        p.drawEllipse(pt, R_MARK, R_MARK)
        p.setPen(c("mk_text"))
        p.drawText(QRectF(pt.x() - R_MARK, pt.y() - R_MARK, 2 * R_MARK, 2 * R_MARK), Qt.AlignCenter,
                   str(m.get("lesion_no") if m.get("lesion_no") is not None else ""))
        if m.get("signed"):                                           # a signed pathology case of this lesion
            tag = QRectF(pt.x() + R_MARK * 0.55, pt.y() - R_MARK - 6, 13, 13)
            p.setPen(QPen(c("map_line"), 1))
            p.setBrush(QBrush(c("base")))
            p.drawRoundedRect(tag, 3, 3)
            p.setPen(c("accent"))
            p.setFont(_font(10, bold=True))
            p.drawText(tag, Qt.AlignCenter, "P")
            p.setFont(_font(12, bold=True))


def _fit(rect: QRectF) -> tuple[float, float, float]:
    k = min(rect.width() / W, rect.height() / H) or 1.0
    return k, rect.left() + (rect.width() - W * k) / 2, rect.top() + (rect.height() - H * k) / 2


def render(painter: QPainter, rect, markers: list[dict], printing: bool = False, *, selected: str | None = None,
           hint: str = "") -> None:
    """Draw the diagram with its markers into rect (any painter: a widget, an image, a printer), keeping the
    proportions and centred. printing=True: the light look on white whatever the look on screen, no selection ring
    and no hint (what is printed is never themed); printing=False: the look on screen on the base colour."""
    rect = QRectF(rect)
    c = _palette(printing)
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    if printing:
        painter.fillRect(rect, QColor(255, 255, 255))  # paper
        selected, hint = None, ""
    else:
        painter.fillRect(rect, c("base"))
    k, ox, oy = _fit(rect)
    painter.translate(ox, oy)
    painter.scale(k, k)
    _draw_drawing(painter, c, hint)
    _draw_markers(painter, c, [m for m in markers or [] if isinstance(m, dict)], selected)
    painter.restore()


# ------------------------------------------------------------------------------------------------ the widget
class UterusMap(QWidget):
    """The diagram on screen. set_markers / markers / set_read_only; markerPlaced(dict), markerSelected(id),
    markerMoved(dict) and markerRemoved(id); changed() after any of them that alters the markers."""
    markerPlaced = Signal(dict)
    markerSelected = Signal(str)
    markerMoved = Signal(dict)
    markerRemoved = Signal(str)
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._markers: list[dict] = []
        self._selected: str | None = None
        self._read_only = False
        self._drag: str | None = None
        self._dragged = False
        self.setMinimumSize(260, 225)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.CrossCursor)
        theme.notifier().changed.connect(self._retheme)      # THEME1: a bound slot, dropped with the widget

    def _retheme(self, _scheme: str = "") -> None:
        self.update()

    # ---------------------------------------------------------------- the interface
    def set_markers(self, markers: list[dict]) -> None:
        self._markers = [dict(m) for m in markers or [] if isinstance(m, dict)]
        for m in self._markers:
            m["id"] = str(m.get("id") or uuid.uuid4().hex[:8])
        if self._selected not in {m["id"] for m in self._markers}:
            self._selected = None
        self.update()

    def markers(self) -> list[dict]:
        return [dict(m) for m in self._markers]

    def set_read_only(self, on: bool) -> None:
        self._read_only = bool(on)
        self._drag = None
        self.setCursor(Qt.ArrowCursor if self._read_only else Qt.CrossCursor)
        self.update()

    def read_only(self) -> bool:
        return self._read_only

    def selected(self) -> str | None:
        return self._selected

    def set_selected(self, marker_id: str | None) -> None:
        """Select a marker from outside (no signal), e.g. when the lesion is chosen in the form."""
        self._selected = marker_id if marker_id in {m["id"] for m in self._markers} else None
        self.update()

    def next_lesion_no(self) -> int:
        nums = [m.get("lesion_no") for m in self._markers if isinstance(m.get("lesion_no"), int)]
        return max(nums, default=0) + 1

    # ---------------------------------------------------------------- geometry
    def to_design(self, pos) -> tuple[float, float]:
        k, ox, oy = _fit(QRectF(self.rect()))
        return (pos.x() - ox) / k, (pos.y() - oy) / k

    def to_widget(self, x: float, y: float) -> QPointF:
        k, ox, oy = _fit(QRectF(self.rect()))
        return QPointF(ox + x * k, oy + y * k)

    def marker_at(self, x: float, y: float) -> str | None:
        """The id of the marker at a point (drawing units), the one drawn last on top."""
        for m in reversed(self._markers):
            c = _marker_xy(m)
            if (x - c.x()) ** 2 + (y - c.y()) ** 2 <= (R_MARK + 3) ** 2:
                return m["id"]
        return None

    def _find(self, marker_id: str) -> dict | None:
        return next((m for m in self._markers if m["id"] == marker_id), None)

    # ---------------------------------------------------------------- events
    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        self.setFocus(Qt.MouseFocusReason)
        x, y = self.to_design(e.position())
        hit = self.marker_at(x, y)
        if hit is not None:
            self._selected = hit
            self._drag, self._dragged = (None if self._read_only else hit), False
            self.update()
            self.markerSelected.emit(hit)
            return
        site = site_at(x, y)
        if self._read_only or site is None:
            return
        m = {"id": uuid.uuid4().hex[:8], "site": site, "x": round(x / W, 4), "y": round(y / H, 4),
             "lesion_no": self.next_lesion_no()}
        self._markers.append(m)
        self._selected = m["id"]
        self.update()
        self.markerPlaced.emit(dict(m))
        self.changed.emit()

    def mouseMoveEvent(self, e):
        if self._drag is None or not (e.buttons() & Qt.LeftButton):
            return
        m = self._find(self._drag)
        x, y = self.to_design(e.position())
        site = site_at(x, y)
        if m is None or site is None:            # off the drawing: the marker stays on its last site
            return
        m.update(site=site, x=round(x / W, 4), y=round(y / H, 4))
        self._dragged = True
        self.update()

    def mouseReleaseEvent(self, e):
        m = self._find(self._drag) if self._drag else None
        if m is not None and self._dragged:
            self.markerMoved.emit(dict(m))
            self.changed.emit()
        self._drag, self._dragged = None, False

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self._selected and not self._read_only:
            gone = self._selected
            self._markers = [m for m in self._markers if m["id"] != gone]
            self._selected = None
            self.update()
            self.markerRemoved.emit(gone)
            self.changed.emit()
            return
        super().keyPressEvent(e)

    # ---------------------------------------------------------------- painting
    def paintEvent(self, _e):
        p = QPainter(self)
        hint = "" if self._read_only else "Klik: nova promena · prevucite da pomerite · Delete briše izabranu"
        render(p, QRectF(self.rect()), self._markers, False, selected=self._selected, hint=hint)
        p.end()
