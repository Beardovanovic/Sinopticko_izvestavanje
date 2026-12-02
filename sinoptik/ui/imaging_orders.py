"""Biopsy orders of the Centar za imidžing dijagnostiku in the windows (design v2 approved by Bojan, 29 Nov 2026).

- OrderDialog: „Uputnica za biopsiju – patologija” of one finding of a saved BI-RADS report (the radiologist,
  the administrator). Core / vacuum / lymph node / surgical biopsy with the times and the fixative, or a fine-needle
  aspiration with the cytology fields instead of formalin.
- paint_order / paint_label and the print functions: the A4 order with the patient ID as a Code 128 bar code at the
  top right, and the 56 × 30 mm sticker for the container (paper: black on white, never themed).
- ReceiveDialog: „Prijem biopsije iz Centra za imidžing dijagnostiku” on the laboratory board – the technician scans
  or types the patient ID, picks the order and confirms with their own Sinoptik password.
- ImagingBoard: the Administrator's tracking board (Popunjeno → Biopsirano → Primljeno u lab.; more steps later).
- Hitno (part B, schema 21): an order still waiting for the laboratory can be marked urgent by the Administrator
  (Još ▾ on the card) or a pathologist (the „Radiologija” tab of the case). It is red with HITNO and on top of the
  board and of the reception list, so the technicians who receive it see it.
"""
from __future__ import annotations

from datetime import date, datetime

from PySide6.QtCore import QDate, QDateTime, QRectF, QRegularExpression, QSizeF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QRegularExpressionValidator
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateEdit, QDateTimeEdit, QDialog, QFileDialog, QFrame,
                               QGridLayout, QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
                               QScrollArea, QSpinBox, QToolBar, QToolButton, QVBoxLayout, QWidget)

from .. import casecode, storage
from .. import hitno as H
from .. import imaging as I
from .. import imaging_orders as O
from ..auth import ui_visible
from . import hitno as hitno_ui
from . import theme
from .casecode import paint_code

TITLE = "Uputnica za biopsiju – patologija"
RECEIVE_TITLE = "Prijem biopsije iz Centra za imidžing dijagnostiku"
BOARD_TITLE = "Praćenje biopsija iz Centra za imidžing dijagnostiku"
DB_AWAY = "Baza trenutno nije dostupna, pa izmena nije sačuvana. Pokušajte ponovo za nekoliko trenutaka."
LABEL_MM = (56.0, 30.0)
PAGE_MM = (210.0, 297.0)


def names_of(db) -> dict:
    try:
        return {u.username: u.display for u in db.users.all()}
    except storage.Errors:
        return {}


# ---------------------------------------------------------------------------------------------- a time
class TimeField(QWidget):
    """„upisano” + date and time + „Sada”: an ISO time to the minute, or None while it is not known yet."""

    def __init__(self, label: str, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.on = QCheckBox(label)
        self.edit = QDateTimeEdit(QDateTime.currentDateTime())
        self.edit.setDisplayFormat("dd.MM.yyyy. HH:mm")
        self.edit.setCalendarPopup(True)
        self.now_btn = QPushButton("Sada")
        self.now_btn.setToolTip("Sadašnje vreme")
        self.now_btn.clicked.connect(self.set_now)
        self.on.toggled.connect(self._toggled)
        for w in (self.on, self.edit, self.now_btn):
            lay.addWidget(w)
        lay.addStretch(1)
        self._toggled(False)

    def _toggled(self, on: bool):
        self.edit.setEnabled(on and self.on.isEnabled())

    def set_now(self):
        self.edit.setDateTime(QDateTime.currentDateTime())
        self.on.setChecked(True)

    def value(self) -> str | None:
        if not self.on.isChecked():
            return None
        return self.edit.dateTime().toPython().replace(second=0, microsecond=0).isoformat(timespec="minutes")

    def set_value(self, iso: str | None):
        d = O._dt(iso)
        self.on.setChecked(d is not None)
        if d is not None:
            self.edit.setDateTime(QDateTime(d))
        self._toggled(self.on.isChecked())

    def set_read_only(self, ro: bool):
        for w in (self.on, self.now_btn):
            w.setEnabled(not ro)
        self.edit.setEnabled(not ro and self.on.isChecked())


# ---------------------------------------------------------------------------------------------- the order
class OrderDialog(QDialog):
    """One order. `order` None: a new one for `report` (saved) and the finding n."""

    def __init__(self, db, user, report: dict, order: dict | None = None, n: int | None = None, parent=None):
        super().__init__(parent)
        from .imaging_window import FieldRow           # the same rows as the report form
        self._FieldRow = FieldRow
        self.db, self.user, self.report = db, user, report
        self.store = O.OrderStore(db.conn)
        self.names = names_of(db)
        self.order = order or O.blank(report, n if n is not None else self._first_finding())
        self.saved = False
        self._loading = True
        self.setWindowTitle(TITLE)
        v = QVBoxLayout(self)
        self.top = QLabel()
        self.top.setTextFormat(Qt.RichText)
        v.addWidget(self.top)
        self.state = QLabel()
        self.state.setObjectName("banner")
        self.state.setWordWrap(True)
        self.state.hide()
        v.addWidget(self.state)
        self.rows: dict = {}
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        bv = QVBoxLayout(body)
        # what is sent
        g1 = QGroupBox("Šta se šalje")
        l1 = QVBoxLayout(g1)
        frow = QHBoxLayout()
        flab = QLabel("Nalaz iz izveštaja")
        flab.setObjectName("itemTitle")
        flab.setFixedWidth(200)
        frow.addWidget(flab)
        self.finding = QComboBox()
        for f in O.orderable(report):
            self.finding.addItem(O.finding_label(report, f), f.get("n"))
        self.finding.currentIndexChanged.connect(self._finding_picked)
        frow.addWidget(self.finding, 1)
        l1.addLayout(frow)
        for f in O.WHAT:
            l1.addWidget(self._row(f))
        bv.addWidget(g1)
        # times and fixation / cytology
        self.g_fix = QGroupBox("Vreme i fiksacija")
        l2 = QVBoxLayout(self.g_fix)
        self.taken = TimeField("Vreme uzimanja uzorka")
        self.taken.on.toggled.connect(self._times_changed)
        self.taken.edit.dateTimeChanged.connect(self._times_changed)
        l2.addWidget(self.taken)
        self.formalin = TimeField("Vreme stavljanja u formalin")
        self.formalin.on.toggled.connect(self._times_changed)
        self.formalin.edit.dateTimeChanged.connect(self._times_changed)
        l2.addWidget(self.formalin)
        self.ci = QLabel()
        self.ci.setWordWrap(True)
        l2.addWidget(self.ci)
        for f in O.FIXATION:
            l2.addWidget(self._row(f))
        self.cyto_rows = [self._row(f) for f in O.CYTOLOGY]
        for r in self.cyto_rows:
            l2.addWidget(r)
        bv.addWidget(self.g_fix)
        g3 = QGroupBox("Za patologa")
        l3 = QVBoxLayout(g3)
        self.clinical = QPlainTextEdit()
        self.clinical.setPlaceholderText("Klinički podaci za patologa")
        self.clinical.setFixedHeight(80)
        l3.addWidget(self.clinical)
        bv.addWidget(g3)
        bv.addStretch(1)
        scroll.setWidget(body)
        v.addWidget(scroll, 1)
        hint = QLabel("Lokalizacija, veličina i kategorija prenose se iz izveštaja. Bez imena pacijenta – samo "
                      "bolnički ID. Protokol bira patolog.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        self.missing = QLabel()
        self.missing.setWordWrap(True)
        theme.set_tone(self.missing, "required")
        v.addWidget(self.missing)
        bb = QHBoxLayout()
        self.cancel_btn = QPushButton("Poništi uputnicu…")
        self.cancel_btn.clicked.connect(self.cancel_order)
        bb.addWidget(self.cancel_btn)
        self.pmenu = QMenu(self)
        self.pmenu.addAction("Štampaj uputnicu…", lambda: print_order(self, self.order, self.names))
        self.pmenu.addAction("Štampaj nalepnicu za posudu…", lambda: print_label(self, self.order))
        self.pmenu.addAction("Sačuvaj uputnicu kao PDF…", lambda: save_order_pdf(self, self.order, self.names))
        self.print_btn = QToolButton(text="Štampa ▾")
        self.print_btn.setMenu(self.pmenu)
        self.print_btn.setPopupMode(QToolButton.InstantPopup)
        bb.addWidget(self.print_btn)
        bb.addStretch(1)
        self.save_btn = QPushButton("Sačuvaj uputnicu")
        self.save_btn.clicked.connect(lambda: self.save(print_after=False))
        self.save_print_btn = QPushButton("Sačuvaj i štampaj uputnicu i kod…")
        self.save_print_btn.setDefault(True)
        self.save_print_btn.clicked.connect(lambda: self.save(print_after=True))
        self.close_btn = QPushButton("Odustani")
        self.close_btn.clicked.connect(self.reject)
        for b in (self.save_btn, self.save_print_btn, self.close_btn):
            bb.addWidget(b)
        v.addLayout(bb)
        self.resize(1040, 860)
        self._load(self.order)

    # ---------------------------------------------------------------- building
    def _first_finding(self):
        fs = O.orderable(self.report)
        if not fs:
            return None
        best = I.most_suspicious(self.report)
        for f in fs:
            if best and I.cat_key((f.get("values") or {}).get("finding_cat")) == best:
                return f.get("n")
        return fs[0].get("n")

    def _row(self, field):
        row = self._FieldRow(field)
        row.comment.hide()                           # an order has no comment per field
        row.changed.connect(self._changed)
        self.rows[field.key] = row
        return row

    def _load(self, o: dict):
        self._loading = True
        try:
            i = self.finding.findData(o.get("finding_n"))
            if i < 0 and o.get("finding_n") is not None and o.get("finding"):
                self.finding.addItem(o["finding"], o["finding_n"])       # a finding renumbered since
                i = self.finding.count() - 1
            self.finding.setCurrentIndex(max(0, i))
            a = o.get("answers") or {}
            for k, row in self.rows.items():
                row.set_value(a.get(k))
            self.clinical.setPlainText(a.get("o_clinical") or "")
            self.taken.set_value(o.get("taken_at"))
            self.formalin.set_value(o.get("formalin_at"))
        finally:
            self._loading = False
        self._apply()

    def _apply(self):
        o = self.order
        number = O.number_text(o) or "nova (broj se dodeljuje pri čuvanju)"
        who = o.get("ordered_by") or getattr(self.user, "username", "") or ""
        at = O.when(o.get("ordered_at")) or datetime.now().strftime("%d.%m.%Y. %H:%M")
        self.top.setText(f"<b>Uputnica {number}</b> &nbsp;·&nbsp; ID pacijenta: <b>{o.get('patient_id') or '—'}</b>"
                         f" &nbsp;·&nbsp; uputio: {self.names.get(who, who) or '—'}, {at}")
        st = o.get("stage") or O.stage(o)
        ro = st in ("received", "cancelled") or not O.may_order(self.user)
        if st == "received":
            rb = o.get("received_by") or ""
            self.state.setText(f"Laboratorija je primila uzorak ({self.names.get(rb, rb)}, "
                               f"{O.when(o.get('received_at'))}) – uputnica se više ne menja.")
            self.state.show()
        elif st == "cancelled":
            self.state.setText(f"Uputnica je poništena: {o.get('cancel_reason') or ''}")
            self.state.show()
        else:
            self.state.hide()
        self.finding.setEnabled(not ro)
        for row in self.rows.values():
            row.setEnabled(not ro)
        self.clinical.setReadOnly(ro)
        self.taken.set_read_only(ro)
        self.formalin.set_read_only(ro)
        self.save_btn.setVisible(not ro)
        self.save_print_btn.setVisible(not ro)
        self.close_btn.setText("Zatvori" if ro or o.get("id") else "Odustani")
        self.cancel_btn.setVisible(o.get("id") is not None and st in ("ordered", "biopsied")
                                   and O.may_order(self.user))
        self.print_btn.setVisible(o.get("id") is not None)
        self._changed()

    def _finding_picked(self, _i=None):
        if self._loading:
            return
        n = self.finding.currentData()
        f = O._finding(self.report, n)
        if f is None or self.order.get("id") is not None:
            self._changed()
            return
        d = O.blank(self.report, n)                   # a new order follows the finding picked
        self.rows["o_procedure"].set_value(d["answers"].get("o_procedure"))
        self.clinical.setPlainText(d["answers"].get("o_clinical") or "")
        self._changed()

    def _times_changed(self, *_a):
        if not self._loading:
            self._changed()

    def collect(self) -> dict:
        o = dict(self.order)
        a = {k: row.value() for k, row in self.rows.items()}
        a["o_clinical"] = self.clinical.toPlainText().strip()
        o["answers"] = a
        o["finding_n"] = self.finding.currentData()
        o["taken_at"] = self.taken.value()
        o["formalin_at"] = self.formalin.value()
        return o

    def _changed(self):
        if getattr(self, "_loading", False):
            return
        o = self.collect()
        fna = O.is_fna(o)
        self.g_fix.setTitle("Citologija (aspiracija tankom iglom) – umesto formalina" if fna else "Vreme i fiksacija")
        for k in O.CORE_ONLY:
            self.rows[k].setVisible(not fna)
        for r in self.cyto_rows:
            r.setVisible(fna)
        self.formalin.setVisible(not fna)
        other = (o["answers"].get("o_fixative") or "") not in ("", O.FORMALIN)
        self.rows["o_fixative_other"].setVisible(not fna and other)
        if fna and self.rows["o_protocol"].value() == O.PROTOCOL_DEFAULT:
            self.rows["o_protocol"].set_value(O.PROTOCOL_CYTOLOGY)
        elif not fna and self.rows["o_protocol"].value() not in O.protocols_for(o):
            self.rows["o_protocol"].set_value(O.PROTOCOL_DEFAULT)      # B1: no cytology / node template on a breast core
            o = self.collect()
        text, tone = O.cold_ischaemia_text(o)
        self.ci.setVisible(not fna)
        self.ci.setText(text)
        theme.set_tone(self.ci, tone)
        st = o.get("stage") or O.stage(o)
        gaps = O.order_missing(o) if st not in ("received", "cancelled") else []
        for k, row in self.rows.items():
            row.set_missing(any(g == k for g, _t in gaps))
        self.missing.setText(("Nedostaje: " + "; ".join(t for _k, t in gaps)) if gaps else "")
        self.missing.setVisible(bool(gaps))
        ok = not gaps
        self.save_btn.setEnabled(ok)
        self.save_print_btn.setEnabled(ok)

    # ---------------------------------------------------------------- actions
    def save(self, print_after: bool = False) -> bool:
        o = self.collect()
        try:
            stored = self.store.save(o, self.user)
        except O.OrderConflict as e:
            QMessageBox.warning(self, TITLE, str(e))
            fresh = self.store.get(o["id"]) if o.get("id") else None
            if fresh is not None:
                self.order = fresh
                self._load(fresh)
            return False
        except I.ImagingError as e:
            QMessageBox.warning(self, TITLE, str(e))
            return False
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return False
        self.order = stored
        self.saved = True
        self._load(stored)
        if print_after:
            if print_order(self, stored, self.names):
                print_label(self, stored)
        self.accept()
        return True

    def cancel_order(self):
        o = self.order
        if o.get("id") is None:
            return
        reason, ok = QInputDialog.getText(self, "Poništi uputnicu", f"Razlog poništavanja uputnice {o['number']}:")
        if not ok:
            return
        try:
            self.order = self.store.cancel(o["id"], self.user, reason)
        except I.ImagingError as e:
            QMessageBox.warning(self, "Poništi uputnicu", str(e))
            return
        except storage.Errors:
            QMessageBox.information(self, "Poništi uputnicu", DB_AWAY)
            return
        self.saved = True
        self._load(self.order)


# ---------------------------------------------------------------------------------------------- the paper
def _font(dpmm: float, mm: float, bold: bool = False) -> QFont:
    f = QFont("Arial")
    f.setPixelSize(max(1, round(mm * dpmm)))
    f.setBold(bold)
    return f


def paint_order(p: QPainter, dpmm: float, order: dict, names: dict | None = None) -> None:
    """The A4 order: the title, the lines (wrapped) and the patient ID bar code at the top right."""
    black = QColor(0, 0, 0)   # paper
    p.save()
    p.setPen(black)
    left, width = 15 * dpmm, 180 * dpmm
    p.setFont(_font(dpmm, 5, True))
    p.drawText(QRectF(left, 12 * dpmm, 125 * dpmm, 10 * dpmm), Qt.AlignLeft | Qt.TextWordWrap,
               "UPUTNICA ZA PATOHISTOLOŠKU ANALIZU")
    pid = str(order.get("patient_id") or "")
    if pid:
        w_mm, _h = casecode.code_size_mm(pid, "bar")
        paint_code(p, (PAGE_MM[0] - 12 - w_mm) * dpmm, 8 * dpmm, dpmm, pid, "bar")
    font = _font(dpmm, 3.6)
    p.setFont(font)
    fm = QFontMetricsF(font)
    y = 30 * dpmm
    for line in O.order_lines(order, names):
        if not line:
            y += 3 * dpmm
            continue
        r = fm.boundingRect(QRectF(left, y, width, 1000 * dpmm), Qt.AlignLeft | Qt.TextWordWrap, line)
        p.drawText(QRectF(left, y, width, r.height()), Qt.AlignLeft | Qt.TextWordWrap, line)
        y += r.height() + 1.6 * dpmm
    p.restore()


def paint_label(p: QPainter, dpmm: float, order: dict, x: float = 0.0, y: float = 0.0) -> None:
    """The 56 × 30 mm container sticker at (x, y) device pixels: the patient ID bar code, the order number, the
    side and the finding, the time."""
    black = QColor(0, 0, 0)   # paper
    p.save()
    pid = str(order.get("patient_id") or "")
    if pid:
        paint_code(p, x + 2 * dpmm, y + 1.5 * dpmm, dpmm, pid, "bar")
    p.setPen(black)
    p.setFont(_font(dpmm, 2.6, True))
    first, second = O.label_lines(order)
    p.drawText(QRectF(x + 2 * dpmm, y + 20.5 * dpmm, (LABEL_MM[0] - 4) * dpmm, 4 * dpmm), Qt.AlignLeft, first)
    p.setFont(_font(dpmm, 2.6))
    p.drawText(QRectF(x + 2 * dpmm, y + 24.5 * dpmm, (LABEL_MM[0] - 4) * dpmm, 4 * dpmm), Qt.AlignLeft, second)
    p.restore()


def _printer(page_mm=None):
    from PySide6.QtGui import QPageLayout, QPageSize
    from PySide6.QtPrintSupport import QPrinter
    printer = QPrinter(QPrinter.HighResolution)
    if page_mm is None:
        printer.setPageSize(QPageSize(QPageSize.A4))
    else:
        printer.setPageSize(QPageSize(QSizeF(*page_mm), QPageSize.Millimeter, "Nalepnica 56 x 30 mm"))
        printer.setPageOrientation(QPageLayout.Landscape if page_mm[0] > page_mm[1] else QPageLayout.Portrait)
    printer.setFullPage(True)                 # positions are from the edge of the paper (as the case code, v0.42)
    return printer


def _dpmm(printer) -> float:
    return printer.resolution() / 25.4


def print_order(parent, order: dict, names: dict | None = None) -> bool:
    if not order.get("id"):
        return False
    from PySide6.QtPrintSupport import QPrintDialog
    printer = _printer()
    dlg = QPrintDialog(printer, parent)
    dlg.setWindowTitle(f"Štampaj uputnicu {order.get('number') or ''}")
    if dlg.exec() != QDialog.Accepted:
        return False
    p = QPainter(printer)
    try:
        paint_order(p, _dpmm(printer), order, names)
    finally:
        p.end()
    return True


def print_label(parent, order: dict) -> bool:
    if not order.get("id"):
        return False
    from PySide6.QtPrintSupport import QPrintDialog
    printer = _printer(LABEL_MM)
    dlg = QPrintDialog(printer, parent)
    dlg.setWindowTitle("Štampaj nalepnicu za posudu (56 × 30 mm)")
    if dlg.exec() != QDialog.Accepted:
        return False
    p = QPainter(printer)
    try:
        paint_label(p, _dpmm(printer), order)
    finally:
        p.end()
    return True


def order_pdf(order: dict, names: dict | None = None) -> bytes:
    """The order as an A4 PDF (the sticker is not in it)."""
    import os
    import tempfile
    from PySide6.QtPrintSupport import QPrinter
    fd, path = tempfile.mkstemp(prefix="sinoptik-", suffix=".pdf")
    os.close(fd)
    try:
        printer = _printer()
        printer.setOutputFormat(QPrinter.PdfFormat)
        printer.setOutputFileName(path)
        p = QPainter(printer)
        try:
            paint_order(p, _dpmm(printer), order, names)
        finally:
            p.end()
        with open(path, "rb") as f:
            return f.read()
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def save_order_pdf(parent, order: dict, names: dict | None = None) -> None:
    if not order.get("id"):
        return
    name = f"Uputnica {order.get('number', '').replace('/', '-')}.pdf"
    path, _ = QFileDialog.getSaveFileName(parent, "Sačuvaj uputnicu kao PDF", name, "PDF (*.pdf)")
    if not path:
        return
    try:
        with open(path, "wb") as f:
            f.write(order_pdf(order, names))
    except Exception as e:  # noqa: BLE001 - say what went wrong with the file
        QMessageBox.warning(parent, "PDF", f"PDF nije sačuvan: {e}")


# ---------------------------------------------------------------------------------------------- the laboratory
def receivers(db) -> list:
    """Who may accept a biopsy: the active laboratory technicians first, then the administrators."""
    try:
        users = [u for u in db.users.all() if u.active and u.can("imaging_receive")]
    except storage.Errors:
        return []
    return sorted(users, key=lambda u: (u.role != "technician", u.display.lower()))


def _order_line(o: dict) -> str:
    a = o.get("answers") or {}
    what = [o.get("finding") or ""]
    proc = a.get("o_procedure") or ""
    if a.get("o_needle"):
        proc += f" {a['o_needle']}"
    if a.get("o_cores") and not O.is_fna(o):
        proc += f", {a['o_cores']} cilindara"
    if a.get("o_smears") and O.is_fna(o):
        proc += f", {a['o_smears']} razmaza"
    what.append(proc.strip())
    if o.get("taken_at"):
        what.append(f"biopsirano {O.when(o['taken_at'], year=False)}")
    else:
        what.append("još nije upisano vreme biopsije")
    fx = O.in_formalin_text(o)
    if fx:
        what.append(fx[0].lower() + fx[1:])
    return (f"{H.BADGE} · " if H.is_on(o) else "") + f"{o.get('number')} · " + " · ".join(w for w in what if w)


class ReceiveDialog(QDialog):
    """The technician accepts the sample: patient ID (scanned or typed) or the order number, the order, how many
    containers / cores came, a note, who and the sign-in password."""

    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.store = O.OrderStore(db.conn)
        self.names = names_of(db)
        self.received: list[dict] = []
        self.setWindowTitle(RECEIVE_TITLE)
        v = QVBoxLayout(self)
        g = QGridLayout()
        g.addWidget(QLabel("Skenirajte kod pacijenta ili upišite ID (ili broj uputnice IMG-…):"), 0, 0)
        self.pid = QLineEdit()
        self.pid.setValidator(QRegularExpressionValidator(QRegularExpression(r"(\d{0,6}|[Ii][Mm][Gg][-\s\d/]{0,9})")))
        self.pid.setClearButtonEnabled(True)
        self.pid.returnPressed.connect(self.find)
        self.pid.textChanged.connect(lambda _t: self._find_timer.start())
        self._find_timer = QTimer(self, singleShot=True, interval=300)
        self._find_timer.timeout.connect(self.find)
        g.addWidget(self.pid, 0, 1)
        v.addLayout(g)
        v.addWidget(QLabel("Otvorene uputnice ovog pacijenta:"))
        self.list = QListWidget()
        self.list.setMinimumHeight(110)
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.currentItemChanged.connect(lambda *_a: self._picked())
        v.addWidget(self.list)
        g2 = QGridLayout()
        g2.addWidget(QLabel("Broj posuda / cilindara primljeno:"), 0, 0)
        self.count = QSpinBox(minimum=0, maximum=60)
        self.count.setFixedWidth(80)
        g2.addWidget(self.count, 0, 1, Qt.AlignLeft)
        g2.addWidget(QLabel("Napomena:"), 1, 0)
        self.note = QLineEdit()
        g2.addWidget(self.note, 1, 1)
        g2.addWidget(QLabel("Broj slučaja (PH), ako je dodeljen:"), 2, 0)
        self.case_number = QLineEdit(placeholderText="npr. 11234/26")
        self.case_number.setFixedWidth(200)
        self.case_number.setToolTip("Uputnica se povezuje sa slučajem tog broja; ako slučaj još nije unet, veza čeka "
                                    "prvo čuvanje slučaja. Biopsija dojke se izveštava samo po CAP protokolima "
                                    "biopsije dojke.")
        g2.addWidget(self.case_number, 2, 1, Qt.AlignLeft)
        g2.addWidget(QLabel("Primio (tehničar):"), 3, 0)
        self.who = QComboBox()
        self.who.setMinimumWidth(280)
        for u in receivers(db):
            self.who.addItem(f"{u.display} – {u.level_label}", u.username)
        if user is not None:
            self.who.setCurrentIndex(max(0, self.who.findData(user.username)))
        g2.addWidget(self.who, 3, 1, Qt.AlignLeft)
        g2.addWidget(QLabel("Lozinka za prijavu:"), 4, 0)
        self.password = QLineEdit(echoMode=QLineEdit.Password)
        self.password.setFixedWidth(200)
        self.password.returnPressed.connect(self.confirm)
        g2.addWidget(self.password, 4, 1, Qt.AlignLeft)
        self.result = QLabel()
        self.result.setWordWrap(True)
        g2.addWidget(self.result, 5, 1)
        v.addLayout(g2)
        note = QLabel("Prijem se beleži sa vremenom i imenom tehničara. Upisan broj slučaja (PH) povezuje uputnicu sa "
                      "slučajem; može se povezati i kasnije, iz prozora za izveštavanje.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        v.addWidget(note)
        bb = QHBoxLayout()
        bb.addStretch(1)
        self.ok = QPushButton("Potvrdi prijem")
        self.ok.setDefault(True)
        self.ok.clicked.connect(self.confirm)
        bb.addWidget(self.ok)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        bb.addWidget(close)
        v.addLayout(bb)
        self.resize(900, 460)
        self._picked()

    def find(self, keep_message: bool = False):
        self._find_timer.stop()
        text = self.pid.text().strip()
        self.list.clear()
        orders: list[dict] = []
        try:
            if O.parse_number(text):
                o = self.store.by_number(text)
                orders = [o] if o is not None and o["stage"] in ("ordered", "biopsied") else []
            elif I.valid_patient_id(text):
                orders = self.store.of_patient(text, open_only=True)
        except storage.Errors:
            self._say(DB_AWAY, "alarm")
            return
        for o in orders:
            it = QListWidgetItem(_order_line(o))
            it.setData(Qt.UserRole, o)
            if H.is_on(o):
                theme.set_item_tone(it, H.TONE)
                it.setToolTip(H.TIP)
            elif not o.get("taken_at"):
                theme.set_item_tone(it, "muted")
            self.list.addItem(it)
        if orders:
            first = next((i for i, o in enumerate(orders) if o.get("taken_at")), 0)
            self.list.setCurrentRow(first)
            if not keep_message:
                self._say("", None)
        elif text and not keep_message:
            self._say("Nema otvorene uputnice za ovaj ID pacijenta." if I.valid_patient_id(text) or O.parse_number(text)
                      else "", "warn")
        self._picked()

    def _say(self, text: str, tone):
        self.result.setText(text)
        theme.set_tone(self.result, tone)

    def current(self) -> dict | None:
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it is not None else None

    def _picked(self):
        o = self.current()
        self.ok.setEnabled(o is not None)
        if o is not None:
            a = o.get("answers") or {}
            self.count.setValue(int((a.get("o_smears") if O.is_fna(o) else a.get("o_cores")) or 1))

    def confirm(self):
        o = self.current()
        if o is None:
            return
        if not o.get("taken_at") and QMessageBox.question(
                self, RECEIVE_TITLE, f"Na uputnici {o['number']} radiolog još nije upisao vreme uzimanja uzorka.\n"
                                     "Primiti uzorak ipak?") != QMessageBox.Yes:
            return
        try:
            got = self.store.receive(o["id"], self.db.users, self.who.currentData() or "", self.password.text(),
                                     self.count.value(), self.note.text(), self.case_number.text())
        except I.ImagingError as e:
            self._say(str(e), "alarm")
            self.password.selectAll()
            return
        except storage.Errors:
            self._say(DB_AWAY, "alarm")
            return
        self.received.append(got)
        who = self.names.get(got["received_by"], got["received_by"])
        link = ""
        if self.case_number.text().strip():
            from .. import order_links as L
            link = f" Uputnica je {L.order_case_text(self.db.conn, L.IMG, got['id'])}."
        self._say(f"Lozinka potvrđena: {who}. Primljeno po uputnici {got['number']} "
                  f"({got['received_count']}), {O.when(got['received_at'])}.{link}", "ok")
        self.password.clear()
        self.note.clear()
        self.case_number.clear()
        self.find(keep_message=True)


def show_receive(parent, db, user) -> list[dict]:
    if user is not None and not ui_visible(user, "imaging_receive"):
        return []
    d = ReceiveDialog(db, user, parent)
    d.exec()
    return d.received


# ---------------------------------------------------------------------------------------------- the board
COLUMNS = (("ordered", "Popunjene – čeka biopsiju", "Nema uputnica koje čekaju biopsiju."),
           ("biopsied", "Biopsirane – čeka prijem u laboratoriji", "Nijedan uzorak ne čeka prijem."),
           ("received", "Primljene u laboratoriji", "Nema primljenih uzoraka za izabrani dan."))
CARD_STATE = {"ordered": "ordered", "biopsied": "working", "received": "done"}


def _steps(o: dict) -> list[tuple[str, bool | None, str]]:
    return [("Popunjeno", True, O.when(o.get("ordered_at"), year=False)),
            ("Biopsirano", bool(o.get("taken_at")), O.when(o.get("taken_at"), year=False)),
            ("Primljeno u lab.", bool(o.get("received_at")), O.when(o.get("received_at"), year=False)),
            (O.LATER_STEP, None, "")]


class OrderCard(QFrame):
    def __init__(self, o: dict, board: "ImagingBoard"):
        super().__init__()
        self.order, self.board = o, board
        self.setObjectName("labCard")
        self.setProperty("state", CARD_STATE.get(o["stage"], "ordered"))
        waiting = o["stage"] in ("ordered", "biopsied")
        self.setProperty("hitno", H.is_on(o) and waiting)
        v = QVBoxLayout(self)
        v.setSpacing(2)
        names = board.names
        if H.is_on(o):
            mark = QHBoxLayout()
            mark.addWidget(hitno_ui.badge())
            mark.addStretch(1)
            v.addLayout(mark)

        def line(text, obj):
            lab = QLabel(text)
            lab.setObjectName(obj)
            lab.setWordWrap(True)
            v.addWidget(lab)
            return lab
        line(str(o.get("patient_id") or ""), "labNumber")
        a = o.get("answers") or {}
        proc = a.get("o_procedure") or ""
        if a.get("o_needle"):
            proc += f" {a['o_needle']}"
        if a.get("o_cores") and not O.is_fna(o):
            proc += f", {a['o_cores']} cilindara"
        line(f"{o.get('finding') or ''} · {proc}".strip(" ·"), "labPatient")
        who = o.get("ordered_by") or ""
        line(f"Uputnica {o.get('number')} · {names.get(who, who)}", "labTag")
        if o["stage"] == "biopsied":
            fx = O.in_formalin_text(o)
            if fx:
                line(fx, "labStainer")
        if o["stage"] == "received":
            rb = o.get("received_by") or ""
            line(f"Primio/la: {names.get(rb, rb)} (lozinka potvrđena) · {O.when(o.get('received_at'), year=False)}"
                 f" · {o.get('received_count') or '—'} posuda/cilindara"
                 + (f" · {o['received_note']}" if o.get("received_note") else ""), "labEta")
        steps = QHBoxLayout()
        for name, done, at in _steps(o):
            s = QLabel(("✓ " if done is True else "○ " if done is False else "· ") + name + (f"\n{at}" if at else ""))
            s.setObjectName("labTag")
            theme.set_tone(s, "ok" if done is True else "muted" if done is None else None)
            steps.addWidget(s)
            steps.addSpacing(6)
        steps.addStretch(1)
        v.addLayout(steps)
        bl = QHBoxLayout()
        b = QPushButton("Otvori uputnicu")
        b.clicked.connect(lambda: board.open_order(self.order))
        bl.addWidget(b)
        more = QToolButton(text="Još ▾")
        more.setPopupMode(QToolButton.InstantPopup)
        m = QMenu(more)
        m.addAction("Štampaj uputnicu…", lambda: print_order(board, self.order, board.names))
        m.addAction("Štampaj nalepnicu za posudu…", lambda: print_label(board, self.order))
        if waiting and hitno_ui.may_set(board.user):
            m.addAction(H.UNSET_TEXT if H.is_on(o) else H.SET_TEXT,
                        lambda: board.switch_hitno(self.order, not H.is_on(self.order)))
        if o["stage"] in ("ordered", "biopsied"):
            m.addAction("Poništi uputnicu…", lambda: board.cancel(self.order))
        if o["stage"] == "received":
            m.addAction("Poništi prijem…", lambda: board.undo_receive(self.order))
        m.addAction("Istorija…", lambda: board.history(self.order))
        more.setMenu(m)
        bl.addWidget(more)
        bl.addStretch(1)
        v.addLayout(bl)


class BoardColumn(QFrame):
    def __init__(self, key: str, title: str, empty: str):
        super().__init__()
        self.key, self.title, self.empty_text = key, title, empty
        v = QVBoxLayout(self)
        v.setContentsMargins(2, 2, 2, 2)
        self.head = QLabel(title)
        self.head.setObjectName("labColumn")
        v.addWidget(self.head)
        self.extra = QHBoxLayout()
        v.addLayout(self.extra)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        box = QWidget()
        self.cards = QVBoxLayout(box)
        self.cards.setContentsMargins(0, 0, 0, 0)
        self.cards.addStretch(1)
        scroll.setWidget(box)
        v.addWidget(scroll, 1)

    def fill(self, orders: list[dict], board):
        while self.cards.count() > 1:
            w = self.cards.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        self.head.setText(f"{self.title} ({len(orders)})")
        if not orders:
            lab = QLabel(self.empty_text)
            lab.setObjectName("hint")
            lab.setWordWrap(True)
            self.cards.insertWidget(0, lab)
        for i, o in enumerate(orders):
            self.cards.insertWidget(i, OrderCard(o, board))


class ImagingBoard(QMainWindow):
    """The Administrator's board of the centre's biopsies; radiologists never see it (Bojan, 29 Nov)."""

    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        if parent is not None:
            self.setWindowFlag(Qt.Window, True)
        self.db, self.user = db, user
        self.store = O.OrderStore(db.conn)
        self.names = names_of(db)
        self._stamp = None
        self.setWindowTitle(f"Sinoptik – {BOARD_TITLE}")
        tb = QToolBar(BOARD_TITLE)
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.addToolBar(tb)
        t = QLabel(f" {BOARD_TITLE} – samo administrator ")
        t.setObjectName("itemTitle")
        tb.addWidget(t)
        tb.addSeparator()
        tb.addAction("Osveži", lambda: self.reload(force=True)).setShortcut("F5")
        tb.addAction("Prijem biopsija…", self.receive)
        root = QWidget()
        h = QHBoxLayout(root)
        h.setSpacing(4)
        self.columns: dict[str, BoardColumn] = {}
        for key, title, empty in COLUMNS:
            c = BoardColumn(key, title, empty)
            self.columns[key] = c
            h.addWidget(c, 1)
        done = self.columns["received"]
        self.day = QDateEdit(QDate.currentDate())
        self.day.setCalendarPopup(True)
        self.day.setDisplayFormat("dd.MM.yyyy.")
        self.day.dateChanged.connect(lambda _d: self.reload(force=True))
        self.search = QLineEdit(placeholderText="ID pacijenta / uputnica")
        self.search.setClearButtonEnabled(True)
        self._search_timer = QTimer(self, singleShot=True, interval=350)
        self._search_timer.timeout.connect(lambda: self.reload(force=True))
        self.search.textChanged.connect(lambda _t: self._search_timer.start())
        done.extra.addWidget(self.day)
        done.extra.addWidget(self.search, 1)
        self.setCentralWidget(root)
        self.status = QLabel()
        self.statusBar().addWidget(self.status, 1)
        self.resize(1600, 820)
        from .. import live
        self._timer = QTimer(self, interval=live.interval_seconds(db) * 1000)
        self._timer.timeout.connect(self.reload)
        self._timer.start()
        self.reload(force=True)

    def reload(self, force: bool = False):
        try:
            stamp = (self.store.stamp(), self.day.date().toPython(), self.search.text().strip(), date.today())
            if not force and stamp == self._stamp:
                return
            board = self.store.board(self.day.date().toPython(), self.search.text())
        except storage.Errors:
            self.status.setText("Baza trenutno nije dostupna – tabla nije osvežena.")
            return
        self._stamp = stamp
        self.names = names_of(self.db)
        for key, col in self.columns.items():
            col.fill(board[key], self)
        self.status.setText(f"Osveženo u {datetime.now():%H:%M:%S}   ·   Radiolozi ovu tablu ne vide.")

    def _report(self, o: dict) -> dict | None:
        return I.ImagingStore(self.db.conn).get(o["report_id"])

    def open_order(self, o: dict):
        fresh = self.store.get(o["id"]) or o
        report = self._report(fresh)
        if report is None:
            QMessageBox.warning(self, TITLE, "BI-RADS izveštaj ove uputnice više ne postoji.")
            return
        OrderDialog(self.db, self.user, report, fresh, parent=self).exec()
        self.reload(force=True)

    def receive(self):
        show_receive(self, self.db, self.user)
        self.reload(force=True)

    def cancel(self, o: dict):
        reason, ok = QInputDialog.getText(self, "Poništi uputnicu", f"Razlog poništavanja uputnice {o['number']}:")
        if not ok:
            return
        try:
            self.store.cancel(o["id"], self.user, reason)
        except I.ImagingError as e:
            QMessageBox.warning(self, "Poništi uputnicu", str(e))
        except storage.Errors:
            QMessageBox.information(self, "Poništi uputnicu", DB_AWAY)
        self.reload(force=True)

    def switch_hitno(self, o: dict, on: bool) -> bool:
        try:
            changed = self.store.set_hitno(o["id"], self.user, on)
        except I.ImagingError as e:
            QMessageBox.warning(self, BOARD_TITLE, str(e))
            changed = False
        except storage.Errors:
            QMessageBox.information(self, BOARD_TITLE, DB_AWAY)
            changed = False
        self.reload(force=True)
        return changed

    def undo_receive(self, o: dict):
        reason, ok = QInputDialog.getText(self, "Poništi prijem",
                                          f"Prijem po uputnici {o['number']} se vraća. Razlog:")
        if not ok:
            return
        try:
            self.store.undo_receive(o["id"], self.user, reason)
        except I.ImagingError as e:
            QMessageBox.warning(self, "Poništi prijem", str(e))
        except storage.Errors:
            QMessageBox.information(self, "Poništi prijem", DB_AWAY)
        self.reload(force=True)

    def history(self, o: dict):
        acts = {"created": "napravljena", "saved": "sačuvana", "received": "primljeno u laboratoriji",
                "cancelled": "poništena", "receipt_undone": "prijem poništen",
                H.ON_ACTION: "označena kao hitna", H.OFF_ACTION: "uklonjena oznaka hitno"}
        rows = self.store.log(o["id"])
        text = "\n".join(f"{O.when(r['at'])}  {self.names.get(r['user'], r['user'] or '')}: "
                         f"{acts.get(r['action'], r['action'])}" + (f" – {r['reason']}" if r.get("reason") else "")
                         for r in rows)
        QMessageBox.information(self, f"Istorija uputnice {o['number']}", text or "Nema zapisa.")
