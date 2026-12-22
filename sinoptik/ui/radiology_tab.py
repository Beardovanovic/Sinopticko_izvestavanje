"""„Radiologija” in the reporting window (Bojan, 29 Nov 2026: the administrator, the pathologist and the resident see
the radiologist's result and the diagram). Read only: the signed BI-RADS reports of the case's patient ID from the
Centar za imidžing dijagnostiku, the biopsy orders of the report chosen, the breast diagram and the text, with
„Kopiraj nalaz radiologa”. Drafts of the radiologists are never shown; nothing here changes a report.

Hitno (part B, schema 21): a biopsy order still waiting for the laboratory shows HITNO when it is urgent, and a
pathologist or the Administrator marks or unmarks it here („Hitno ▾”); the laboratory's reception list and the
Administrator's board then show it red and on top.

B1 (Bojan, 2 Dec 2026: breast biopsies from radiology only on the CAP breast biopsy protocols): every order line says
whether it is linked to a case, and „Poveži sa ovim slučajem ▾” links an order to the case open in the window
(order_links; the case's protocol must be one the order allows).

B2: „Novi slučaj po uputnici ▾” starts a new case from an order not linked yet – the patient ID and the suggested
protocol are filled in and the order is linked at the first save (MainWindow.open_from_order).

O-RADS (v0.137.0, Bojan 10 Dec 2026): the signed O-RADS ultrasound reports of the same patient ID (radiologists and
gynaecologists) are listed with the BI-RADS ones, newest first; for them the text is shown (no breast diagram).
v0.143.0: their orders to pathology (GIN-… / IMG-…, orads_orders) are listed too, with the same „Poveži sa ovim
slučajem ▾”, „Novi slučaj po uputnici ▾” and „Hitno ▾” as the BI-RADS orders (source "orads" of order_links).
v0.151.0: an O-RADS report whose lesions were placed on the uterus diagram of the Ginekologija window shows that
diagram here too, read only, with its legend („1 – Desni jajnik”; gyn_map_store, ui/uterus_map.py)."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
                               QToolButton, QVBoxLayout, QWidget)

from .. import gyn_map_store as GM
from .. import hitno as H
from .. import imaging as I
from .. import imaging_orders as O
from .. import order_links as L
from .. import orads as OR
from .. import orads_orders as RO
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


# Other signed radiology reports of the patient shown in the same tab, read only (no diagram): one entry per report
# kind – key, of_patient(conn, pid) -> signed reports, title(report, names), text(report, names); with orders to
# pathology (v0.145.0, LI-RADS) also orders(conn, report_id), summary(order, names, link) and the order_links source.
# LI-RADS jetre (plan step 4, 10 Dec 2026). O-RADS has its own branch below (its orders are listed too).
def _lirads_signed(conn, pid: str) -> list[dict]:
    from .. import lirads as LR
    return [r for r in LR.LiradsStore(conn).of_patient(pid) if r.get("status") == "final"]


def _lirads_text(r: dict, names: dict) -> str:
    from .. import lirads as LR
    return r.get("report_text") or LR.report_text(r, names)


def _lirads_title(r: dict, names: dict) -> str:
    from .. import lirads as LR
    return LR.short_title(r, names)


def _lirads_orders(conn, report_id: int) -> list[dict]:
    """v0.145.0: the liver biopsy orders of a LI-RADS report (lirads_orders, source "lirads" of order_links)."""
    from .. import lirads_orders as LRO
    return LRO.LiradsOrderStore(conn).of_report(report_id)


def lirads_summary(o: dict, names: dict, link: str = "") -> str:
    """„Uputnica IMG-0107/26: Opservacija 2 – segment VII, 24 mm, LR-5 · biopsija jetre → Histolab” and its times."""
    from .. import lirads_orders as LRO
    first = (f"{H.BADGE} · " if H.is_on(o) and o.get("stage") in LRO.WAITING else "") \
        + f"Uputnica {o['number']}: {o.get('obs') or ''} · biopsija jetre → Histolab".replace(":  · ", ": ")
    times = []
    if o.get("taken_at"):
        times.append(f"uzeto {LRO.when(o['taken_at'], year=False)}")
    if o.get("formalin_at"):
        times.append(f"u fiksativu {LRO.when(o['formalin_at'], year=False)}")
    if o.get("received_at"):
        rb = o.get("received_by") or ""
        times.append(f"primio/la {names.get(rb, rb)} {LRO.when(o['received_at'], year=False)}")
    else:
        times.append("još nije primljeno u laboratoriji")
    if link:
        times.append(link)
    return first + "\n" + " · ".join(times)


EXTRA_REPORTS: list[dict] = [
    {"key": "lirads", "of_patient": _lirads_signed, "title": _lirads_title, "text": _lirads_text,
     "orders": _lirads_orders, "summary": lirads_summary, "source": "lirads"},
]


def orads_title(r: dict, names: dict) -> str:
    """„O-RADS ultrazvuk 10.12.2026. · dr Gina Ginić · O-RADS 3” (O-RADS MR … · O-RADS MRI 4 for an MRI report)."""
    who = r.get("finalized_by") or r.get("doctor") or ""
    cat = r.get("category")
    return (f"{OR.title_of(r)} {I.date_label(r.get('exam_date'))} · {names.get(who, who)}"
            + (f" · {OR.badge_text(cat, r)}" if cat is not None else ""))


def is_orads(r: dict | None) -> bool:
    return bool(r) and r.get("_kind") == "orads"


WAITING = ("ordered", "biopsied")      # stages in which the laboratory has not received the sample yet


def order_summary(o: dict, names: dict, link: str = "") -> str:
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
    if link:
        times.append(link)
    return first + "\n" + " · ".join(times)


def orads_summary(o: dict, names: dict, link: str = "") -> str:
    """„Uputnica GIN-0042/26: Promena 2 – levo, … · biopsija → Histolab” and its times (v0.143.0)."""
    a = o.get("answers") or {}
    where = "Citologija" if o.get("kind") == RO.FLUID else "Histolab"
    what = o.get("lesion") or ("Ascites" if a.get("o_fluid") == RO.ASCITES else "")
    first = (f"{H.BADGE} · " if H.is_on(o) and o.get("stage") in RO.WAITING else "") \
        + f"Uputnica {o['number']}: {what} · {RO.kind_word(o)} → {where}".replace(":  · ", ": ")
    times = []
    if o.get("taken_at"):
        times.append(f"uzeto {RO.when(o['taken_at'], year=False)}")
    if o.get("formalin_at"):
        times.append(f"u fiksativu {RO.when(o['formalin_at'], year=False)}")
    if o.get("received_at"):
        rb = o.get("received_by") or ""
        times.append(f"primio/la {names.get(rb, rb)} {RO.when(o['received_at'], year=False)}")
    else:
        times.append("još nije primljeno u laboratoriji")
    if link:
        times.append(link)
    return first + "\n" + " · ".join(times)


class RadiologyPanel(QWidget):
    """set_patient(pid) shows the signed reports of that patient; count tells the tab title."""
    counted = Signal(int)
    linked = Signal()                          # an order was linked to the open case (the window re-checks protocols)
    open_order = Signal(dict)                  # B2: „Novi slučaj po uputnici” (the window starts the case)

    def __init__(self, db, parent=None, user=None):
        super().__init__(parent)
        self.db, self.user = db, user          # user: the Hitno action (MainWindow.apply_role sets it)
        self.case_ref: tuple = (None, "")      # (case id, PH number) of the case open in the window (B1)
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
        self.link_btn = QToolButton(text="Poveži sa ovim slučajem ▾")
        self.link_btn.setToolTip("Uputnica se povezuje sa slučajem otvorenim u prozoru; slučaj tada može imati samo "
                                 "protokole koje uputnica dozvoljava (biopsija dojke: CAP protokoli biopsije dojke).")
        self.link_btn.setPopupMode(QToolButton.InstantPopup)
        self.link_menu = QMenu(self.link_btn)
        self.link_btn.setMenu(self.link_menu)
        hrow.addWidget(self.link_btn)
        self.link_btn.hide()
        self.new_btn = QToolButton(text="Novi slučaj po uputnici ▾")
        self.new_btn.setToolTip("Novi slučaj sa ID pacijenta i predloženim protokolom uputnice; uputnica se povezuje "
                                "sa slučajem pri prvom čuvanju.")
        self.new_btn.setPopupMode(QToolButton.InstantPopup)
        self.new_menu = QMenu(self.new_btn)
        self.new_btn.setMenu(self.new_menu)
        hrow.addWidget(self.new_btn)
        self.new_btn.hide()
        hrow.addStretch(1)
        v.addLayout(hrow)
        self.hitno_btn.hide()
        self._orders: list[dict] = []
        self._source = L.IMG                       # v0.143.0: RO.ORADS while an O-RADS report is shown
        self.breast_box = QWidget()                # the breast diagram, its legend and shapes (hidden for O-RADS)
        bv = QVBoxLayout(self.breast_box)
        bv.setContentsMargins(0, 0, 0, 0)
        self.map = BreastMap("R")
        self.map.setMinimumSize(280, 340)
        self.map.picked.connect(self._picked)
        bv.addWidget(self.map, 3)
        leg = QHBoxLayout()
        for group, text in LEGEND:
            sw = QLabel(text)
            sw.setObjectName("biradsBadge")
            sw.setProperty("cat", group)
            leg.addWidget(sw)
        leg.addStretch(1)
        bv.addLayout(leg)
        shapes = QLabel(SHAPES)
        shapes.setObjectName("hint")
        shapes.setWordWrap(True)
        bv.addWidget(shapes)
        v.addWidget(self.breast_box, 3)
        self.gyn_box = QWidget()                   # v0.151.0: the uterus diagram of an O-RADS report (read only)
        gv = QVBoxLayout(self.gyn_box)
        gv.setContentsMargins(0, 0, 0, 0)
        self.gyn_map = None                        # made at the first report with markers (ui/uterus_map.py)
        self.gyn_legend = QLabel()
        self.gyn_legend.setObjectName("hint")
        self.gyn_legend.setWordWrap(True)
        gv.addWidget(self.gyn_legend)
        v.addWidget(self.gyn_box, 3)
        self.gyn_box.hide()
        brow = QHBoxLayout()
        self.copy_btn = QPushButton("Kopiraj nalaz radiologa")
        self.copy_btn.setToolTip("Tekst potpisanog BI-RADS, O-RADS ili LI-RADS izveštaja u clipboard (npr. za klinički podatak)")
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
        same = getattr(self, "_shown_pid", None) == (pid or "").strip()
        keep = self._key(self.current()) if same and hasattr(self, "reports") else None     # RT7, below
        self.pid = (pid or "").strip()
        self.reports = []
        if I.valid_patient_id(self.pid):
            try:
                store = I.ImagingStore(self.db.conn)
                self.reports = [r for r in store.of_patient(self.pid) if r.get("status") == "final"]
                self.names = {u.username: u.display for u in self.db.users.all()}
            except storage.Errors:
                self.reports = []
            try:
                gyn = [dict(r, _kind="orads") for r in OR.OradsStore(self.db.conn).of_patient(self.pid)
                       if r.get("status") == "final"]
            except storage.Errors:
                gyn = []
            for extra in EXTRA_REPORTS:
                try:
                    gyn += [dict(r, _kind=extra["key"]) for r in extra["of_patient"](self.db.conn, self.pid)]
                except storage.Errors:
                    pass
            if gyn:
                self.reports = sorted(self.reports + gyn, key=lambda r: (r.get("exam_date") or "",
                                                                         r.get("finalized_at") or ""), reverse=True)
        if not self.pid:
            self.head.setText("Radiološki nalazi pacijenta – upišite ID pacijenta u slučaju.")
        elif not I.valid_patient_id(self.pid):
            self.head.setText(f"„{self.pid}” nije bolnički ID pacijenta ({I.PATIENT_ID_RULE})")
        elif not self.reports:
            self.head.setText(f"Za pacijenta <b>{self.pid}</b> nema potpisanih BI-RADS izveštaja Centra za imidžing "
                              "dijagnostiku ni potpisanih O-RADS i LI-RADS izveštaja.")
        else:
            self.head.setText(f"Radiološki nalazi pacijenta <b>{self.pid}</b> · samo čitanje")
        # RT7 (code review 22 Dec 2026): a save on another PC refreshes this tab; the chosen report stays chosen (by
        # its kind and id: a BI-RADS and an O-RADS report can share an id) and its text keeps its scroll position
        old_text, pos = self.text.toPlainText(), self.text.verticalScrollBar().value()
        self.pick.blockSignals(True)
        self.pick.clear()
        for r in self.reports:
            self.pick.addItem(self._title(r), r["id"])
        i = next((k for k, r in enumerate(self.reports) if self._key(r) == keep), -1) if keep else -1
        self.pick.setCurrentIndex(i if i >= 0 else (0 if self.reports else -1))
        self.pick.blockSignals(False)
        self.pick.setEnabled(bool(self.reports))
        self._shown_pid = self.pid
        self._show()
        if i >= 0 and self.text.toPlainText() == old_text:
            self.text.verticalScrollBar().setValue(pos)
        self.counted.emit(len(self.reports))
        return len(self.reports)

    @staticmethod
    def _key(r: dict | None):
        return (r.get("_kind") or "imaging", r.get("id")) if r else None

    @staticmethod
    def _extra(r: dict | None) -> dict | None:
        return next((x for x in EXTRA_REPORTS if r is not None and x["key"] == r.get("_kind")), None)

    def _title(self, r: dict) -> str:
        x = self._extra(r)
        if x:
            return x["title"](r, self.names)
        return orads_title(r, self.names) if is_orads(r) else report_title(r, self.names)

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
            self._link_menu()
            self.map.set_points([], None)
            self._show_gyn(None)
            return
        extra = self._extra(r)
        self.breast_box.setVisible(not is_orads(r) and extra is None)
        self._show_gyn(r if is_orads(r) else None)
        if extra is not None:                      # a LI-RADS report: its text (and its orders, extra["orders"])
            self.text.setPlainText(extra["text"](r, self.names))
            self._source = extra.get("source") or L.IMG
            orders, links = [], {}
            if extra.get("orders"):
                try:
                    orders = [o for o in extra["orders"](self.db.conn, r["id"]) if o["stage"] != "cancelled"]
                    links = {o["id"]: L.order_case_text(self.db.conn, self._source, o["id"]) for o in orders}
                except storage.Errors:
                    orders, links = [], {}
            self.orders.setText("\n".join(extra["summary"](o, self.names, links.get(o["id"], "")) for o in orders))
            self.orders.setVisible(bool(orders))
            self._orders, self._links = orders, links
            self._hitno_menu()
            self._link_menu()
            return
        if is_orads(r):                            # the text and the orders to pathology (no breast diagram)
            self.text.setPlainText(r.get("report_text") or OR.report_text(r, self.names))
            self._source = RO.ORADS
            try:
                orders = [o for o in RO.OradsOrderStore(self.db.conn).of_report(r["id"]) if o["stage"] != "cancelled"]
                links = {o["id"]: L.order_case_text(self.db.conn, RO.ORADS, o["id"]) for o in orders}
            except storage.Errors:
                orders, links = [], {}
            self.orders.setText("\n".join(orads_summary(o, self.names, links.get(o["id"], "")) for o in orders))
            self.orders.setVisible(bool(orders))
            self._orders, self._links = orders, links
            self._hitno_menu()
            self._link_menu()
            return
        self._source = L.IMG
        self.map.set_side(r["side"])
        self.map.set_points([I.map_point(r, f) for f in r.get("findings") or []], None)
        self.text.setPlainText(r.get("report_text") or I.report_text(r, self.names))
        try:
            orders = [o for o in O.OrderStore(self.db.conn).of_report(r["id"]) if o["stage"] != "cancelled"]
        except storage.Errors:
            orders = []
        try:
            links = {o["id"]: L.order_case_text(self.db.conn, L.IMG, o["id"]) for o in orders}
        except storage.Errors:
            links = {}
        self.orders.setText("\n".join(order_summary(o, self.names, links.get(o["id"], "")) for o in orders))
        self.orders.setVisible(bool(orders))
        self._orders = orders
        self._links = links
        self._hitno_menu()
        self._link_menu()

    def _show_gyn(self, r: dict | None) -> None:
        """The uterus diagram of an O-RADS report with markers, read only; hidden for any other report."""
        markers = []
        if r is not None:
            try:
                markers = GM.markers_of(r, RO.results_of_report(self.db.conn, r["id"]))
            except storage.Errors:
                markers = GM.markers_of(r)
        if not markers:
            self.gyn_box.hide()
            if self.gyn_map is not None:
                self.gyn_map.set_markers([])
            return
        if self.gyn_map is None:
            from .uterus_map import UterusMap
            self.gyn_map = UterusMap()
            self.gyn_map.set_read_only(True)
            self.gyn_map.setMinimumSize(280, 210)
            self.gyn_box.layout().insertWidget(0, self.gyn_map, 1)
        self.gyn_map.set_markers(markers)
        self.gyn_legend.setText(" · ".join(GM.legend_lines(markers)))
        self.gyn_box.show()

    def _link_menu(self) -> None:
        """„Poveži sa ovim slučajem ▾”: the orders not linked yet, for whoever edits cases, once the case has a number."""
        self.link_menu.clear()
        number = (self.case_ref[1] or "").strip()
        free = [o for o in self._orders if getattr(self, "_links", {}).get(o["id"]) == "nije povezano sa slučajem"]
        for o in free:
            self.link_menu.addAction(f"Uputnica {o['number']} → slučaj {number}", lambda o=o: self.link_order(o))
        may = self.user is None or self.user.can("edit")
        self.link_btn.setVisible(bool(free) and bool(number) and may)
        self.new_menu.clear()
        for o in free:
            what = o.get("finding") or o.get("lesion") or o.get("obs") \
                or (RO.kind_word(o) if self._source == RO.ORADS else "")
            self.new_menu.addAction(f"Uputnica {o['number']}: {what or ''}".rstrip(": "),
                                    lambda o=o: self.open_order.emit(o))
        self.new_btn.setVisible(bool(free) and may)

    def link_order(self, o: dict) -> bool:
        try:
            L.link(self.db.conn, o.get("_source") or self._source, o["id"], self.case_ref[1], self.user)
        except L.LinkError as e:
            QMessageBox.warning(self, "Radiologija", str(e))
            return False
        except storage.Errors:
            QMessageBox.information(self, "Radiologija", "Baza trenutno nije dostupna, pa veza nije sačuvana.")
            return False
        self._show()
        self.linked.emit()
        return True

    def _hitno_menu(self) -> None:
        """„Hitno ▾”: one entry per order still waiting for the laboratory (a pathologist or the Administrator)."""
        self.hitno_menu.clear()
        from .. import lirads_orders as LRO
        stages = {RO.ORADS: RO.WAITING, LRO.LIRADS: LRO.WAITING}.get(self._source, WAITING)
        waiting = [o for o in self._orders if o.get("stage") in stages]
        for o in waiting:
            text = f"{H.UNSET_TEXT if H.is_on(o) else H.SET_TEXT}: uputnica {o['number']}"
            self.hitno_menu.addAction(text, lambda o=o: self.switch_hitno(o, not H.is_on(o)))
        self.hitno_btn.setVisible(bool(waiting) and hitno_ui.may_set(self.user))

    def switch_hitno(self, o: dict, on: bool) -> bool:
        try:
            from .. import lirads as LR
            from .. import lirads_orders as LRO
            store = RO.OradsOrderStore(self.db.conn) if o.get("_source") == RO.ORADS \
                else LRO.LiradsOrderStore(self.db.conn) if o.get("_source") == LRO.LIRADS else O.OrderStore(self.db.conn)
            changed = store.set_hitno(o["id"], self.user, on)
        except (I.ImagingError, OR.OradsError, LR.LiradsError) as e:
            QMessageBox.warning(self, "Radiologija", str(e))
            changed = False
        except storage.Errors:
            QMessageBox.information(self, "Radiologija", "Baza trenutno nije dostupna, pa izmena nije sačuvana.")
            changed = False
        self._show()
        return changed

    def _picked(self, n: int):
        r = self.current()
        if r is not None and not is_orads(r) and self._extra(r) is None:
            self.map.set_points([I.map_point(r, f) for f in r.get("findings") or []], n)

    def copy(self):
        if self.current() is not None:
            QGuiApplication.clipboard().setText(self.text.toPlainText())
