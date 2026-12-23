"""The liver biopsy order from a LI-RADS observation in the window (v0.145.0, plan step 8, LI-RADS half).

- LiradsOrderDialog: „Uputnica za biopsiju jetre (LI-RADS)” of one observation of a saved LI-RADS report (CT/MR,
  ultrasound surveillance or treatment response), received at Histolab. The procedure, what is taken (the observation,
  or the observation and separately the background liver), guidance, needle, cores, fixative, the time the sample was
  taken and put in the fixative, and the clinical text taken over from the report. The pathology templates the case
  may have are fixed (order_sources): „Jetra – iglena biopsija”, CAP HCC, CAP intrahepatic bile ducts. Number
  IMG-nnnn/yy, the series of the Centar za imidžing dijagnostiku (shared with its orders and the O-RADS orders).
- paint_order / paint_label and the print functions: the A4 order with the order number as a Code 128 bar code at
  the top right (the patient ID as text only, RO5), and the 56 × 30 mm sticker for the container
  (paper: black on white, never themed).
- LiradsReceiveDialog / show_receive: Histolab accepts the sample with the PH number it gets; the order is linked to
  the case (lirads_orders.LiradsOrderStore.receive).
The dialog, the reception, the paper and the print rule are shared with the other order types (ui/order_base.py).
No patient name and no admission number anywhere: the hospital patient ID and the PH number only.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QComboBox, QGroupBox, QHBoxLayout, QLabel, QVBoxLayout

from .. import hitno as H
from .. import imaging as I
from .. import lirads as LR
from .. import lirads_orders as R
from .. import storage
from .order_base import (DB_AWAY, LABEL_MM, LOG_ACTIONS, PAGE_MM, OrderDialogBase, ReceiveDialogBase,  # noqa: F401
                         TimeField, names_of, paint_order_page, paint_sticker, print_page, take_newer)

TITLE = R.TITLE


class LiradsOrderDialog(OrderDialogBase):
    """One order. `order` None: a new one for `report` (saved), observation n (None: the first one)."""

    TITLE = TITLE
    M = R
    ERROR = LR.LiradsError
    CONFLICT = R.OrderConflict
    WAITING = R.WAITING
    HINT = ("Segment, veličina i LI-RADS kategorija prenose se iz izveštaja. Bez imena pacijenta – samo bolnički ID. "
            "Uputnica ide uz uzorak; Histolab ga prima vašim brojem uputnice.")
    RECEIVED_TEXT = "Histolab je primio uzorak"

    def __init__(self, db, user, report: dict, order: dict | None = None, n: int | None = None, parent=None):
        super().__init__(db, user, report, order or R.blank(report, n), R.LiradsOrderStore(db.conn), parent)

    # ---------------------------------------------------------------- building
    def _build_body(self, bv):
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
        self.taken = self._time_field("Vreme uzimanja uzorka")
        l1.addWidget(self.taken)
        self.formalin = self._time_field("U fiksativu od")
        l1.addWidget(self.formalin)
        l1.addWidget(self.hitno)
        bv.addWidget(g1)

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

    def _load_what(self, o: dict):
        self._fill_obs(o.get("obs_n"))

    def _apply_what(self, ro: bool, new: bool):
        self.obs.setEnabled(not ro)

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

    def _collect_what(self, o: dict):
        o["obs_n"] = self.obs.currentData()

    def _print_fns(self):
        return print_order, print_label


# ---------------------------------------------------------------------------------------------- the paper
ORDER_TITLE = "UPUTNICA ZA PATOLOGIJU (BIOPSIJA JETRE)"


def paint_order(p: QPainter, dpmm: float, order: dict, names: dict | None = None) -> None:
    """The A4 order: the title, the lines (wrapped) and the order number bar code at the top right."""
    paint_order_page(p, dpmm, order, ORDER_TITLE, R.order_lines(order, names))


def paint_label(p: QPainter, dpmm: float, order: dict, x: float = 0.0, y: float = 0.0) -> None:
    """The 56 × 30 mm sticker at (x, y) device pixels: the order number bar code, the patient ID, the observation,
    the time the sample was taken."""
    paint_sticker(p, dpmm, order, R.label_lines(order), x, y)


def print_order(parent, order: dict, names: dict | None = None) -> bool:
    return print_page(parent, order, lambda p, d: paint_order(p, d, order, names),
                      f"Štampaj uputnicu {order.get('number') or ''}", may_order=R.may_order)


def print_label(parent, order: dict) -> bool:
    return print_page(parent, order, lambda p, d: paint_label(p, d, order),
                      "Štampaj nalepnicu za posudu (56 × 30 mm)", LABEL_MM, may_order=R.may_order)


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


class LiradsReceiveDialog(ReceiveDialogBase):
    """Histolab accepts the liver biopsy of a LI-RADS order: the order number IMG-… (its code scanned, or typed) or
    the patient ID, the order, how many containers came, the PH number the sample gets, a note, who and the sign-in
    password."""

    TITLE = RECEIVE_TITLE
    M = R
    ERROR = LR.LiradsError
    WAITING = R.WAITING
    SOURCE = R.LIRADS
    PROMPT = "Skenirajte kod uputnice ili upišite broj uputnice (IMG-…) ili ID pacijenta:"
    LIST_LABEL = "Uputnice koje čekaju prijem – biopsije jetre (Histolab, hitne na vrhu):"
    NOT_FOUND = "Nema LI-RADS uputnice koja čeka prijem za ovaj ID ili broj."

    def __init__(self, db, user, parent=None):
        super().__init__(db, user, R.LiradsOrderStore(db.conn), parent)

    def receivers(self) -> list:
        return receivers(self.db)

    def find_orders(self, text: str) -> list[dict]:
        try:
            return self.store.of_patient(I.patient_id(text), open_only=True)
        except I.ImagingError:
            return []

    def waiting_orders(self) -> list[dict]:
        return self.store.waiting()

    def line(self, o: dict) -> str:
        return receive_line(o)

    def default_count(self, o: dict) -> int:
        return 2 if (o.get("answers") or {}).get("o_target") == R.TARGETS[1] else 1


def show_receive(parent, db, user) -> list[dict]:
    if not R.may_receive(user):
        return []
    d = LiradsReceiveDialog(db, user, parent)
    d.exec()
    return d.received
