"""The order to pathology from an O-RADS report in the window (v0.143.0, plan step 8, O-RADS half).

- OradsOrderDialog: „Uputnica za patologiju (O-RADS)” of one lesion of a saved O-RADS report (or of the ascites): a
  biopsy of the ovary / adnexa (received at Histolab) or the fluid – the content of a cyst or the ascites (received
  at the Citologija bench). The fields of the kind, the time the sample was taken (and, for the biopsy, put in the
  fixative), the clinical text taken over from the report; the pathology templates the case may have are fixed by
  the kind (order_sources), not a choice. Number GIN-nnnn/yy on the Ginekolog workplace, IMG-nnnn/yy for the
  radiologist (the series of the Centar za imidžing dijagnostiku).
- paint_order / paint_label and the print functions: the A4 order with the patient ID as a Code 128 bar code at the
  top right, and the 56 × 30 mm sticker for the container or the tube (paper: black on white, never themed). The page
  helpers are the imaging centre's (ui/imaging_orders.py), so every order looks alike.
- OradsReceiveDialog / show_receive: the laboratory accepts the sample with the PH number it gets – the biopsy at
  Histolab, the fluid at the Citologija bench (its card goes to „Primljeno” there); the order is linked to the case
  (orads_orders.OradsOrderStore.receive).
No patient name and no admission number anywhere: the hospital patient ID and the PH number only.
"""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QRectF, QRegularExpression, Qt, QTimer
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QRegularExpressionValidator
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QGridLayout, QGroupBox, QHBoxLayout, QInputDialog,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit,
                               QPushButton, QScrollArea, QSpinBox, QToolButton, QVBoxLayout, QWidget)

from .. import casecode, storage
from .. import hitno as H
from .. import imaging as I
from .. import orads_orders as R
from . import theme
from .casecode import paint_code
from .imaging_orders import LABEL_MM, PAGE_MM, TimeField, _dpmm, _font, _printer, names_of

TITLE = R.TITLE
DB_AWAY = "Baza trenutno nije dostupna, pa izmena nije sačuvana. Pokušajte ponovo za nekoliko trenutaka."
NO_LESION = "— bez promene (ascites) —"
LOG_ACTIONS = {"created": "napisana", "saved": "izmenjena", "received": "uzorak primljen", "cancelled": "poništena",
               "receipt_undone": "prijem poništen", H.ON_ACTION: "označena kao hitna", H.OFF_ACTION: "skinuta oznaka hitno"}


class OradsOrderDialog(QDialog):
    """One order. `order` None: a new one for `report` (saved), lesion n (None: the ascites), of `kind`
    (R.BIOPSY / R.FLUID). series: GIN or IMG for a new order (None: by the user's level, R.series_for)."""

    def __init__(self, db, user, report: dict, order: dict | None = None, n: int | None = None,
                 kind: str = R.BIOPSY, fluid: str = "", series: str | None = None, parent=None):
        super().__init__(parent)
        from .imaging_window import FieldRow            # the same rows as the BI-RADS order
        self._FieldRow = FieldRow
        self.db, self.user, self.report = db, user, report
        self.series = series
        self.store = R.OradsOrderStore(db.conn)
        self.names = names_of(db)
        if n is None and kind == R.BIOPSY and order is None:
            n = (R.orderable(report) or [{}])[0].get("n")
        self.order = order or R.blank(report, n, kind, fluid)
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
        g1 = QGroupBox("Šta se šalje")
        l1 = QVBoxLayout(g1)
        krow = QHBoxLayout()
        klab = QLabel("Vrsta uputnice")
        klab.setObjectName("itemTitle")
        klab.setFixedWidth(200)
        krow.addWidget(klab)
        self.kind = QComboBox()
        for k, text in R.KINDS.items():
            self.kind.addItem(text, k)
        self.kind.currentIndexChanged.connect(self._kind_picked)
        krow.addWidget(self.kind, 1)
        l1.addLayout(krow)
        lrow = QHBoxLayout()
        llab = QLabel("Promena iz nalaza")
        llab.setObjectName("itemTitle")
        llab.setFixedWidth(200)
        lrow.addWidget(llab)
        self.lesion = QComboBox()
        self.lesion.currentIndexChanged.connect(self._lesion_picked)
        lrow.addWidget(self.lesion, 1)
        l1.addLayout(lrow)
        self.proto = QLabel()
        self.proto.setTextFormat(Qt.RichText)
        self.proto.setObjectName("hint")
        self.proto.setWordWrap(True)
        l1.addWidget(self.proto)
        for f in R.BIOPSY_FIELDS + R.FLUID_FIELDS:
            l1.addWidget(self._row(f))
        self.taken = TimeField("Vreme uzimanja uzorka")
        self.taken.on.toggled.connect(self._times_changed)
        self.taken.edit.dateTimeChanged.connect(self._times_changed)
        l1.addWidget(self.taken)
        self.formalin = TimeField("U fiksativu od")
        self.formalin.on.toggled.connect(self._times_changed)
        self.formalin.edit.dateTimeChanged.connect(self._times_changed)
        l1.addWidget(self.formalin)
        self.hitno = QCheckBox(H.LABEL)
        self.hitno.setToolTip(H.TIP)
        l1.addWidget(self.hitno)
        bv.addWidget(g1)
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
        hint = QLabel("Strana, vrsta, veličina i O-RADS kategorija prenose se iz nalaza. Bez imena pacijenta – samo "
                      "bolnički ID. Uputnica ide uz uzorak; laboratorija ga prima vašim brojem uputnice.")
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
        self.pmenu.addAction("Štampaj uputnicu…", lambda: print_order(self, self.order, self.names))
        self.pmenu.addAction("Štampaj nalepnicu za posudu…", lambda: print_label(self, self.order))
        self.print_btn = QToolButton(text="Štampa ▾")
        self.print_btn.setMenu(self.pmenu)
        self.print_btn.setPopupMode(QToolButton.InstantPopup)
        bb.addWidget(self.print_btn)
        bb.addStretch(1)
        self.save_btn = QPushButton("Sačuvaj uputnicu")
        self.save_btn.clicked.connect(lambda: self.save(print_after=False))
        self.save_print_btn = QPushButton("Sačuvaj i štampaj uputnicu i nalepnicu…")
        self.save_print_btn.setDefault(True)
        self.save_print_btn.clicked.connect(lambda: self.save(print_after=True))
        self.close_btn = QPushButton("Odustani")
        self.close_btn.clicked.connect(self.reject)
        for b in (self.save_btn, self.save_print_btn, self.close_btn):
            bb.addWidget(b)
        v.addLayout(bb)
        self.resize(980, 780)
        self._load(self.order)

    # ---------------------------------------------------------------- building
    def _row(self, field):
        row = self._FieldRow(field)
        row.comment.hide()                           # an order has no comment per field
        row.changed.connect(self._changed)
        self.rows[field.key] = row
        return row

    def _fill_lesions(self, kind: str, keep):
        self.lesion.blockSignals(True)
        self.lesion.clear()
        if kind == R.FLUID:
            self.lesion.addItem(NO_LESION, None)
        for x in R.orderable(self.report):
            self.lesion.addItem(R.lesion_label(self.report, x), x.get("n"))
        i = self.lesion.findData(keep)
        if i < 0 and keep is not None and self.order.get("lesion"):
            self.lesion.addItem(self.order["lesion"], keep)          # a lesion renumbered since
            i = self.lesion.count() - 1
        self.lesion.setCurrentIndex(max(0, i))
        self.lesion.blockSignals(False)

    def _load(self, o: dict):
        self._loading = True
        try:
            self.kind.setCurrentIndex(max(0, self.kind.findData(o.get("kind"))))
            self._fill_lesions(o.get("kind"), o.get("lesion_n"))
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
        number = o.get("number") or R.number_text(o) or "nova (broj se dodeljuje pri čuvanju)"
        who = o.get("ordered_by") or getattr(self.user, "username", "") or ""
        at = R.when(o.get("ordered_at")) or datetime.now().strftime("%d.%m.%Y. %H:%M")
        mark = f" &nbsp;·&nbsp; <b>{H.BADGE}</b>" if H.is_on(o) else ""
        self.top.setText(f"<b>Uputnica {number}</b>{mark} &nbsp;·&nbsp; ID pacijenta: <b>{o.get('patient_id') or '—'}"
                         f"</b> &nbsp;·&nbsp; uputio: {self.names.get(who, who) or '—'}, {at}")
        st = o.get("stage") or R.stage(o)
        ro = st in ("received", "cancelled") or not R.may_order_report(self.user, self.report)
        if st == "received":
            rb = o.get("received_by") or ""
            self.state.setText(f"Laboratorija je primila uzorak ({self.names.get(rb, rb)}, "
                               f"{R.when(o.get('received_at'))}) – uputnica se više ne menja.")
            self.state.show()
        elif st == "cancelled":
            self.state.setText(f"Uputnica je poništena: {o.get('cancel_reason') or ''}")
            self.state.show()
        else:
            self.state.hide()
        new = o.get("id") is None
        self.kind.setEnabled(not ro and new)
        self.lesion.setEnabled(not ro)
        for row in self.rows.values():
            row.setEnabled(not ro)
        self.clinical.setReadOnly(ro)
        self.taken.set_read_only(ro)
        self.formalin.set_read_only(ro)
        self.save_btn.setVisible(not ro)
        self.save_print_btn.setVisible(not ro)
        self.close_btn.setText("Zatvori" if ro or not new else "Odustani")
        mine = R.may_order(self.user)
        self.cancel_btn.setVisible(not new and st in R.WAITING and mine)
        self.log_btn.setVisible(not new)
        self.print_btn.setVisible(not new and mine)
        self.hitno.setVisible(H.may_set(self.user) and new)
        self._shown()
        self._changed()

    def _shown(self):
        """Only the rows of the kind picked (and „Drugi fiksativ” only when „Drugo” is ticked)."""
        kind = self.kind.currentData()
        keys = {f.key for f in R.FIELDS.get(kind, [])}
        other = (self.rows["o_fixative"].value() or "") == "Drugo (navesti)"
        for k, row in self.rows.items():
            row.setVisible(k in keys and (k != "o_fixative_other" or other))
        self.formalin.setVisible(kind == R.BIOPSY)
        allowed = R.FLUID_ALLOWED if kind == R.FLUID else R.BIOPSY_ALLOWED
        where = "Citologija" if kind == R.FLUID else "Histolab"
        self.proto.setText(f"Šablon patologije: <b>{R.WHAT_ALLOWED[allowed]}</b> · prijem: <b>{where}</b>")

    def _kind_picked(self, _i=None):
        if self._loading or self.order.get("id") is not None:
            return
        kind = self.kind.currentData()
        n = self.lesion.currentData()
        self._loading = True
        try:
            self._fill_lesions(kind, n)
            d = R.blank(self.report, self.lesion.currentData(), kind)
            for k, row in self.rows.items():                # what the kind fills in by itself
                if k in d["answers"]:
                    row.set_value(d["answers"][k])
            self.clinical.setPlainText(d["answers"].get("o_clinical") or "")
        finally:
            self._loading = False
        self._shown()
        self._changed()

    def _lesion_picked(self, _i=None):
        if self._loading or self.order.get("id") is not None:
            if not self._loading:
                self._changed()
            return
        kind = self.kind.currentData()
        n = self.lesion.currentData()
        fluid = ""
        if kind == R.FLUID:                                  # a lesion: its cyst content; none: the ascites
            fluid = R.CYST if n is not None else R.ASCITES
            self._loading = True
            self.rows["o_fluid"].set_value(fluid)
            self._loading = False
        d = R.blank(self.report, n, kind, fluid)
        self.clinical.setPlainText(d["answers"].get("o_clinical") or "")
        self._changed()

    def _times_changed(self, *_a):
        if not self._loading:
            self._changed()

    def collect(self) -> dict:
        o = dict(self.order)
        kind = self.kind.currentData()
        a = {k: row.value() for k, row in self.rows.items()}
        a["o_clinical"] = self.clinical.toPlainText().strip()
        o["answers"] = a
        o["kind"] = kind
        o["lesion_n"] = self.lesion.currentData()
        o["taken_at"] = self.taken.value()
        o["formalin_at"] = self.formalin.value() if kind == R.BIOPSY else None
        return o

    def _changed(self):
        if getattr(self, "_loading", False):
            return
        self._shown()
        o = self.collect()
        st = o.get("stage") or R.stage(o)
        gaps = R.order_missing(o) if st not in ("received", "cancelled") else []
        for k, row in self.rows.items():
            row.set_missing(any(g == k for g, _t in gaps))
        self.missing.setText(("Nedostaje: " + "; ".join(t for _k, t in gaps)) if gaps else "")
        self.missing.setVisible(bool(gaps))
        self.save_btn.setEnabled(not gaps)
        self.save_print_btn.setEnabled(not gaps)

    # ---------------------------------------------------------------- actions
    def save(self, print_after: bool = False) -> bool:
        o = self.collect()
        try:
            stored = self.store.save(o, self.user, hitno=not self.hitno.isHidden() and self.hitno.isChecked(),
                                     series=self.series)
        except R.OrderConflict as e:
            QMessageBox.warning(self, TITLE, str(e))
            fresh = self.store.get(o["id"]) if o.get("id") else None
            if fresh is not None:
                self.order = fresh
                self._load(fresh)
            return False
        except R.OrderError as e:
            QMessageBox.warning(self, TITLE, str(e))
            return False
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return False
        self.order = stored
        self.saved = True
        self._load(stored)
        if print_after and print_order(self, stored, self.names):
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
        except R.OrderError as e:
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
        out = []
        for r in rows:
            who = self.names.get(r.get("user") or "", r.get("user") or "—")
            line = f"{R.when(r.get('at'))} · {who} · {LOG_ACTIONS.get(r.get('action'), r.get('action'))}"
            out.append(line + (f" – {r['reason']}" if r.get("reason") else ""))
        return out

    def show_log(self):
        lines = self.log_lines()
        QMessageBox.information(self, f"Dnevnik uputnice {self.order.get('number') or ''}",
                                "\n".join(lines) or "Nema zapisa.")


# ---------------------------------------------------------------------------------------------- the paper
def order_title(order: dict) -> str:
    return "UPUTNICA ZA CITOLOŠKU ANALIZU" if order.get("kind") == R.FLUID else "UPUTNICA ZA PATOLOGIJU (BIOPSIJA)"


def paint_order(p: QPainter, dpmm: float, order: dict, names: dict | None = None) -> None:
    """The A4 order: the title, the lines (wrapped) and the patient ID bar code at the top right."""
    black = QColor(0, 0, 0)   # paper
    p.save()
    p.setPen(black)
    left, width = 15 * dpmm, 180 * dpmm
    p.setFont(_font(dpmm, 5, True))
    p.drawText(QRectF(left, 12 * dpmm, 125 * dpmm, 10 * dpmm), Qt.AlignLeft | Qt.TextWordWrap, order_title(order))
    pid = str(order.get("patient_id") or "")
    if pid:
        w_mm, _h = casecode.code_size_mm(pid, "bar")
        paint_code(p, (PAGE_MM[0] - 12 - w_mm) * dpmm, 8 * dpmm, dpmm, pid, "bar")
    font = _font(dpmm, 3.6)
    p.setFont(font)
    fm = QFontMetricsF(font)
    y = 30 * dpmm
    for line in R.order_lines(order, names):
        if not line:
            y += 3 * dpmm
            continue
        r = fm.boundingRect(QRectF(left, y, width, 1000 * dpmm), Qt.AlignLeft | Qt.TextWordWrap, line)
        p.drawText(QRectF(left, y, width, r.height()), Qt.AlignLeft | Qt.TextWordWrap, line)
        y += r.height() + 1.6 * dpmm
    p.restore()


def paint_label(p: QPainter, dpmm: float, order: dict, x: float = 0.0, y: float = 0.0) -> None:
    """The 56 × 30 mm sticker at (x, y) device pixels: the patient ID bar code, the order number, the lesion and the
    kind, the time the sample was taken."""
    black = QColor(0, 0, 0)   # paper
    p.save()
    pid = str(order.get("patient_id") or "")
    if pid:
        paint_code(p, x + 2 * dpmm, y + 1.5 * dpmm, dpmm, pid, "bar")
    p.setPen(black)
    p.setFont(_font(dpmm, 2.6, True))
    first, second = R.label_lines(order)
    p.drawText(QRectF(x + 2 * dpmm, y + 20.5 * dpmm, (LABEL_MM[0] - 4) * dpmm, 4 * dpmm), Qt.AlignLeft, first)
    p.setFont(_font(dpmm, 2.6))
    p.drawText(QRectF(x + 2 * dpmm, y + 24.5 * dpmm, (LABEL_MM[0] - 4) * dpmm, 4 * dpmm), Qt.AlignLeft, second)
    p.restore()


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


# ---------------------------------------------------------------------------------------------- the reception
RECEIVE_TITLE = "Prijem uzoraka po O-RADS uputnici"


def kinds_for(user) -> tuple:
    """What this user's bench receives: the biopsy (Histolab), the fluid (the Citologija bench), or both."""
    return tuple(k for k in R.KINDS if R.may_receive(user, k))


def may_receive_any(user) -> bool:
    return bool(kinds_for(user))


def receivers(db, kinds) -> list:
    """Who may accept the sample: the active technicians of the bench first, then the administrators."""
    try:
        users = [u for u in db.users.all() if u.active and any(R.may_receive(u, k) for k in kinds)]
    except storage.Errors:
        return []
    return sorted(users, key=lambda u: (u.role != "technician", u.display.lower()))


def receive_line(o: dict) -> str:
    """„HITNO · GIN-0042/26 · ID 123456 · biopsija → Histolab\\nPromena 2 – levo, … · 3 uzorka · uzeto 03.12. 10:15”."""
    a = o.get("answers") or {}
    where = "Citologija" if o.get("kind") == R.FLUID else "Histolab"
    head = (f"{H.BADGE} · " if H.is_on(o) else "") + f"{o['number']} · ID {o.get('patient_id')} · " \
                                                     f"{R.kind_word(o)} → {where}"
    what = [o.get("lesion") or ("ascites" if a.get("o_fluid") == R.ASCITES else "")]
    if o.get("kind") == R.BIOPSY and a.get("o_cores"):
        what.append(f"{a['o_cores']} uzoraka")
    if o.get("kind") == R.FLUID and a.get("o_volume"):
        what.append(f"{a['o_volume']} ml")
    what.append(f"uzeto {R.when(o['taken_at'], year=False)}" if o.get("taken_at")
                else "još nije upisano vreme uzimanja")
    return head + "\n" + " · ".join(w for w in what if w)


class OradsReceiveDialog(QDialog):
    """The laboratory accepts the sample of an O-RADS order: patient ID (scanned or typed) or the order number
    (GIN-… / IMG-…), the order, how many containers came, the PH number the sample gets, a note, who and the sign-in
    password. Only the kinds the user's bench receives are listed (a biopsy at Histolab, the fluid at Citologija)."""

    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.store = R.OradsOrderStore(db.conn)
        self.names = names_of(db)
        self.kinds = kinds_for(user) or tuple(R.KINDS)
        self.received: list[dict] = []
        self.setWindowTitle(RECEIVE_TITLE)
        v = QVBoxLayout(self)
        g = QGridLayout()
        g.addWidget(QLabel("Skenirajte kod pacijenta ili upišite ID (ili broj uputnice GIN-… / IMG-…):"), 0, 0)
        self.pid = QLineEdit()
        self.pid.setValidator(QRegularExpressionValidator(
            QRegularExpression(r"(\d{0,6}|[GgIi][IiMm]?[NnGg]?[-\s\d/]{0,9})")))
        self.pid.setClearButtonEnabled(True)
        self._find_timer = QTimer(self, singleShot=True, interval=300)
        self._find_timer.timeout.connect(self.find)
        self.pid.returnPressed.connect(self.find)
        self.pid.textChanged.connect(lambda _t: self._find_timer.start())
        g.addWidget(self.pid, 0, 1)
        v.addLayout(g)
        benches = " i ".join({R.BIOPSY: "biopsije (Histolab)", R.FLUID: "tečnosti (Citologija)"}[k]
                             for k in self.kinds)
        v.addWidget(QLabel(f"Uputnice koje čekaju prijem – {benches} (hitne na vrhu):"))
        self.list = QListWidget()
        self.list.setMinimumHeight(120)
        self.list.setWordWrap(True)
        self.list.currentItemChanged.connect(lambda *_a: self._picked())
        v.addWidget(self.list)
        g2 = QGridLayout()
        g2.addWidget(QLabel("Broj posuda / uzoraka primljeno:"), 0, 0)
        self.count = QSpinBox(minimum=0, maximum=100)
        self.count.setFixedWidth(80)
        g2.addWidget(self.count, 0, 1, Qt.AlignLeft)
        g2.addWidget(QLabel("Broj slučaja (PH):"), 1, 0)
        self.case_number = QLineEdit(placeholderText="npr. 11234/26")
        self.case_number.setFixedWidth(200)
        self.case_number.setToolTip("Uputnica se povezuje sa slučajem tog broja (samo šabloni koje uputnica "
                                    "dozvoljava); ako slučaj još nije unet, veza čeka prvo čuvanje slučaja.")
        g2.addWidget(self.case_number, 1, 1, Qt.AlignLeft)
        g2.addWidget(QLabel("Napomena:"), 2, 0)
        self.note = QLineEdit()
        g2.addWidget(self.note, 2, 1)
        g2.addWidget(QLabel("Primio (tehničar):"), 3, 0)
        self.who = QComboBox()
        self.who.setMinimumWidth(280)
        for u in receivers(db, self.kinds):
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
        hint = QLabel("Prijem se beleži sa vremenom i imenom tehničara. Tečnost dobija karticu u „Primljeno” na tabli "
                      "Citologije. Bez imena pacijenta – samo bolnički ID i broj slučaja.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)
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
        self.resize(880, 500)
        self.find()

    def find(self, keep_message: bool = False):
        self._find_timer.stop()
        text = self.pid.text().strip()
        self.list.clear()
        try:
            if R.parse_number(text):
                o = self.store.by_number(text)
                orders = [o] if o is not None and o["stage"] in R.WAITING and o["kind"] in self.kinds else []
            elif text:
                try:
                    orders = [o for o in self.store.of_patient(I.patient_id(text), open_only=True)
                              if o["kind"] in self.kinds]
                except I.ImagingError:
                    orders = []
            else:
                orders = self.store.waiting(self.kinds)
        except storage.Errors:
            self._say(DB_AWAY, "alarm")
            return
        for o in orders:
            it = QListWidgetItem(receive_line(o))
            it.setData(Qt.UserRole, o)
            if H.is_on(o):
                theme.set_item_tone(it, H.TONE)
                it.setToolTip(H.TIP)
            elif not o.get("taken_at"):
                theme.set_item_tone(it, "muted")
            self.list.addItem(it)
        if orders:
            self.list.setCurrentRow(next((i for i, o in enumerate(orders) if o.get("taken_at")), 0))
            if not keep_message:
                self._say("", None)
        elif text and not keep_message:
            self._say("Nema O-RADS uputnice koja čeka prijem za ovaj ID ili broj.", "warn")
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
            self.count.setValue(int(a.get("o_cores") or 1) if o.get("kind") == R.BIOPSY else 1)

    def confirm(self) -> bool:
        o = self.current()
        if o is None:
            return False
        if not o.get("taken_at") and QMessageBox.question(
                self, RECEIVE_TITLE, f"Na uputnici {o['number']} lekar još nije upisao vreme uzimanja uzorka.\n"
                                     "Primiti uzorak ipak?") != QMessageBox.Yes:
            return False
        try:
            got = self.store.receive(o["id"], self.db.users, self.who.currentData() or "", self.password.text(),
                                     self.count.value(), self.note.text(), self.case_number.text())
        except R.OrderError as e:
            self._say(str(e), "alarm")
            self.password.selectAll()
            return False
        except storage.Errors:
            self._say(DB_AWAY, "alarm")
            return False
        self.received.append(got)
        who = self.names.get(got["received_by"], got["received_by"])
        from .. import order_links as L
        where = "; kartica je u „Primljeno” na tabli Citologije" if got["kind"] == R.FLUID else ""
        self._say(f"Lozinka potvrđena: {who}. Primljeno po uputnici {got['number']} ({got['received_count']} "
                  f"posuda/uzoraka), {R.when(got['received_at'])}. Uputnica je "
                  f"{L.order_case_text(self.db.conn, R.ORADS, got['id'])}{where}.", "ok")
        self.password.clear()
        self.note.clear()
        self.case_number.clear()
        self.find(keep_message=True)
        return True


def show_receive(parent, db, user) -> list[dict]:
    if not may_receive_any(user):
        return []
    d = OradsReceiveDialog(db, user, parent)
    d.exec()
    return d.received
