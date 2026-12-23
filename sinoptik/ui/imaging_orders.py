"""Biopsy orders of the Centar za imidžing dijagnostiku in the windows (design v2 approved by Bojan, 29 Nov 2026).

- OrderDialog: „Uputnica za biopsiju – patologija” of one finding of a saved BI-RADS report (the radiologist,
  the administrator). Core / vacuum / lymph node / surgical biopsy with the times and the fixative, or a fine-needle
  aspiration with the cytology fields instead of formalin.
- paint_order / paint_label and the print functions: the A4 order with the order number as a Code 128 bar code at
  the top right, and the 56 × 30 mm sticker for the container (paper: black on white, never themed). The patient ID
  is printed as text only (RO5, v0.157.0).
- ReceiveDialog: „Prijem biopsije iz Centra za imidžing dijagnostiku” on the laboratory board – the technician scans
  the order's code (or types its number, or the patient ID of an older paper and picks the order) and confirms with
  their own Sinoptik password.
- ImagingBoard: the Administrator's tracking board (Popunjeno → Biopsirano → Primljeno u lab.; more steps later).
- Hitno (part B, schema 21): an order still waiting for the laboratory can be marked urgent by the Administrator
  (Još ▾ on the card) or a pathologist (the „Radiologija” tab of the case). It is red with HITNO and on top of the
  board and of the reception list, so the technicians who receive it see it.
The dialog, the reception, the paper and the print rule are shared with the other order types (ui/order_base.py,
DUP1 of the code review of v0.152.1).
"""
from __future__ import annotations

from datetime import date, datetime

from PySide6.QtCore import QDate, Qt, QTimer
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (QComboBox, QDateEdit, QFrame, QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QMainWindow, QMenu, QMessageBox, QPushButton, QScrollArea, QToolBar, QToolButton,
                               QVBoxLayout, QWidget)

from .. import hitno as H
from . import dbguard
from .. import imaging as I
from .. import imaging_orders as O
from .. import storage
from ..auth import ui_visible
from . import hitno as hitno_ui
from . import theme
from .order_base import (DB_AWAY, LABEL_MM, PAGE_MM, LOG_ACTIONS, OrderDialogBase, ReceiveDialogBase,  # noqa: F401
                         TimeField, _dpmm, _font, _printer, log_text, may_print_order, names_of, paint_order_page,
                         paint_sticker, print_page, take_newer)

TITLE = "Uputnica za biopsiju – patologija"
RECEIVE_TITLE = "Prijem biopsije iz Centra za imidžing dijagnostiku"
BOARD_TITLE = "Praćenje biopsija iz Centra za imidžing dijagnostiku"
WAITING = ("ordered", "biopsied")


def first_finding(report: dict):
    """The finding a new order starts on: the most suspicious one that can be ordered, else the first."""
    fs = O.orderable(report)
    if not fs:
        return None
    best = I.most_suspicious(report)
    for f in fs:
        if best and I.cat_key((f.get("values") or {}).get("finding_cat")) == best:
            return f.get("n")
    return fs[0].get("n")


# ---------------------------------------------------------------------------------------------- the order
class OrderDialog(OrderDialogBase):
    """One order. `order` None: a new one for `report` (saved) and the finding n."""

    TITLE = TITLE
    M = O
    ERROR = I.ImagingError
    CONFLICT = O.OrderConflict
    WAITING = WAITING
    WITH_HITNO = False                       # Hitno: on the board (Administrator) and in „Radiologija” (pathologist)
    HINT = ("Lokalizacija, veličina i kategorija prenose se iz izveštaja. Bez imena pacijenta – samo bolnički ID. "
            "Protokol bira patolog.")
    SAVE_PRINT_TEXT = "Sačuvaj i štampaj uputnicu i kod…"
    SIZE = (1040, 860)

    def __init__(self, db, user, report: dict, order: dict | None = None, n: int | None = None, parent=None):
        order = order or O.blank(report, n if n is not None else first_finding(report))
        super().__init__(db, user, report, order, O.OrderStore(db.conn), parent)

    def _first_finding(self):
        return first_finding(self.report)

    # ---------------------------------------------------------------- building
    def _build_body(self, bv):
        g1 = QGroupBox("Šta se šalje")
        l1 = QVBoxLayout(g1)
        frow = QHBoxLayout()
        flab = QLabel("Nalaz iz izveštaja")
        flab.setObjectName("itemTitle")
        flab.setFixedWidth(200)
        frow.addWidget(flab)
        self.finding = QComboBox()
        for f in O.orderable(self.report):
            self.finding.addItem(O.finding_label(self.report, f), f.get("n"))
        self.finding.currentIndexChanged.connect(self._finding_picked)
        frow.addWidget(self.finding, 1)
        l1.addLayout(frow)
        for f in O.WHAT:
            l1.addWidget(self._row(f))
        bv.addWidget(g1)
        # times and fixation / cytology
        self.g_fix = QGroupBox("Vreme i fiksacija")
        l2 = QVBoxLayout(self.g_fix)
        self.taken = self._time_field("Vreme uzimanja uzorka")
        l2.addWidget(self.taken)
        self.formalin = self._time_field("Vreme stavljanja u formalin")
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

    def _load_what(self, o: dict):
        i = self.finding.findData(o.get("finding_n"))
        if i < 0 and o.get("finding_n") is not None and o.get("finding"):
            self.finding.addItem(o["finding"], o["finding_n"])       # a finding renumbered since
            i = self.finding.count() - 1
        self.finding.setCurrentIndex(max(0, i))

    def _apply_what(self, ro: bool, new: bool):
        self.finding.setEnabled(not ro)

    def _collect_what(self, o: dict):
        o["finding_n"] = self.finding.currentData()

    def _finding_picked(self, _i=None):
        if self._loading:
            return
        n = self.finding.currentData()
        f = O._finding(self.report, n)
        if f is None or self.order.get("id") is not None:
            self._changed()
            return
        d = O.blank(self.report, n)                   # a new order follows the finding picked
        self._loading = True
        try:
            self.rows["o_procedure"].set_value(d["answers"].get("o_procedure"))
            self.clinical.setPlainText(d["answers"].get("o_clinical") or "")
        finally:
            self._loading = False
        self._changed()

    def _shown(self):
        """A fine-needle aspiration: the cytology rows instead of formalin; the protocol follows the procedure."""
        o = super().collect()
        fna = O.is_fna(o)
        self.g_fix.setTitle("Citologija (aspiracija tankom iglom) – umesto formalina" if fna else "Vreme i fiksacija")
        for k in O.CORE_ONLY:
            self.rows[k].setVisible(not fna)
        for r in self.cyto_rows:
            r.setVisible(fna)
        self.formalin.setVisible(not fna)
        other = (o["answers"].get("o_fixative") or "") not in ("", O.FORMALIN)
        self.rows["o_fixative_other"].setVisible(not fna and other)
        if fna and self.rows["o_protocol"].value() != O.PROTOCOL_CYTOLOGY:
            self.rows["o_protocol"].set_value(O.PROTOCOL_CYTOLOGY)       # task B: an FNA only on breast cytology
        elif not fna and self.rows["o_protocol"].value() not in O.protocols_for(o):
            self.rows["o_protocol"].set_value(O.PROTOCOL_DEFAULT)      # B1: no cytology / node template on a breast core
        self.ci.setVisible(not fna)

    def _after_collect(self, o: dict):
        text, tone = O.cold_ischaemia_text(o)
        self.ci.setText(text)
        theme.set_tone(self.ci, tone)

    def _print_fns(self):
        return print_order, print_label


# ---------------------------------------------------------------------------------------------- the paper
def paint_order(p: QPainter, dpmm: float, order: dict, names: dict | None = None) -> None:
    """The A4 order: the title, the lines (wrapped) and the patient ID bar code at the top right."""
    paint_order_page(p, dpmm, order, "UPUTNICA ZA PATOHISTOLOŠKU ANALIZU", O.order_lines(order, names))


def paint_label(p: QPainter, dpmm: float, order: dict, x: float = 0.0, y: float = 0.0) -> None:
    """The 56 × 30 mm container sticker at (x, y) device pixels: the order number bar code, the patient ID, the
    side and the finding, the time."""
    paint_sticker(p, dpmm, order, O.label_lines(order), x, y)


def print_order(parent, order: dict, names: dict | None = None) -> bool:
    return print_page(parent, order, lambda p, d: paint_order(p, d, order, names),
                      f"Štampaj uputnicu {order.get('number') or ''}", may_order=O.may_order)


def print_label(parent, order: dict) -> bool:
    return print_page(parent, order, lambda p, d: paint_label(p, d, order),
                      "Štampaj nalepnicu za posudu (56 × 30 mm)", LABEL_MM, may_order=O.may_order)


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


class ReceiveDialog(ReceiveDialogBase):
    """The technician accepts the sample: the order number (its code scanned, or typed) or the patient ID, the
    order, how many containers / cores came, a note, who and the sign-in password."""

    TITLE = RECEIVE_TITLE
    M = O
    ERROR = I.ImagingError
    WAITING = WAITING
    SOURCE = "img"
    PROMPT = "Skenirajte kod uputnice ili upišite broj uputnice (IMG-…) ili ID pacijenta:"
    LIST_LABEL = "Otvorene uputnice ovog pacijenta:"
    COUNT_LABEL = "Broj posuda / cilindara primljeno:"
    COUNT_MAX = 60
    UNIT = "posuda/cilindara"
    CASE_TIP = ("Uputnica se povezuje sa slučajem tog broja; ako slučaj još nije unet, veza čeka prvo čuvanje "
                "slučaja. Biopsija dojke se izveštava samo po CAP protokolima biopsije dojke.")
    HINT = ("Prijem se beleži sa vremenom i imenom tehničara. Upisan broj slučaja (PH) povezuje uputnicu sa "
            "slučajem; može se povezati i kasnije, iz prozora za izveštavanje.")
    NOT_FOUND = "Nema otvorene uputnice za ovaj ID pacijenta."
    NOT_TAKEN = ("Na uputnici {number} radiolog još nije upisao vreme uzimanja uzorka.\n"
                 "Primiti uzorak ipak?")
    SIZE = (900, 460)

    def __init__(self, db, user, parent=None):
        super().__init__(db, user, O.OrderStore(db.conn), parent)

    def receivers(self) -> list:
        return receivers(self.db)

    def find_orders(self, text: str) -> list[dict]:
        return self.store.of_patient(text, open_only=True) if I.valid_patient_id(text) else []

    def line(self, o: dict) -> str:
        return _order_line(o)

    def default_count(self, o: dict) -> int:
        a = o.get("answers") or {}
        return int((a.get("o_smears") if O.is_fna(o) else a.get("o_cores")) or 1)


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
        if may_print_order(board.user, O.may_order):         # DUP1: the one print rule of the order dialogs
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
        self.setWindowTitle(f"BRPIS – {BOARD_TITLE}")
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
        self._timer.timeout.connect(dbguard.unless_away(self.reload))     # H1S: not while the server is away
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
        """„Istorija…” of a card: the same log lines as „Dnevnik uputnice” of the order dialogs."""
        try:
            rows = self.store.log(o["id"])
        except storage.Errors:
            QMessageBox.information(self, BOARD_TITLE, DB_AWAY)
            return
        QMessageBox.information(self, f"Istorija uputnice {o['number']}",
                                "\n".join(log_text(rows, self.names, O.when)) or "Nema zapisa.")
