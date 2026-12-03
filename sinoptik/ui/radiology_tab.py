"""„Radiologija” in the reporting window (Bojan, 29 Nov 2026: the administrator, the pathologist and the resident see
the radiologist's result and the diagram). Read only: the signed BI-RADS reports of the case's patient ID from the
Centar za imidžing dijagnostiku, the biopsy orders of the report chosen, the breast diagram and the text, with
„Kopiraj nalaz radiologa”. Drafts of the radiologists are never shown; nothing here changes a report.

Hitno (part B, schema 21): a biopsy order still waiting for the laboratory shows HITNO when it is urgent, and a
pathologist or the Administrator marks or unmarks it here („Hitno ▾”); the laboratory's reception list and the
Administrator's board then show it red and on top."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
                               QToolButton, QVBoxLayout, QWidget)

from .. import hitno as H
from .. import imaging as I
from .. import imaging_orders as O
from .. import storage
from . import hitno as hitno_ui
from .breast_map import LEGEND, SHAPES, BreastMap


def report_title(r: dict, names: dict) -> str:
    """„Ultrazvuk desne dojke 29.11.2026. · dr Ivana Ivić · BI-RADS 4C”."""
    m = I.MODALITIES.get(r.get("modality"))
    side = {"R": "desne", "L": "leve"}.get(r.get("side"), "")
    who = r.get("finalized_by") or r.get("radiologist") or ""
    cat = I.cat_short(r.get("category"))
    return (f"{m.label if m else ''} {side} dojke {I.date_label(r.get('exam_date'))} · {names.get(who, who)}"
            + (f" · BI-RADS {cat}" if cat else ""))


WAITING = ("ordered", "biopsied")      # stages in which the laboratory has not received the sample yet


def order_summary(o: dict, names: dict) -> str:
    a = o.get("answers") or {}
    proc = a.get("o_procedure") or ""
    if a.get("o_needle"):
        proc += f" {a['o_needle']}"
    if a.get("o_cores") and not O.is_fna(o):
        proc += f", {a['o_cores']} cilindara"
    first = (f"{H.BADGE} · " if H.is_on(o) and o.get("stage") in WAITING else "") \
        + f"Uputnica {o['number']}: {o.get('finding') or ''} · {proc}".rstrip(" ·")
    times = []
    if o.get("taken_at"):
        times.append(f"uzeto {O.when(o['taken_at'], year=False)}")
    if o.get("formalin_at"):
        times.append(f"u formalinu {O.when(o['formalin_at'], year=False)}")
    ci = O.cold_ischaemia(o)
    if ci is not None:
        times.append(f"hladna ishemija {ci} min")
    if o.get("received_at"):
        rb = o.get("received_by") or ""
        times.append(f"primio/la {names.get(rb, rb)} {O.when(o['received_at'], year=False)}")
    else:
        times.append("još nije primljeno u laboratoriji")
    return first + "\n" + " · ".join(times)


class RadiologyPanel(QWidget):
    """set_patient(pid) shows the signed reports of that patient; count tells the tab title."""
    counted = Signal(int)

    def __init__(self, db, parent=None, user=None):
        super().__init__(parent)
        self.db, self.user = db, user          # user: the Hitno action (MainWindow.apply_role sets it)
        self.pid = ""
        self.reports: list[dict] = []
        self.names: dict = {}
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
        self.hitno_btn = QToolButton(text=f"{H.LABEL} ▾")
        self.hitno_btn.setToolTip(H.TIP)
        self.hitno_btn.setPopupMode(QToolButton.InstantPopup)
        self.hitno_menu = QMenu(self.hitno_btn)
        self.hitno_btn.setMenu(self.hitno_menu)
        hrow.addWidget(self.hitno_btn)
        hrow.addStretch(1)
        v.addLayout(hrow)
        self.hitno_btn.hide()
        self._orders: list[dict] = []
        self.map = BreastMap("R")
        self.map.setMinimumSize(280, 340)
        self.map.picked.connect(self._picked)
        v.addWidget(self.map, 3)
        leg = QHBoxLayout()
        for group, text in LEGEND:
            sw = QLabel(text)
            sw.setObjectName("biradsBadge")
            sw.setProperty("cat", group)
            leg.addWidget(sw)
        leg.addStretch(1)
        v.addLayout(leg)
        shapes = QLabel(SHAPES)
        shapes.setObjectName("hint")
        shapes.setWordWrap(True)
        v.addWidget(shapes)
        brow = QHBoxLayout()
        self.copy_btn = QPushButton("Kopiraj nalaz radiologa")
        self.copy_btn.setToolTip("Tekst potpisanog BI-RADS izveštaja u clipboard (npr. za klinički podatak)")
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
        """The signed reports of the patient, newest first. Returns how many there are."""
        self.pid = (pid or "").strip()
        self.reports = []
        if I.valid_patient_id(self.pid):
            try:
                store = I.ImagingStore(self.db.conn)
                self.reports = [r for r in store.of_patient(self.pid) if r.get("status") == "final"]
                self.names = {u.username: u.display for u in self.db.users.all()}
            except storage.Errors:
                self.reports = []
        if not self.pid:
            self.head.setText("Radiološki nalazi pacijenta – upišite ID pacijenta u slučaju.")
        elif not I.valid_patient_id(self.pid):
            self.head.setText(f"„{self.pid}” nije bolnički ID pacijenta ({I.PATIENT_ID_RULE})")
        elif not self.reports:
            self.head.setText(f"Za pacijenta <b>{self.pid}</b> nema potpisanih BI-RADS izveštaja Centra za imidžing "
                              "dijagnostiku.")
        else:
            self.head.setText(f"Radiološki nalazi pacijenta <b>{self.pid}</b> · samo čitanje")
        self.pick.blockSignals(True)
        self.pick.clear()
        for r in self.reports:
            self.pick.addItem(report_title(r, self.names), r["id"])
        self.pick.blockSignals(False)
        self.pick.setEnabled(bool(self.reports))
        self._show()
        self.counted.emit(len(self.reports))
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
            self._hitno_menu()
            self.map.set_points([], None)
            return
        self.map.set_side(r["side"])
        self.map.set_points([I.map_point(r, f) for f in r.get("findings") or []], None)
        self.text.setPlainText(r.get("report_text") or I.report_text(r, self.names))
        try:
            orders = [o for o in O.OrderStore(self.db.conn).of_report(r["id"]) if o["stage"] != "cancelled"]
        except storage.Errors:
            orders = []
        self.orders.setText("\n".join(order_summary(o, self.names) for o in orders))
        self.orders.setVisible(bool(orders))
        self._orders = orders
        self._hitno_menu()

    def _hitno_menu(self) -> None:
        """„Hitno ▾”: one entry per order still waiting for the laboratory (a pathologist or the Administrator)."""
        self.hitno_menu.clear()
        waiting = [o for o in self._orders if o.get("stage") in WAITING]
        for o in waiting:
            text = f"{H.UNSET_TEXT if H.is_on(o) else H.SET_TEXT}: uputnica {o['number']}"
            self.hitno_menu.addAction(text, lambda o=o: self.switch_hitno(o, not H.is_on(o)))
        self.hitno_btn.setVisible(bool(waiting) and hitno_ui.may_set(self.user))

    def switch_hitno(self, o: dict, on: bool) -> bool:
        try:
            changed = O.OrderStore(self.db.conn).set_hitno(o["id"], self.user, on)
        except I.ImagingError as e:
            QMessageBox.warning(self, "Radiologija", str(e))
            changed = False
        except storage.Errors:
            QMessageBox.information(self, "Radiologija", "Baza trenutno nije dostupna, pa izmena nije sačuvana.")
            changed = False
        self._show()
        return changed

    def _picked(self, n: int):
        r = self.current()
        if r is not None:
            self.map.set_points([I.map_point(r, f) for f in r.get("findings") or []], n)

    def copy(self):
        if self.current() is not None:
            QGuiApplication.clipboard().setText(self.text.toPlainText())
