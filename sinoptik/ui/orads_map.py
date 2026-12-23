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

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QPainter, QPainterPath, QPen

from .. import orads as O
from . import theme
from .marker_map import MarkerMap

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


class OradsMap(MarkerMap):
    """set_points(list of lesion_point dicts, selected n). placed(x, y, side): a click on the drawing in placing mode
    (drawing units); picked(n): a click on marker n (always, also on a signed report). The widget itself is the
    shared diagram of ui/marker_map.py."""
    W, H = W, H
    MIN_SIZE = (260, 200)
    KEY = "side"
    MAX_R = 18.0
    STEP = 26
    TIP_WORD = "Promena"
    MARKER_BOLD = False

    def home(self, place: str) -> QPointF:
        return HOME[place]

    def place_at(self, x: float, y: float) -> str | None:
        return side_at(x, y)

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
