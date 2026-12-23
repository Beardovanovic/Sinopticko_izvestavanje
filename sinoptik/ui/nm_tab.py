"""„Nuklearna medicina” in the reporting window (NM-4, ulazi.md 4.2 step 6), read only, like „Radiologija”: the signed
thyroid ultrasound reports (EU-TIRADS / ACR TI-RADS) of the case's patient ID, the thyroid diagram with the nodules,
the FNA orders of the report chosen and „Kopiraj nalaz”. Drafts of Nuklearna medicina are never shown; nothing here
changes a report.

Every order line says whether it is linked to a case. „Poveži sa ovim slučajem ▾” links an order to the case open in
the window (the case must be the Betezda thyroid cytology template, order_links); „Novi slučaj po uputnici ▾” starts
a new cy_thyroid case from an order that has no saved case yet – the patient ID, the template, the PH number given at
the reception and five fields of the template (thyroid_cytology.prefill) are filled in, and the order is linked at
the first save (MainWindow.open_from_order). No risk of malignancy and no MKB-10 code (Bojan, 2 Dec 2026)."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
                               QToolButton, QVBoxLayout, QWidget)

from .. import order_links as L
from .. import storage
from .. import thyroid as T
from .. import thyroid_cytology as C
from .. import thyroid_orders as N
from .thyroid_map import ThyroidMap, gland_point


def report_title(r: dict, names: dict) -> str:
    """„Ultrazvuk štitaste žlezde 29.11.2026. · dr Ivana Ivić · EU-TIRADS 4 · TR4”."""
    who = r.get("finalized_by") or r.get("doctor") or ""
    ev = T.evaluate(r)
    eu, acr = ev.get("eu_max"), ev.get("acr_max")
    cats = " · ".join(x for x in (f"EU-TIRADS {eu}" if eu else "", f"TR{acr}" if acr else "") if x)
    return f"Ultrazvuk štitaste žlezde {T.date_label(r.get('exam_date'))} · {names.get(who, who)}" + (
        f" · {cats}" if cats else "")


def order_summary(o: dict) -> str:
    """„NM-0042/26 · Primljeno u laboratoriji · čvor 1 – desni režanj … \\n povezano sa slučajem 11234/26”."""
    first = N.stage_line(o) + (f" · {o['nodule']}" if o.get("nodule") else f" · čvor {o.get('nodule_n')}")
    return first + "\n" + (o.get("link") or "")


def linked_nodule(orders: list[dict], links: list[dict]):
    """NT2: nodule_n of the Nuklearna medicina order among `orders` that one of `links` (order_links rows of the
    open case) points to; None when none does."""
    ids = {r.get("order_id") for r in links if r.get("source") == L.NM}
    return next((o.get("nodule_n") for o in orders if o.get("id") in ids), None)


class NuclearPanel(QWidget):
    """set_patient(pid) shows the signed thyroid reports of that patient; returns how many (the tab title)."""
    linked = Signal()                          # an order was linked to the open case (the window re-checks protocols)
    open_order = Signal(dict)                  # „Novi slučaj po uputnici” (the window starts the case)

    def __init__(self, db, parent=None, user=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.case_ref: tuple = (None, "")      # (case id, PH number) of the case open in the window
        self.pid = ""
        self.reports: list[dict] = []
        self.names: dict = {}
        self._orders: list[dict] = []
        v = QVBoxLayout(self)
        v.setContentsMargins(4, 4, 4, 4)
        self.head = QLabel()
        self.head.setTextFormat(Qt.RichText)
        self.head.setWordWrap(True)
        v.addWidget(self.head)
        row = QHBoxLayout()
        row.addWidget(QLabel("Pregled:"))
        self.pick = QComboBox()
        self.pick.currentIndexChanged.connect(self._show)
        row.addWidget(self.pick, 1)
        v.addLayout(row)
        self.orders = QLabel()
        self.orders.setObjectName("labTag")
        self.orders.setWordWrap(True)
        self.orders.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(self.orders)
        hrow = QHBoxLayout()
        self.link_btn = QToolButton(text="Poveži sa ovim slučajem ▾")
        self.link_btn.setToolTip("Uputnica se povezuje sa slučajem otvorenim u prozoru; slučaj tada može imati samo "
                                 "obrazac Betezda citologije štitaste žlezde.")
        self.link_btn.setPopupMode(QToolButton.InstantPopup)
        self.link_menu = QMenu(self.link_btn)
        self.link_btn.setMenu(self.link_menu)
        hrow.addWidget(self.link_btn)
        self.new_btn = QToolButton(text="Novi slučaj po uputnici ▾")
        self.new_btn.setToolTip("Novi slučaj sa obrascem Betezda citologije štitaste žlezde, ID pacijenta i podacima "
                                "uputnice; uputnica se povezuje sa slučajem pri prvom čuvanju.")
        self.new_btn.setPopupMode(QToolButton.InstantPopup)
        self.new_menu = QMenu(self.new_btn)
        self.new_btn.setMenu(self.new_menu)
        hrow.addWidget(self.new_btn)
        hrow.addStretch(1)
        v.addLayout(hrow)
        self.link_btn.hide()
        self.new_btn.hide()
        self.map = ThyroidMap("gland")
        self.map.setMinimumSize(260, 240)
        self.map.picked.connect(self._picked)
        v.addWidget(self.map, 3)
        hint = QLabel("Šema je pogled spreda: desni režanj pacijenta je levo. Boja prema kategoriji sistema koji se "
                      "štampa; uokviren je čvor uputnice.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        brow = QHBoxLayout()
        self.copy_btn = QPushButton("Kopiraj nalaz")
        self.copy_btn.setToolTip("Tekst potpisanog nalaza nuklearne medicine u clipboard (npr. za klinički podatak)")
        self.copy_btn.clicked.connect(self.copy)
        brow.addWidget(self.copy_btn)
        brow.addStretch(1)
        v.addLayout(brow)
        self.text = QPlainTextEdit(readOnly=True)
        f = QFont("Consolas")
        f.setStyleHint(QFont.Monospace)
        f.setPointSize(9)
        self.text.setFont(f)
        v.addWidget(self.text, 2)
        self.set_patient("")

    def set_patient(self, pid: str) -> int:
        self.pid = (pid or "").strip()
        self.reports = []
        valid = True
        try:
            T.patient_id(self.pid)
        except T.ThyroidError:
            valid = False
        if valid:
            try:
                self.reports = C.signed_of_patient(self.db.conn, self.pid)
                self.names = {u.username: u.display for u in self.db.users.all()}
            except storage.Errors:
                self.reports = []
        if not self.pid:
            self.head.setText("Nalazi nuklearne medicine – upišite ID pacijenta u slučaju.")
        elif not valid:
            self.head.setText(f"„{self.pid}” nije bolnički ID pacijenta ({T.PATIENT_ID_RULE})")
        elif not self.reports:
            self.head.setText(f"Za pacijenta <b>{self.pid}</b> nema potpisanih nalaza ultrazvuka štitaste žlezde "
                              "Nuklearne medicine.")
        else:
            self.head.setText(f"Nalazi nuklearne medicine pacijenta <b>{self.pid}</b> · samo čitanje")
        keep = self.pick.currentData()
        self.pick.blockSignals(True)
        self.pick.clear()
        for r in self.reports:
            self.pick.addItem(report_title(r, self.names), r["id"])
        i = self.pick.findData(keep) if keep is not None else -1
        self.pick.setCurrentIndex(i if i >= 0 else (0 if self.reports else -1))
        self.pick.blockSignals(False)
        self.pick.setEnabled(bool(self.reports))
        self._show()
        return len(self.reports)

    def current(self) -> dict | None:
        i = self.pick.currentIndex()
        return self.reports[i] if 0 <= i < len(self.reports) else None

    def _show(self, _i=None):
        r = self.current()
        self.copy_btn.setEnabled(r is not None)
        if r is None:
            self.text.clear()
            self.orders.clear()
            self.orders.hide()
            self._orders = []
            self._menus()
            self.map.set_points([], None)
            return
        try:
            self._orders = C.orders_for_case(self.db.conn, r["id"])
        except storage.Errors:
            self._orders = []
        mark = self._linked_nodule()
        self.map.set_points([gland_point(r, f) for f in r.get("nodules") or []], mark)
        self.text.setPlainText(r.get("report_text") or T.report_text(r, self.names))
        self.orders.setText("\n".join(order_summary(o) for o in self._orders))
        self.orders.setVisible(bool(self._orders))
        self._menus()

    def _linked_nodule(self):
        """NT2 (v0.154.0): the nodule framed as „čvor uputnice” is the one of the order linked to the case open in
        the window (by its id, or by its number while the link waits for the case); none when the case is not
        linked to an order of this report. With no case open (only the patient) the nodule is framed only when the
        report has a single order, so it is never a guess. Before, the first order's nodule was framed in every
        case."""
        case_id, number = self.case_ref[0], (self.case_ref[1] or "").strip()
        if case_id is None and not number:
            return self._orders[0].get("nodule_n") if len(self._orders) == 1 else None
        try:
            links = L.links_of_case(self.db.conn, case_id, number or None)
        except (storage.Errors, ValueError):
            return None
        return linked_nodule(self._orders, links)

    def _menus(self) -> None:
        """The orders without a case: „Poveži sa ovim slučajem ▾” (once the open case has a number) and „Novi slučaj
        po uputnici ▾”, for whoever edits cases."""
        number = (self.case_ref[1] or "").strip()
        may = self.user is None or self.user.can("edit")
        self.link_menu.clear()
        unlinked = [o for o in self._orders if o.get("unlinked")]
        for o in unlinked:
            self.link_menu.addAction(f"Uputnica {o['number']} → slučaj {number}", lambda o=o: self.link_order(o))
        self.link_btn.setVisible(bool(unlinked) and bool(number) and may)
        self.new_menu.clear()
        free = [o for o in self._orders if o.get("free")]
        for o in free:
            self.new_menu.addAction(f"Uputnica {o['number']}: čvor {o.get('nodule_n')}",
                                    lambda o=o: self.open_order.emit({**o, "_source": L.NM}))
        self.new_btn.setVisible(bool(free) and may)

    def link_order(self, o: dict) -> bool:
        try:
            L.link(self.db.conn, L.NM, o["id"], self.case_ref[1], self.user)
        except L.LinkError as e:
            QMessageBox.warning(self, "Nuklearna medicina", str(e))
            return False
        except storage.Errors:
            QMessageBox.information(self, "Nuklearna medicina", "Baza trenutno nije dostupna, pa veza nije sačuvana.")
            return False
        self._show()
        self.linked.emit()
        return True

    def _picked(self, n: int):
        r = self.current()
        if r is not None:
            self.map.set_points([gland_point(r, f) for f in r.get("nodules") or []], n)

    def copy(self):
        if self.current() is not None:
            QGuiApplication.clipboard().setText(self.text.toPlainText())
