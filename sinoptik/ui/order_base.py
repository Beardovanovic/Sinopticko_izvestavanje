"""The shared base of the four order dialogs to pathology (DUP1, code review of v0.152.1; fix group 4, 23 Dec 2026).

The orders of the Centar za imidžing dijagnostiku (BI-RADS, ui/imaging_orders.py), of the O-RADS and LI-RADS windows
(ui/orads_orders.py, ui/lirads_orders.py) and of Nuklearna medicina (ui/thyroid_orders.py) were four near-copies that
had drifted apart. What they have in common lives here once; each module keeps only what is its own (the fields of
„Šta se šalje”, the lines of the paper, the texts).

- OrderDialogBase: one order: the head line, the banner of a received or cancelled order, the fields, „Za patologa”,
  what is missing, „Poništi uputnicu…”, „Dnevnik uputnice”, „Štampa ▾”, the save buttons. C42 (v0.155.0): a save
  refused because the order changed on another PC offers „Učitaj noviju verziju” (take_newer).
- ReceiveDialogBase: the laboratory accepts the sample of an order with the technician's own password.
- The paper: paint_order_page / paint_sticker / print_page draw the A4 order and the 56 × 30 mm sticker (black on
  white) with the ORDER NUMBER as a Code 128 bar code (the program's one bar code logic, ui/casecode.paint_code); the
  hospital patient ID is printed as text only (RO5, Bojan 23 Dec 2026). A scan at reception therefore opens exactly
  that order, even when the patient has two open orders (two lesions biopsied in one session). Papers printed before
  v0.157.0 carry the patient ID in the code: such a scan lists that patient's open orders and the technician picks
  one (nothing is preselected when there is more than one).
- One print rule for all four (may_print_order; coordinator 23 Dec 2026): the order sheet and its container or
  smear-box sticker are printed by the level that writes that order type and by the Administrator – never by a
  resident, never by a level that only reads the order (a pathologist in „Radiologija”). Cassette and slide labels and
  the case code are not printed here: those stay with the laboratory technician and the Administrator
  (auth.may_print_labels).
No patient name and no admission number anywhere: the hospital patient ID and the PH number only.
"""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QDateTime, QRectF, QRegularExpression, QSizeF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QRegularExpressionValidator
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateTimeEdit, QDialog, QGridLayout, QGroupBox, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox,
                               QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QToolButton, QVBoxLayout, QWidget)

from .. import casecode, casenum, storage
from .. import hitno as H
from . import theme
from .casecode import paint_code

EMPTY_PASSWORD = "Upišite lozinku za prijavu da biste potvrdili prijem."
DB_AWAY = "Baza trenutno nije dostupna, pa izmena nije sačuvana. Pokušajte ponovo za nekoliko trenutaka."
LABEL_MM = (56.0, 30.0)
PAGE_MM = (210.0, 297.0)
NEW_NUMBER = "nova (broj se dodeljuje pri čuvanju)"
NOT_ALLOWED_PRINT = "Uputnicu i nalepnicu štampa samo nivo koji piše ovu uputnicu i administrator."
LOG_ACTIONS = {"created": "napisana", "saved": "izmenjena", "received": "uzorak primljen", "cancelled": "poništena",
               "receipt_undone": "prijem poništen", H.ON_ACTION: "označena kao hitna",
               H.OFF_ACTION: "skinuta oznaka hitno"}


# ---------------------------------------------------------------------------------------------- shared helpers
# The reception field. A USB scanner in keyboard mode types the order number through the PC's keyboard layout: on
# the Serbian Latin layout its "-" and "/" arrive as other characters ('IMG'0042-26'), on the Serbian Cyrillic layout
# the letters arrive in Cyrillic ('ИМГ…'). The program's one reader of order numbers (casenum.order_number, RO5a)
# knows these forms; the order stores' own parse_number then reads the normalised number.
def typed_text(text: str | None) -> str:
    """The reception field's text as the order stores read it: an order number scanned or typed with any
    separators ('IMG'0042-26', 'имг 42/26', 'nm-7-26') -> 'IMG-0042/26' style; anything else only stripped."""
    t = (text or "").strip()
    return casenum.order_number(t) or t


def may_print_order(user, may_order) -> bool:
    """The one print rule of the four order dialogs: the order sheet and its sticker go with whoever may write that
    order type (may_order(user)) and the Administrator; a resident prints nothing. user None: the program itself."""
    if user is None:
        return True
    if getattr(user, "role", "") == "resident":
        return False
    return bool(may_order(user))


def take_newer(parent, title: str, reason: str, store, order: dict) -> dict | None:
    """C42: a save refused because the order changed on another PC. The stored order when the user chose to load it
    (or must: it was received or cancelled meanwhile), None to keep their own entry on screen."""
    fresh = store.get(order["id"]) if order.get("id") else None
    if fresh is None:
        QMessageBox.warning(parent, title, reason)
        return None
    if (fresh.get("stage") or "") in ("received", "cancelled"):
        QMessageBox.warning(parent, title, reason + "\n\nPrikazuje se sačuvana uputnica.")
        return fresh
    box = QMessageBox(QMessageBox.Warning, title, reason, parent=parent)
    box.setInformativeText("Učitati noviju verziju? Vaš unos se tada odbacuje.")
    load = box.addButton("Učitaj noviju verziju", QMessageBox.AcceptRole)
    box.addButton("Zadrži moj unos", QMessageBox.RejectRole)
    box.exec()
    return fresh if box.clickedButton() is load else None


def names_of(db) -> dict:
    try:
        return {u.username: u.display for u in db.users.all()}
    except storage.Errors:
        return {}


def log_text(rows: list[dict], names: dict, when) -> list[str]:
    """The lines of „Dnevnik uputnice”: when · who · what (– the reason)."""
    out = []
    for r in rows:
        who = names.get(r.get("user") or "", r.get("user") or "—")
        line = f"{when(r.get('at'))} · {who} · {LOG_ACTIONS.get(r.get('action'), r.get('action'))}"
        out.append(line + (f" – {r['reason']}" if r.get("reason") else ""))
    return out


def _dt(iso: str | None):
    if not iso:
        return None
    try:
        return datetime.fromisoformat(str(iso))
    except ValueError:
        return None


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
        d = _dt(iso)
        self.on.setChecked(d is not None)
        if d is not None:
            self.edit.setDateTime(QDateTime(d))
        self._toggled(self.on.isChecked())

    def set_read_only(self, ro: bool):
        for w in (self.on, self.now_btn):
            w.setEnabled(not ro)
        self.edit.setEnabled(not ro and self.on.isChecked())


# ---------------------------------------------------------------------------------------------- the paper
def _font(dpmm: float, mm: float, bold: bool = False) -> QFont:
    f = QFont("Arial")
    f.setPixelSize(max(1, round(mm * dpmm)))
    f.setBold(bold)
    return f


def code_content(order: dict) -> str:
    """What the bar code of the order sheet and of the sticker carries: the order number ('IMG-0042/26'), never the
    patient ID (RO5); '' for an order not saved yet (it is not printed)."""
    return str(order.get("number") or "")


def paint_order_page(p: QPainter, dpmm: float, order: dict, title: str, lines) -> None:
    """The A4 order: the title, the lines (wrapped; the patient ID is one of them, as text) and the order number
    bar code at the top right."""
    black = QColor(0, 0, 0)   # paper
    p.save()
    p.setPen(black)
    left, width = 15 * dpmm, 180 * dpmm
    p.setFont(_font(dpmm, 5, True))
    p.drawText(QRectF(left, 12 * dpmm, 125 * dpmm, 10 * dpmm), Qt.AlignLeft | Qt.TextWordWrap, title)
    code = code_content(order)
    if code:
        w_mm, _h = casecode.code_size_mm(code, "bar")
        paint_code(p, (PAGE_MM[0] - 12 - w_mm) * dpmm, 8 * dpmm, dpmm, code, "bar")
    font = _font(dpmm, 3.6)
    p.setFont(font)
    fm = QFontMetricsF(font)
    y = 30 * dpmm
    for line in lines:
        if not line:
            y += 3 * dpmm
            continue
        r = fm.boundingRect(QRectF(left, y, width, 1000 * dpmm), Qt.AlignLeft | Qt.TextWordWrap, line)
        p.drawText(QRectF(left, y, width, r.height()), Qt.AlignLeft | Qt.TextWordWrap, line)
        y += r.height() + 1.6 * dpmm
    p.restore()


def paint_sticker(p: QPainter, dpmm: float, order: dict, lines, x: float = 0.0, y: float = 0.0) -> None:
    """The 56 × 30 mm sticker at (x, y) device pixels: the order number bar code (the number in small letters
    beneath it) and two lines (the first bold; it begins with the patient ID as text)."""
    black = QColor(0, 0, 0)   # paper
    p.save()
    code = code_content(order)
    if code:
        paint_code(p, x + 2 * dpmm, y + 1.5 * dpmm, dpmm, code, "bar")
    p.setPen(black)
    p.setFont(_font(dpmm, 2.6, True))
    first, second = lines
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


def print_page(parent, order: dict, paint, title: str, page_mm=None, may_order=None) -> bool:
    """The print dialog, then paint(painter, dots per mm) on the page; only a saved order is printed. may_order: the
    order type's writer test – the print rule is checked against the user of the window that asks (parent.user, as
    the case code does), so every way to the paper obeys it."""
    if not order.get("id"):
        return False
    if may_order is not None and not may_print_order(getattr(parent, "user", None), may_order):
        QMessageBox.warning(parent, "Štampa", NOT_ALLOWED_PRINT)
        return False
    from PySide6.QtPrintSupport import QPrintDialog
    printer = _printer(page_mm)
    dlg = QPrintDialog(printer, parent)
    dlg.setWindowTitle(title)
    if dlg.exec() != QDialog.Accepted:
        return False
    p = QPainter(printer)
    try:
        paint(p, _dpmm(printer))
    finally:
        p.end()
    return True


# ---------------------------------------------------------------------------------------------- the order
class OrderDialogBase(QDialog):
    """One order to pathology. A subclass gives the store module M (when, number_text, stage, order_missing), the
    store, its error class, the texts, and builds „Šta se šalje” in _build_body (it may add self.formalin and place
    self.hitno). Hooks: _load_what, _collect_what, _apply_what, _shown, _after_collect, _save_kwargs, _print_fns."""

    TITLE = ""
    M = None                                   # the store module (imaging_orders, orads_orders, …)
    ERROR = Exception                          # what the store raises for a refused action
    CONFLICT = Exception                       # the store's OrderConflict (C42)
    WAITING = ("ordered", "taken")             # the stages in which the order can still be cancelled
    WITH_HITNO = True                          # a Hitno box on a new order (the BI-RADS order: on the board only)
    HINT = ""
    RECEIVED_TEXT = "Laboratorija je primila uzorak"
    LABEL_ACTION = "Štampaj nalepnicu za posudu…"
    SAVE_PRINT_TEXT = "Sačuvaj i štampaj uputnicu i nalepnicu…"
    SIZE = (980, 780)

    def __init__(self, db, user, report: dict, order: dict, store, parent=None):
        super().__init__(parent)
        from .imaging_window import FieldRow            # the same rows as the report forms
        self._FieldRow = FieldRow
        self.db, self.user, self.report = db, user, report
        self.store = store
        self.names = names_of(db)
        self.order = order
        self.saved = False
        self._loading = True
        self.formalin: TimeField | None = None
        self.hitno: QCheckBox | None = None
        if self.WITH_HITNO:
            self.hitno = QCheckBox(H.LABEL)
            self.hitno.setToolTip(H.TIP)
        self.setWindowTitle(self.TITLE)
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
        self._build_body(bv)
        g3 = QGroupBox("Za patologa")
        l3 = QVBoxLayout(g3)
        self.clinical = QPlainTextEdit()
        self.clinical.setPlaceholderText("Klinički podaci za patologa")
        self.clinical.setFixedHeight(80)
        self.clinical.textChanged.connect(self._times_changed)
        l3.addWidget(self.clinical)
        bv.addWidget(g3)
        bv.addStretch(1)
        scroll.setWidget(body)
        v.addWidget(scroll, 1)
        hint = QLabel(self.HINT)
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
        self.log_btn = QPushButton("Dnevnik uputnice")
        self.log_btn.setToolTip("Ko je uputnicu napisao, menjao, poništio i kada je uzorak primljen")
        self.log_btn.clicked.connect(self.show_log)
        bb.addWidget(self.log_btn)
        self.pmenu = QMenu(self)
        self.pmenu.addAction("Štampaj uputnicu…", lambda: self.print_sheet(self.order))
        self.pmenu.addAction(self.LABEL_ACTION, lambda: self.print_sticker(self.order))
        self.print_btn = QToolButton(text="Štampa ▾")
        self.print_btn.setMenu(self.pmenu)
        self.print_btn.setPopupMode(QToolButton.InstantPopup)
        bb.addWidget(self.print_btn)
        bb.addStretch(1)
        self.save_btn = QPushButton("Sačuvaj uputnicu")
        self.save_btn.clicked.connect(lambda: self.save(print_after=False))
        self.save_print_btn = QPushButton(self.SAVE_PRINT_TEXT)
        self.save_print_btn.setDefault(True)
        self.save_print_btn.clicked.connect(lambda: self.save(print_after=True))
        self.close_btn = QPushButton("Odustani")
        self.close_btn.clicked.connect(self.reject)
        for b in (self.save_btn, self.save_print_btn, self.close_btn):
            bb.addWidget(b)
        v.addLayout(bb)
        self.resize(*self.SIZE)
        self._load(self.order)

    # ---------------------------------------------------------------- what a subclass gives
    def _build_body(self, layout: QVBoxLayout) -> None:
        raise NotImplementedError

    def _load_what(self, o: dict) -> None:
        """The pickers of „Šta se šalje” from the order (inside the loading guard)."""

    def _collect_what(self, o: dict) -> None:
        """What the pickers give to the order being collected."""

    def _apply_what(self, ro: bool, new: bool) -> None:
        """Enable or disable the pickers."""

    def _shown(self) -> None:
        """Which rows show for what is picked."""

    def _after_collect(self, o: dict) -> None:
        """Anything shown from the collected order (before the missing fields)."""

    def _save_kwargs(self) -> dict:
        return {"hitno": self.hitno_wanted()} if self.hitno is not None else {}

    def _print_fns(self):
        """(print_order(parent, order, names), print_label(parent, order)) of the subclass's module."""
        raise NotImplementedError

    def may_order(self) -> bool:
        """Whether the user writes this order type (self.M.may_order)."""
        return self.M.may_order(self.user)

    def may_edit(self) -> bool:
        return self.may_order()

    # ---------------------------------------------------------------- building
    def _row(self, field):
        row = self._FieldRow(field)
        row.comment.hide()                           # an order has no comment per field
        row.changed.connect(self._changed)
        self.rows[field.key] = row
        return row

    def _time_field(self, label: str) -> TimeField:
        t = TimeField(label)
        t.on.toggled.connect(self._times_changed)
        t.edit.dateTimeChanged.connect(self._times_changed)
        return t

    def _load(self, o: dict):
        self._loading = True
        try:
            self._load_what(o)
            a = o.get("answers") or {}
            for k, row in self.rows.items():
                row.set_value(a.get(k))
            self.clinical.setPlainText(a.get("o_clinical") or "")
            self.taken.set_value(o.get("taken_at"))
            if self.formalin is not None:
                self.formalin.set_value(o.get("formalin_at"))
        finally:
            self._loading = False
        self._apply()

    def _apply(self):
        o = self.order
        M = self.M
        number = o.get("number") or M.number_text(o) or NEW_NUMBER
        who = o.get("ordered_by") or getattr(self.user, "username", "") or ""
        at = M.when(o.get("ordered_at")) or datetime.now().strftime("%d.%m.%Y. %H:%M")
        mark = f" &nbsp;·&nbsp; <b>{H.BADGE}</b>" if H.is_on(o) else ""
        self.top.setText(f"<b>Uputnica {number}</b>{mark} &nbsp;·&nbsp; ID pacijenta: <b>{o.get('patient_id') or '—'}"
                         f"</b> &nbsp;·&nbsp; uputio: {self.names.get(who, who) or '—'}, {at}")
        st = o.get("stage") or M.stage(o)
        ro = st in ("received", "cancelled") or not self.may_edit()
        if st == "received":
            rb = o.get("received_by") or ""
            self.state.setText(f"{self.RECEIVED_TEXT} ({self.names.get(rb, rb)}, "
                               f"{M.when(o.get('received_at'))}) – uputnica se više ne menja.")
            self.state.show()
        elif st == "cancelled":
            self.state.setText(f"Uputnica je poništena: {o.get('cancel_reason') or ''}")
            self.state.show()
        else:
            self.state.hide()
        new = o.get("id") is None
        self._apply_what(ro, new)
        for row in self.rows.values():
            row.setEnabled(not ro)
        self.clinical.setReadOnly(ro)
        self.taken.set_read_only(ro)
        if self.formalin is not None:
            self.formalin.set_read_only(ro)
        self.save_btn.setVisible(not ro)
        self.save_print_btn.setVisible(not ro)
        self.close_btn.setText("Zatvori" if ro or not new else "Odustani")
        self.cancel_btn.setVisible(not new and st in self.WAITING and self.may_order())
        self.log_btn.setVisible(not new)
        self.print_btn.setVisible(not new and self.may_print())
        if self.hitno is not None:
            self.hitno.setVisible(H.may_set(self.user) and new)
        self._changed()

    def _times_changed(self, *_a):
        if not self._loading:
            self._changed()

    def collect(self) -> dict:
        o = dict(self.order)
        a = {k: row.value() for k, row in self.rows.items()}
        a["o_clinical"] = self.clinical.toPlainText().strip()
        o["answers"] = a
        o["taken_at"] = self.taken.value()
        if self.formalin is not None:
            o["formalin_at"] = self.formalin.value()
        self._collect_what(o)
        return o

    def _changed(self):
        if getattr(self, "_loading", False):
            return
        self._shown()
        o = self.collect()
        self._after_collect(o)
        st = o.get("stage") or self.M.stage(o)
        gaps = self.M.order_missing(o) if st not in ("received", "cancelled") else []
        for k, row in self.rows.items():
            row.set_missing(any(g == k for g, _t in gaps))
        self.missing.setText(("Nedostaje: " + "; ".join(t for _k, t in gaps)) if gaps else "")
        self.missing.setVisible(bool(gaps))
        self.save_btn.setEnabled(not gaps)
        self.save_print_btn.setEnabled(not gaps)

    def hitno_wanted(self) -> bool:
        """The Hitno box counts only while it is offered (a new order, a pathologist or the Administrator)."""
        return self.hitno is not None and not self.hitno.isHidden() and self.hitno.isChecked()

    # ---------------------------------------------------------------- printing
    def may_print(self) -> bool:
        return may_print_order(self.user, self.M.may_order)

    def print_sheet(self, order: dict) -> bool:
        if not self.may_print():
            QMessageBox.warning(self, self.TITLE, NOT_ALLOWED_PRINT)
            return False
        return bool(self._print_fns()[0](self, order, self.names))

    def print_sticker(self, order: dict) -> bool:
        if not self.may_print():
            QMessageBox.warning(self, self.TITLE, NOT_ALLOWED_PRINT)
            return False
        return bool(self._print_fns()[1](self, order))

    # ---------------------------------------------------------------- actions
    def save(self, print_after: bool = False) -> bool:
        o = self.collect()
        try:
            stored = self.store.save(o, self.user, **self._save_kwargs())
        except self.CONFLICT as e:
            fresh = take_newer(self, self.TITLE, str(e), self.store, o)
            if fresh is not None:
                self.order = fresh
                self._load(fresh)
            return False
        except self.ERROR as e:
            QMessageBox.warning(self, self.TITLE, str(e))
            return False
        except storage.Errors:
            QMessageBox.information(self, self.TITLE, DB_AWAY)
            return False
        self.order = stored
        self.saved = True
        self._load(stored)
        if print_after and self.may_print() and self.print_sheet(stored):
            self.print_sticker(stored)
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
        except self.ERROR as e:
            QMessageBox.warning(self, "Poništi uputnicu", str(e))
            return
        except storage.Errors:
            QMessageBox.information(self, "Poništi uputnicu", DB_AWAY)
            return
        self.saved = True
        self._load(self.order)

    def log_lines(self) -> list[str]:
        if self.order.get("id") is None:
            return []
        try:
            rows = self.store.log(self.order["id"])
        except storage.Errors:
            return []
        return log_text(rows, self.names, self.M.when)

    def show_log(self):
        lines = self.log_lines()
        QMessageBox.information(self, f"Dnevnik uputnice {self.order.get('number') or ''}",
                                "\n".join(lines) or "Nema zapisa.")


# ---------------------------------------------------------------------------------------------- the laboratory
class ReceiveDialogBase(QDialog):
    """The laboratory accepts the sample of an order: patient ID (scanned or typed) or the order number, the order,
    how many containers came, the PH number the sample gets, a note, who and the sign-in password. A subclass gives
    the store, the texts and the hooks receivers(), find_orders(text), waiting_orders(), line(o), default_count(o)
    and done_suffix(got)."""

    TITLE = ""
    M = None
    ERROR = Exception
    WAITING = ("ordered", "taken")             # the stages in which the sample can still be received
    SOURCE = ""                                # order_links source of the order type
    PROMPT = "Skenirajte kod uputnice ili upišite broj uputnice ili ID pacijenta:"
    # a patient ID (up to six digits) or an order number: at most three letters (the series, never a name), then
    # digits and separators of any keyboard layout
    PATTERN = r"(\d{0,6}|\p{L}{1,3}[^\p{L}]{0,10})"
    LIST_LABEL = "Uputnice koje čekaju prijem (hitne na vrhu):"
    COUNT_LABEL = "Broj posuda / uzoraka primljeno:"
    COUNT_MAX = 100
    UNIT = "posuda/uzoraka"
    CASE_TIP = ("Uputnica se povezuje sa slučajem tog broja (samo šabloni koje uputnica dozvoljava); ako slučaj još "
                "nije unet, veza čeka prvo čuvanje slučaja.")
    HINT = "Prijem se beleži sa vremenom i imenom tehničara. Bez imena pacijenta – samo bolnički ID i broj slučaja."
    NOT_FOUND = "Nema uputnice koja čeka prijem za ovaj ID ili broj."
    NOT_WAITING = ("Uputnica {number} ne čeka prijem ovde: već je primljena ili poništena, ili pripada drugom "
                   "prijemu.")
    PICK = ("Ovaj ID pacijenta ima više uputnica koje čekaju prijem ({n}). Izaberite onu čiji broj piše na posudi "
            "(stariji papir nosi kod pacijenta, a ne kod uputnice).")
    NOT_TAKEN = ("Na uputnici {number} lekar još nije upisao vreme uzimanja uzorka.\n"
                 "Primiti uzorak ipak?")
    SIZE = (880, 500)

    def __init__(self, db, user, store, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.store = store
        self.names = names_of(db)
        self.received: list[dict] = []
        self.setWindowTitle(self.TITLE)
        v = QVBoxLayout(self)
        g = QGridLayout()
        g.addWidget(QLabel(self.PROMPT), 0, 0)
        self.pid = QLineEdit()
        self.pid.setValidator(QRegularExpressionValidator(QRegularExpression(self.PATTERN)))
        self.pid.setClearButtonEnabled(True)
        self._find_timer = QTimer(self, singleShot=True, interval=300)
        self._find_timer.timeout.connect(self.find)
        self.pid.returnPressed.connect(self.find)
        self.pid.textChanged.connect(lambda _t: self._find_timer.start())
        g.addWidget(self.pid, 0, 1)
        v.addLayout(g)
        v.addWidget(QLabel(self.list_label()))
        self.list = QListWidget()
        self.list.setMinimumHeight(120)
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.currentItemChanged.connect(lambda *_a: self._picked())
        self.list.itemSelectionChanged.connect(self._picked)
        v.addWidget(self.list)
        g2 = QGridLayout()
        g2.addWidget(QLabel(self.COUNT_LABEL), 0, 0)
        self.count = QSpinBox(minimum=0, maximum=self.COUNT_MAX)
        self.count.setFixedWidth(80)
        g2.addWidget(self.count, 0, 1, Qt.AlignLeft)
        g2.addWidget(QLabel("Broj slučaja (PH):"), 1, 0)
        self.case_number = QLineEdit(placeholderText="npr. 11234/26")
        self.case_number.setFixedWidth(200)
        self.case_number.setToolTip(self.CASE_TIP)
        g2.addWidget(self.case_number, 1, 1, Qt.AlignLeft)
        g2.addWidget(QLabel("Napomena:"), 2, 0)
        self.note = QLineEdit()
        g2.addWidget(self.note, 2, 1)
        g2.addWidget(QLabel("Primio (tehničar):"), 3, 0)
        self.who = QComboBox()
        self.who.setMinimumWidth(280)
        for u in self.receivers():
            self.who.addItem(f"{u.display} – {u.level_label}", u.username)
        if user is not None:
            self.who.setCurrentIndex(max(0, self.who.findData(user.username)))
        g2.addWidget(self.who, 3, 1, Qt.AlignLeft)
        g2.addWidget(QLabel("Lozinka za prijavu:"), 4, 0)
        self.password = QLineEdit(echoMode=QLineEdit.Password)
        self.password.setFixedWidth(200)
        self.password.textChanged.connect(self._password_typed)   # RC1: Enter confirms only with a password
        g2.addWidget(self.password, 4, 1, Qt.AlignLeft)
        self.result = QLabel()
        self.result.setWordWrap(True)
        g2.addWidget(self.result, 5, 1)
        v.addLayout(g2)
        hint = QLabel(self.HINT)
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        bb = QHBoxLayout()
        bb.addStretch(1)
        # RC1 (code review 2): no button is the default while the password is empty, so the Enter that ends a scan
        # in the field above only finds the order; once a password is typed, Enter („Potvrdi prijem”) confirms once.
        self.ok = QPushButton("Potvrdi prijem")
        self.ok.setAutoDefault(False)
        self.ok.setDefault(False)
        self.ok.clicked.connect(self.confirm)
        bb.addWidget(self.ok)
        close = QPushButton("Zatvori")
        close.setAutoDefault(False)
        close.clicked.connect(self.accept)
        bb.addWidget(close)
        v.addLayout(bb)
        self.resize(*self.SIZE)
        self.find()

    # ---------------------------------------------------------------- what a subclass gives
    def list_label(self) -> str:
        return self.LIST_LABEL

    def receivers(self) -> list:
        return []

    def find_orders(self, text: str) -> list[dict]:
        """The open orders of the typed patient ID (an order number is found by the base)."""
        return []

    def waiting_orders(self) -> list[dict]:
        """Every order waiting for this bench, shown while nothing is typed."""
        return []

    def accepts(self, o: dict) -> bool:
        """Whether an order found by its number belongs to this dialog (still waiting, of this bench)."""
        return o["stage"] in self.WAITING

    def line(self, o: dict) -> str:
        return str(o.get("number") or "")

    def default_count(self, o: dict) -> int:
        return 1

    def done_suffix(self, got: dict) -> str:
        return ""

    # ---------------------------------------------------------------- finding
    def find(self, keep_message: bool = False):
        self._find_timer.stop()
        text = typed_text(self.pid.text())
        by_number = bool(text) and self.M.parse_number(text) is not None
        self.list.clear()
        try:
            if by_number:                         # the order's own code (RO5) or its number typed: that one order
                o = self.store.by_number(text)
                orders = [o] if o is not None and self.accepts(o) else []
            elif text:
                orders = self.find_orders(text)
            else:
                orders = self.waiting_orders()
        except storage.Errors:
            self._say(DB_AWAY, "alarm")
            return
        for o in orders:
            it = QListWidgetItem(self.line(o))
            it.setData(Qt.UserRole, o)
            if H.is_on(o):
                theme.set_item_tone(it, H.TONE)
                it.setToolTip(H.TIP)
            elif not o.get("taken_at"):
                theme.set_item_tone(it, "muted")
            self.list.addItem(it)
        if len(orders) == 1:                      # RO5: only a single order is preselected, never one of several
            self.list.setCurrentRow(0)
        if not keep_message:
            if len(orders) > 1 and text and not by_number:
                self._say(self.PICK.format(n=len(orders)), "warn")
            elif orders or not text:
                self._say("", None)
            elif by_number:
                self._say(self.NOT_WAITING.format(number=text), "warn")
            else:
                self._say(self.NOT_FOUND, "warn")
        self._picked()

    def _say(self, text: str, tone):
        self.result.setText(text)
        theme.set_tone(self.result, tone)

    def current(self) -> dict | None:
        """The order the technician picked: the current row only while it is selected (a row that is merely current
        because the list got the keyboard focus is no choice)."""
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it is not None and it.isSelected() else None

    def _password_typed(self, text: str):
        self.ok.setDefault(bool(text))

    def keyPressEvent(self, e):
        """RC1: Enter that reached the dialog presses „Potvrdi prijem” only when it is the default (a password is
        typed); otherwise it is swallowed, as in PlainDialog, so no other button is pressed by a scan."""
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not self.ok.isDefault():
            e.accept()
            return
        super().keyPressEvent(e)

    def _picked(self):
        o = self.current()
        self.ok.setEnabled(o is not None)
        if o is not None:
            try:
                self.count.setValue(int(self.default_count(o)))
            except (TypeError, ValueError):
                self.count.setValue(1)

    # ---------------------------------------------------------------- accepting
    def confirm(self) -> bool:
        o = self.current()
        if o is None:
            return False
        if not self.password.text():                  # RC1: no attempt without a password (never counted)
            self._say(EMPTY_PASSWORD, "warn")
            self.password.setFocus()
            return False
        if not o.get("taken_at") and QMessageBox.question(
                self, self.TITLE, self.NOT_TAKEN.format(number=o["number"])) != QMessageBox.Yes:
            return False
        try:
            got = self.store.receive(o["id"], self.db.users, self.who.currentData() or "", self.password.text(),
                                     self.count.value(), self.note.text(), self.case_number.text())
        except self.ERROR as e:
            self._say(str(e), "alarm")
            self.password.selectAll()
            return False
        except storage.Errors:
            self._say(DB_AWAY, "alarm")
            return False
        self.received.append(got)
        who = self.names.get(got["received_by"], got["received_by"])
        head = (f"Lozinka potvrđena: {who}. Primljeno po uputnici {got['number']} ({got['received_count']} "
                f"{self.UNIT}), {self.M.when(got['received_at'])}.")
        try:                                     # RO2: the password goes whatever the message can show
            from .. import order_links as L
            text = f"{head} Uputnica je {L.order_case_text(self.db.conn, self.SOURCE, got['id'])}" \
                   f"{self.done_suffix(got)}."
        except storage.Errors:
            text = head + " Veza sa slučajem trenutno nije dostupna za prikaz."
        finally:
            self.password.clear()
            self.note.clear()
            self.case_number.clear()
        self._say(text, "ok")
        self.find(keep_message=True)
        return True
