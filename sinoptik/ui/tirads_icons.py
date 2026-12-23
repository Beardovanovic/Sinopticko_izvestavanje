"""Pictograms of the thyroid form (NM-2): a small schematic drawing beside every option of a scored feature.

Our own drawings, painted with QPainter from theme tokens (ic_*, mk_*), no image files and nothing copied from the
ACR chart or the EU-TIRADS figures (both copyrighted; design ulazi.md 3.4):
- Sastav: an empty dark circle (cyst), a circle of small bubbles (spongiform), half and half (mixed), a filled
  circle (solid), a circle hidden by a shadow (cannot be judged);
- Ehogenost: the nodule on a grey "thyroid" with a darker "muscle" band above it – the reference the definitions use;
- Oblik: wide ellipse, circle, tall ellipse with the beam arrow, tall ellipse over the long axis (taller than long),
  irregular blob;
- Ivica: clean edge, dashed edge, bumps, spikes, a nodule breaking the capsule line;
- Ehogeni fokusi: comet tail, coarse spot with a shadow, a bright rim, tiny dots;
- Limfni čvor: bean with a bright hilum, without it, round, with dots, with a cyst, with rim vessels.
icon(field_key, option_id) gives a QIcon (None for an option without a drawing); the cache holds the drawings of
one look and is cleared on the first drawing after the look changes.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap

from . import theme

SIZE = 28
_cache: dict = {}


def _blend(a: QColor, b: QColor, t: float) -> QColor:
    return QColor(round(a.red() + (b.red() - a.red()) * t), round(a.green() + (b.green() - a.green()) * t),
                  round(a.blue() + (b.blue() - a.blue()) * t))


def _c(token: str) -> QColor:
    return theme.color(token)


def _circle(p: QPainter, fill: QColor, r: float = 10.0, c: QPointF | None = None) -> QRectF:
    c = c or QPointF(14, 14)
    rect = QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r)
    p.setPen(QPen(_c("ic_line"), 1.4))
    p.setBrush(QBrush(fill))
    p.drawEllipse(rect)
    return rect


def _dots(p: QPainter, rect: QRectF, color: QColor, step: float = 4.0, r: float = 1.2, half: bool = False) -> None:
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(color))
    cx, cy, rad = rect.center().x(), rect.center().y(), rect.width() / 2 - 2
    y = rect.top() + 3
    while y < rect.bottom() - 2:
        x = rect.left() + 3
        while x < rect.right() - 2:
            if (x - cx) ** 2 + (y - cy) ** 2 < rad ** 2 and (not half or x < cx):
                p.drawEllipse(QPointF(x, y), r, r)
            x += step
        y += step


def _composition(p: QPainter, oid: str) -> None:
    tissue, dark = _c("ic_tissue"), _c("ic_dark")
    if oid == "pure_cyst":
        _circle(p, dark)
    elif oid == "almost_cystic":
        rect = _circle(p, dark)
        p.setPen(Qt.NoPen)
        p.setBrush(tissue)
        p.drawEllipse(QRectF(rect.left() + 3, rect.bottom() - 7, 6, 4))
    elif oid in ("spongiform_entire", "spongiform_mostly"):
        rect = _circle(p, tissue)
        _dots(p, rect, dark, step=4.2, r=1.4, half=oid == "spongiform_mostly")
    elif oid in ("mixed_solid", "mixed_cystic"):
        rect = _circle(p, tissue if oid == "mixed_solid" else dark)
        p.setPen(Qt.NoPen)
        p.setBrush(dark if oid == "mixed_solid" else tissue)
        path = QPainterPath()
        path.moveTo(rect.center())
        path.arcTo(rect.adjusted(1, 1, -1, -1), 300, 90 if oid == "mixed_solid" else 120)
        path.closeSubpath()
        p.drawPath(path)
    elif oid == "solid":
        _circle(p, tissue)
    else:                                                  # cannot be judged: a bright arc and a shadow
        rect = _circle(p, tissue)
        p.setPen(Qt.NoPen)
        p.setBrush(dark)
        p.drawRect(QRectF(rect.left() + 1, rect.center().y(), rect.width() - 2, rect.height() / 2 + 2))
        p.setPen(QPen(_c("ic_bright"), 2.4))
        p.setBrush(Qt.NoBrush)
        p.drawArc(rect.adjusted(2, 2, -2, -2), 20 * 16, 140 * 16)


def _echogenicity(p: QPainter, oid: str) -> None:
    tissue, muscle, dark, bright = _c("ic_tissue"), _c("ic_muscle"), _c("ic_dark"), _c("ic_bright")
    p.setPen(Qt.NoPen)
    p.setBrush(muscle)
    p.drawRect(QRectF(1, 2, 26, 7))                        # the strap muscles above the thyroid
    p.setBrush(tissue)
    p.drawRect(QRectF(1, 9, 26, 17))
    fill = {"anechoic": dark, "hyperechoic": bright, "isoechoic": tissue, "mild_hypo": _blend(tissue, muscle, 0.6),
            "marked_hypo": _blend(muscle, dark, 0.6)}.get(oid, tissue)
    p.setPen(QPen(_c("ic_line"), 1.2, Qt.DashLine if oid == "isoechoic" else Qt.SolidLine))
    p.setBrush(fill)
    p.drawEllipse(QRectF(7, 12, 14, 11))
    if oid == "undetermined":
        p.setPen(_c("ic_line"))
        p.drawText(QRectF(7, 12, 14, 11), Qt.AlignCenter, "?")


def _shape(p: QPainter, oid: str) -> None:
    tissue = _c("ic_tissue")
    p.setPen(QPen(_c("ic_line"), 1.4))
    p.setBrush(tissue)
    if oid == "oval":
        p.drawEllipse(QRectF(2, 8, 24, 13))
    elif oid == "round":
        p.drawEllipse(QRectF(5, 5, 18, 18))
    elif oid == "taller":
        p.drawEllipse(QRectF(9, 4, 12, 21))
        p.setPen(QPen(_c("ic_line"), 1.2))
        p.drawLine(QPointF(4, 3), QPointF(4, 25))          # the ultrasound beam, top to bottom
        p.drawLine(QPointF(4, 25), QPointF(2, 21))
        p.drawLine(QPointF(4, 25), QPointF(6, 21))
    elif oid == "taller_long":                             # the longitudinal section: taller than its length
        p.drawEllipse(QRectF(8, 3, 13, 19))
        p.setPen(QPen(_c("ic_line"), 1.2))
        p.drawLine(QPointF(4, 25), QPointF(24, 25))        # the long axis of the lobe, left to right
        p.drawLine(QPointF(4, 25), QPointF(7, 23))
        p.drawLine(QPointF(24, 25), QPointF(21, 23))
    else:
        path = QPainterPath()
        pts = [(4, 12), (9, 4), (15, 8), (22, 5), (25, 14), (20, 19), (23, 25), (13, 22), (6, 24), (7, 17)]
        path.moveTo(*pts[0])
        for x, y in pts[1:]:
            path.lineTo(x, y)
        path.closeSubpath()
        p.drawPath(path)


def _polar(fn, c: QPointF | None = None, n: int = 90) -> QPainterPath:
    c = c or QPointF(14, 15)
    path = QPainterPath()
    for i in range(n + 1):
        a = 2 * math.pi * i / n
        r = fn(a)
        pt = QPointF(c.x() + r * math.cos(a), c.y() + r * math.sin(a))
        path.moveTo(pt) if i == 0 else path.lineTo(pt)
    path.closeSubpath()
    return path


def _margin(p: QPainter, oid: str) -> None:
    tissue = _c("ic_tissue")
    p.setBrush(tissue)
    if oid == "smooth":
        p.setPen(QPen(_c("ic_line"), 1.6))
        p.drawEllipse(QRectF(4, 6, 20, 17))
    elif oid == "ill_defined":
        p.setPen(QPen(_c("ic_line"), 1.4, Qt.DotLine))
        p.drawEllipse(QRectF(4, 6, 20, 17))
    elif oid == "lobulated":
        p.setPen(QPen(_c("ic_line"), 1.4))
        p.drawPath(_polar(lambda a: 9 + 1.8 * math.sin(6 * a)))
    elif oid == "irregular":
        p.setPen(QPen(_c("ic_line"), 1.2))
        p.drawPath(_polar(lambda a: 7 + (4.5 if int(a / (2 * math.pi) * 22) % 2 else 0), n=44))
    elif oid == "ete":
        p.setPen(QPen(_c("ic_line"), 1.4))
        p.drawEllipse(QRectF(6, 7, 16, 16))
        p.setPen(QPen(_c("ic_line"), 2.0))
        p.drawLine(QPointF(1, 8), QPointF(8, 8))           # the thyroid capsule, broken by the nodule
        p.drawLine(QPointF(20, 8), QPointF(27, 8))
    else:
        p.setPen(QPen(_c("ic_line"), 1.4))
        p.drawEllipse(QRectF(4, 6, 20, 17))
        p.drawText(QRectF(4, 6, 20, 17), Qt.AlignCenter, "?")


def _foci(p: QPainter, oid: str) -> None:
    tissue, dark, bright = _c("ic_tissue"), _c("ic_dark"), _c("ic_bright")
    if oid == "none":
        _circle(p, tissue)
    elif oid == "comet":
        _circle(p, dark)
        p.setPen(QPen(bright, 1.6))
        for i, w in enumerate((5, 4, 3, 2)):               # the V-shaped tail below a bright point
            y = 9 + i * 3
            p.drawLine(QPointF(14 - w / 2, y), QPointF(14 + w / 2, y))
    elif oid == "macro":
        rect = _circle(p, tissue)
        p.setPen(Qt.NoPen)
        p.setBrush(dark)
        p.drawRect(QRectF(11, 15, 7, rect.bottom() - 15))   # the acoustic shadow
        p.setBrush(bright)
        p.drawEllipse(QRectF(10, 10, 8, 6))
    elif oid == "rim":
        rect = _circle(p, tissue)
        p.setPen(QPen(bright, 3.0))
        p.setBrush(Qt.NoBrush)
        p.drawArc(rect.adjusted(1, 1, -1, -1), 30 * 16, 200 * 16)
    else:
        rect = _circle(p, tissue)
        _dots(p, rect, bright, step=5.0, r=1.0)


def _node(p: QPainter, oid: str) -> None:
    tissue, dark, bright = _c("ic_tissue"), _c("ic_dark"), _c("ic_bright")
    bean = QPainterPath()
    bean.addEllipse(QRectF(2, 8, 24, 13))
    p.setPen(QPen(_c("ic_line"), 1.4))
    if oid == "round":
        p.setBrush(_blend(tissue, dark, 0.4))
        p.drawEllipse(QRectF(6, 6, 16, 16))
        return
    p.setBrush(_blend(tissue, dark, 0.45))
    p.drawPath(bean)
    p.setPen(Qt.NoPen)
    if oid in ("hilum", "thyroid_like"):
        p.setBrush(bright)
        p.drawEllipse(QRectF(9, 12, 10, 5) if oid == "hilum" else QRectF(6, 10, 9, 8))
    elif oid == "micro":
        _dots(p, QRectF(2, 8, 24, 13), bright, step=4.5, r=0.9)
    elif oid == "cystic":
        p.setBrush(dark)
        p.drawEllipse(QRectF(12, 11, 7, 6))
    elif oid in ("peripheral", "central"):
        p.setPen(QPen(_c("mk_malignant") if oid == "peripheral" else _c("mk_probably"), 1.6))
        p.setBrush(Qt.NoBrush)
        if oid == "peripheral":
            p.drawArc(QRectF(3, 9, 22, 11), 20 * 16, 140 * 16)
            p.drawArc(QRectF(3, 9, 22, 11), 200 * 16, 140 * 16)
        else:
            p.drawLine(QPointF(6, 14.5), QPointF(22, 14.5))


DRAW = {"composition": _composition, "echogenicity": _echogenicity, "shape": _shape, "margin": _margin,
        "foci": _foci, "node_features": _node}


def pixmap(field_key: str, option_id: str, size: int = SIZE) -> QPixmap | None:
    draw = DRAW.get(field_key)
    if draw is None:
        return None
    scheme = theme.scheme()
    if _cache and next(iter(_cache))[0] != scheme:     # TH2: the look changed, drop the old look's drawings
        clear()
    key = (scheme, field_key, option_id, size)
    if key in _cache:
        return _cache[key]
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / SIZE, size / SIZE)
    draw(p, option_id)
    p.end()
    _cache[key] = pm
    return pm


def icon(field_key: str, option_id: str) -> QIcon | None:
    pm = pixmap(field_key, option_id)
    return QIcon(pm) if pm is not None else None


def clear() -> None:
    _cache.clear()
