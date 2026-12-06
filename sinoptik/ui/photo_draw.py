"""Drawing on grossing photos in the windows (P13; the rules and the table are in sinoptik/photo_draw.py).

A double click on a photo in „Fotografije” opens it here (videos and unreadable files still go to the Windows
viewer, as before). Over the photo: the strip „Crtaj” – Izaberi (select, move, delete), Linija, Strelica, Slobodno,
Pravougaonik, Elipsa, Tekst, Oznaka kalupa (the case's cassette keys from „Ključ kaseta” are offered), Lenjir (mm)
and Postavi razmeru (draw over a known length and type it in mm, once per photo) – a colour, undo/redo and
„Prikaži crtež” to hide the drawing. „Sačuvaj” stores the drawing as vector data; the photo file is never written.
„Sačuvaj kopiju sa crtežom…” writes a flattened PNG/JPG where the user picks, never into a photo folder.
Whoever may not give photos to cases sees the drawing and can copy it, but not change it.
Colours come only from theme.py (draw_* tokens, the same in Svetla and Tamna: a photo is never themed).
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QStandardPaths, Qt, QUrl
from PySide6.QtGui import (QBrush, QDesktopServices, QFont, QIcon, QImage, QImageReader, QKeySequence, QPainter,
                           QPainterPath, QPen, QPixmap, QShortcut)
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QGraphicsItem,
                               QGraphicsPathItem, QGraphicsPixmapItem, QGraphicsScene, QGraphicsSimpleTextItem,
                               QGraphicsView, QHBoxLayout, QInputDialog, QLabel, QMessageBox, QPushButton,
                               QToolButton, QVBoxLayout)

from .. import photo_draw as D
from .. import storage
from . import theme

TITLE = "Fotografija"
TOOLS = (("select", "Izaberi", "Izaberite, pomerite ili obrišite (Delete) nacrtano"),
         ("line", "Linija", ""), ("arrow", "Strelica", ""), ("free", "Slobodno", "Crtanje slobodnom rukom"),
         ("rect", "Pravougaonik", ""), ("ellipse", "Elipsa", ""), ("text", "Tekst", "Kliknite gde ide tekst"),
         ("marker", "Oznaka kalupa", "Kliknite gde je uzet kalup; nudi se ključ kaseta slučaja (A1, A2…)"),
         ("ruler", "Lenjir (mm)", "Povucite preko onoga što merite; dužina u mm kada je razmera postavljena"),
         ("scale", "Postavi razmeru…", "Povucite liniju preko poznate dužine (npr. lenjira na fotografiji) i "
                                       "upišite koliko je mm"))
DRAW_HINT = "Ko sme da dodeljuje fotografije slučajevima, sme i da crta po njima."


def _clamp(p: QPointF, rect: QRectF) -> QPointF:
    return QPointF(min(max(p.x(), rect.left()), rect.right()), min(max(p.y(), rect.top()), rect.bottom()))


def base_width(w: int, h: int) -> float:
    """The line width that reads on a photo of this size (photo pixels)."""
    return max(2.0, round(max(w, h) / 450.0, 1))


# ---------------------------------------------------------------- shapes as graphics items
def _pens(colour: str, w: float) -> tuple[QPen, QPen]:
    pen = QPen(theme.color(colour), w, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    halo = QPen(theme.color("draw_halo"), w * 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    halo_c = halo.color()
    halo_c.setAlphaF(0.55)
    halo.setColor(halo_c)
    return pen, halo


def _label(text: str, size: float, colour: str, parent) -> QGraphicsSimpleTextItem:
    t = QGraphicsSimpleTextItem(text, parent)
    f = QFont()
    f.setPixelSize(max(8, int(size)))
    f.setBold(True)
    t.setFont(f)
    t.setBrush(QBrush(theme.color(colour)))
    outline = QPen(theme.color("draw_halo"), max(1.0, size / 14.0))
    t.setPen(outline)
    return t


def shape_path(s: dict, w: float) -> QPainterPath:
    path = QPainterPath()
    pts = [QPointF(x, y) for x, y in s["p"]]
    t = s["t"]
    if t in ("line", "arrow", "ruler"):
        a, b = pts[0], pts[1]
        path.moveTo(a)
        path.lineTo(b)
        ang = math.atan2(b.y() - a.y(), b.x() - a.x())
        if t == "arrow":
            head = max(10.0, w * 5)
            for d in (math.radians(155), math.radians(-155)):
                path.moveTo(b)
                path.lineTo(b + QPointF(math.cos(ang + d) * head, math.sin(ang + d) * head))
        else:
            tick = max(6.0, w * 3)
            nx, ny = -math.sin(ang) * tick, math.cos(ang) * tick
            for p in (a, b):
                path.moveTo(p + QPointF(nx, ny))
                path.lineTo(p - QPointF(nx, ny))
    elif t == "free":
        path.moveTo(pts[0])
        for p in pts[1:]:
            path.lineTo(p)
    elif t in ("rect", "ellipse"):
        r = QRectF(pts[0], pts[1]).normalized()
        path.addRect(r) if t == "rect" else path.addEllipse(r)
    return path


def make_item(s: dict, index: int, w0: float, px_per_mm: float | None) -> QGraphicsItem:
    """One top-level item per shape (its halo underneath, the coloured line on top, a label as a child)."""
    w = s.get("w") or w0
    pen, halo = _pens(s["c"], w)
    t = s["t"]
    if t in ("text", "marker"):
        x, y = s["p"][0]
        size = w * 9
        if t == "marker":
            r = size * 0.85
            path = QPainterPath()
            path.addEllipse(QPointF(x, y), r, r)
            item = QGraphicsPathItem(path)
            item.setPen(QPen(theme.color("draw_halo"), max(1.0, w / 2)))
            item.setBrush(QBrush(theme.color(s["c"])))
            lab = QGraphicsSimpleTextItem(s["s"], item)
            f = QFont()
            f.setPixelSize(max(8, int(size * (0.9 if len(s["s"]) <= 2 else 0.65))))
            f.setBold(True)
            lab.setFont(f)
            lab.setBrush(QBrush(theme.color("draw_halo")))
            br = lab.boundingRect()
            lab.setPos(x - br.width() / 2, y - br.height() / 2)
        else:
            item = QGraphicsPathItem(QPainterPath())
            item.setPen(QPen(Qt.NoPen))
            lab = _label(s["s"], size, s["c"], item)
            lab.setPos(x, y - lab.boundingRect().height() / 2)
            box = QPainterPath()
            box.addRect(lab.mapRectToParent(lab.boundingRect()))
            item.setPath(box)            # a body to click on when selecting
    else:
        path = shape_path(s, w)
        item = QGraphicsPathItem(path)
        item.setPen(halo)
        top = QGraphicsPathItem(path, item)
        top.setPen(pen)
        if t == "ruler":
            mid = QPointF((s["p"][0][0] + s["p"][1][0]) / 2, (s["p"][0][1] + s["p"][1][1]) / 2)
            lab = _label(D.mm_text(D.length_mm(s, px_per_mm)), w * 8, s["c"], item)
            lab.setPos(mid + QPointF(w * 3, -lab.boundingRect().height() - w * 2))
    item.setData(0, index)
    return item


# ---------------------------------------------------------------- the canvas
class Canvas(QGraphicsView):
    def __init__(self, win: "PhotoDrawWindow"):
        super().__init__()
        self.win = win
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setBackgroundBrush(QBrush(theme.color("window")))
        self.pixmap_item: QGraphicsPixmapItem | None = None
        self.temp: dict | None = None
        self.temp_item = None
        self.fit = True
        self._moving = False

    def set_image(self, img: QImage) -> None:
        self.scene().clear()
        self.pixmap_item = self.scene().addPixmap(QPixmap.fromImage(img))
        self.pixmap_item.setZValue(-1)
        self.scene().setSceneRect(self.pixmap_item.boundingRect())
        self.fit_view()

    def fit_view(self) -> None:
        self.fit = True
        if self.pixmap_item is not None:
            self.fitInView(self.pixmap_item, Qt.KeepAspectRatio)

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        if self.fit:
            self.fit_view()

    def wheelEvent(self, e):  # noqa: N802
        f = 1.15 if e.angleDelta().y() > 0 else 1 / 1.15
        self.fit = False
        self.scale(f, f)

    def image_rect(self) -> QRectF:
        return self.pixmap_item.boundingRect() if self.pixmap_item is not None else QRectF()

    # ------------------------------------------------------------ drawing
    def mousePressEvent(self, e):  # noqa: N802
        tool = self.win.tool
        if tool == "select" or not self.win.editable or e.button() != Qt.LeftButton or self.pixmap_item is None:
            self._moving = tool == "select"
            super().mousePressEvent(e)
            return
        p = _clamp(self.mapToScene(e.position().toPoint()), self.image_rect())
        if tool in D.ONE_POINT:
            self.win.place_point(tool, p)
            return
        self.temp = {"t": "line" if tool == "scale" else tool, "c": self.win.colour, "p": [[p.x(), p.y()]],
                     "w": self.win.w0, "scale": tool == "scale"}
        if tool != "free":
            self.temp["p"].append([p.x(), p.y()])
        self._show_temp()

    def mouseMoveEvent(self, e):  # noqa: N802
        if self.temp is None:
            super().mouseMoveEvent(e)
            return
        p = _clamp(self.mapToScene(e.position().toPoint()), self.image_rect())
        if self.temp["t"] == "free":
            last = self.temp["p"][-1]
            if math.hypot(p.x() - last[0], p.y() - last[1]) >= max(1.0, self.win.w0 / 2):
                self.temp["p"].append([p.x(), p.y()])
        else:
            self.temp["p"][1] = [p.x(), p.y()]
        self._show_temp()

    def mouseReleaseEvent(self, e):  # noqa: N802
        if self.temp is None:
            super().mouseReleaseEvent(e)
            if self._moving:
                self._moving = False
                self.win.items_moved()
            return
        shape, self.temp = self.temp, None
        if self.temp_item is not None:
            self.scene().removeItem(self.temp_item)
            self.temp_item = None
        self.win.finish_stroke(shape)

    def _show_temp(self) -> None:
        if self.temp_item is not None:
            self.scene().removeItem(self.temp_item)
            self.temp_item = None
        s = {k: v for k, v in self.temp.items() if k != "scale"}
        if s["t"] == "free" and len(s["p"]) < 2:
            s = {**s, "p": s["p"] * 2}
        self.temp_item = make_item(s, -1, self.win.w0, self.win.px_per_mm)
        self.scene().addItem(self.temp_item)


# ---------------------------------------------------------------- the window
class PhotoDrawWindow(QDialog):
    def __init__(self, db, user, path: str, case_number: str = "", cassette_keys: list[str] | None = None,
                 parent=None):
        super().__init__(parent)
        self.db, self.user, self.path, self.case_number = db, user, str(path), case_number or ""
        self.keys = list(cassette_keys or [])
        self.editable = D.may_draw(user)
        self.key = D.photo_key(self.path)
        self.setWindowTitle(f"{TITLE} – {self.case_number} – {Path(self.path).name}".replace(" –  –", " –"))
        self.resize(1100, 820)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self.tool = "select"
        self.colour = D.DEFAULT_COLOUR
        self.shapes: list[dict] = []
        self.px_per_mm: float | None = None
        self.rev: int | None = None
        self.saved_state = None
        self.undo_stack: list = []
        self.redo_stack: list = []
        self.w0 = 3.0
        self.ok = False
        self.items: list = []                    # the shapes' graphics items, in the order of self.shapes

        lay = QVBoxLayout(self)
        strip = QHBoxLayout()
        self.l_draw = QLabel("<b>Crtaj:</b>")
        strip.addWidget(self.l_draw)
        self.tool_group = QButtonGroup(self)
        self.tool_group.setExclusive(True)
        self.tool_buttons: dict[str, QToolButton] = {}
        for key, text, tip in TOOLS:
            b = QToolButton(text=text)
            b.setCheckable(True)
            b.setToolTip(tip or text)
            b.setToolButtonStyle(Qt.ToolButtonTextOnly)
            self.tool_group.addButton(b)
            self.tool_buttons[key] = b
            b.clicked.connect(lambda _c=False, k=key: self.set_tool(k))
            strip.addWidget(b)
        self.tool_buttons["select"].setChecked(True)
        self.colour_box = QComboBox()
        for token, name in D.COLOURS.items():
            pm = QPixmap(14, 14)
            pm.fill(theme.color(token))
            self.colour_box.addItem(QIcon(pm), name, token)
        self.colour_box.setCurrentIndex(self.colour_box.findData(D.DEFAULT_COLOUR))
        self.colour_box.currentIndexChanged.connect(self._colour_picked)
        strip.addWidget(self.colour_box)
        self.b_undo = QToolButton(text="↶ Poništi")
        self.b_undo.setToolTip("Poništi (Ctrl+Z)")
        self.b_undo.clicked.connect(self.undo)
        self.b_redo = QToolButton(text="↷ Ponovi")
        self.b_redo.setToolTip("Ponovi (Ctrl+Y)")
        self.b_redo.clicked.connect(self.redo)
        self.b_delete = QToolButton(text="Obriši izabrano")
        self.b_delete.setToolTip("Obriši izabrane oblike (Delete)")
        self.b_delete.clicked.connect(self.delete_selected)
        for b in (self.b_undo, self.b_redo, self.b_delete):
            strip.addWidget(b)
        strip.addStretch(1)
        self.show_box = QCheckBox("Prikaži crtež")
        self.show_box.setChecked(True)
        self.show_box.toggled.connect(self._show_drawing)
        strip.addWidget(self.show_box)
        lay.addLayout(strip)

        self.canvas = Canvas(self)
        lay.addWidget(self.canvas, 1)
        self.info = QLabel()
        self.info.setWordWrap(True)
        theme.set_tone(self.info, "muted")
        lay.addWidget(self.info)
        self.warn = QLabel()
        self.warn.setWordWrap(True)
        theme.set_tone(self.warn, "warn")
        self.warn.hide()
        lay.addWidget(self.warn)
        row = QHBoxLayout()
        self.b_fit = QPushButton("Uklopi u prozor")
        self.b_fit.clicked.connect(self.canvas.fit_view)
        self.b_windows = QPushButton("Otvori u Windows pregledaču")
        self.b_windows.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.path)))
        self.b_copy = QPushButton("Sačuvaj kopiju sa crtežom…")
        self.b_copy.setToolTip("PNG ili JPG sa ucrtanim crtežom, gde izaberete (original se ne menja)")
        self.b_copy.clicked.connect(self.save_copy)
        for b in (self.b_fit, self.b_windows, self.b_copy):
            row.addWidget(b)
        row.addStretch(1)
        self.b_save = QPushButton("Sačuvaj crtež")
        self.b_save.clicked.connect(self.save)
        self.b_close = QPushButton("Zatvori")
        self.b_close.clicked.connect(self.reject)
        row.addWidget(self.b_save)
        row.addWidget(self.b_close)
        lay.addLayout(row)
        for seq, slot in ((QKeySequence.Undo, self.undo), (QKeySequence.Redo, self.redo),
                          (QKeySequence("Ctrl+Y"), self.redo), (QKeySequence.Delete, self.delete_selected)):
            QShortcut(seq, self, activated=slot)
        for w in (self.l_draw, *self.tool_buttons.values(), self.colour_box, self.b_undo, self.b_redo,
                  self.b_delete, self.b_save):
            w.setVisible(self.editable)
        self.ok = self._load()

    # ------------------------------------------------------------ loading
    def _load(self) -> bool:
        r = QImageReader(self.path)
        r.setAutoTransform(True)                # the same orientation as the thumbnails
        img = r.read()
        if img.isNull():
            return False
        self.image = img
        self.w0 = base_width(img.width(), img.height())
        self.items = []
        self.canvas.set_image(img)
        try:
            rec = D.get(self.db.conn, self.key)
        except storage.Errors:
            rec = None
            self.warn.setText("Baza trenutno nije dostupna – crtež se ne može učitati ni sačuvati.")
            self.warn.show()
        self.record = rec
        if rec:
            self.shapes = rec["shapes"]
            self.px_per_mm = rec["px_per_mm"]
            self.rev = rec["rev"]
            if D.replaced(rec, self.path):
                self.warn.setText("Pažnja: fotografija nije ista datoteka na kojoj je crtež napravljen (druga "
                                  "veličina) – crtež možda ne stoji na pravom mestu.")
                self.warn.show()
        self.saved_state = self._state()
        self.redraw()
        return True

    def _state(self) -> str:
        return json.dumps([self.shapes, self.px_per_mm], sort_keys=True)

    def dirty(self) -> bool:
        return self.editable and self._state() != self.saved_state

    # ------------------------------------------------------------ drawing
    def redraw(self) -> None:
        sc = self.canvas.scene()
        for it in self.items:
            sc.removeItem(it)
        self.items = []                          # kept here: PySide must not drop the items' wrappers
        for i, s in enumerate(self.shapes):
            it = make_item(s, i, self.w0, self.px_per_mm)
            movable = self.editable and self.tool == "select"
            it.setFlag(QGraphicsItem.ItemIsSelectable, movable)
            it.setFlag(QGraphicsItem.ItemIsMovable, movable)
            it.setVisible(self.show_box.isChecked())
            sc.addItem(it)
            self.items.append(it)
        self._update_info()

    def _update_info(self) -> None:
        bits = []
        if self.px_per_mm:
            bits.append(f"Razmera: {self.px_per_mm:.2f} px/mm".replace(".", ","))
        elif self.editable:
            bits.append("Razmera nije postavljena (Postavi razmeru… za dužine u mm)")
        rec = getattr(self, "record", None)
        if rec and rec.get("at"):
            at = rec["at"]
            bits.append(f"Crtež sačuvao/la {rec.get('by_name') or rec.get('by_user') or ''}, "
                        f"{at[8:10]}.{at[5:7]}.{at[:4]}. u {at[11:16]}")
        if not self.editable:
            bits.append(f"Samo pregled. {DRAW_HINT}")
        if self.dirty():
            bits.append("Ima nesačuvanih izmena")
        self.info.setText(" · ".join(bits))
        self.b_undo.setEnabled(bool(self.undo_stack))
        self.b_redo.setEnabled(bool(self.redo_stack))

    def _push(self) -> None:
        self.undo_stack.append((copy.deepcopy(self.shapes), self.px_per_mm))
        del self.undo_stack[:-200]
        self.redo_stack.clear()

    def set_tool(self, key: str) -> None:
        self.tool = key
        self.tool_buttons[key].setChecked(True)
        self.canvas.setDragMode(QGraphicsView.RubberBandDrag if key == "select" else QGraphicsView.NoDrag)
        self.canvas.setCursor(Qt.ArrowCursor if key == "select" else Qt.CrossCursor)
        self.redraw()

    def _colour_picked(self, _i=None) -> None:
        self.colour = self.colour_box.currentData()
        sel = self.selected()
        if sel and self.tool == "select":
            self._push()
            for i in sel:
                self.shapes[i]["c"] = self.colour
            self.redraw()

    def _show_drawing(self, on: bool) -> None:
        for it in self.items:
            it.setVisible(on)

    def add_shape(self, s: dict) -> None:
        try:
            s = D.clean_shape(s)
        except ValueError:
            return
        self._push()
        self.shapes.append(s)
        self.redraw()

    def finish_stroke(self, s: dict) -> None:
        is_scale = s.pop("scale", False)
        if s["t"] in D.TWO_POINTS and D.length_px(s) < 3:
            return
        if s["t"] == "free" and len(s["p"]) < 2:
            return
        if is_scale:
            self.set_scale(D.length_px(s))
            return
        self.add_shape(s)
        if s["t"] == "ruler" and not self.px_per_mm:
            self.info.setText("Dužina je „? mm” dok se ne postavi razmera (Postavi razmeru…).")

    def set_scale(self, length_pixels: float) -> None:
        mm, ok = QInputDialog.getDouble(self, "Razmera fotografije", "Koliko mm je linija koju ste povukli?",
                                        10.0, D.MIN_MM, D.MAX_MM, 1)
        if not ok:
            return
        try:
            ppm = D.scale_from(length_pixels, mm)
        except D.DrawError as e:
            QMessageBox.warning(self, TITLE, str(e))
            return
        self._push()
        self.px_per_mm = ppm
        self.redraw()

    def place_point(self, tool: str, p: QPointF) -> None:
        if tool == "text":
            text, ok = QInputDialog.getText(self, "Tekst na fotografiji", "Tekst:")
        else:
            default = D.next_marker(self.shapes, self.keys)
            choices = [default] + [k for k in self.keys if k != default]
            text, ok = QInputDialog.getItem(self, "Oznaka kalupa", "Kalup (ključ kaseta):", choices, 0, True)
        if ok and str(text).strip():
            self.add_shape({"t": tool, "c": self.colour, "p": [[p.x(), p.y()]], "s": str(text), "w": self.w0})

    def selected(self) -> list[int]:
        return sorted(it.data(0) for it in self.items if it.isSelected())

    def items_moved(self) -> None:
        moved = [(it.data(0), it.pos()) for it in self.items if it.pos().x() or it.pos().y()]
        if not moved:
            return
        keep = self.selected()
        self._push()
        for i, d in moved:
            self.shapes[i]["p"] = [[round(x + d.x(), 1), round(y + d.y(), 1)] for x, y in self.shapes[i]["p"]]
        self.redraw()
        for it in self.items:
            if it.data(0) in keep:
                it.setSelected(True)

    def delete_selected(self) -> None:
        sel = set(self.selected())
        if not sel or not self.editable:
            return
        self._push()
        self.shapes = [s for i, s in enumerate(self.shapes) if i not in sel]
        self.redraw()

    def undo(self) -> None:
        if not self.undo_stack or not self.editable:
            return
        self.redo_stack.append((copy.deepcopy(self.shapes), self.px_per_mm))
        self.shapes, self.px_per_mm = self.undo_stack.pop()
        self.redraw()

    def redo(self) -> None:
        if not self.redo_stack or not self.editable:
            return
        self.undo_stack.append((copy.deepcopy(self.shapes), self.px_per_mm))
        self.shapes, self.px_per_mm = self.redo_stack.pop()
        self.redraw()

    # ------------------------------------------------------------ saving
    def save(self) -> bool:
        try:
            size = Path(self.path).stat().st_size
        except OSError:
            size = None
        try:
            self.rev = D.save(self.db.conn, self.user, self.key, self.shapes, self.px_per_mm, self.case_number,
                              Path(self.path).name, size, expected_rev=self.rev or 0)
        except D.Conflict as e:
            ans = QMessageBox.question(self, TITLE, f"{e}\n\nZameniti njegov crtež vašim? (Ne = učitaj njegov)",
                                       QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel)
            if ans == QMessageBox.Yes:
                self.rev = D.get(self.db.conn, self.key)["rev"]
                return self.save()
            if ans == QMessageBox.No:
                self.undo_stack.clear()
                self.redo_stack.clear()
                self._load()
            return False
        except D.DrawError as e:
            QMessageBox.warning(self, TITLE, str(e))
            return False
        except storage.Errors:
            QMessageBox.information(self, TITLE, "Baza trenutno nije dostupna, crtež nije sačuvan. Pokušajte "
                                                 "ponovo za nekoliko trenutaka.")
            return False
        self.record = D.get(self.db.conn, self.key)
        self.saved_state = self._state()
        self._update_info()
        return True

    def flattened(self) -> QImage:
        """The photo with the drawing burnt in, at the photo's own size (for the copy only)."""
        sc = self.canvas.scene()
        sc.clearSelection()
        shown = self.show_box.isChecked()
        self._show_drawing(True)
        out = QImage(self.image.size(), QImage.Format_RGB32)
        p = QPainter(out)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        rect = self.canvas.image_rect()
        sc.render(p, QRectF(0, 0, out.width(), out.height()), rect)
        p.end()
        self._show_drawing(shown)
        return out

    def save_copy(self) -> None:
        pics = QStandardPaths.writableLocation(QStandardPaths.PicturesLocation) or str(Path.home())
        name = f"{Path(self.path).stem}_crtez.jpg"
        target, _f = QFileDialog.getSaveFileName(self, "Sačuvaj kopiju sa crtežom", str(Path(pics) / name),
                                                 "JPG (*.jpg *.jpeg);;PNG (*.png)")
        if not target:
            return
        if Path(target).suffix.lower() not in (".jpg", ".jpeg", ".png"):
            target += ".jpg"
        if D.in_photo_folder(target) or Path(target).resolve() == Path(self.path).resolve():
            QMessageBox.warning(self, TITLE, "Kopija se ne čuva u folder fotografija (indeks bi je uzeo kao novu "
                                             "fotografiju slučaja). Izaberite drugo mesto, npr. Slike ili Desktop.")
            return
        img = self.flattened()
        if not img.save(target, None, 92):
            QMessageBox.warning(self, TITLE, f"Kopija nije sačuvana: {target}")
            return
        QMessageBox.information(self, TITLE, f"Sačuvano: {target}")

    def reject(self):
        if self.dirty():
            ans = QMessageBox.question(self, TITLE, "Sačuvati crtež?",
                                       QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
            if ans == QMessageBox.Cancel:
                return
            if ans == QMessageBox.Save and not self.save():
                return
        super().reject()


# ---------------------------------------------------------------- the photo list's hooks (ui/photos.py)
def case_keys_of(win) -> list[str]:
    """The cassette keys of the case open in the window („Ključ kaseta”, also in the boxes of a range)."""
    form = getattr(win, "form", None)
    answers = getattr(form, "answers", None) or getattr(win, "answers", None) or {}
    texts = [answers.get("gross_cassettes") or ""]
    try:
        from .. import gross
        texts += [p.get("gross_cassettes") or "" for p in gross.parts(answers)]
    except Exception:  # noqa: BLE001 - no range boxes
        pass
    keys: list[str] = []
    for t in texts:
        for k in D.cassette_keys(str(t)):
            if k not in keys:
                keys.append(k)
    return keys


def open_photo(panel, path: str, case_number: str = "") -> bool:
    """Opens the photo in the drawing window; False when it is not for here (a video, an unreadable file, no
    database) – the caller then hands it to Windows as before."""
    win = panel.window()
    db = getattr(win, "db", None)
    if db is None or not QImageReader(str(path)).canRead():
        return False
    d = PhotoDrawWindow(db, getattr(win, "user", None), path, case_number, case_keys_of(win), win)
    if not d.ok:
        return False
    d.exec()
    mark_drawn(panel)
    return True


DRAWN_MARK = "✎ "


def mark_drawn(panel) -> None:
    """Puts „✎” in front of the photos of the list that have a drawing."""
    db = getattr(panel.window(), "db", None)
    view = getattr(panel, "view", None)
    if db is None or view is None or not view.count():
        return
    items = [view.item(i) for i in range(view.count())]
    keys = {}
    for it in items:
        p = it.data(Qt.UserRole)
        if p:
            keys[D.photo_key(p)] = it
    try:
        drawn = D.drawn_keys(db.conn, keys)
    except storage.Errors:
        return
    for k, it in keys.items():
        text = it.text()
        has = text.startswith(DRAWN_MARK)
        if (k in drawn) != has:
            it.setText(DRAWN_MARK + text if k in drawn else text[len(DRAWN_MARK):])
