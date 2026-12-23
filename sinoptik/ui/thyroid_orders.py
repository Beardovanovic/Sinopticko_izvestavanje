"""The FNA order of Nuklearna medicina in the window (NM-3; ulazi.md 4.2, steps 1-2).

- NmOrderDialog: „Uputnica za punkciju (FNA) – citologija” of one nodule of a saved thyroid report (a specialist of
  Nuklearna medicina or the Administrator). The cytology fields, the time of the aspiration, the clinical text taken
  over from the nodule; the pathology protocol is fixed (Bethesda thyroid cytology), not a choice.
- paint_order / paint_label and the print functions: the A4 order with the order number as a Code 128 bar code at
  the top right (the patient ID as text only, RO5), and the 56 × 30 mm sticker for the smear box
  (paper: black on white, never themed).
- NmReceiveDialog / show_receive: the cytology bench accepts the smears (only there), with the PH number; the order
  is linked to the case and the smears get their card on the Citologija board (thyroid_orders.NmOrderStore.receive).
The dialog, the reception, the paper and the print rule are shared with the other order types (ui/order_base.py).
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QComboBox, QGroupBox, QHBoxLayout, QLabel, QVBoxLayout

from .. import hitno as H
from .. import storage
from .. import thyroid as T
from .. import thyroid_orders as N
from .order_base import (DB_AWAY, LABEL_MM, LOG_ACTIONS, PAGE_MM, OrderDialogBase, ReceiveDialogBase,  # noqa: F401
                         TimeField, names_of, paint_order_page, paint_sticker, print_page, take_newer)

TITLE = N.TITLE
WAITING = ("ordered", "punctured")


class NmOrderDialog(OrderDialogBase):
    """One order. `order` None: a new one for `report` (saved) and nodule n (else the most suspicious one)."""

    TITLE = TITLE
    M = N
    ERROR = T.ThyroidError
    CONFLICT = N.OrderConflict
    WAITING = WAITING
    HINT = ("Lokalizacija, veličina i kategorije prenose se iz nalaza. Bez imena pacijenta – samo bolnički ID. "
            "Uputnica ide uz razmaze; laboratorija je prima vašim brojem uputnice.")
    RECEIVED_TEXT = "Laboratorija je primila razmaze"
    LABEL_ACTION = "Štampaj nalepnicu za razmaze…"
    SIZE = (980, 760)

    def __init__(self, db, user, report: dict, order: dict | None = None, n: int | None = None, parent=None):
        order = order or N.blank(report, n if n is not None else N.first_nodule(report))
        super().__init__(db, user, report, order, N.NmOrderStore(db.conn), parent)

    # ---------------------------------------------------------------- building
    def _build_body(self, bv):
        g1 = QGroupBox("Šta se šalje")
        l1 = QVBoxLayout(g1)
        frow = QHBoxLayout()
        flab = QLabel("Čvor iz nalaza")
        flab.setObjectName("itemTitle")
        flab.setFixedWidth(200)
        frow.addWidget(flab)
        self.nodule = QComboBox()
        for f in N.orderable(self.report):
            self.nodule.addItem(N.nodule_label(self.report, f), f.get("n"))
        self.nodule.currentIndexChanged.connect(self._nodule_picked)
        frow.addWidget(self.nodule, 1)
        l1.addLayout(frow)
        proto = QLabel(f"Protokol patologije: <b>{N.PROTOCOL_TEXT}</b> (jedini protokol za punkciju štitaste žlezde)")
        proto.setTextFormat(Qt.RichText)
        proto.setObjectName("hint")
        l1.addWidget(proto)
        for f in N.WHAT:
            l1.addWidget(self._row(f))
        self.taken = self._time_field("Vreme punkcije")
        l1.addWidget(self.taken)
        l1.addWidget(self.hitno)
        bv.addWidget(g1)

    def _load_what(self, o: dict):
        i = self.nodule.findData(o.get("nodule_n"))
        if i < 0 and o.get("nodule_n") is not None and o.get("nodule"):
            self.nodule.addItem(o["nodule"], o["nodule_n"])         # a nodule renumbered since
            i = self.nodule.count() - 1
        self.nodule.setCurrentIndex(max(0, i))

    def _apply_what(self, ro: bool, new: bool):
        self.nodule.setEnabled(not ro and new)

    def _nodule_picked(self, _i=None):
        if self._loading or self.order.get("id") is not None:
            return
        d = N.blank(self.report, self.nodule.currentData())    # a new order follows the nodule picked
        self.clinical.setPlainText(d["answers"].get("o_clinical") or "")
        self._changed()

    def _collect_what(self, o: dict):
        o["nodule_n"] = self.nodule.currentData()

    def _print_fns(self):
        return print_order, print_label


# ---------------------------------------------------------------------------------------------- the paper
def paint_order(p: QPainter, dpmm: float, order: dict, names: dict | None = None) -> None:
    """The A4 order: the title, the lines (wrapped) and the order number bar code at the top right."""
    paint_order_page(p, dpmm, order, "UPUTNICA ZA CITOLOŠKU ANALIZU", N.order_lines(order, names))


def paint_label(p: QPainter, dpmm: float, order: dict, x: float = 0.0, y: float = 0.0) -> None:
    """The 56 × 30 mm sticker at (x, y) device pixels: the order number bar code, the patient ID, the nodule and the
    smears, the time of the aspiration."""
    paint_sticker(p, dpmm, order, N.label_lines(order), x, y)


def print_order(parent, order: dict, names: dict | None = None) -> bool:
    return print_page(parent, order, lambda p, d: paint_order(p, d, order, names),
                      f"Štampaj uputnicu {order.get('number') or ''}", may_order=N.may_order)


def print_label(parent, order: dict) -> bool:
    return print_page(parent, order, lambda p, d: paint_label(p, d, order),
                      "Štampaj nalepnicu za razmaze (56 × 30 mm)", LABEL_MM, may_order=N.may_order)


# ---------------------------------------------------------------------------------------------- the reception
RECEIVE_TITLE = "Prijem razmaza Nuklearne medicine"


def receivers(db) -> list:
    """Who may accept the smears: the active technicians of the cytology bench first, then the administrators."""
    try:
        users = [u for u in db.users.all() if u.active and N.may_receive(u)]
    except storage.Errors:
        return []
    return sorted(users, key=lambda u: (u.role != "technician", u.display.lower()))


def receive_line(o: dict) -> str:
    """„HITNO · NM-0042/26 · Čvor 1 – desni režanj … · 25 G, 4 razmaza · punktirano 03.12. 10:15”."""
    a = o.get("answers") or {}
    what = [o.get("nodule") or f"čvor {o.get('nodule_n')}"]
    proc = " ".join(x for x in (a.get("o_needle") or "", f"{a['o_smears']} razmaza" if a.get("o_smears") else "") if x)
    if proc:
        what.append(proc)
    what.append(f"punktirano {N.when(o['taken_at'], year=False)}" if o.get("taken_at")
                else "još nije upisano vreme punkcije")
    head = (f"{H.BADGE} · " if H.is_on(o) else "") + f"{o['number']} · ID {o.get('patient_id')}"
    return head + "\n" + " · ".join(w for w in what if w)


class NmReceiveDialog(ReceiveDialogBase):
    """The cytology bench accepts the smears of an FNA order of Nuklearna medicina (coordinator, 3 Dec 2026: only
    there): the order number NM-… (its code scanned, or typed) or the patient ID, the order, how many smears came,
    the PH number the sample gets, a note, who and the sign-in password. The order is linked to the PH number (only the Betezda
    thyroid cytology template) and the smears get their card in „Primljeno” on the Citologija board."""

    TITLE = RECEIVE_TITLE
    M = N
    ERROR = T.ThyroidError
    WAITING = WAITING
    SOURCE = "nm"
    PROMPT = "Skenirajte kod uputnice ili upišite broj uputnice (NM-…) ili ID pacijenta:"
    COUNT_LABEL = "Broj razmaza primljeno:"
    UNIT = "razmaza"
    CASE_TIP = ("Uputnica se povezuje sa slučajem tog broja (samo Betezda citologija štitaste žlezde); ako slučaj još "
                "nije unet, veza čeka prvo čuvanje slučaja.")
    HINT = ("Prijem se beleži sa vremenom i imenom tehničara; kartica razmaza ide u „Primljeno” na tabli "
            "Citologije. Bez ROM-a i bez MKB šifre.")
    NOT_FOUND = "Nema uputnice Nuklearne medicine koja čeka prijem za ovaj ID ili broj."
    NOT_TAKEN = "Na uputnici {number} lekar još nije upisao vreme punkcije.\nPrimiti razmaze ipak?"
    SIZE = (860, 480)

    def __init__(self, db, user, parent=None):
        super().__init__(db, user, N.NmOrderStore(db.conn), parent)

    def receivers(self) -> list:
        return receivers(self.db)

    def find_orders(self, text: str) -> list[dict]:
        try:
            return self.store.of_patient(T.patient_id(text), open_only=True)
        except T.ThyroidError:
            return []

    def waiting_orders(self) -> list[dict]:
        return self.store.waiting()

    def line(self, o: dict) -> str:
        return receive_line(o)

    def default_count(self, o: dict) -> int:
        return int((o.get("answers") or {}).get("o_smears") or 1)

    def done_suffix(self, got: dict) -> str:
        return "; kartica je u „Primljeno” na tabli Citologije"


def show_receive(parent, db, user) -> list[dict]:
    if not N.may_receive(user):
        return []
    d = NmReceiveDialog(db, user, parent)
    d.exec()
    return d.received
