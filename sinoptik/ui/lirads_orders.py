"""The liver biopsy order from a LI-RADS observation in the window (v0.145.0, plan step 8, LI-RADS half).

- LiradsOrderDialog: „Uputnica za biopsiju jetre (LI-RADS)” of one observation of a saved LI-RADS report (CT/MR,
  ultrasound surveillance or treatment response), received at Histolab. The procedure, what is taken (the observation,
  or the observation and separately the background liver), guidance, needle, cores, fixative, the time the sample was
  taken and put in the fixative, and the clinical text taken over from the report. The pathology templates the case
  may have are fixed (order_sources): „Jetra – iglena biopsija”, CAP HCC, CAP intrahepatic bile ducts. Number
  IMG-nnnn/yy, the series of the Centar za imidžing dijagnostiku (shared with its orders and the O-RADS orders).
- paint_order / paint_label and the print functions: the A4 order with the patient ID as a Code 128 bar code at the
  top right, and the 56 × 30 mm sticker for the container (paper: black on white, never themed). The page helpers
  are the imaging centre's (ui/imaging_orders.py), so every order looks alike.
- LiradsReceiveDialog / show_receive: Histolab accepts the sample with the PH number it gets; the order is linked to
  the case (lirads_orders.LiradsOrderStore.receive).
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
from .. import lirads_orders as R
from . import theme
from .casecode import paint_code
from .imaging_orders import LABEL_MM, PAGE_MM, TimeField, _dpmm, _font, _printer, names_of

TITLE = R.TITLE
DB_AWAY = "Baza trenutno nije dostupna, pa izmena nije sačuvana. Pokušajte ponovo za nekoliko trenutaka."
LOG_ACTIONS = {"created": "napisana", "saved": "izmenjena", "received": "uzorak primljen", "cancelled": "poništena",
               "receipt_undone": "prijem poništen", H.ON_ACTION: "označena kao hitna", H.OFF_ACTION: "skinuta oznaka hitno"}


class LiradsOrderDialog(QDialog):
    """One order. `order` None: a new one for `report` (saved), observation n (None: the first one)."""

    def __init__(self, db, user, report: dict, order: dict | None = None, n: int | None = None, parent=None):
        super().__init__(parent)
        from .imaging_window import FieldRow            # the same rows as the BI-RADS order
        self._FieldRow = FieldRow
        self.db, self.user, self.report = db, user, report
        self.store = R.LiradsOrderStore(db.conn)
        self.names = names_of(db)
        self.order = order or R.blank(report, n)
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
        orow = QHBoxLayout()
        olab = QLabel("Opservacija iz izveštaja")
        olab.setObjectName("itemTitle")
        olab.setFixedWidth(200)
        orow.addWidget(olab)
        self.obs = QComboBox()
        self.obs.currentIndexChanged.connect(self._obs_picked)
        orow.addWidget(self.obs, 1)
        l1.addLayout(orow)
        self.proto = QLabel(f"Šablon patologije: <b>{R.WHAT_ALLOWED[R.ALLOWED]}</b> · prijem: <b>Histolab</b>")
        self.proto.setTextFormat(Qt.RichText)
        self.proto.setObjectName("hint")
        self.proto.setWordWrap(True)
        l1.addWidget(self.proto)
        for f in R.FIELDS:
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
        hint = QLabel("Segment, veličina i LI-RADS kategorija prenose se iz izveštaja. Bez imena pacijenta – samo "
                      "bolnički ID. Uputnica ide uz uzorak; Histolab ga prima vašim brojem uputnice.")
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

    def _fill_obs(self, keep):
        self.obs.blockSignals(True)
        self.obs.clear()
        for x in R.orderable(self.report):
            self.obs.addItem(R.obs_label(self.report, x), x.get("n"))
        i = self.obs.findData(keep)
        if i < 0 and keep is not None and self.order.get("obs"):
            self.obs.addItem(self.order["obs"], keep)          # an observation renumbered since
            i = self.obs.count() - 1
        self.obs.setCurrentIndex(max(0, i))
        self.obs.blockSignals(False)

    def _load(self, o: dict):
        self._loading = True
        try:
            self._fill_obs(o.get("obs_n"))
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
        mine = R.may_order(self.user)
        ro = st in ("received", "cancelled") or not mine
        if st == "received":
            rb = o.get("received_by") or ""
            self.state.setText(f"Histolab je primio uzorak ({self.names.get(rb, rb)}, "
                               f"{R.when(o.get('received_at'))}) – uputnica se više ne menja.")
            self.state.show()
        elif st == "cancelled":
            self.state.setText(f"Uputnica je poništena: {o.get('cancel_reason') or ''}")
            self.state.show()
        else:
            self.state.hide()
        new = o.get("id") is None
        self.obs.setEnabled(not ro)
        for row in self.rows.values():
            row.setEnabled(not ro)
        self.clinical.setReadOnly(ro)
        self.taken.set_read_only(ro)
        self.formalin.set_read_only(ro)
        self.save_btn.setVisible(not ro)
        self.save_print_btn.setVisible(not ro)
        self.close_btn.setText("Zatvori" if ro or not new else "Odustani")
        self.cancel_btn.setVisible(not new and st in R.WAITING and mine)
        self.log_btn.setVisible(not new)
        self.print_btn.setVisible(not new and mine)
        self.hitno.setVisible(H.may_set(self.user) and new)
        self._shown()
        self._changed()

    def _shown(self):
        """„Cilindri pozadinske jetre” only when the background liver is taken too, „Drugi fiksativ” only when
        „Drugo” is ticked."""
        bg = (self.rows["o_target"].value() or "") == R.TARGETS[1]
        other = (self.rows["o_fixative"].value() or "") == R.OTHER_FIX
        self.rows["o_bg_cores"].setVisible(bg)
        self.rows["o_fixative_other"].setVisible(other)

    def _obs_picked(self, _i=None):
        if self._loading or self.order.get("id") is not None:
            if not self._loading:
                self._changed()
            return
        d = R.blank(self.report, self.obs.currentData())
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
        o["obs_n"] = self.obs.currentData()
        o["taken_at"] = self.taken.value()
        o["formalin_at"] = self.formalin.value()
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
            stored = self.store.save(o, self.user, hitno=not self.hitno.isHidden() and self.hitno.isChecked())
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
ORDER_TITLE = "UPUTNICA ZA PATOLOGIJU (BIOPSIJA JETRE)"


def paint_order(p: QPainter, dpmm: float, order: dict, names: dict | None = None) -> None:
    """The A4 order: the title, the lines (wrapped) and the patient ID bar code at the top right."""
    black = QColor(0, 0, 0)   # paper
    p.save()
    p.setPen(black)
    left, width = 15 * dpmm, 180 * dpmm
    p.setFont(_font(dpmm, 5, True))
    p.drawText(QRectF(left, 12 * dpmm, 125 * dpmm, 10 * dpmm), Qt.AlignLeft | Qt.TextWordWrap, ORDER_TITLE)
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
    """The 56 × 30 mm sticker at (x, y) device pixels: the patient ID bar code, the order number, the observation,
    the time the sample was taken."""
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
RECEIVE_TITLE = "Prijem biopsija jetre po LI-RADS uputnici"


def receivers(db) -> list:
    """Who may accept the sample: the active Histolab technicians first, then the administrators."""
    try:
        users = [u for u in db.users.all() if u.active and R.may_receive(u)]
    except storage.Errors:
        return []
    return sorted(users, key=lambda u: (u.role != "technician", u.display.lower()))


def receive_line(o: dict) -> str:
    """„HITNO · IMG-0107/26 · ID 123456 · biopsija jetre → Histolab\\nOpservacija 2 – … · cilindara: 3 · uzeto …”."""
    a = o.get("answers") or {}
    head = (f"{H.BADGE} · " if H.is_on(o) else "") + f"{o['number']} · ID {o.get('patient_id')} · " \
                                                     "biopsija jetre → Histolab"
    what = [o.get("obs") or ""]
    if a.get("o_cores"):
        what.append(f"cilindara: {a['o_cores']}")
    if a.get("o_bg_cores") and a.get("o_target") == R.TARGETS[1]:
        what.append(f"pozadinske jetre: {a['o_bg_cores']}")
    what.append(f"uzeto {R.when(o['taken_at'], year=False)}" if o.get("taken_at")
                else "još nije upisano vreme uzimanja")
    return head + "\n" + " · ".join(w for w in what if w)


class LiradsReceiveDialog(QDialog):
    """Histolab accepts the liver biopsy of a LI-RADS order: patient ID (scanned or typed) or the order number
    (IMG-…), the order, how many containers came, the PH number the sample gets, a note, who and the sign-in
    password."""

    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.store = R.LiradsOrderStore(db.conn)
        self.names = names_of(db)
        self.received: list[dict] = []
        self.setWindowTitle(RECEIVE_TITLE)
        v = QVBoxLayout(self)
        g = QGridLayout()
        g.addWidget(QLabel("Skenirajte kod pacijenta ili upišite ID (ili broj uputnice IMG-…):"), 0, 0)
        self.pid = QLineEdit()
        self.pid.setValidator(QRegularExpressionValidator(QRegularExpression(r"(\d{0,6}|[Ii][Mm]?[Gg]?[-\s\d/]{0,9})")))
        self.pid.setClearButtonEnabled(True)
        self._find_timer = QTimer(self, singleShot=True, interval=300)
        self._find_timer.timeout.connect(self.find)
        self.pid.returnPressed.connect(self.find)
        self.pid.textChanged.connect(lambda _t: self._find_timer.start())
        g.addWidget(self.pid, 0, 1)
        v.addLayout(g)
        v.addWidget(QLabel("Uputnice koje čekaju prijem – biopsije jetre (Histolab, hitne na vrhu):"))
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
        hint = QLabel("Prijem se beleži sa vremenom i imenom tehničara. Bez imena pacijenta – samo bolnički ID i broj "
                      "slučaja.")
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
                orders = [o] if o is not None and o["stage"] in R.WAITING else []
            elif text:
                try:
                    orders = self.store.of_patient(I.patient_id(text), open_only=True)
                except I.ImagingError:
                    orders = []
            else:
                orders = self.store.waiting()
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
            self._say("Nema LI-RADS uputnice koja čeka prijem za ovaj ID ili broj.", "warn")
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
            self.count.setValue(2 if a.get("o_target") == R.TARGETS[1] else 1)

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
        self._say(f"Lozinka potvrđena: {who}. Primljeno po uputnici {got['number']} ({got['received_count']} "
                  f"posuda/uzoraka), {R.when(got['received_at'])}. Uputnica je "
                  f"{L.order_case_text(self.db.conn, R.LIRADS, got['id'])}.", "ok")
        self.password.clear()
        self.note.clear()
        self.case_number.clear()
        self.find(keep_message=True)
        return True


def show_receive(parent, db, user) -> list[dict]:
    if not R.may_receive(user):
        return []
    d = LiradsReceiveDialog(db, user, parent)
    d.exec()
    return d.received
