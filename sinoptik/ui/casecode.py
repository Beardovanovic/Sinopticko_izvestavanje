"""Case code on paper and from a USB scanner (v0.42).

Printing: „Štampa ▾” → „Štampaj makroskopski opis…” (the grossing sheet that travels with the slides, the code on
every page) and „Štampaj kod slučaja…” (only the code; one copy, or several on an A4 sheet to cut out). Both go
through the standard Windows print dialog, so any office printer and plain paper will do. The code is a QR code
(2D scanners, phones) next to a Code 128 barcode (cheap 1D scanners), with the number in large letters.

The code is always at the same place of the A4 sheet, measured from the edge of the paper: the cell chosen in
Podešavanja → Položaj koda na A4… (PositionDialog, shared by all computers); the text of the sheet flows around it.

Reading: ScanFilter watches the keyboard of the whole program and recognises a keyboard-mode scanner by its
speed (sinoptik.casecode.ScanDetector); the scanned characters never reach the field that has focus.
"""
from __future__ import annotations

import time
from datetime import datetime

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QKeyEvent, QPainter, QPen, QTextLayout, QTextOption
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
                               QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from .. import casecode, code128, qrcode
from ..casecode import (BAR_HEIGHT_MM, BAR_MODULE_MM, BAR_QUIET, GAP_MM, NUMBER_MM, QR_MODULE_MM, QR_QUIET,
                        code_size_mm)

SLIP_W_MM, SLIP_H_MM = 95.0, 27.0
TEXT_PAD_MM = 3.0            # free space between the code and the text around it


def paint_code(p: QPainter, x: float, y: float, dpmm: float, number: str) -> tuple[float, float]:
    """Draws the code block with its top-left corner at (x, y) device pixels; dpmm = device pixels per mm.
    Returns the size drawn (device pixels). Modules are whole device pixels, so bars keep their exact widths."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, False)
    p.setPen(Qt.NoPen)
    black = QColor(0, 0, 0)
    qr = qrcode.encode(number)
    qm = max(1, round(QR_MODULE_MM * dpmm))
    qsize = (len(qr) + 2 * QR_QUIET) * qm
    for r, row in enumerate(qr):
        for c, v in enumerate(row):
            if v:
                p.fillRect(int(x) + (c + QR_QUIET) * qm, int(y) + (r + QR_QUIET) * qm, qm, qm, black)
    bars = code128.modules(number)
    bm = max(1, round(BAR_MODULE_MM * dpmm))
    bx = int(x) + qsize + round(GAP_MM * dpmm) + BAR_QUIET * bm
    by = int(y) + QR_QUIET * qm
    bh = round(BAR_HEIGHT_MM * dpmm)
    i = 0
    while i < len(bars):                     # one rectangle per bar
        if bars[i]:
            j = i
            while j < len(bars) and bars[j]:
                j += 1
            p.fillRect(bx + i * bm, by, (j - i) * bm, bh, black)
            i = j
        else:
            i += 1
    bwidth = (len(bars) + 2 * BAR_QUIET) * bm
    font = QFont("Arial")                    # the number in large letters under the bars
    font.setBold(True)
    font.setPixelSize(max(1, round(NUMBER_MM * dpmm)))
    p.setFont(font)
    p.setPen(QPen(black))
    ty = by + bh + round(0.8 * dpmm)
    p.drawText(QRectF(bx - BAR_QUIET * bm, ty, bwidth, font.pixelSize() * 1.3), Qt.AlignHCenter | Qt.AlignTop, number)
    p.restore()
    return qsize + round(GAP_MM * dpmm) + bwidth, qsize


def _dpmm(device) -> float:
    return device.resolution() / 25.4


def _paper(p: QPainter, device) -> None:
    """From here on the painter's (0, 0) is the corner of the paper, not of the printable area."""
    r = device.pageLayout().paintRectPixels(device.resolution())
    p.translate(-r.left(), -r.top())


def shared_cell(db) -> tuple[int, int]:
    try:
        return casecode.parse_cell(db.setting(casecode.POSITION_KEY) if db is not None else None)
    except Exception:  # noqa: BLE001 - the shared database is away: the default place
        return casecode.default_cell()


def paint_at_cell(p: QPainter, dpmm: float, cell: tuple[int, int], number: str) -> QRectF:
    """The code at its cell (paper coordinates); returns its rectangle in device pixels."""
    x, y, w, h = casecode.code_rect_mm(cell, number)
    paint_code(p, x * dpmm, y * dpmm, dpmm, number)
    return QRectF(x * dpmm, y * dpmm, w * dpmm, h * dpmm)


# ---------------------------------------------------------------- slips

def slips_per_page(device) -> tuple[int, int]:
    d = _dpmm(device)
    r = device.pageLayout().paintRectPixels(device.resolution())
    return max(1, int(r.width() // (SLIP_W_MM * d))), max(1, int(r.height() // (SLIP_H_MM * d)))


def print_slips(device, number: str, copies: int = 1, cell: tuple[int, int] | None = None) -> int:
    """One copy: the code at `cell` of the sheet. More: a grid of slips with dashed cutting lines (its own layout).
    Returns the number of pages."""
    d = _dpmm(device)
    p = QPainter(device)
    if copies <= 1:
        try:
            _paper(p, device)
            paint_at_cell(p, d, cell or casecode.default_cell(), number)
        finally:
            p.end()
        return 1
    cols, rows = slips_per_page(device)
    per_page = cols * rows
    w, h = SLIP_W_MM * d, SLIP_H_MM * d
    cw, ch = code_size_mm(number)
    pages = 0
    try:
        for k in range(copies):
            if k and k % per_page == 0:
                device.newPage()
            if k % per_page == 0:
                pages += 1
            i = k % per_page
            sx, sy = (i % cols) * w, (i // cols) * h
            pen = QPen(QColor(150, 150, 150))
            pen.setStyle(Qt.DashLine)
            pen.setWidthF(max(1.0, 0.2 * d))
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(sx, sy, w, h))
            paint_code(p, sx + (w - cw * d) / 2, sy + (h - ch * d) / 2, d, number)
    finally:
        p.end()
    return pages


# ---------------------------------------------------------------- grossing sheet

def gross_sheet_text(window) -> str:
    from .. import gross
    return "\n".join(gross.gross_lines(window.protocol, window.answers))


def body_rect(dpmm: float) -> QRectF:
    """Where the text of the sheet goes (paper coordinates): inside the 1 cm band, above the footer."""
    e = casecode.EDGE_MM
    return QRectF(e * dpmm, e * dpmm, (casecode.PAGE_W_MM - 2 * e) * dpmm, (casecode.PAGE_H_MM - 2 * e - 8) * dpmm)


def flow_lines(paragraphs: list[tuple[str, QFont]], body: QRectF, reserved: QRectF, device) -> list[list]:
    """Lays the text out line by line around `reserved` (the code with some free space): a line that would cross
    it gets the wider free part beside it. Returns per page a list of (layout, line) already positioned."""
    pages: list[list] = [[]]
    y = body.top()
    left = QRectF(body.left(), 0, max(0.0, reserved.left() - body.left()), 0)
    right = QRectF(reserved.right(), 0, max(0.0, body.right() - reserved.right()), 0)
    beside = left if left.width() >= right.width() else right
    for text, font in paragraphs:
        fm = QFontMetricsF(font, device)
        lh = fm.lineSpacing()
        layout = QTextLayout(text, font, device)
        opt = QTextOption()
        opt.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(opt)
        layout.beginLayout()
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            while True:
                if y + lh > body.bottom():
                    pages.append([])
                    y = body.top()
                if y < reserved.bottom() and y + lh > reserved.top():      # this line is level with the code
                    if beside.width() < 20 * fm.averageCharWidth():           # no room beside it: go below
                        y = reserved.bottom()
                        continue
                    x, width = beside.left(), beside.width()
                else:
                    x, width = body.left(), body.width()
                break
            line.setLineWidth(width)
            line.setPosition(QPointF(x, y))
            pages[-1].append((layout, line))
            y += lh
        layout.endLayout()
    return pages


def print_gross(device, case_number: str, info: list[tuple[str, str]], text: str,
                cell: tuple[int, int] | None = None) -> int:
    """The Makroskopski opis sheet: the code at its cell on every page; title, case data and the text flow around
    it, over as many pages as needed; a footer with the case and page. Returns the number of pages."""
    number = casecode.content(case_number)
    cell = cell or casecode.default_cell()
    d = _dpmm(device)
    x, y, w, h = casecode.code_rect_mm(cell, number)
    pad = TEXT_PAD_MM
    reserved = QRectF((x - pad) * d, (y - pad) * d, (w + 2 * pad) * d, (h + 2 * pad) * d)
    body = body_rect(d)
    title = QFont("Arial")
    title.setBold(True)
    title.setPixelSize(max(1, round(5 * d)))
    small = QFont("Arial")
    small.setPixelSize(max(1, round(3.5 * d)))
    normal = QFont("Arial")
    normal.setPixelSize(max(1, round(3.9 * d)))          # ~11 pt
    paras = [("MAKROSKOPSKI OPIS", title)]
    paras += [(f"{label}: {value}", small) for label, value in info if value]
    paras.append(("", small))
    paras += [(ln, normal) for ln in (text or "(Makroskopski opis nije unet.)").split("\n")]
    pages = flow_lines(paras, body, reserved, device)
    p = QPainter(device)
    try:
        _paper(p, device)
        for n, lines in enumerate(pages):
            if n:
                device.newPage()
            paint_at_cell(p, d, cell, number)
            p.setPen(QColor(0, 0, 0))
            for layout, line in lines:
                line.draw(p, QPointF(0, 0))
            p.setFont(small)
            p.drawText(QRectF(body.left(), body.bottom() + 2 * d, body.width(), 5 * d),
                       Qt.AlignRight | Qt.AlignVCenter, f"{case_number} · strana {n + 1}/{len(pages)}")
    finally:
        p.end()
    return len(pages)


# ---------------------------------------------------------------- position on A4 (Podešavanja)

class GridPicker(QWidget):
    """A portrait A4 sheet in 1 cm cells, numbered in cm. A click sets the cell of the code's top-left corner;
    the footprint is shown with a preview of the code, and is kept out of the 1 cm band along the edges."""
    changed = Signal(int, int)
    PX = 22                                   # screen pixels per cm
    MARGIN = 24                               # room for the cm numbers

    def __init__(self, cell: tuple[int, int], parent=None):
        super().__init__(parent)
        self.cell = casecode.clamp(*cell)
        self.setFixedSize(self.MARGIN + casecode.PAGE_W_MM / 10 * self.PX + 4,
                          self.MARGIN + casecode.PAGE_H_MM / 10 * self.PX + 4)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Kliknite polje u kome počinje kod (gornji levi ugao). Brojevi su centimetri od ivice "
                        "papira; siva ivica od 1 cm se ne štampa.")
        dpmm = 12.0                           # the preview: drawn sharp, then scaled to the cells
        w, h = code_size_mm(casecode.LONGEST)
        self.preview = QImage(int(w * dpmm) + 2, int(h * dpmm) + 2, QImage.Format_RGB32)
        self.preview.fill(0xFFFFFF)
        pp = QPainter(self.preview)
        paint_code(pp, 0, 0, dpmm, "1234/26")
        pp.end()

    def cell_at(self, pos) -> tuple[int, int]:
        return int((pos.x() - self.MARGIN) // self.PX), int((pos.y() - self.MARGIN) // self.PX)

    def set_cell(self, col: int, row: int) -> None:
        self.cell = casecode.clamp(col, row)
        self.changed.emit(*self.cell)
        self.update()

    def mousePressEvent(self, e):
        col, row = self.cell_at(e.position())
        if 0 <= col < casecode.GRID_COLS and 0 <= row < casecode.GRID_ROWS:
            self.set_cell(col, row)

    def paintEvent(self, _e):
        p = QPainter(self)
        m, px = self.MARGIN, self.PX
        pw, ph = casecode.PAGE_W_MM / 10 * px, casecode.PAGE_H_MM / 10 * px
        p.fillRect(QRectF(m, m, pw, ph), QColor(255, 255, 255))
        edge = casecode.EDGE_MM / 10 * px
        grey = QColor(225, 225, 225)
        for r in (QRectF(m, m, pw, edge), QRectF(m, m + ph - edge, pw, edge),
                  QRectF(m, m, edge, ph), QRectF(m + pw - edge, m, edge, ph)):
            p.fillRect(r, grey)
        p.setPen(QPen(QColor(200, 200, 200)))
        for c in range(casecode.GRID_COLS + 1):
            p.drawLine(QPointF(m + c * px, m), QPointF(m + c * px, m + ph))
        for r in range(casecode.GRID_ROWS + 1):
            p.drawLine(QPointF(m, m + r * px), QPointF(m + pw, m + r * px))
        p.setPen(QPen(QColor(90, 90, 90)))
        f = QFont()
        f.setPixelSize(9)
        p.setFont(f)
        for c in range(0, casecode.GRID_COLS + 1, 2):
            p.drawText(QRectF(m + c * px - 10, 2, 20, m - 4), Qt.AlignCenter, str(c))
        for r in range(0, casecode.GRID_ROWS + 1, 2):
            p.drawText(QRectF(0, m + r * px - 8, m - 3, 16), Qt.AlignRight | Qt.AlignVCenter, str(r))
        fw, fh = casecode.footprint()
        col, row = self.cell
        foot = QRectF(m + col * px, m + row * px, fw * px, fh * px)
        p.fillRect(foot, QColor(200, 225, 255))
        w, h = code_size_mm(casecode.LONGEST)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.drawImage(QRectF(foot.left(), foot.top(), w / 10 * px, h / 10 * px), self.preview)
        p.setPen(QPen(QColor(30, 100, 200), 2))
        p.drawRect(foot)
        p.setPen(QPen(QColor(0, 0, 0)))
        p.drawRect(QRectF(m, m, pw, ph))
        p.end()


class PositionDialog(QDialog):
    """Podešavanja → Položaj koda na A4…: one place for the code on every printed sheet, for all computers."""

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Položaj koda na A4")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Kod slučaja se na svakom listu (makroskopski opis, jedan kod slučaja) štampa na istom "
                             "mestu.<br>Kliknite polje gornjeg levog ugla koda; polja su centimetri od ivice papira. "
                             "Važi za sve računare."))
        self.grid = GridPicker(shared_cell(db), self)
        lay.addWidget(self.grid, 0, Qt.AlignHCenter)
        self.where = QLabel()
        lay.addWidget(self.where)
        self.grid.changed.connect(lambda c, r: self._show())
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Save).setText("Sačuvaj")
        bb.button(QDialogButtonBox.Cancel).setText("Odustani")
        self.b_default = QPushButton("Podrazumevano (gore desno)")
        self.b_default.clicked.connect(lambda: self.grid.set_cell(*casecode.default_cell()))
        bb.addButton(self.b_default, QDialogButtonBox.ResetRole)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._show()

    def _show(self):
        col, row = self.grid.cell
        fw, fh = casecode.footprint()
        self.where.setText(f"Kod počinje {col} cm od leve i {row} cm od gornje ivice papira "
                           f"(zauzima oko {fw} × {fh} cm).")

    def save(self):
        self.db.set_setting(casecode.POSITION_KEY, casecode.cell_text(*self.grid.cell))
        self.accept()


def show_position_dialog(window) -> None:
    if window._settings_allowed():
        PositionDialog(window.db, window).exec()


# ---------------------------------------------------------------- dialogs (main window)

def _number_or_warn(parent, case_number: str) -> str | None:
    number = casecode.content(case_number)
    if not number:
        QMessageBox.warning(parent, "Kod slučaja", "Unesite ispravan broj slučaja (npr. 1234/26) pre štampe koda.")
    return number or None


def _printer(parent, title: str):
    from PySide6.QtGui import QPageSize
    from PySide6.QtPrintSupport import QPrintDialog, QPrinter
    printer = QPrinter(QPrinter.HighResolution)
    printer.setPageSize(QPageSize(QPageSize.A4))
    dlg = QPrintDialog(printer, parent)
    dlg.setWindowTitle(title)
    return printer if dlg.exec() == QDialog.Accepted else None


class SlipDialog(QDialog):
    def __init__(self, number: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Štampaj kod slučaja")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Kod slučaja <b>{number}</b> (QR kod i bar kod). Jedan primerak se štampa na mestu "
                             "izabranom u Podešavanja → Položaj koda na A4; više primeraka staje na jedan A4 list, "
                             "sa isprekidanim linijama za sečenje."))
        form = QFormLayout()
        self.copies = QSpinBox(minimum=1, maximum=100, value=1)
        form.addRow("Broj primeraka:", self.copies)
        lay.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Štampaj…")
        bb.button(QDialogButtonBox.Cancel).setText("Odustani")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


def print_slip_dialog(window) -> None:
    number = _number_or_warn(window, window.f_case.text())
    if not number:
        return
    d = SlipDialog(number, window)
    if not d.exec():
        return
    printer = _printer(window, "Štampa koda slučaja")
    if printer is not None:
        print_slips(printer, number, d.copies.value(), shared_cell(window.db))
        window.statusBar().showMessage(f"Kod slučaja {number} je poslat na štampu.", 5000)


def print_gross_dialog(window) -> None:
    case_number = window.f_case.text().strip()
    if not _number_or_warn(window, case_number):
        return
    text = gross_sheet_text(window)
    if not text.strip():
        if QMessageBox.question(window, "Makroskopski opis",
                                "Makroskopski opis ovog slučaja još nije unet. Štampati list samo sa kodom?") \
                != QMessageBox.Yes:
            return
    printer = _printer(window, "Štampa makroskopskog opisa")
    if printer is None:
        return
    info = [("Broj slučaja", case_number), ("ID pacijenta", window.f_pid.text().strip()),
            ("Protokol", getattr(window.protocol, "title", "")),
            ("Odštampano", datetime.now().strftime("%d.%m.%Y. %H:%M"))]
    print_gross(printer, case_number, info, text, shared_cell(window.db))
    window.statusBar().showMessage(f"Makroskopski opis {case_number} je poslat na štampu.", 5000)


# ---------------------------------------------------------------- scanner

def ensure_scan_filter() -> "ScanFilter":
    """The one scanner filter of the program (installed once, however many main windows are opened)."""
    global _FILTER
    if _FILTER is None:
        _FILTER = ScanFilter()
        QApplication.instance().installEventFilter(_FILTER)
    return _FILTER


_FILTER: "ScanFilter | None" = None


_MODIFIERS = {Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_AltGr, Qt.Key_CapsLock,
              Qt.Key_NumLock}


class ScanFilter(QObject):
    """Application-wide filter: recognises a scanner burst, eats it, and calls on_scan(number, ask) where ask is
    True when the user used the keyboard or mouse in the program within the last minute (casecode.decide).

    It only listens while `window` is the active window and no dialog, menu or lock screen is open; then keys go
    through untouched. Keys held back while a burst might still be a scan are given back in order to the widget
    they were meant for as soon as it is clear they are typing."""

    def __init__(self, window: QWidget | None = None, on_scan=None, clock=time.monotonic):
        super().__init__(window or QApplication.instance())
        self.window = window          # None: whichever main window is active (one filter for the whole program)
        self.on_scan = on_scan
        self.clock = clock
        self.det = casecode.ScanDetector()
        self.last_input: float | None = clock()       # the program has just started: someone is at it
        self._replaying = False
        self.timer = QTimer(self, singleShot=True, interval=int(casecode.MAX_GAP * 1000) + 15)
        self.timer.timeout.connect(self._timeout)

    # --- helpers
    def listening(self) -> bool:
        app = QApplication.instance()
        win = app.activeWindow()
        if self.window is not None:
            ok = win is self.window
        else:
            ok = win is not None and hasattr(win, "open_scanned")
        return (ok and app.activeModalWidget() is None and app.activePopupWidget() is None
                and not getattr(win, "_locked", False))

    def _deliver(self, number: str, ask: bool, win) -> None:
        if self.on_scan is not None:
            self.on_scan(number, ask)
        elif win is not None and hasattr(win, "open_scanned"):
            win.open_scanned(number, ask)

    def _give_back(self, keys) -> None:
        if not keys:
            return
        self._replaying = True
        try:
            for k in keys:
                target, ev = k.payload
                try:
                    QApplication.sendEvent(target, ev)
                except RuntimeError:                      # the widget is gone
                    pass
        finally:
            self._replaying = False
        self.last_input = self.clock()                   # they were the user's own keys

    def _timeout(self):
        keys = self.det.flush_due(self.clock() + 1.0)   # the timer means the gap has passed
        self._give_back(keys)

    # --- events
    def eventFilter(self, obj, ev):
        t = ev.type()
        if t in (QEvent.MouseButtonPress, QEvent.Wheel):
            self.last_input = self.clock()
            return False
        if t != QEvent.KeyPress or self._replaying:
            return False
        app = QApplication.instance()
        target = app.focusWidget() or app.activeWindow()
        if obj is not target:                             # the same key on its way to a parent / to the QWindow
            return False
        if ev.key() in _MODIFIERS:
            return False
        if not self.listening():
            self._give_back(self.det.flush())
            self.last_input = self.clock()
            return False
        now = self.clock()
        text = ev.text()
        if ev.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
            text = ""                                     # a shortcut is never part of a scan
        enter = ev.key() in (Qt.Key_Return, Qt.Key_Enter)
        copy = QKeyEvent(ev.type(), ev.key(), ev.modifiers(), ev.text(), ev.isAutoRepeat(), ev.count())
        eat = self.det.feed(text if not enter else "", now, enter=enter, payload=(obj, copy))
        self._give_back(self.det.released)
        if self.det.scanned:
            number, self.det.scanned = self.det.scanned, None
            self.timer.stop()
            ask = casecode.decide(now, self.last_input) == "ask"
            win = app.activeWindow()
            QTimer.singleShot(0, lambda: self._deliver(number, ask, win))
            return True
        if eat and self.det.held:
            self.timer.start()
            return True
        if eat:
            return True
        self.last_input = now
        return False
