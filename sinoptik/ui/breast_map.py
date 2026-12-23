"""The breast diagram of the imaging centre: one breast with the nipple, the axilla and the nodal regions.

Front view as the radiologist faces the patient, so the right breast has its axilla on the viewer's left and the
left breast on the right (the drawing is mirrored by the side). The clock face is the usual one (12 up, 3 to the
viewer's right); rings at 20, 40 and 60 mm from the nipple (the outline is 80 mm); quadrant names of the patient's
own sides (GSK = gornji spoljašnji). A small side view shows the depth (front, middle, back third).

Markers are numbered as the findings of the report, shaped by their kind (mass, calcifications, non-mass, asymmetry,
lymph node) and coloured by their BI-RADS category (theme tokens mk_*). A click on the drawing places the selected
finding (clock face, distance; a nodal region for a lymph node) and a click on a marker selects that finding.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from .. import imaging as I
from . import theme

DESIGN_W, DESIGN_H = 540, 660        # one breast, in drawing units; the painter scales it to the widget
OUTER_MM = 80.0                      # the outline of the drawing is 80 mm from the nipple
ZONES = (  # (key, label, centre dx in lateral units of R, dy, width, height)
    ("I", "Aksila I", 1.36, -1.02, 0.50, 0.40),
    ("II", "II", 0.98, -1.26, 0.34, 0.30),
    ("III", "III", 0.62, -1.48, 0.30, 0.26),
    ("SC", "Supraklavikularni", 0.55, -1.98, 0.80, 0.22),
)
ZONE_BASIN = {v: k for k, v in I.BASIN_ZONES.items()}     # "I" -> "Aksilarni, nivo I"


def _token(cat: str | None) -> str:
    return f"mk_{I.cat_group(cat)}"


class BreastMap(QWidget):
    """side: "R" or "L". set_points(list of imaging.map_point dicts). placed(hours, mm, basin): a click on the
    drawing (basin = a lymph node region or "", hours/mm = -1 then); picked(n): a click on marker n."""
    placed = Signal(float, float, str)
    picked = Signal(int)

    def __init__(self, side: str = "R", parent=None):
        super().__init__(parent)
        self.side = side
        self.points: list[dict] = []
        self.selected: int | None = None
        self.placing = False
        self._k, self._ox, self._oy = 1.0, 0.0, 0.0
        self._zones: list[tuple[str, QRectF]] = []
        self._hits: list[tuple[int, QPointF]] = []
        self.setMinimumSize(int(DESIGN_W * 0.45), int(DESIGN_H * 0.45))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        theme.notifier().changed.connect(self._retheme)

    def _retheme(self, _scheme: str) -> None:
        self.update()

    # ---------------------------------------------------------------- state
    def set_side(self, side: str) -> None:
        self.side = side
        self.update()

    def set_points(self, points: list[dict], selected: int | None = None) -> None:
        self.points = [p for p in points if p]
        self.selected = selected
        self.update()

    def set_placing(self, on: bool) -> None:
        self.placing = on
        self.setCursor(Qt.CrossCursor if on else Qt.ArrowCursor)

    # ---------------------------------------------------------------- geometry
    def geo(self) -> tuple[float, float, float, int]:
        cx = DESIGN_W * (0.56 if self.side == "R" else 0.44)
        cy = DESIGN_H * 0.56
        r = DESIGN_W * 0.28
        lat = -1 if self.side == "R" else 1          # the viewer's left is the patient's right (lateral of R)
        return cx, cy, r, lat

    @staticmethod
    def clock_pt(cx: float, cy: float, r: float, h: float) -> QPointF:
        a = math.radians(90 - h * 30)
        return QPointF(cx + r * math.cos(a), cy - r * math.sin(a))

    def point_for(self, hours: float, mm: float) -> QPointF:
        """Drawing coordinates of a point given by the clock face and the distance from the nipple."""
        cx, cy, r, _lat = self.geo()
        return self.clock_pt(cx, cy, min(mm, OUTER_MM * 1.05) * r / OUTER_MM, hours)

    def to_design(self, pos: QPointF) -> QPointF:
        return QPointF((pos.x() - self._ox) / self._k, (pos.y() - self._oy) / self._k)

    def locate(self, p: QPointF) -> tuple[float, float, str] | None:
        """(hours, mm, "") of a drawing point on the breast, (-1, -1, basin) in a nodal region, None elsewhere."""
        for key, rect in self._zones:
            if rect.contains(p):
                return -1.0, -1.0, ZONE_BASIN.get(key, "")
        cx, cy, r, _lat = self.geo()
        dx, dy = p.x() - cx, cy - p.y()
        mm = math.hypot(dx, dy) * OUTER_MM / r
        if mm > OUTER_MM * 1.15:
            return None
        hours = ((90 - math.degrees(math.atan2(dy, dx))) / 30) % 12
        return (hours or 12.0), mm, ""

    # ---------------------------------------------------------------- mouse
    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return super().mousePressEvent(e)
        p = self.to_design(e.position())
        if not self.placing:
            for n, pt in self._hits:
                if math.hypot(pt.x() - p.x(), pt.y() - p.y()) <= 16:
                    self.picked.emit(n)
                    return
            return
        where = self.locate(p)
        if where is not None:
            self.placed.emit(*where)

    # ---------------------------------------------------------------- painting
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), theme.color("base"))
        k = min(self.width() / DESIGN_W, self.height() / DESIGN_H)
        self._k = k
        self._ox, self._oy = (self.width() - DESIGN_W * k) / 2, (self.height() - DESIGN_H * k) / 2
        p.translate(self._ox, self._oy)
        p.scale(k, k)
        self._draw(p)
        p.end()

    def _draw(self, p: QPainter) -> None:
        side = self.side
        cx, cy, r, lat = self.geo()
        mm = r / OUTER_MM
        f = QFont()
        f.setPointSizeF(9)
        tf = QFont()
        tf.setPointSizeF(11.5)
        tf.setBold(True)
        p.setFont(tf)
        p.setPen(theme.color("accent"))
        p.drawText(QRectF(0, 6, DESIGN_W, 22), Qt.AlignHCenter, "DESNA DOJKA" if side == "R" else "LEVA DOJKA")
        p.setFont(f)
        # the body around it: the sternum (medial) and the clavicle
        p.setPen(QPen(theme.color("map_grid"), 1.2, Qt.DashLine))
        med_x = cx - lat * (r + 34)
        p.drawLine(QPointF(med_x, cy - 1.62 * r), QPointF(med_x, cy + r + 30))
        clav = QPainterPath()
        clav.moveTo(med_x, cy - 1.66 * r)
        clav.cubicTo(cx, cy - 1.60 * r, cx + lat * r * 0.6, cy - 1.72 * r, cx + lat * 1.75 * r, cy - 1.80 * r)
        p.setBrush(Qt.NoBrush)
        p.drawPath(clav)
        p.setPen(theme.color("muted"))
        p.drawText(QRectF(cx - lat * 0.2 * r - 50, cy - 1.62 * r + 2, 100, 14), Qt.AlignHCenter, "ključna kost")
        self._regions(p, cx, cy, r, lat)
        # the outline with the axillary tail toward the axilla
        path = QPainterPath()
        steps = 120
        for i in range(steps + 1):
            t = 2 * math.pi * i / steps
            x, y = math.cos(t), math.sin(t)
            d = max(0.0, x * lat * 0.72 + y * -0.69)
            kk = 1 + 0.55 * d ** 6
            px, py = cx + r * x * kk, cy + r * y * kk * 0.98
            path.lineTo(px, py) if i else path.moveTo(px, py)
        p.setPen(QPen(theme.color("map_line"), 2))
        p.setBrush(theme.color("map_skin"))
        p.drawPath(path)
        # distance rings
        p.setBrush(Qt.NoBrush)
        for d in (20, 40, 60):
            p.setPen(QPen(theme.color("map_grid"), 1, Qt.DotLine))
            p.drawEllipse(QPointF(cx, cy), d * mm, d * mm)
            p.setPen(theme.color("muted"))
            p.drawText(QPointF(cx + 3, cy + d * mm - 3), f"{d}")
        p.setPen(theme.color("muted"))
        p.drawText(QPointF(cx + 3, cy + OUTER_MM * mm + 13), "mm od bradavice")
        # quadrant lines, clock ticks and numbers
        p.setPen(QPen(theme.color("map_grid"), 1.2, Qt.DashLine))
        p.drawLine(QPointF(cx - r, cy), QPointF(cx + r, cy))
        p.drawLine(QPointF(cx, cy - r), QPointF(cx, cy + r))
        for h in range(1, 13):
            a, b = self.clock_pt(cx, cy, r * 0.93, h), self.clock_pt(cx, cy, r, h)
            p.setPen(QPen(theme.color("map_line"), 1.4))
            p.drawLine(a, b)
            q = self.clock_pt(cx, cy, r + 15, h)
            if (side == "R" and h in (10, 11)) or (side == "L" and h in (1, 2)):
                q = self.clock_pt(cx, cy, r * 0.82, h)          # the tail is outside here: the number inside
            p.setPen(theme.color("text"))
            p.drawText(QRectF(q.x() - 12, q.y() - 9, 24, 18), Qt.AlignCenter, str(h))
        bf = QFont(f)
        bf.setBold(True)
        p.setFont(bf)
        p.setPen(theme.color("muted"))
        o = r * 0.52
        for txt, sx, sy in (("GSK", lat, -1), ("GUK", -lat, -1), ("DSK", lat, 1), ("DUK", -lat, 1)):
            p.drawText(QRectF(cx + sx * o - 22, cy + sy * o - 9, 44, 18), Qt.AlignCenter, txt)
        p.setFont(f)
        # areola and nipple
        p.setPen(QPen(theme.color("map_line"), 1))
        p.setBrush(theme.color("map_areola"))
        p.drawEllipse(QPointF(cx, cy), 15 * mm, 15 * mm)
        p.setBrush(theme.color("map_line"))
        p.drawEllipse(QPointF(cx, cy), 4, 4)
        p.setPen(theme.color("muted"))

        def inner(sgn):
            return QRectF(cx + sgn * (r - 6) - (74 if sgn > 0 else 0), cy + 6, 74, 16)
        p.drawText(inner(lat), Qt.AlignRight if lat > 0 else Qt.AlignLeft, "lateralno")
        p.drawText(inner(-lat), Qt.AlignRight if -lat > 0 else Qt.AlignLeft, "medijalno")
        # the findings
        self._hits = []
        for fd in self.points:
            if fd["kind"] == "ln":
                pt = self._basin_pt.get(fd.get("basin"))
                if pt is None:                       # intramammary node: on the breast, at its clock if it has one
                    if fd.get("clock") is None:
                        continue
                    pt = self.point_for(fd["clock"], fd.get("mm", 40.0))
            else:
                pt = self.point_for(fd["clock"], fd["mm"])
            self._marker(p, pt, fd)
            self._hits.append((fd["n"], pt))
        self._profile(p)

    def _regions(self, p, cx, cy, r, lat):
        """Axilla levels I-III, supraclavicular and internal mammary, as rounded zones."""
        self._basin_pt = {}
        self._zones = []
        f = QFont()
        f.setPointSizeF(8.5)
        p.setFont(f)
        for key, label, dx, dy, w, h in ZONES:
            c = QPointF(cx + lat * dx * r, cy + dy * r)
            rect = QRectF(c.x() - w * r / 2, c.y() - h * r / 2, w * r, h * r)
            p.setPen(QPen(theme.color("map_node_line"), 1.2, Qt.DashLine))
            p.setBrush(theme.color("map_node"))
            p.drawRoundedRect(rect, 10, 10)
            p.setPen(theme.color("text_soft"))
            p.drawText(rect.adjusted(2, 2, -2, -2), Qt.AlignHCenter | Qt.AlignTop, label)
            self._basin_pt[key] = QPointF(c.x(), c.y() + h * r * 0.12)
            self._zones.append((key, rect))
        mx = cx - lat * (r + 34)
        rect = QRectF(mx - 10, cy - r * 0.95, 20, r * 1.5)
        p.setPen(QPen(theme.color("map_node_line"), 1.2, Qt.DashLine))
        p.setBrush(theme.color("map_node"))
        p.drawRoundedRect(rect, 8, 8)
        p.save()
        p.translate(mx + 5, cy + r * 0.5)
        p.rotate(-90)
        p.setPen(theme.color("text_soft"))
        p.drawText(QRectF(0, -12, r * 1.4, 14), Qt.AlignHCenter | Qt.AlignVCenter, "unutrašnji mamarni")
        p.restore()
        self._basin_pt["IM"] = QPointF(mx, cy - r * 0.55)
        self._zones.append(("IM", rect.adjusted(-6, 0, 6, 0)))

    def _marker(self, p, pt, fd):
        col = theme.color(_token(fd.get("cat")))
        sel = fd["n"] == self.selected
        rad = 11
        p.setPen(QPen(theme.color("text"), 2.5 if sel else 1.2))
        p.setBrush(col)
        k = fd["kind"]
        if k == "calc":
            for dx, dy in ((-9, -4), (8, -7), (-3, 8), (9, 6), (2, -12), (-11, 7)):
                p.drawEllipse(QPointF(pt.x() + dx, pt.y() + dy), 2.4, 2.4)
        if k == "nme":
            p.setBrush(QBrush(col, Qt.BDiagPattern))
            p.drawRoundedRect(QRectF(pt.x() - 26, pt.y() - 12, 52, 24), 9, 9)
            p.setBrush(col)
        if k == "ln":
            p.drawEllipse(QRectF(pt.x() - 14, pt.y() - 9, 28, 18))
        elif k == "asym":
            path = QPainterPath()
            path.moveTo(pt.x(), pt.y() - rad - 2)
            path.lineTo(pt.x() + rad + 2, pt.y() + rad)
            path.lineTo(pt.x() - rad - 2, pt.y() + rad)
            path.closeSubpath()
            p.drawPath(path)
        else:
            p.drawEllipse(pt, rad, rad)
        f = QFont()
        f.setPointSizeF(9)
        f.setBold(True)
        p.setFont(f)
        p.setPen(theme.color("mk_text"))
        p.drawText(QRectF(pt.x() - 12, pt.y() - 9, 24, 18), Qt.AlignCenter, str(fd["n"]))
        if sel:
            p.setPen(QPen(theme.color("map_select"), 2, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(pt, rad + 7, rad + 7)

    def _profile(self, p):
        """Side view (as on MLO / sagittal): the chest wall, three depth thirds, the findings at their depth."""
        side = self.side
        w, h = 150, 96
        x0 = 12 if side == "R" else DESIGN_W - w - 12
        y0 = DESIGN_H - h - 24
        f = QFont()
        f.setPointSizeF(8.5)
        p.setFont(f)
        p.setPen(theme.color("muted"))
        p.drawText(QRectF(x0 - (0 if side == "R" else 80), y0 - 16, w + 80, 14),
                   Qt.AlignLeft if side == "R" else Qt.AlignRight, "Bočno: dubina (P / S / Z trećina)")
        wall = x0 + (w - 8 if side == "R" else 8)
        dirn = -1 if side == "R" else 1
        p.setPen(QPen(theme.color("map_line"), 2))
        p.drawLine(QPointF(wall, y0), QPointF(wall, y0 + h))
        path = QPainterPath()
        path.moveTo(wall, y0 + 8)
        path.cubicTo(wall + dirn * 70, y0 + 6, wall + dirn * 120, y0 + 30, wall + dirn * 126, y0 + h * 0.55)
        path.cubicTo(wall + dirn * 120, y0 + 78, wall + dirn * 60, y0 + h - 2, wall, y0 + h - 6)
        p.setBrush(theme.color("map_skin"))
        p.drawPath(path)
        p.setPen(QPen(theme.color("map_grid"), 1, Qt.DashLine))
        for k in (1, 2):
            xx = wall + dirn * 126 * k / 3
            p.drawLine(QPointF(xx, y0 + 6), QPointF(xx, y0 + h - 6))
        p.setPen(theme.color("muted"))
        for k, t in enumerate(("Z", "S", "P")):
            xx = wall + dirn * 126 * (k + 0.5) / 3
            p.drawText(QRectF(xx - 8, y0 + h + 1, 16, 12), Qt.AlignCenter, t)
        p.setBrush(theme.color("map_line"))
        p.drawEllipse(QPointF(wall + dirn * 127, y0 + h * 0.55), 3, 3)
        for fd in self.points:
            if fd["kind"] == "ln" or fd.get("depth") is None:
                continue
            xx = wall + dirn * 126 * (2 - fd["depth"] + 0.5) / 3
            yy = y0 + h * 0.55 - (math.cos(math.radians(fd["clock"] * 30)) * 22)
            p.setPen(QPen(theme.color("text"), 1))
            p.setBrush(theme.color(_token(fd.get("cat"))))
            p.drawEllipse(QPointF(xx, yy), 7, 7)
            ff = QFont()
            ff.setPointSizeF(7.5)
            ff.setBold(True)
            p.setFont(ff)
            p.setPen(theme.color("mk_text"))
            p.drawText(QRectF(xx - 7, yy - 7, 14, 14), Qt.AlignCenter, str(fd["n"]))
            p.setFont(f)


LEGEND = (("benign", "BI-RADS 1–2"), ("probably", "3"), ("suspicious", "0 / 4 / 4A–4C"), ("malignant", "5"),
          ("known", "6"))
SHAPES = "● masa   ⁘ kalcifikacije   ▭ nemasena lezija / NME   ▲ asimetrija / distorzija   ⬭ limfni čvor"
