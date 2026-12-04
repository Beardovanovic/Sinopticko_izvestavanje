"""Case code on paper and from a USB scanner (v0.42; one code with a small number, v0.42.1).

Printing: „Štampa ▾” → „Štampaj makroskopski opis…” (the grossing sheet that travels with the slides, the code on
every page) and „Štampaj kod slučaja…” (only the code; one copy, or several on an A4 sheet to cut out). Both go
through the standard Windows print dialog, so any office printer and plain paper will do. One code is printed: a
Code 128 barcode (default) or a QR code, with the number nnnnn/yy in small letters beneath it.

Kind and place are chosen in Podešavanja → Položaj koda na A4… (PositionDialog, shared by all computers): the code
is always at the same place of the sheet, measured from the edge of the paper; the text of the sheet flows around it.

Reading: ScanFilter watches the keyboard of the whole program and recognises a keyboard-mode scanner by its
speed (sinoptik.casecode.ScanDetector); the scanned characters never reach the field that has focus.
"""
from __future__ import annotations

import time
from datetime import datetime

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QKeyEvent, QPainter, QPen, QTextLayout, QTextOption
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel,
                               QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from .. import casecode, code128, qrcode
from . import theme
from ..auth import LABEL_PRINT_REFUSED, PRINT_REFUSED, may_print, may_print_labels
from ..casecode import (BAR_HEIGHT_MM, BAR_MODULE_MM, BAR_QUIET, NUMBER_GAP_MM, NUMBER_MM, QR_MODULE_MM, QR_QUIET,
                        code_size_mm)

SLIP_PAD_MM = 3.0            # free space around each code on the sheet of copies
TEXT_PAD_MM = 3.0            # free space between the code and the text around it


def paint_code(p: QPainter, x: float, y: float, dpmm: float, number: str, kind: str = casecode.DEFAULT_KIND,
               scale: float = 1.0, show_number: bool = True, bar_height_mm: float | None = None
               ) -> tuple[float, float]:
    """Draws the code with its top-left corner at (x, y) device pixels (dpmm = device pixels per mm) and the number
    in small letters centred beneath it. Returns the size drawn (device pixels). Modules are whole device pixels,
    so bars keep their exact widths. v0.63: `scale` makes the same code bigger (photo tag), `show_number` False
    leaves the small number out (the tag prints it large above the code)."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, False)
    p.setPen(Qt.NoPen)
    black = QColor(0, 0, 0)   # paper
    x0, y0 = int(x), int(y)
    if kind == "qr":
        qr = qrcode.encode(number)
        qm = max(1, round(QR_MODULE_MM * scale * dpmm))
        width = (len(qr) + 2 * QR_QUIET) * qm
        for r, row in enumerate(qr):
            for c, v in enumerate(row):
                if v:
                    p.fillRect(x0 + (c + QR_QUIET) * qm, y0 + (r + QR_QUIET) * qm, qm, qm, black)
        code_h = width
    else:
        bars = code128.modules(number)
        bm = max(1, round(BAR_MODULE_MM * scale * dpmm))
        width = (len(bars) + 2 * BAR_QUIET) * bm
        bx = x0 + BAR_QUIET * bm
        code_h = round((bar_height_mm or BAR_HEIGHT_MM * scale) * dpmm)
        i = 0
        while i < len(bars):                 # one rectangle per bar
            if bars[i]:
                j = i
                while j < len(bars) and bars[j]:
                    j += 1
                p.fillRect(bx + i * bm, y0, (j - i) * bm, code_h, black)
                i = j
            else:
                i += 1
    if not show_number:
        p.restore()
        return width, code_h
    font = QFont("Arial")
    font.setPixelSize(max(1, round(NUMBER_MM * dpmm)))
    p.setFont(font)
    p.setPen(QPen(black))
    ty = y0 + code_h + round(NUMBER_GAP_MM * dpmm)
    th = font.pixelSize() * 1.3
    p.drawText(QRectF(x0, ty, width, th), Qt.AlignHCenter | Qt.AlignTop, number)
    p.restore()
    return width, ty + th - y0


def _dpmm(device) -> float:
    return device.resolution() / 25.4


def _paper(p: QPainter, device) -> None:
    """From here on the painter's (0, 0) is the corner of the paper, not of the printable area."""
    r = device.pageLayout().paintRectPixels(device.resolution())
    p.translate(-r.left(), -r.top())


def shared_layout(db) -> tuple[str, tuple[int, int]]:
    """(kind, cell) from the shared settings; the defaults (barcode, top right) when unset or unreachable."""
    try:
        kind = casecode.parse_kind(db.setting(casecode.KIND_KEY) if db is not None else None)
        return kind, casecode.parse_cell(db.setting(casecode.POSITION_KEY) if db is not None else None, kind)
    except Exception:  # noqa: BLE001 - the shared database is away: the default place
        return casecode.DEFAULT_KIND, casecode.default_cell()


def paint_at_cell(p: QPainter, dpmm: float, cell: tuple[int, int], number: str,
                  kind: str = casecode.DEFAULT_KIND) -> QRectF:
    """The code at its cell (paper coordinates); returns its rectangle in device pixels."""
    x, y, w, h = casecode.code_rect_mm(cell, number, kind)
    paint_code(p, x * dpmm, y * dpmm, dpmm, number, kind)
    return QRectF(x * dpmm, y * dpmm, w * dpmm, h * dpmm)


# ---------------------------------------------------------------- slips

def slip_size_mm(kind: str) -> tuple[float, float]:
    w, h = code_size_mm(casecode.LONGEST, kind)
    return w + 2 * SLIP_PAD_MM, h + 2 * SLIP_PAD_MM


def slips_per_page(kind: str = casecode.DEFAULT_KIND) -> tuple[int, int]:
    """Columns and rows of the sheet of copies, inside the 1 cm band of the paper."""
    w, h = slip_size_mm(kind)
    e = casecode.EDGE_MM
    return max(1, int((casecode.PAGE_W_MM - 2 * e) // w)), max(1, int((casecode.PAGE_H_MM - 2 * e) // h))


def print_slips(device, number: str, copies: int = 1, cell: tuple[int, int] | None = None,
                kind: str = casecode.DEFAULT_KIND) -> int:
    """One copy: the code at `cell` of the sheet. More: a grid of codes with dashed cutting lines (its own layout).
    Returns the number of pages."""
    d = _dpmm(device)
    p = QPainter(device)
    if copies <= 1:
        try:
            _paper(p, device)
            paint_at_cell(p, d, cell or casecode.default_cell(kind), number, kind)
        finally:
            p.end()
        return 1
    cols, rows = slips_per_page(kind)
    per_page = cols * rows
    sw, sh = slip_size_mm(kind)
    w, h = sw * d, sh * d
    cw, ch = code_size_mm(number, kind)
    e = casecode.EDGE_MM * d
    pages = 0
    try:
        _paper(p, device)
        for k in range(copies):
            if k and k % per_page == 0:
                device.newPage()
            if k % per_page == 0:
                pages += 1
            i = k % per_page
            sx, sy = e + (i % cols) * w, e + (i // cols) * h
            pen = QPen(QColor(150, 150, 150))   # paper
            pen.setStyle(Qt.DashLine)
            pen.setWidthF(max(1.0, 0.2 * d))
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(sx, sy, w, h))
            paint_code(p, sx + (w - cw * d) / 2, sy + (h - ch * d) / 2, d, number, kind)
    finally:
        p.end()
    return pages


# ---------------------------------------------------------------- photo tag (v0.63)

def paint_photo_tag(p: QPainter, x: float, y: float, dpmm: float, number: str, kind: str = casecode.DEFAULT_KIND,
                    size: str = casecode.DEFAULT_TAG, module_mm: float | None = None) -> None:
    """„Oznaka za fotografiju” with its top-left corner at (x, y) device pixels: the case number in large digits
    and the case code beneath (casecode.tag_layout). Black on white paper; nothing else is printed."""
    lay = casecode.tag_layout(number, kind, size, module_mm)
    black = QColor(0, 0, 0)   # paper
    p.save()
    dx, dy, dw, dh = (v * dpmm for v in lay["digits"])
    font = QFont("Arial")
    font.setBold(True)
    font.setPixelSize(max(1, round(dh)))
    fm = QFontMetricsF(font)
    if fm.horizontalAdvance(number) > dw:                 # a long number: smaller letters, never cut off
        font.setPixelSize(max(1, int(font.pixelSize() * dw / fm.horizontalAdvance(number))))
    p.setFont(font)
    p.setPen(QPen(black))
    p.drawText(QRectF(x + dx, y + dy, dw, dh * 1.25), Qt.AlignHCenter | Qt.AlignTop, number)
    cx, cy, cw, ch = lay["code"]
    paint_code(p, x + cx * dpmm, y + cy * dpmm, dpmm, number, kind, scale=lay["scale"], show_number=False,
               bar_height_mm=ch if kind != "qr" else None)
    p.restore()


def render_photo_tag(number: str, kind: str = casecode.DEFAULT_KIND, size: str = casecode.DEFAULT_TAG,
                     dpmm: float = 12.0, module_mm: float | None = None) -> QImage:
    """The tag as a picture (preview and tests)."""
    lay = casecode.tag_layout(number, kind, size, module_mm)
    img = QImage(round(lay["w"] * dpmm), round(lay["h"] * dpmm), QImage.Format_RGB32)
    img.fill(QColor(255, 255, 255))   # paper
    p = QPainter(img)
    paint_photo_tag(p, 0, 0, dpmm, number, kind, size, module_mm)
    p.end()
    return img


def print_photo_tags(device, numbers: list[str], kind: str = casecode.DEFAULT_KIND, size: str = casecode.DEFAULT_TAG,
                     copies: int = 1, module_mm: float | None = None) -> int:
    """One tag per page (the printer's page set to the tag's size beforehand), `copies` of each number. Returns pages."""
    d = _dpmm(device)
    p = QPainter(device)
    pages = 0
    try:
        _paper(p, device)
        for number in numbers:
            for _ in range(max(1, copies)):
                if pages:
                    device.newPage()
                paint_photo_tag(p, 0, 0, d, number, kind, size, module_mm)
                pages += 1
    finally:
        p.end()
    return pages


class PhotoTagDialog(QDialog):
    def __init__(self, numbers: list[str], kind: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Štampaj oznaku za fotografiju")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(
            f"Oznaka sa velikim brojem slučaja i kodom ({casecode.KINDS[kind]}) za <b>{', '.join(numbers)}</b>. "
            "Stavlja se pored uzorka kada se fotografiše, tako da je broj na fotografiji; BRPIS ga sam pročita "
            "i fotografiju razvrsta. Oznaka je papir za jednokratnu upotrebu."))
        form = QFormLayout()
        self.size = QComboBox()
        for key, (label, *_rest) in casecode.TAG_SIZES.items():
            self.size.addItem(label, key)
        self.copies = QSpinBox(minimum=1, maximum=20, value=1)
        form.addRow("Veličina:", self.size)
        form.addRow("Primeraka po broju:", self.copies)
        lay.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Štampaj…")
        bb.button(QDialogButtonBox.Cancel).setText("Odustani")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


def tag_numbers(window) -> list[str]:
    """The numbers to tag: the open case's own (the first of a range, as every case code) and, for a regular case
    linked to an ex tempore case, that one too (one tag per number)."""
    out = [n for n in [casecode.content(window.f_case.text())] if n]
    try:
        role, other = window.db.et_link(getattr(window, "case_id", None))
    except Exception:
        role, other = None, None
    if role == "main" and other:
        n = casecode.content(other.get("case_number") or "")
        if n and n not in out:
            out.append(n)
    return out


def print_photo_tag_dialog(window) -> None:
    if not may_print_labels(getattr(window, "user", None)):     # the same rule as every case code and label
        QMessageBox.warning(window, "Oznaka za fotografiju", LABEL_PRINT_REFUSED)
        return
    if not _number_or_warn(window, window.f_case.text()):
        return
    numbers = tag_numbers(window)
    kind, _cell = shared_layout(window.db)
    d = PhotoTagDialog(numbers, kind, window)
    if not d.exec():
        return
    size = d.size.currentData()
    try:
        module = casecode.tag_module(size, window.db.setting(casecode.TAG_MODULE_KEY))
    except Exception:
        module = casecode.tag_module(size)
    from PySide6.QtCore import QSizeF
    from PySide6.QtGui import QPageLayout, QPageSize
    from PySide6.QtPrintSupport import QPrintDialog, QPrinter
    _label, w, h, _own = casecode.TAG_SIZES[size]
    printer = QPrinter(QPrinter.HighResolution)
    printer.setPageSize(QPageSize(QSizeF(w, h), QPageSize.Millimeter, "Oznaka za fotografiju",
                                  QPageSize.ExactMatch))
    printer.setPageOrientation(QPageLayout.Portrait)
    dlg = QPrintDialog(printer, window)
    dlg.setWindowTitle("Štampa oznake za fotografiju")
    if dlg.exec() != QDialog.Accepted:
        return
    print_photo_tags(printer, numbers, kind, size, d.copies.value(), module)
    window.statusBar().showMessage(f"Oznaka za fotografiju {', '.join(numbers)} je poslata na štampu.", 5000)


# ---------------------------------------------------------------- grossing sheet

def gross_sheet_text(window) -> str:
    from .. import gross
    return "\n".join(gross.gross_lines(window.protocol, window.answers, window.f_case.text()))


def gross_sheet_texts(window) -> list[tuple[str, str]]:
    """(number, text) of every sheet: one for a single number, one per number of a range (v0.82)."""
    from .. import gross
    return [(num, "\n".join(lines))
            for num, lines in gross.gross_sheets(window.protocol, window.answers, window.f_case.text())]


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
                cell: tuple[int, int] | None = None, kind: str = casecode.DEFAULT_KIND, with_code: bool = True) -> int:
    """The Makroskopski opis sheet: the code at its cell on every page; title, case data and the text flow around
    it, over as many pages as needed; a footer with the case and page. Returns the number of pages.
    with_code=False (v0.44: a user who may not print codes): the same sheet without the code, text over the page."""
    return print_gross_sheets(device, [(case_number, text)], info, cell, kind, with_code)


def print_gross_sheets(device, sheets: list[tuple[str, str]], info: list[tuple[str, str]],
                       cell: tuple[int, int] | None = None, kind: str = casecode.DEFAULT_KIND,
                       with_code: bool = True, whole: str = "") -> int:
    """Several Makroskopski opis sheets in one print job (v0.82: one per number of a range, each with the code of
    its own number and „Broj slučaja” that number; whole = the range, named beside it). Every sheet starts on a new
    page and counts its own pages. Returns the number of pages printed."""
    cell = cell or casecode.default_cell(kind)
    d = _dpmm(device)
    body = body_rect(d)
    title = QFont("Arial")
    title.setBold(True)
    title.setPixelSize(max(1, round(5 * d)))
    small = QFont("Arial")
    small.setPixelSize(max(1, round(3.5 * d)))
    normal = QFont("Arial")
    normal.setPixelSize(max(1, round(3.9 * d)))          # ~11 pt
    jobs = []
    for case_number, text in sheets:
        number = casecode.content(case_number)
        x, y, w, h = casecode.code_rect_mm(cell, number, kind)
        pad = TEXT_PAD_MM
        reserved = QRectF((x - pad) * d, (y - pad) * d, (w + 2 * pad) * d, (h + 2 * pad) * d) if with_code \
            else QRectF()
        shown = case_number + (f" (raspon {whole})" if whole and whole != case_number else "")
        rows = [(label, shown if label == "Broj slučaja" else value) for label, value in info]
        paras = [("MAKROSKOPSKI OPIS", title)]
        paras += [(f"{label}: {value}", small) for label, value in rows if value]
        paras.append(("", small))
        paras += [(ln, normal) for ln in (text or "(Makroskopski opis nije unet.)").split("\n")]
        jobs.append((case_number, number, flow_lines(paras, body, reserved, device)))
    total = 0
    p = QPainter(device)
    try:
        _paper(p, device)
        for case_number, number, pages in jobs:
            for n, lines in enumerate(pages):
                if total:
                    device.newPage()
                total += 1
                if with_code:
                    paint_at_cell(p, d, cell, number, kind)
                p.setPen(QColor(0, 0, 0))   # paper
                for layout, line in lines:
                    line.draw(p, QPointF(0, 0))
                p.setFont(small)
                p.drawText(QRectF(body.left(), body.bottom() + 2 * d, body.width(), 5 * d),
                           Qt.AlignRight | Qt.AlignVCenter, f"{case_number} · strana {n + 1}/{len(pages)}")
    finally:
        p.end()
    return total


# ---------------------------------------------------------------- kind and position on A4 (Podešavanja)

class GridPicker(QWidget):
    """A portrait A4 sheet in 1 cm cells, numbered in cm. A click sets the cell of the code's top-left corner;
    the footprint of the chosen kind is shown with a preview of the code, kept out of the 1 cm band."""
    changed = Signal(int, int)
    PX = 22                                   # screen pixels per cm
    MARGIN = 24                               # room for the cm numbers

    def __init__(self, cell: tuple[int, int], kind: str = casecode.DEFAULT_KIND, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.cell = casecode.clamp(*cell, kind)
        self.setFixedSize(self.MARGIN + casecode.PAGE_W_MM / 10 * self.PX + 4,
                          self.MARGIN + casecode.PAGE_H_MM / 10 * self.PX + 4)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Kliknite polje u kome počinje kod (gornji levi ugao). Brojevi su centimetri od ivice "
                        "papira; siva ivica od 1 cm se ne štampa.")
        self._make_preview()

    def _make_preview(self):
        dpmm = 12.0                           # drawn sharp, then scaled to the cells
        w, h = code_size_mm(casecode.LONGEST, self.kind)
        self.preview = QImage(int(w * dpmm) + 2, int(h * dpmm) + 2, QImage.Format_RGB32)
        self.preview.fill(0xFFFFFF)
        pp = QPainter(self.preview)
        paint_code(pp, 0, 0, dpmm, "1234/26", self.kind)
        pp.end()

    def set_kind(self, kind: str) -> None:
        self.kind = casecode.parse_kind(kind)
        self._make_preview()
        self.set_cell(*self.cell)

    def cell_at(self, pos) -> tuple[int, int]:
        return int((pos.x() - self.MARGIN) // self.PX), int((pos.y() - self.MARGIN) // self.PX)

    def set_cell(self, col: int, row: int) -> None:
        self.cell = casecode.clamp(col, row, self.kind)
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
        p.fillRect(QRectF(m, m, pw, ph), QColor(255, 255, 255))   # paper
        edge = casecode.EDGE_MM / 10 * px
        grey = QColor(225, 225, 225)   # paper
        for r in (QRectF(m, m, pw, edge), QRectF(m, m + ph - edge, pw, edge),
                  QRectF(m, m, edge, ph), QRectF(m + pw - edge, m, edge, ph)):
            p.fillRect(r, grey)
        p.setPen(QPen(QColor(200, 200, 200)))   # paper
        for c in range(casecode.GRID_COLS + 1):
            p.drawLine(QPointF(m + c * px, m), QPointF(m + c * px, m + ph))
        for r in range(casecode.GRID_ROWS + 1):
            p.drawLine(QPointF(m, m + r * px), QPointF(m + pw, m + r * px))
        p.setPen(QPen(theme.color("ruler_text")))
        f = QFont()
        f.setPixelSize(9)
        p.setFont(f)
        for c in range(0, casecode.GRID_COLS + 1, 2):
            p.drawText(QRectF(m + c * px - 10, 2, 20, m - 4), Qt.AlignCenter, str(c))
        for r in range(0, casecode.GRID_ROWS + 1, 2):
            p.drawText(QRectF(0, m + r * px - 8, m - 3, 16), Qt.AlignRight | Qt.AlignVCenter, str(r))
        fw, fh = casecode.footprint(self.kind)
        col, row = self.cell
        foot = QRectF(m + col * px, m + row * px, fw * px, fh * px)
        p.fillRect(foot, QColor(200, 225, 255))   # paper
        w, h = code_size_mm(casecode.LONGEST, self.kind)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.drawImage(QRectF(foot.left(), foot.top(), w / 10 * px, h / 10 * px), self.preview)
        p.setPen(QPen(QColor(30, 100, 200), 2))   # paper
        p.drawRect(foot)
        p.setPen(QPen(QColor(0, 0, 0)))   # paper
        p.drawRect(QRectF(m, m, pw, ph))
        p.end()


class PositionDialog(QDialog):
    """Podešavanja → Položaj koda na A4…: the kind of code and one place for it on every sheet, for all computers."""

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Kod slučaja na A4")
        kind, cell = shared_layout(db)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Kod slučaja se na svakom listu (makroskopski opis, jedan kod slučaja) štampa na istom "
                             "mestu, sa brojem sitnim slovima ispod.<br>Kliknite polje gornjeg levog ugla koda; polja "
                             "su centimetri od ivice papira. Važi za sve računare."))
        form = QFormLayout()
        self.kind = QComboBox()
        for k, label in casecode.KINDS.items():
            self.kind.addItem(label, k)
        self.kind.setCurrentIndex(self.kind.findData(kind))
        self.kind.setToolTip("Bar kod čitaju i najjeftiniji (1D) i 2D skeneri. QR kod je manji, ali ga čita samo "
                             "2D skener.")
        form.addRow("Vrsta koda:", self.kind)
        lay.addLayout(form)
        self.grid = GridPicker(cell, kind, self)
        lay.addWidget(self.grid, 0, Qt.AlignHCenter)
        self.where = QLabel()
        lay.addWidget(self.where)
        self.grid.changed.connect(lambda c, r: self._show())
        self.kind.currentIndexChanged.connect(lambda _i: self.grid.set_kind(self.kind.currentData()))
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Save).setText("Sačuvaj")
        bb.button(QDialogButtonBox.Cancel).setText("Odustani")
        self.b_default = QPushButton("Podrazumevano (gore desno)")
        self.b_default.clicked.connect(lambda: self.grid.set_cell(*casecode.default_cell(self.grid.kind)))
        bb.addButton(self.b_default, QDialogButtonBox.ResetRole)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._show()

    def _show(self):
        col, row = self.grid.cell
        fw, fh = casecode.footprint(self.grid.kind)
        self.where.setText(f"Kod počinje {col} cm od leve i {row} cm od gornje ivice papira "
                           f"(zauzima oko {fw} × {fh} cm).")

    def save(self):
        kind = self.grid.kind
        self.db.set_setting(casecode.KIND_KEY, kind)
        self.db.set_setting(casecode.POSITION_KEY, casecode.cell_text(*self.grid.cell, kind))
        self.accept()


def show_position_dialog(window) -> None:
    if window._settings_allowed():
        PositionDialog(window.db, window).exec()


def show_tag_module_dialog(window) -> None:
    """v0.63: how big the code of the photo tag is (the QR module in mm; the bar code follows), for all PCs."""
    if not window._settings_allowed():
        return
    from PySide6.QtWidgets import QInputDialog
    current = casecode.tag_module(casecode.DEFAULT_TAG, window.db.setting(casecode.TAG_MODULE_KEY))
    value, ok = QInputDialog.getDouble(
        window, "Veličina oznake za fotografiju",
        "Veličina jednog kvadratića QR koda u mm (bar kod: 0,4 od toga).\n"
        "Veće je lakše pročitati sa fotografije celog uzorka; kod se nikad ne štampa širi od oznake.\n"
        "Uobičajeno: 1,5 mm (A6), 2 mm (A5), 1 mm (nalepnica).",
        current, casecode.TAG_MODULE_MIN, casecode.TAG_MODULE_MAX, 1)
    if ok:
        window.db.set_setting(casecode.TAG_MODULE_KEY, f"{value:.1f}")
        window.statusBar().showMessage(f"Oznaka za fotografiju: kvadratić koda {value:.1f} mm.", 5000)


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
    def __init__(self, number: str, kind: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Štampaj kod slučaja")
        cols, rows = slips_per_page(kind)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"{casecode.KINDS[kind]} slučaja <b>{number}</b>. Jedan primerak se štampa na mestu "
                             "izabranom u Podešavanja → Položaj koda na A4; više primeraka staje na A4 list (do "
                             f"{cols * rows} na strani), sa isprekidanim linijama za sečenje."))
        form = QFormLayout()
        self.copies = QSpinBox(minimum=1, maximum=200, value=1)
        form.addRow("Broj primeraka:", self.copies)
        lay.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Štampaj…")
        bb.button(QDialogButtonBox.Cancel).setText("Odustani")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


def print_slip_dialog(window) -> None:
    if not may_print_labels(getattr(window, "user", None)):     # v0.44: technician and administrator only
        QMessageBox.warning(window, "Kod slučaja", LABEL_PRINT_REFUSED)
        return
    number = _number_or_warn(window, window.f_case.text())
    if not number:
        return
    kind, cell = shared_layout(window.db)
    d = SlipDialog(number, kind, window)
    if not d.exec():
        return
    printer = _printer(window, "Štampa koda slučaja")
    if printer is not None:
        print_slips(printer, number, d.copies.value(), cell, kind)
        window.statusBar().showMessage(f"Kod slučaja {number} je poslat na štampu.", 5000)


def print_gross_dialog(window) -> None:
    if not may_print(getattr(window, "user", None)):            # v0.46.1: the resident prints nothing
        QMessageBox.warning(window, "Makroskopski opis", PRINT_REFUSED)
        return
    case_number = window.f_case.text().strip()
    if not _number_or_warn(window, case_number):
        return
    sheets = gross_sheet_texts(window)
    if not any(text.strip() for _num, text in sheets):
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
    kind, cell = shared_layout(window.db)
    # v0.44: the code only for the technician and the administrator; the others get the sheet without it
    with_code = may_print_labels(getattr(window, "user", None))
    if len(sheets) == 1:
        print_gross(printer, case_number, info, sheets[0][1], cell, kind, with_code=with_code)
    else:                                   # a range: one sheet per number, each with its own code
        print_gross_sheets(printer, sheets, info, cell, kind, with_code=with_code, whole=case_number)
    more = f" ({len(sheets)} lista, po jedan za svaki broj)" if len(sheets) > 1 else ""
    window.statusBar().showMessage(f"Makroskopski opis {case_number} je poslat na štampu{more}.", 5000)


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
        else:       # P9: also the laboratory board and the Skener board (scan_open.install sets scan_kind)
            ok = win is not None and (hasattr(win, "open_scanned") or bool(getattr(win, "scan_kind", "")))
        focus = app.focusWidget()
        if focus is not None and focus.property("takesScans"):   # P9: a field that wants the scanned text itself
            return False
        return (ok and app.activeModalWidget() is None and app.activePopupWidget() is None
                and not getattr(win, "_locked", False) and not getattr(win, "locked", False))

    def _deliver(self, number: str, ask: bool, win) -> None:
        if self.on_scan is not None:
            self.on_scan(number, ask)
        elif win is not None and (hasattr(win, "open_scanned") or getattr(win, "scan_kind", "")):
            from . import scan_open                       # P9: a label opens its case, block or slide
            scan_open.deliver(win, number, ask)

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
