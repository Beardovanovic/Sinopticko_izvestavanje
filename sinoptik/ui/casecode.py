"""Case code on paper and from a USB scanner (v0.42).

Printing: „Štampa ▾” → „Štampaj makroskopski opis…” (the grossing sheet that travels with the slides, the code in
the header of every page) and „Štampaj kod slučaja…” (only the code, one slip or several on an A4 sheet to cut
out). Both go through the standard Windows print dialog, so any office printer and plain paper will do.
The code is a QR code (2D scanners, phones) next to a Code 128 barcode (cheap 1D scanners), with the number in
large letters for people.

Reading: ScanFilter watches the keyboard of the whole program and recognises a keyboard-mode scanner by its
speed (sinoptik.casecode.ScanDetector); the scanned characters never reach the field that has focus.
"""
from __future__ import annotations

import time
from datetime import datetime

from PySide6.QtCore import QEvent, QObject, QRectF, QSizeF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QKeyEvent, QPainter, QPen, QTextDocument, QTextOption
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QFormLayout, QLabel, QMessageBox,
                               QSpinBox, QVBoxLayout, QWidget)

from .. import casecode, code128, qrcode

QR_MODULE_MM = 0.6           # 21 modules -> 12.6 mm; phones and 2D scanners read it from 5-20 cm
QR_QUIET = 4
BAR_MODULE_MM = 0.38         # Code 128 narrow bar; reliable on 600 dpi office printers
BAR_QUIET = 10
BAR_HEIGHT_MM = 11.0
SLIP_W_MM, SLIP_H_MM = 95.0, 27.0
GAP_MM = 3.0


def code_size_mm(number: str) -> tuple[float, float]:
    """Width and height of the code block (QR + barcode + number), quiet zones included."""
    q = len(qrcode.encode(number)) + 2 * QR_QUIET
    b = len(code128.modules(number)) + 2 * BAR_QUIET
    return q * QR_MODULE_MM + GAP_MM + b * BAR_MODULE_MM, q * QR_MODULE_MM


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
    # the number in large letters under the bars, within the height of the QR code
    font = QFont("Arial")
    font.setBold(True)
    font.setPixelSize(max(1, round(5.5 * dpmm)))
    p.setFont(font)
    p.setPen(QPen(black))
    ty = by + bh + round(0.8 * dpmm)
    th = int(y) + qsize - QR_QUIET * qm - ty + round(2 * dpmm)
    p.drawText(QRectF(bx - BAR_QUIET * bm, ty, bwidth, max(th, font.pixelSize() * 1.3)),
               Qt.AlignHCenter | Qt.AlignTop, number)
    p.restore()
    return qsize + round(GAP_MM * dpmm) + bwidth, qsize


def _dpmm(device) -> float:
    return device.resolution() / 25.4 if hasattr(device, "resolution") else device.logicalDpiX() / 25.4


def _page(device) -> QRectF:
    """The paintable area of a page in device pixels, origin at its top-left (as QPainter sees it)."""
    r = device.pageLayout().paintRectPixels(device.resolution())
    return QRectF(0, 0, r.width(), r.height())


# ---------------------------------------------------------------- slips

def slips_per_page(device) -> tuple[int, int]:
    d = _dpmm(device)
    page = _page(device)
    return max(1, int(page.width() // (SLIP_W_MM * d))), max(1, int(page.height() // (SLIP_H_MM * d)))


def print_slips(device, number: str, copies: int = 1) -> int:
    """Prints `copies` slips with the code of `number` (n/yy); more than one are laid out in a grid with dashed
    cutting lines. Returns the number of pages."""
    d = _dpmm(device)
    cols, rows = slips_per_page(device)
    per_page = cols * rows
    w, h = SLIP_W_MM * d, SLIP_H_MM * d
    cw, ch = code_size_mm(number)
    p = QPainter(device)
    pages = 0
    try:
        for k in range(copies):
            if k and k % per_page == 0:
                device.newPage()
            if k % per_page == 0:
                pages += 1
            i = k % per_page
            sx, sy = (i % cols) * w, (i // cols) * h
            if copies > 1:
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


def print_gross(device, case_number: str, info: list[tuple[str, str]], text: str) -> int:
    """The Makroskopski opis sheet: on every page a header with the title, the case and the code; the text below,
    over as many pages as it needs. Returns the number of pages."""
    number = casecode.content(case_number)
    d = _dpmm(device)
    page = _page(device)
    cw, ch = code_size_mm(number)
    header_h = ch * d + 3 * d
    body = QRectF(0, header_h + 2 * d, page.width(), page.height() - header_h - 8 * d)
    doc = QTextDocument()
    font = QFont("Arial")
    font.setPixelSize(max(1, round(3.9 * d)))         # ~11 pt
    doc.setDefaultFont(font)
    opt = QTextOption()
    opt.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
    doc.setDefaultTextOption(opt)
    doc.setPlainText(text or "(Makroskopski opis nije unet.)")
    doc.setDocumentMargin(0)
    doc.setPageSize(QSizeF(body.width(), body.height()))
    pages = max(1, doc.pageCount())
    p = QPainter(device)
    try:
        for n in range(pages):
            if n:
                device.newPage()
            title = QFont("Arial")
            title.setBold(True)
            title.setPixelSize(max(1, round(5 * d)))
            p.setFont(title)
            p.setPen(QColor(0, 0, 0))
            left_w = page.width() - cw * d - 4 * d
            p.drawText(QRectF(0, 0, left_w, 7 * d), Qt.AlignLeft | Qt.AlignVCenter, "MAKROSKOPSKI OPIS")
            small = QFont("Arial")
            small.setPixelSize(max(1, round(3.5 * d)))
            p.setFont(small)
            fm = QFontMetricsF(small)
            yy = 8 * d
            for label, value in info:
                if value:
                    p.drawText(QRectF(0, yy, left_w, fm.height()), Qt.AlignLeft, f"{label}: {value}")
                    yy += fm.height() * 1.1
            paint_code(p, page.width() - cw * d, 0, d, number)
            p.drawLine(QRectF(0, header_h, page.width(), 0).topLeft(), QRectF(0, header_h, page.width(), 0).topRight())
            p.save()
            p.translate(body.left(), body.top() - n * body.height())
            p.setClipRect(QRectF(0, n * body.height(), body.width(), body.height()))
            doc.drawContents(p, QRectF(0, n * body.height(), body.width(), body.height()))
            p.restore()
            p.setFont(small)
            p.drawText(QRectF(0, page.height() - 5 * d, page.width(), 5 * d), Qt.AlignRight | Qt.AlignVCenter,
                       f"{case_number} · strana {n + 1}/{pages}")
    finally:
        p.end()
    return pages


# ---------------------------------------------------------------- dialogs (main window)

def _number_or_warn(parent, case_number: str) -> str | None:
    number = casecode.content(case_number)
    if not number:
        QMessageBox.warning(parent, "Kod slučaja", "Unesite ispravan broj slučaja (npr. 1234/26) pre štampe koda.")
    return number or None


def _printer(parent, title: str):
    from PySide6.QtPrintSupport import QPrintDialog, QPrinter
    printer = QPrinter(QPrinter.HighResolution)
    from PySide6.QtGui import QPageSize
    printer.setPageSize(QPageSize(QPageSize.A4))
    dlg = QPrintDialog(printer, parent)
    dlg.setWindowTitle(title)
    return printer if dlg.exec() == QDialog.Accepted else None


class SlipDialog(QDialog):
    def __init__(self, number: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Štampaj kod slučaja")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Kod slučaja <b>{number}</b> (QR kod i bar kod). Jedan primerak se štampa kao mali "
                             "listić na vrhu strane; više primeraka staje na jedan A4 list, sa isprekidanim "
                             "linijama za sečenje."))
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
        print_slips(printer, number, d.copies.value())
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
    print_gross(printer, case_number, info, text)
    window.statusBar().showMessage(f"Makroskopski opis {case_number} je poslat na štampu.", 5000)


# ---------------------------------------------------------------- scanner

_MODIFIERS = {Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_AltGr, Qt.Key_CapsLock,
              Qt.Key_NumLock}


class ScanFilter(QObject):
    """Application-wide filter: recognises a scanner burst, eats it, and calls on_scan(number, ask) where ask is
    True when the user used the keyboard or mouse in the program within the last minute (casecode.decide).

    It only listens while `window` is the active window and no dialog, menu or lock screen is open; then keys go
    through untouched. Keys held back while a burst might still be a scan are given back in order to the widget
    they were meant for as soon as it is clear they are typing."""

    def __init__(self, window: QWidget, on_scan, clock=time.monotonic):
        super().__init__(window)
        self.window = window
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
        return (app.activeWindow() is self.window and app.activeModalWidget() is None
                and app.activePopupWidget() is None and not getattr(self.window, "_locked", False))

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
            QTimer.singleShot(0, lambda: self.on_scan(number, ask))
            return True
        if eat and self.det.held:
            self.timer.start()
            return True
        if eat:
            return True
        self.last_input = now
        return False
