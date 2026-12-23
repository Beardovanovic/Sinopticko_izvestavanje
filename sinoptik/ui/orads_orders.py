"""The order to pathology from an O-RADS report in the window (v0.143.0, plan step 8, O-RADS half).

- OradsOrderDialog: „Uputnica za patologiju (O-RADS)” of one lesion of a saved O-RADS report (or of the ascites): a
  biopsy of the ovary / adnexa (received at Histolab) or the fluid – the content of a cyst or the ascites (received
  at the Citologija bench). The fields of the kind, the time the sample was taken (and, for the biopsy, put in the
  fixative), the clinical text taken over from the report; the pathology templates the case may have are fixed by
  the kind (order_sources), not a choice. Number GIN-nnnn/yy on the Ginekolog workplace, IMG-nnnn/yy for the
  radiologist (the series of the Centar za imidžing dijagnostiku).
- paint_order / paint_label and the print functions: the A4 order with the order number as a Code 128 bar code at
  the top right (the patient ID as text only, RO5), and the 56 × 30 mm sticker for the container or the tube
  (paper: black on white, never themed).
- OradsReceiveDialog / show_receive: the laboratory accepts the sample with the PH number it gets – the biopsy at
  Histolab, the fluid at the Citologija bench (its card goes to „Primljeno” there); the order is linked to the case
  (orads_orders.OradsOrderStore.receive).
The dialog, the reception, the paper and the print rule are shared with the other order types (ui/order_base.py).
No patient name and no admission number anywhere: the hospital patient ID and the PH number only.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QComboBox, QGroupBox, QHBoxLayout, QLabel, QVBoxLayout

from .. import hitno as H
from .. import imaging as I
from .. import orads as OR
from .. import orads_orders as R
from .. import storage
from .order_base import (DB_AWAY, LABEL_MM, LOG_ACTIONS, PAGE_MM, OrderDialogBase, ReceiveDialogBase,  # noqa: F401
                         TimeField, names_of, paint_order_page, paint_sticker, print_page, take_newer)

TITLE = R.TITLE
NO_LESION = "— bez promene (ascites) —"


class OradsOrderDialog(OrderDialogBase):
    """One order. `order` None: a new one for `report` (saved), lesion n (None: the ascites), of `kind`
    (R.BIOPSY / R.FLUID). series: GIN or IMG for a new order (None: by the user's level, R.series_for)."""

    TITLE = TITLE
    M = R
    ERROR = OR.OradsError
    CONFLICT = R.OrderConflict
    WAITING = R.WAITING
    HINT = ("Strana, vrsta, veličina i O-RADS kategorija prenose se iz nalaza. Bez imena pacijenta – samo bolnički ID. "
            "Uputnica ide uz uzorak; laboratorija ga prima vašim brojem uputnice.")

    def __init__(self, db, user, report: dict, order: dict | None = None, n: int | None = None,
                 kind: str = R.BIOPSY, fluid: str = "", series: str | None = None, parent=None):
        if n is None and kind == R.BIOPSY and order is None:
            n = (R.orderable(report) or [{}])[0].get("n")
        self.series = series
        super().__init__(db, user, report, order or R.blank(report, n, kind, fluid), R.OradsOrderStore(db.conn),
                         parent)

    def may_edit(self) -> bool:
        return R.may_order_report(self.user, self.report)

    # ---------------------------------------------------------------- building
    def _build_body(self, bv):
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
        self.taken = self._time_field("Vreme uzimanja uzorka")
        l1.addWidget(self.taken)
        self.formalin = self._time_field("U fiksativu od")
        l1.addWidget(self.formalin)
        l1.addWidget(self.hitno)
        bv.addWidget(g1)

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

    def _load_what(self, o: dict):
        self.kind.setCurrentIndex(max(0, self.kind.findData(o.get("kind"))))
        self._fill_lesions(o.get("kind"), o.get("lesion_n"))

    def _apply_what(self, ro: bool, new: bool):
        self.kind.setEnabled(not ro and new)
        self.lesion.setEnabled(not ro)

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
        self._changed()

    def _lesion_picked(self, _i=None):
        if self._loading or self.order.get("id") is not None:
            if not self._loading:
                self._changed()
            return
        kind = self.kind.currentData()
        n = self.lesion.currentData()
        fluid = ""
        self._loading = True
        try:
            if kind == R.FLUID:                              # a lesion: its cyst content; none: the ascites
                fluid = R.CYST if n is not None else R.ASCITES
                self.rows["o_fluid"].set_value(fluid)
            d = R.blank(self.report, n, kind, fluid)
            self.clinical.setPlainText(d["answers"].get("o_clinical") or "")
        finally:
            self._loading = False
        self._changed()

    def _collect_what(self, o: dict):
        kind = self.kind.currentData()
        o["kind"] = kind
        o["lesion_n"] = self.lesion.currentData()
        if kind != R.BIOPSY:
            o["formalin_at"] = None

    def _save_kwargs(self) -> dict:
        return {"hitno": self.hitno_wanted(), "series": self.series}

    def _print_fns(self):
        return print_order, print_label


# ---------------------------------------------------------------------------------------------- the paper
def order_title(order: dict) -> str:
    return "UPUTNICA ZA CITOLOŠKU ANALIZU" if order.get("kind") == R.FLUID else "UPUTNICA ZA PATOLOGIJU (BIOPSIJA)"


def paint_order(p: QPainter, dpmm: float, order: dict, names: dict | None = None) -> None:
    """The A4 order: the title, the lines (wrapped) and the order number bar code at the top right."""
    paint_order_page(p, dpmm, order, order_title(order), R.order_lines(order, names))


def paint_label(p: QPainter, dpmm: float, order: dict, x: float = 0.0, y: float = 0.0) -> None:
    """The 56 × 30 mm sticker at (x, y) device pixels: the order number bar code, the patient ID, the lesion and the
    kind, the time the sample was taken."""
    paint_sticker(p, dpmm, order, R.label_lines(order), x, y)


def print_order(parent, order: dict, names: dict | None = None) -> bool:
    return print_page(parent, order, lambda p, d: paint_order(p, d, order, names),
                      f"Štampaj uputnicu {order.get('number') or ''}", may_order=R.may_order)


def print_label(parent, order: dict) -> bool:
    return print_page(parent, order, lambda p, d: paint_label(p, d, order),
                      "Štampaj nalepnicu za posudu (56 × 30 mm)", LABEL_MM, may_order=R.may_order)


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


class OradsReceiveDialog(ReceiveDialogBase):
    """The laboratory accepts the sample of an O-RADS order: the order number GIN-… / IMG-… (its code scanned, or
    typed) or the patient ID, the order, how many containers came, the PH number the sample gets, a note, who and the
    sign-in password. Only the kinds the user's bench receives are listed (a biopsy at Histolab, the fluid at Citologija)."""

    TITLE = RECEIVE_TITLE
    M = R
    ERROR = OR.OradsError
    WAITING = R.WAITING
    SOURCE = R.ORADS
    PROMPT = "Skenirajte kod uputnice ili upišite broj uputnice (GIN-… / IMG-…) ili ID pacijenta:"
    HINT = ("Prijem se beleži sa vremenom i imenom tehničara. Tečnost dobija karticu u „Primljeno” na tabli "
            "Citologije. Bez imena pacijenta – samo bolnički ID i broj slučaja.")
    NOT_FOUND = "Nema O-RADS uputnice koja čeka prijem za ovaj ID ili broj."

    def __init__(self, db, user, parent=None):
        self.kinds = kinds_for(user) or tuple(R.KINDS)
        super().__init__(db, user, R.OradsOrderStore(db.conn), parent)

    def list_label(self) -> str:
        benches = " i ".join({R.BIOPSY: "biopsije (Histolab)", R.FLUID: "tečnosti (Citologija)"}[k]
                             for k in self.kinds)
        return f"Uputnice koje čekaju prijem – {benches} (hitne na vrhu):"

    def receivers(self) -> list:
        return receivers(self.db, self.kinds)

    def accepts(self, o: dict) -> bool:
        return o["stage"] in R.WAITING and o["kind"] in self.kinds

    def find_orders(self, text: str) -> list[dict]:
        try:
            return [o for o in self.store.of_patient(I.patient_id(text), open_only=True) if o["kind"] in self.kinds]
        except I.ImagingError:
            return []

    def waiting_orders(self) -> list[dict]:
        return self.store.waiting(self.kinds)

    def line(self, o: dict) -> str:
        return receive_line(o)

    def default_count(self, o: dict) -> int:
        return int((o.get("answers") or {}).get("o_cores") or 1) if o.get("kind") == R.BIOPSY else 1

    def done_suffix(self, got: dict) -> str:
        return "; kartica je u „Primljeno” na tabli Citologije" if got["kind"] == R.FLUID else ""


def show_receive(parent, db, user) -> list[dict]:
    if not may_receive_any(user):
        return []
    d = OradsReceiveDialog(db, user, parent)
    d.exec()
    return d.received
