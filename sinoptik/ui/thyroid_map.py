"""The thyroid and neck diagrams of the Nuklearna medicina window (NM-2), painted from theme tokens.

ThyroidMap, mode "gland": front view as the doctor faces the patient – the patient's right lobe on the viewer's left
(the same convention as the breast diagram), the isthmus between the lobes, each lobe in upper, middle and lower
thirds. A click places the selected nodule (lobe and third), Ctrl+click adds a part to it (v0.124.0: several thirds,
lobes, the whole gland – every part it takes is tinted); a click on a marker selects that nodule. Markers are
numbered as the nodules, sized by the largest diameter, coloured by the category of the system the report prints
(mk_* tokens), a ring for a cyst.
Mode "neck": the cervical lymph node levels I–VI on both sides as zones; a click places the selected lymph node
(level, side); markers coloured by the assessment (normal / indeterminate / suspicious).
TransverseView: the selected nodule as an ellipse of its transverse and AP diameters, with AP/T – the taller-than-wide
check made visible.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from .. import thyroid as T
from . import theme

W, H = 400, 420                       # drawing units; the painter scales them to the widget
LOBE_W, LOBE_H, LOBE_TOP = 120, 270, 70
LOBE_X = {"right": 50, "left": 230}   # the patient's right lobe on the viewer's left
ISTHMUS = QRectF(160, 220, 80, 50)
THIRDS = ("upper", "middle", "lower")
# neck levels: (level, side, x, y, w, h) in drawing units, the patient's right side on the viewer's left
NECK = []
for _side, _x0, _sign in (("right", 0, 1), ("left", W, -1)):
    for _lvl, _dx, _y, _w, _h in (("I", 120, 40, 70, 50), ("II", 70, 100, 70, 70), ("III", 70, 175, 70, 70),
                                  ("IV", 70, 250, 70, 70), ("V", 10, 140, 55, 170)):
        _x = _x0 + _sign * _dx - (0 if _sign > 0 else _w)
        NECK.append((_lvl, _side, QRectF(_x, _y, _w, _h)))
NECK.append(("VI", "central", QRectF(160, 200, 80, 140)))
NODE_GROUP = {"normal": "benign", "indeterminate": "probably", "suspicious": "malignant"}


class ThyroidMap(QWidget):
    """set_points(list of dicts {n, lobe, third, size, group, cyst} or {n, level, side, group}). placed(a, b):
    (lobe, third) in the gland mode, (level, side) in the neck mode; picked(n): a click on marker n."""
    placed = Signal(str, str)
    extended = Signal(str, str)        # v0.124.0: Ctrl+click adds the part to (or takes it from) the selected nodule
    picked = Signal(int)

    def __init__(self, mode: str = "gland", parent=None):
        super().__init__(parent)
        self.mode = mode
        self.points: list[dict] = []
        self.selected: int | None = None
        self.placing = False
        self._k, self._ox, self._oy = 1.0, 0.0, 0.0
        self._hits: list[tuple[int, QPointF, float]] = []
        self.setMinimumSize(240, 250)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        theme.notifier().changed.connect(self._retheme)      # THEME1: a bound slot, dropped with the widget

    def _retheme(self, _scheme: str = "") -> None:
        self.update()

    def set_points(self, points: list[dict], selected: int | None = None) -> None:
        self.points = [p for p in points if p]
        self.selected = selected
        self.update()

    def set_placing(self, on: bool) -> None:
        self.placing = on
        self.setCursor(Qt.CrossCursor if on else Qt.ArrowCursor)

    # ---------------------------------------------------------------- geometry
    @staticmethod
    def lobe_rect(lobe: str) -> QRectF:
        return ISTHMUS if lobe == "isthmus" else QRectF(LOBE_X[lobe], LOBE_TOP, LOBE_W, LOBE_H)

    @classmethod
    def third_rect(cls, lobe: str, third: str | None) -> QRectF:
        r = cls.lobe_rect(lobe)
        if lobe == "isthmus" or third not in THIRDS:
            return r
        h = r.height() / 3
        return QRectF(r.left(), r.top() + THIRDS.index(third) * h, r.width(), h)

    @classmethod
    def parts_rect(cls, p: dict) -> QRectF | None:
        """Where the marker of a nodule sits: the ticked thirds of its first lobe (one rectangle, the thirds are
        neighbours on the drawing), or the isthmus; None when it has no place."""
        parts = [x for x in p.get("parts") or [(p.get("lobe"), p.get("third"))] if x[0] in (*LOBE_X, "isthmus")]
        if not parts:
            return None
        first = parts[0][0]
        rects = [cls.third_rect(lobe, third or None) for lobe, third in parts if lobe == first]
        r = rects[0]
        for x in rects[1:]:
            r = r.united(x)
        return r

    def hit(self, x: float, y: float) -> tuple[str, str] | None:
        """(lobe, third) or (level, side) at a point in drawing units."""
        pt = QPointF(x, y)
        if self.mode == "neck":
            return next(((lvl, side) for lvl, side, r in NECK if r.contains(pt)), None)
        if ISTHMUS.contains(pt):
            return "isthmus", ""
        for lobe in LOBE_X:
            for third in THIRDS:
                if self.third_rect(lobe, third).contains(pt):
                    return lobe, third
        return None

    def _to_design(self, pos) -> tuple[float, float]:
        return (pos.x() - self._ox) / self._k, (pos.y() - self._oy) / self._k

    def anchor(self, p: dict, i: int = 0) -> QPointF:
        if self.mode == "neck":
            r = next((r for lvl, side, r in NECK if lvl == p.get("level") and (side == p.get("side") or lvl == "VI")),
                     None)
        else:
            r = self.parts_rect(p)
        if r is None:
            return QPointF(-100, -100)
        dx = ((i % 3) - 1) * 22
        dy = (i // 3) * 22
        return QPointF(r.center().x() + dx, r.center().y() + dy)

    # ---------------------------------------------------------------- events
    def mousePressEvent(self, e):
        x, y = self._to_design(e.position())
        for n, c, r in self._hits:
            if (x - c.x()) ** 2 + (y - c.y()) ** 2 <= (r + 3) ** 2:
                self.picked.emit(n)
                return
        h = self.hit(x, y)
        if h is not None and self.mode == "gland" and e.modifiers() & Qt.ControlModifier:
            self.extended.emit(*h)
        elif self.placing and h is not None:
            self.placed.emit(*h)

    # ---------------------------------------------------------------- painting
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), theme.color("base"))
        self._k = min(self.width() / W, self.height() / H)
        self._ox, self._oy = (self.width() - W * self._k) / 2, (self.height() - H * self._k) / 2
        p.translate(self._ox, self._oy)
        p.scale(self._k, self._k)
        f = QFont()
        f.setPointSizeF(9)
        p.setFont(f)
        (self._neck if self.mode == "neck" else self._gland)(p)
        self._markers(p)
        p.end()

    def _gland(self, p: QPainter):
        p.setPen(theme.color("muted"))
        p.drawText(QRectF(0, 8, 160, 20), Qt.AlignCenter, "Desno (pacijentovo)")
        p.drawText(QRectF(240, 8, 160, 20), Qt.AlignCenter, "Levo")
        p.setPen(QPen(theme.color("map_line"), 2))
        p.setBrush(QBrush(theme.color("map_skin")))
        path = QPainterPath()
        for lobe in LOBE_X:
            path.addRoundedRect(self.lobe_rect(lobe), 55, 70)
        path.addRoundedRect(ISTHMUS, 14, 14)
        p.drawPath(path.simplified())
        p.setPen(QPen(theme.color("map_grid"), 1.2, Qt.DashLine))
        for lobe in LOBE_X:
            r = self.lobe_rect(lobe)
            for k in (1, 2):
                y = r.top() + k * r.height() / 3
                p.drawLine(QPointF(r.left() + 8, y), QPointF(r.right() - 8, y))
        p.setPen(theme.color("muted"))
        for lobe in LOBE_X:
            for third, short in zip(THIRDS, ("gornja", "srednja", "donja")):
                r = self.third_rect(lobe, third)
                p.drawText(QRectF(r.left(), r.top() + 4, r.width(), 16), Qt.AlignHCenter, short)
        p.drawText(QRectF(ISTHMUS.left(), ISTHMUS.bottom() + 2, ISTHMUS.width(), 16), Qt.AlignHCenter, "istmus")
        p.setPen(QPen(theme.color("map_grid"), 1.0))
        p.drawLine(QPointF(W / 2, 30), QPointF(W / 2, 60))         # the trachea above the isthmus
        if self.placing:
            p.setPen(theme.color("accent"))
            p.drawText(QRectF(0, H - 26, W, 20), Qt.AlignCenter, "Kliknite na mesto izabranog čvora")

    def _neck(self, p: QPainter):
        p.setPen(theme.color("muted"))
        p.drawText(QRectF(0, 8, 160, 20), Qt.AlignCenter, "Desno (pacijentovo)")
        p.drawText(QRectF(240, 8, 160, 20), Qt.AlignCenter, "Levo")
        for lvl, side, r in NECK:
            p.setPen(QPen(theme.color("map_node_line"), 1.4))
            p.setBrush(QBrush(theme.color("map_node")))
            p.drawRoundedRect(r, 8, 8)
            p.setPen(theme.color("text_soft"))
            p.drawText(r, Qt.AlignCenter, lvl)
        if self.placing:
            p.setPen(theme.color("accent"))
            p.drawText(QRectF(0, H - 26, W, 20), Qt.AlignCenter, "Kliknite na nivo izabranog limfnog čvora")

    def _areas(self, p: QPainter):
        """v0.124.0: every part of the gland a nodule takes is tinted in its category colour (the marker sits once)."""
        for pt in self.points:
            parts = pt.get("parts") or []
            if len(parts) < 2:
                continue
            color = theme.color(f"mk_{pt.get('group') or 'none'}")
            color.setAlpha(70 if pt.get("n") == self.selected else 45)
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(color))
            for lobe, third in parts:
                if lobe in (*LOBE_X, "isthmus"):
                    p.drawRoundedRect(self.third_rect(lobe, third or None).adjusted(4, 3, -4, -3), 10, 10)

    def _markers(self, p: QPainter):
        self._hits = []
        if self.mode == "gland":
            self._areas(p)
        seen: dict = {}
        for pt in self.points:
            key = (pt.get("level"), pt.get("side")) if self.mode == "neck" else \
                tuple(pt.get("parts") or [(pt.get("lobe"), pt.get("third"))])[:1]
            i = seen.get(key, 0)
            seen[key] = i + 1
            c = self.anchor(pt, i)
            if c.x() < 0:
                continue
            size = pt.get("size") or 10
            r = max(9.0, min(18.0, 6 + size / 3))
            color = theme.color(f"mk_{pt.get('group') or 'none'}")
            if pt.get("n") == self.selected:
                p.setPen(QPen(theme.color("map_select"), 3))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(c, r + 4, r + 4)
            if pt.get("cyst"):
                p.setPen(QPen(color, 4))
                p.setBrush(QBrush(theme.color("map_skin")))
            else:
                p.setPen(QPen(theme.color("map_line"), 1))
                p.setBrush(QBrush(color))
            p.drawEllipse(c, r, r)
            p.setPen(theme.color("text") if pt.get("cyst") else theme.color("mk_text"))
            p.drawText(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), Qt.AlignCenter, str(pt.get("n")))
            self._hits.append((pt.get("n"), c, r))


def gland_point(report: dict, f: dict) -> dict | None:
    """A nodule as a marker: placed once its lobe is given; coloured by the category the report prints."""
    v = f.get("values") or {}
    parts = T.place_parts(v)
    if not parts:
        return None
    cat = T.eu_final(f) if T.uses(report, "eu") else T.acr_final(f)
    return {"n": f.get("n"), "lobe": parts[0][0], "third": parts[0][1], "parts": parts,
            "size": T.max_mm(v.get("size_mm")), "group": T.group(cat),
            "cyst": v.get("composition") in ("pure_cyst", "almost_cystic")}


def node_point(x: dict) -> dict | None:
    v = x.get("values") or {}
    if not v.get("level"):
        return None
    return {"n": x.get("n"), "level": v["level"], "side": v.get("side") or "central",
            "group": NODE_GROUP.get(T.node_final(x), "none"), "size": T.max_mm(v.get("size_mm"))}


class TransverseView(QWidget):
    """The selected nodule on the transverse section: width = transverse, height = AP diameter."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.size_mm = None
        self.n = None
        self.setMinimumHeight(110)
        theme.notifier().changed.connect(self._retheme)      # THEME1: a bound slot, dropped with the widget

    def _retheme(self, _scheme: str = "") -> None:
        self.update()

    def set_nodule(self, n: int | None, size_mm) -> None:
        self.n, self.size_mm = n, size_mm
        self.update()

    def ratio_text(self) -> str:
        s = T.taller_suggestion(self.size_mm)
        if s is None:
            return "Poprečni presek: upišite transverzalni i AP promer." if self.n else "Izaberite čvor."
        taller, ratio = s
        text = f"Čvor {self.n}: AP/T = {T._num(ratio)}" + (" – viši nego širi" if taller else "")
        lg = T.longer_suggestion(self.size_mm)
        if lg and lg[0] and not taller:          # AP/L > 1: taller than long, EU-TIRADS only (EU17 lexicon)
            text += f" · AP/L = {T._num(lg[1])} – viši nego duži (EU-TIRADS)"
        return text

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), theme.color("base"))
        t, ap, _l = T.dims(self.size_mm)
        text_h = 20
        box = QRectF(10, 6, self.width() - 20, self.height() - text_h - 12)
        if t and ap:
            k = min(box.width() / t, box.height() / ap) * 0.9
            w, h = t * k, ap * k
            p.setPen(QPen(theme.color("map_line"), 2))
            p.setBrush(QBrush(theme.color("map_skin")))
            p.drawEllipse(QRectF(box.center().x() - w / 2, box.center().y() - h / 2, w, h))
            p.setPen(QPen(theme.color("map_grid"), 1, Qt.DashLine))
            p.drawLine(QPointF(box.center().x(), box.center().y() - h / 2), QPointF(box.center().x(),
                                                                                  box.center().y() + h / 2))
            p.drawLine(QPointF(box.center().x() - w / 2, box.center().y()), QPointF(box.center().x() + w / 2,
                                                                                  box.center().y()))
            p.setPen(theme.color("muted"))
            cx, cy = box.center().x(), box.center().y()
            p.drawText(QRectF(cx - w / 2, cy + 2, w, 16), Qt.AlignCenter, f"T {T._num(t)} mm")
            p.drawText(QRectF(cx + 6, cy - h / 2, 90, 16), Qt.AlignLeft | Qt.AlignVCenter, f"AP {T._num(ap)} mm")
        taller = (T.taller_suggestion(self.size_mm) or (False, 0))[0] \
            or (T.longer_suggestion(self.size_mm) or (False, 0))[0]
        p.setPen(theme.color("warn") if taller else theme.color("text"))
        p.drawText(QRectF(0, self.height() - text_h - 2, self.width(), text_h), Qt.AlignCenter, self.ratio_text())
        p.end()
