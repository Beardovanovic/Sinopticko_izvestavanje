"""The laboratory environment (v0.34): the board of a laboratory.

Three columns, as the laboratory asked for them: Naručene (yellow cards), U radu (white) and Završeni
preanalitički procesi (green). A card moves from left to right: „Preuzmi” → „Završeno i predato”. The board
reloads by itself, so a new order appears without anyone signing in again.

A laboratory PC is shared, so the board never hides behind a lock screen: after AUTO_LOCK_MINUTES without
activity it stays visible and keeps reloading, but its buttons work only after someone signs in again
(„Prijava” – also the way for the next technician to work under his own name).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from html import escape as esc
from pathlib import Path

from PySide6.QtCore import QDate, QEvent, QObject, Qt, QTime, QTimer
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDateEdit, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QHeaderView,
                               QInputDialog, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPushButton,
                               QRadioButton, QScrollArea, QSizePolicy, QSpinBox, QTableWidget, QTableWidgetItem,
                               QTimeEdit, QToolBar, QToolButton, QVBoxLayout, QWidget)

from .. import __version__
from .. import lab as L
from .. import storage
from ..auth import AUTO_LOCK_MINUTES, User
from .auth_dialogs import ChangePasswordDialog, LoginDialog

REFRESH_MS = 20_000
DB_AWAY = "Baza trenutno nije dostupna, pa izmena nije sačuvana. Pokušajte ponovo za nekoliko trenutaka."
LOCKED = "Tabla je zaključana posle neaktivnosti. Kartice se i dalje osvežavaju, a za rad se prijavite."
STYLE = """
QFrame#labCard { border: 1px solid #b9c2cc; border-radius: 6px; background: #ffffff; }
QFrame#labCard[state="ordered"] { background: #fff2a8; border-color: #d9bf45; }
QFrame#labCard[state="working"] { background: #ffffff; border-color: #9aa7b4; }
QFrame#labCard[state="done"] { background: #d9f2dc; border-color: #7fbf8a; }
QFrame#labCard[state="impossible"] { background: #f1e4e4; border-color: #cfa3a3; }
QLabel#labColumn { font-size: 12pt; font-weight: 600; color: #1f3a5f; padding: 4px 2px; }
QLabel#labEmpty { color: #6b7785; font-style: italic; padding: 14px 6px; }
QLabel#labNumber { font-size: 15pt; font-weight: 600; color: #111; }
QLabel#labTag { color: #51606f; font-size: 9pt; }
QLabel#labPatient { color: #222; }
QLabel#labEta { font-weight: 600; }
QLabel#labEta[missing="true"] { font-weight: normal; color: #8a4b00; }
"""
COLUMNS = (("ordered", "Naručene", "Nema naručenih analiza."),
           ("working", "U radu", "Nijedna kartica nije u radu."),
           ("done", "Završeni preanalitički procesi", "Nema završenih za izabrani dan."))


class PlainDialog(QDialog):
    """A dialog in which Enter presses a button only when that button has the focus (the button then handles
    the key itself). Qt gives every dialog a default button, so Enter in a search field would press it – and
    mark an antibody as unavailable, open another case, or start an import before the preview was read."""

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            e.accept()                           # reached the dialog: no button had the focus
            return
        super().keyPressEvent(e)


def guarded(parent, title: str, fn, *args, **kw) -> tuple[bool, object]:
    """Runs a change in the register for a dialog: (True, its result), or (False, None) after the user was told
    why not – the register refused it, or the database is away for a moment (another computer is writing, the
    share dropped)."""
    try:
        return True, fn(*args, **kw)
    except L.LabError as e:
        QMessageBox.warning(parent, title, str(e))
    except storage.Errors:
        QMessageBox.information(parent, title, DB_AWAY)
    return False, None


class _Activity(QObject):
    """Time of the last key or mouse press anywhere in the program (for the board's lock)."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.KeyPress, QEvent.MouseButtonPress, QEvent.Wheel):
            self.window.last_activity = datetime.now()
        return False


class OrderCard(QFrame):
    """One order on the board. What is on it follows the column it is in."""

    def __init__(self, order: dict, board: "LabWindow"):
        super().__init__()
        self.order = order
        self.setObjectName("labCard")
        state = order["status"]
        self.setProperty("state", state)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(3)

        top = QHBoxLayout()
        top.addWidget(QLabel(f"<b>{esc(order.get('pathologist') or 'patolog nije upisan')}</b>"), 1)
        tag = QLabel(L.LABS.get(order["lab"], order["lab"]))      # shown when the board shows both laboratories
        tag.setObjectName("labTag")
        tag.setVisible(board.scope == "both")
        top.addWidget(tag)
        lay.addLayout(top)

        row = QHBoxLayout()
        number = QLabel(esc(order["case_number"]))
        number.setObjectName("labNumber")
        number.setTextInteractionFlags(Qt.TextSelectableByMouse)
        row.addWidget(number)
        if order.get("organ"):
            row.addWidget(QLabel(esc(order["organ"])))
        row.addStretch(1)
        if order.get("block"):
            row.addWidget(QLabel(f"Kalup: <b>{esc(order['block'])}</b>"))
        lay.addLayout(row)
        patient = QLabel(f"ID pacijenta: <b>{esc(order['patient_id'])}</b>" if order.get("patient_id")
                         else "ID pacijenta nije upisan")
        patient.setObjectName("labPatient")
        patient.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(patient)

        text = esc(L.analysis_text(order, antibodies=False))
        if order["kind"] == "antibodies":
            abs_ = order.get("antibodies") or []
            text = (f"<b>{text}</b> ({len(abs_)}): "
                    + ", ".join(f"{a['n']}.&nbsp;{esc(a['name'])}" for a in abs_))
        else:
            text = f"<b>{text}</b>"
        analysis = QLabel(text)
        analysis.setWordWrap(True)
        lay.addWidget(analysis)

        printed = " · odštampano" if order.get("printed_at") else ""
        lay.addWidget(QLabel(f"Naručeno: {L.fmt_dt(order.get('ordered_at'))}{printed}"))
        if state != "ordered":
            lay.addWidget(QLabel(f"Preuzeo: {esc(order.get('taken_name') or '?')}, {L.fmt_dt(order.get('taken_at'))}"))
        if state == "working":
            eta = L.eta_text(order)
            e = QLabel(f"Predviđeno: {esc(eta)}" if eta else "Predviđeno vreme nije upisano")
            e.setObjectName("labEta")
            e.setProperty("missing", not eta)
            lay.addWidget(e)
        elif state == "done":
            lay.addWidget(QLabel(f"<b>Završio i predao:</b> {esc(order.get('done_name') or '?')}, "
                                 f"{L.fmt_dt(order.get('done_at'))}"))
        elif state == "impossible":
            w = QLabel(f"<b>Nije moguće:</b> {esc(order.get('reason') or '')} "
                       f"({esc(order.get('closed_name') or '?')}, {L.fmt_dt(order.get('closed_at'))})")
            w.setWordWrap(True)
            lay.addWidget(w)

        self.buttons: dict[str, QPushButton | QToolButton] = {}
        if state in ("ordered", "working"):
            brow = QHBoxLayout()
            brow.setContentsMargins(0, 4, 0, 0)

            def button(key, text, slot, tip=""):
                b = QPushButton(text)
                b.setToolTip(tip)
                b.clicked.connect(lambda _=False: slot(order["id"], order))     # the order as this card shows it
                b.setEnabled(board.can_act)
                self.buttons[key] = b
                brow.addWidget(b)
                return b
            if state == "ordered":
                button("take", "Preuzmi", board.take, "Kartica prelazi u „U radu” sa vašim imenom i vremenom")
                brow.addStretch(1)
            else:
                button("finish", "Završeno i predato", board.finish,
                       "Kartica prelazi u završene sa vašim imenom i vremenom predaje patologu")
                button("eta", "Predviđeno vreme…", board.edit_eta, "Kada se očekuje završetak – patolog to vidi")
                brow.addStretch(1)
                more = QToolButton(text="Još ▾")
                menu = QMenu(more)
                menu.addAction("Vrati u naručene", lambda: board.give_back(order["id"], order))
                menu.addAction("Nije moguće…", lambda: board.impossible(order["id"], order))
                more.setMenu(menu)
                more.setPopupMode(QToolButton.InstantPopup)
                more.setEnabled(board.can_act)
                self.buttons["more"] = more
                brow.addWidget(more)
            lay.addLayout(brow)

    def set_can_act(self, on: bool) -> None:
        for b in self.buttons.values():
            b.setEnabled(on)


class Column(QWidget):
    def __init__(self, key: str, title: str, empty: str):
        super().__init__()
        self.key, self.title, self.empty = key, title, empty
        self.cards: list[OrderCard] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 0, 4, 0)
        self.head = QLabel(title)
        self.head.setObjectName("labColumn")
        lay.addWidget(self.head)
        self.extra = QHBoxLayout()               # the filter of the finished column
        lay.addLayout(self.extra)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setFrameShape(QFrame.StyledPanel)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        lay.addWidget(self.area, 1)
        inner = QWidget()
        self.lay = QVBoxLayout(inner)            # the cards, then the note, then the stretch
        self.lay.setContentsMargins(6, 6, 6, 6)
        self.lay.setSpacing(8)
        self.note = QLabel(empty)                # „no cards”, or „not all the cards are shown”
        self.note.setObjectName("labEmpty")
        self.note.setWordWrap(True)
        self.lay.addWidget(self.note)
        self.lay.addStretch(1)
        self.area.setWidget(inner)
        self._scope = None                       # the board's scope the cards were made for

    def set_orders(self, orders: list[dict], board, suffix: str = "", total: int | None = None,
                   empty: str | None = None, more: str = "") -> None:
        """Shows these orders. A card whose order did not change stays as it is: on a busy day a column holds
        hundreds of cards, and every change anywhere in the register would otherwise build them all again.
        total: how many there are when not all are shown; more: the note that says so."""
        old = {c.order["id"]: c for c in self.cards} if board.scope == self._scope else {}
        gone = [] if old else list(self.cards)   # another scope: the laboratory's tag on the cards changes
        self._scope = board.scope
        cards, fresh = [], False
        for o in orders:
            c = old.pop(o["id"], None)
            if c is not None and c.order != o:
                gone.append(c)
                c = None
            if c is None:
                c, fresh = OrderCard(o, board), True
            else:
                c.set_can_act(board.can_act)
            cards.append(c)
        gone += old.values()
        if fresh or gone or [c.order["id"] for c in cards] != [c.order["id"] for c in self.cards]:
            for c in self.cards:
                self.lay.removeWidget(c)
            for c in gone:
                c.setParent(None)
                c.deleteLater()
            for i, c in enumerate(cards):
                self.lay.insertWidget(i, c)
        self.cards = cards
        self.note.setText(more if orders else (empty or self.empty))
        self.note.setVisible(not orders or bool(more))
        self.head.setText(f"{self.title}{suffix} ({len(orders) if total is None else total})")


class EtaDialog(QDialog):
    """Predicted end. Immunohistochemistry: in which round (tura) of which day; everything else: today or
    tomorrow, with the time beside it."""

    def __init__(self, order: dict, last: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Predviđeno vreme završetka")
        self.order, self.result_values = order, None
        today = date.today()
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"<b>{esc(order['case_number'])}</b> · {esc(L.analysis_text(order, antibodies=False))}"
                             + (f" · kalup {esc(order['block'])}" if order.get("block") else "")))
        self.ihc = order["kind"] == "antibodies"
        if self.ihc:
            form = QFormLayout()
            self.round = QComboBox()
            self.round.setEditable(True)
            self.round.addItems(["1", "2", "3", "4"])
            self.round.setCurrentText(order.get("eta_round") or last.get("round") or "1")
            day = order.get("eta_date") or last.get("day") or ""
            if not day or day < today.isoformat():
                day = today.isoformat()
            self.day = QDateEdit(QDate.fromString(day, Qt.ISODate))
            self.day.setCalendarPopup(True)
            self.day.setDisplayFormat("dd.MM.yyyy.")
            self.day.setMinimumDate(QDate.fromString(today.isoformat(), Qt.ISODate))
            form.addRow("Tura:", self.round)
            form.addRow("Datum:", self.day)
            lay.addLayout(form)
        else:
            tomorrow = (today + timedelta(days=1)).isoformat()
            nxt = (datetime.now() + timedelta(hours=1)).replace(minute=0)
            t_today = QTime(nxt.hour, 0) if nxt.date() == today else QTime(23, 59)
            t_tomorrow = QTime.fromString(last.get("time_tomorrow") or "09:00", "HH:mm")
            is_tomorrow = order.get("eta_date") == tomorrow
            if order.get("eta_time"):
                saved = QTime.fromString(order["eta_time"], "HH:mm")
                if is_tomorrow:
                    t_tomorrow = saved
                elif order.get("eta_date") == today.isoformat():
                    t_today = saved
            self.r_today, self.r_tomorrow = QRadioButton("Danas u"), QRadioButton("Sutra u")
            self.t_today, self.t_tomorrow = QTimeEdit(t_today), QTimeEdit(t_tomorrow)
            for radio, edit in ((self.r_today, self.t_today), (self.r_tomorrow, self.t_tomorrow)):
                edit.setDisplayFormat("HH:mm")
                row = QHBoxLayout()
                row.addWidget(radio)
                row.addWidget(edit)
                row.addStretch(1)
                lay.addLayout(row)
                radio.toggled.connect(edit.setEnabled)
                edit.setEnabled(False)
            (self.r_tomorrow if is_tomorrow or (not order.get("eta_date") and last.get("tomorrow")) else
             self.r_today).setChecked(True)
        bb = QDialogButtonBox()
        ok = bb.addButton("Sačuvaj", QDialogButtonBox.AcceptRole)
        ok.setDefault(True)
        self.none_btn = bb.addButton("Bez predviđenog vremena", QDialogButtonBox.ResetRole)
        bb.addButton("Odustani", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        self.none_btn.clicked.connect(self._none)
        lay.addWidget(bb)

    def values(self) -> dict:
        if self.ihc:
            return {"round_": self.round.currentText().strip(), "day": self.day.date().toString(Qt.ISODate), "time": ""}
        tomorrow = self.r_tomorrow.isChecked()
        day = date.today() + timedelta(days=1 if tomorrow else 0)
        return {"round_": "", "day": day.isoformat(),
                "time": (self.t_tomorrow if tomorrow else self.t_today).time().toString("HH:mm")}

    def _ok(self):
        self.result_values = self.values()
        self.accept()

    def _none(self):
        self.result_values = {"round_": "", "day": "", "time": ""}
        self.accept()


class ServicesDialog(PlainDialog):
    """„Analize”: what the laboratories offer to the doctors; a laboratory adds analyses for itself."""

    def __init__(self, db, user, current_lab: str = "", parent=None):
        super().__init__(parent)
        self.db, self.user, self.current_lab = db, user, current_lab
        self.setWindowTitle("Analize koje laboratorije nude lekarima")
        self.resize(760, 420)
        lay = QVBoxLayout(self)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Analiza", "Laboratorija", "Lekar upisuje", "U ponudi"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for c in (1, 2, 3):
            self.table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._selection)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        add = QPushButton("Nova analiza…")
        add.clicked.connect(self.add)
        self.toggle_btn = QPushButton("Ukloni iz ponude")
        self.toggle_btn.clicked.connect(self.toggle)
        row.addWidget(add)
        row.addWidget(self.toggle_btn)
        row.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self._rows: list[dict] = []
        self.refresh()

    def refresh(self):
        ok, rows = guarded(self, self.windowTitle(), self.db.lab.services, active_only=False)
        if not ok:
            return
        self._rows = rows
        self.table.setRowCount(len(self._rows))
        for i, s in enumerate(self._rows):
            for j, v in enumerate((s["name"], L.LABS.get(s["lab"], s["lab"]), L.KINDS.get(s["kind"], s["kind"]),
                                   "da" if s["active"] else "ne")):
                it = QTableWidgetItem(v)
                if not s["active"]:
                    it.setForeground(Qt.gray)
                self.table.setItem(i, j, it)
        self._selection()

    def _selected(self) -> dict | None:
        r = self.table.currentRow()
        return self._rows[r] if 0 <= r < len(self._rows) else None

    def _selection(self):
        s = self._selected()
        mine = bool(s) and s["lab"] in L.user_labs(self.user)
        self.toggle_btn.setEnabled(mine)
        self.toggle_btn.setText("Vrati u ponudu" if s and not s["active"] else "Ukloni iz ponude")
        self.toggle_btn.setToolTip("" if mine or not s else "Ovu analizu radi druga laboratorija.")

    def add(self):
        d = NewServiceDialog(L.user_labs(self.user), self.current_lab, self)
        while d.exec():
            if guarded(self, self.windowTitle(), self.db.lab.add_service, d.name.text(), d.kind.currentData(),
                       d.lab.currentData(), user=self.user)[0]:
                break
        self.refresh()

    def toggle(self):
        s = self._selected()
        if not s:
            return
        guarded(self, self.windowTitle(), self.db.lab.set_service_active, s["id"], not s["active"], self.user)
        self.refresh()


class NewServiceDialog(QDialog):
    def __init__(self, labs: tuple, current: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Nova analiza")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit()
        self.name.setMinimumWidth(380)
        self.lab = QComboBox()
        for k in labs:
            self.lab.addItem(L.LABS[k], k)
        if current in labs:
            self.lab.setCurrentIndex(self.lab.findData(current))
        self.kind = QComboBox()
        self.kind.addItem("broj kalupa", "plain")
        self.kind.addItem("broj kalupa i broj nivoa", "levels")
        self.kind.addItem("broj slučaja čija se rezerva traži", "reserve")
        form.addRow("Naziv analize:", self.name)
        form.addRow("Radi je i dobija kartice:", self.lab)
        form.addRow("Lekar uz nju upisuje:", self.kind)
        lay.addLayout(form)
        hint = QLabel("Analiza se odmah pojavljuje u meniju „Dodatna obrada materijala” kod lekara, uz ime "
                      "laboratorije, i njene kartice vidi samo ta laboratorija. Analizu koju rade obe laboratorije "
                      "dodajte posebno za svaku. Ako u nazivu stoji „n nivoa” ili „nnnn/yy”, na kartici se "
                      "zamenjuje onim što lekar upiše.")
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        lay.addWidget(hint)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


class AntibodiesDialog(PlainDialog):
    """„Antitela”: the list the doctors choose from. New antibodies are added here, and an antibody whose
    reagents are used up is switched to „nije trenutno dostupno” – the doctors then see it greyed."""

    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle("Antitela")
        self.resize(720, 560)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.filter = QLineEdit(placeholderText="Traži antitelo…")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._fill)
        self.count = QLabel()
        top.addWidget(self.filter, 1)
        top.addWidget(self.count)
        lay.addLayout(top)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Antitelo", "Stanje"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.verticalHeader().hide()
        self.table.itemSelectionChanged.connect(self._selection)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.b_off = QPushButton("Nije trenutno dostupno")
        self.b_off.setToolTip("Reagensi su potrošeni: lekari antitelo vide sivo i ne mogu da ga naruče")
        self.b_off.clicked.connect(lambda: self._available(False))
        self.b_on = QPushButton("Dostupno")
        self.b_on.clicked.connect(lambda: self._available(True))
        row.addWidget(self.b_off)
        row.addWidget(self.b_on)
        row.addStretch(1)
        self.show_removed = QCheckBox("Prikaži uklonjena")
        self.show_removed.toggled.connect(self.refresh)
        row.addWidget(self.show_removed)
        lay.addLayout(row)
        row = QHBoxLayout()
        for text, slot, tip in (
                ("Novo antitelo…", self.add, "Upišite jedno antitelo"),
                ("Dodaj više…", self.add_many, "Upišite ili nalepite spisak, jedno antitelo u redu"),
                ("Uvezi iz fajla…", self.import_file, "Spisak iz tekstualnog fajla (.txt, .csv) ili iz Excela (.xlsx)")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            row.addWidget(b)
        self.b_rename = QPushButton("Preimenuj…")
        self.b_rename.clicked.connect(self.rename)
        self.b_remove = QPushButton("Ukloni sa spiska")
        self.b_remove.clicked.connect(self.remove)
        row.addWidget(self.b_rename)
        row.addWidget(self.b_remove)
        row.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self._all: list[dict] = []
        self.refresh()

    def refresh(self, *_):
        ok, rows = guarded(self, self.windowTitle(), self.db.lab.antibodies,
                           active_only=not self.show_removed.isChecked())
        if ok:
            self._all = rows
        self._fill()

    def _fill(self, *_):
        q = self.filter.text().strip().casefold()
        self._rows = [a for a in self._all if q in a["name"].casefold()]
        self.table.setRowCount(len(self._rows))
        for i, a in enumerate(self._rows):
            state = ("uklonjeno sa spiska" if not a["active"] else
                     "dostupno" if a["available"] else "nije trenutno dostupno")
            for j, v in enumerate((a["name"], state)):
                it = QTableWidgetItem(v)
                if not a["active"]:
                    it.setForeground(Qt.gray)
                elif not a["available"]:
                    it.setForeground(Qt.darkRed)
                self.table.setItem(i, j, it)
        on_list = [a for a in self._all if a["active"]]
        self.count.setText(f"Na spisku: {len(on_list)} · trenutno nedostupno: "
                           f"{sum(1 for a in on_list if not a['available'])}")
        self._selection()

    def _selected(self) -> list[dict]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self._rows[r] for r in rows if 0 <= r < len(self._rows)]

    def _selection(self):
        sel = self._selected()
        active = [a for a in sel if a["active"]]
        self.b_off.setEnabled(any(a["available"] for a in active))
        self.b_on.setEnabled(any(not a["available"] for a in active))
        self.b_rename.setEnabled(len(sel) == 1)
        self.b_remove.setEnabled(bool(sel))
        self.b_remove.setText("Vrati na spisak" if sel and not any(a["active"] for a in sel) else "Ukloni sa spiska")

    def _do(self, fn, *args) -> bool:
        return guarded(self, self.windowTitle(), fn, *args)[0]

    def _available(self, on: bool):
        for a in self._selected():
            if a["active"] and bool(a["available"]) != on and not self._do(self.db.lab.set_available, a["id"], on,
                                                                           self.user):
                break
        self.refresh()

    def add(self):
        name, ok = QInputDialog.getText(self, "Novo antitelo", "Naziv antitela:")
        if ok and name.strip():
            self._do(self.db.lab.add_antibody, name, self.user)
            self.refresh()

    def add_many(self):
        text, ok = QInputDialog.getMultiLineText(
            self, "Dodaj više antitela",
            "Nalepite ili upišite spisak – jedno antitelo u redu, ili sva u jednom redu razdvojena zarezima:")
        if not ok or not text.strip():
            return
        done, result = guarded(self, self.windowTitle(), self.db.lab.add_antibodies, text, self.user)
        if not done:
            return
        added, skipped = result
        self.refresh()

        def listed(title: str, names: list[str]) -> str:
            return f"\n{title} ({len(names)}): {', '.join(names[:30])}{' …' if len(names) > 30 else ''}" if names else ""
        long = [n for n in skipped if len(n) > L.MAX_NAME]
        QMessageBox.information(
            self, self.windowTitle(), f"Dodato: {len(added)}."
            + listed("Već na spisku", [n for n in skipped if len(n) <= L.MAX_NAME])
            + listed(f"Predugačak naziv (više od {L.MAX_NAME} znakova), nije dodato", [n[:40] + "…" for n in long]))

    def import_file(self, path: str | None = None):
        """The list from a text file or from Excel: shows what the file holds before anything is added."""
        if not path:
            path, _ = QFileDialog.getOpenFileName(
                self, "Uvezi spisak antitela", "",
                "Spisak antitela (*.txt *.csv *.tsv *.xlsx *.xlsm *.xls);;Svi fajlovi (*)")
        if not path:
            return
        done, tables = guarded(self, self.windowTitle(), L.read_tables, path)
        if not done:
            return
        try:
            d = ImportAntibodiesDialog(self.db, Path(path).name, tables, self)
        except storage.Errors:
            QMessageBox.information(self, self.windowTitle(), DB_AWAY)
            return
        if not d.exec():
            return
        done, result = guarded(self, self.windowTitle(), self.db.lab.add_antibody_names, d.names(), self.user)
        if not done:
            return
        added, skipped = result
        self.refresh()
        QMessageBox.information(self, self.windowTitle(), f"Dodato na spisak: {len(added)}." + (
            f"\nPreskočeno (već na spisku ili predugačak naziv): {len(skipped)}." if skipped else ""))

    def rename(self):
        sel = self._selected()
        if len(sel) != 1:
            return
        name, ok = QInputDialog.getText(self, "Preimenuj antitelo", "Naziv antitela:", text=sel[0]["name"])
        if ok and name.strip() and name.strip() != sel[0]["name"]:
            self._do(self.db.lab.rename_antibody, sel[0]["id"], name, self.user)
            self.refresh()

    def remove(self):
        sel = self._selected()
        if not sel:
            return
        back = not any(a["active"] for a in sel)
        if not back and QMessageBox.question(
                self, self.windowTitle(),
                f"Ukloniti sa spiska: {', '.join(a['name'] for a in sel[:20])}{' …' if len(sel) > 20 else ''}?\n"
                "Lekari ih više neće videti. Stare narudžbenice ostaju kakve jesu. Za potrošene reagense koristite "
                "„Nije trenutno dostupno”.") != QMessageBox.Yes:
            return
        for a in sel:
            if bool(a["active"]) != back and not self._do(self.db.lab.set_antibody_active, a["id"], back, self.user):
                break
        self.refresh()


class ImportAntibodiesDialog(PlainDialog):
    """The preview of an import: which sheet and column of the file hold the names, how many rows at the top are
    titles, and what adding the names would do. Nothing is added before the user sees the list."""
    STATES = {"new": "novo", "listed": "već na spisku", "removed": "vraća se na spisak",
              "long": "predugačak naziv – preskače se"}
    ALL = -1                                     # „svi listovi”

    def __init__(self, db, file_name: str, tables: list, parent=None):
        super().__init__(parent)
        if tables and isinstance(tables[0], list):          # the rows of a single list
            tables = [{"name": "", "rows": tables}]
        self.db, self.tables = db, tables
        self._names: list[tuple[str, str]] = []
        self.setWindowTitle("Uvoz spiska antitela")
        self.resize(580, 640)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Fajl: <b>{esc(file_name)}</b>"))
        form = QFormLayout()
        self.sheet = QComboBox()
        for i, t in enumerate(tables):
            count = len(L.names_from(t["rows"], *L.guess_import(t["rows"])))
            self.sheet.addItem(f"{t['name'] or 'spisak'} ({count})", i)
        if len(tables) > 1:
            self.sheet.addItem("svi listovi", self.ALL)
        self.sheet.setCurrentIndex(L.best_table(tables))
        self.column = QComboBox()
        self.skip = QSpinBox()
        self.skip.setRange(0, 50)
        self.skip.setToolTip("Naslov spiska i naslovi kolona stoje iznad naziva i ne uvoze se")
        self.commas = QCheckBox("U jednom polju je više naziva razdvojenih zarezima")
        self.column_label, self.skip_label = QLabel("Nazivi antitela su u:"), QLabel("Naslovnih redova na vrhu:")
        if len(tables) > 1:
            form.addRow("List u fajlu:", self.sheet)
        form.addRow(self.column_label, self.column)
        form.addRow(self.skip_label, self.skip)
        form.addRow("", self.commas)
        lay.addLayout(form)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setObjectName("hint")
        lay.addWidget(self.hint)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Antitelo", "Šta će biti"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.verticalHeader().hide()
        lay.addWidget(self.table, 1)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        bb = QDialogButtonBox()
        self.ok = bb.addButton("Dodaj", QDialogButtonBox.AcceptRole)
        bb.addButton("Odustani", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.sheet.currentIndexChanged.connect(self._sheet_changed)
        self.column.currentIndexChanged.connect(self._fill)
        self.skip.valueChanged.connect(self._fill)
        self.commas.toggled.connect(self._fill)
        self._sheet_changed()

    def _rows(self) -> list | None:
        """The rows of the chosen sheet; None when all the sheets are imported."""
        i = self.sheet.currentData()
        return None if i == self.ALL else self.tables[i if i is not None else 0]["rows"]

    def _sheet_changed(self, *_):
        """Another sheet: its columns, and the title rows as they look in it."""
        rows = self._rows()
        for w in (self.column, self.skip):
            w.blockSignals(True)
        self.column.clear()
        cols = L.text_columns(rows) if rows is not None else []
        column, skip = L.guess_import(rows) if rows is not None else (None, 0)
        for c in cols:
            self.column.addItem(f"kolona {c['letter']} – {c['first'][:30]} ({c['count']})", c["index"])
        if len(cols) > 1:
            self.column.addItem("sve kolone", None)
        self.column.setCurrentIndex(max(0, self.column.findData(column)))
        self.skip.setValue(skip)
        for w in (self.column, self.skip):
            w.blockSignals(False)
        for w in (self.column_label, self.column):
            w.setVisible(len(cols) > 1)
        for w in (self.skip_label, self.skip):
            w.setVisible(rows is not None and len(rows) > 1)
        parts = []
        if len(self.tables) > 1:
            parts.append("Fajl ima više listova. Uvozi se izabrani list, ili svi ako izaberete „svi listovi” – tada "
                         "se kolona sa nazivima i naslovni redovi određuju sami, za svaki list posebno.")
        if len(cols) > 1:
            parts.append("List ima više kolona sa tekstom. Izaberite kolonu u kojoj su nazivi antitela, ili „sve "
                         "kolone” ako su nazivi raspoređeni po celoj tabeli.")
        self.hint.setText(" ".join(parts))
        self.hint.setVisible(bool(parts))
        self._fill()

    def _read(self) -> list[str]:
        rows = self._rows()
        commas = self.commas.isChecked()
        if rows is not None:
            return L.names_from(rows, self.column.currentData(), self.skip.value(), commas)
        return [n for t in self.tables for n in L.names_from(t["rows"], *L.guess_import(t["rows"]), commas)]

    def names(self) -> list[str]:
        """The names the user agreed to add – the ones the preview shows as new or returning."""
        return [n for n, state in self._names if state in ("new", "removed")]

    def _fill(self, *_):
        found = self._read()
        self.commas.setVisible(self.commas.isChecked() or any("," in n for n in found))
        checked = self._names = self.db.lab.check_antibody_names(found)
        self.table.setRowCount(len(checked))
        for i, (name, state) in enumerate(checked):
            for j, v in enumerate((name, self.STATES[state])):
                it = QTableWidgetItem(v)
                if state not in ("new", "removed"):
                    it.setForeground(Qt.gray)
                self.table.setItem(i, j, it)
        count = {k: sum(1 for _n, s in checked if s == k) for k in self.STATES}
        add = count["new"] + count["removed"]
        self.summary.setText(
            f"U fajlu: {len(checked)} · novih: {count['new']}"
            + (f" · vraća se na spisak: {count['removed']}" if count["removed"] else "")
            + f" · već na spisku: {count['listed']}"
            + (f" · predugačkih: {count['long']}" if count["long"] else ""))
        self.ok.setText(f"Dodaj {add} na spisak" if add else "Nema šta da se doda")
        self.ok.setEnabled(bool(add))


class LabWindow(QMainWindow):
    """The board. standalone=True: the program was opened by a laboratory technician (the only window);
    False: the administrator opened the board from the reporting window."""

    def __init__(self, db, user: User | None, standalone: bool = True, parent=None, backups=None):
        super().__init__(parent)
        self.db, self.user, self.standalone, self.backups = db, user, standalone, backups
        self.locked = False
        self.last_activity = datetime.now()
        self._stamp = None
        self._last_eta: dict = {}
        self.scope = "both"
        self.setStyleSheet(STYLE)
        self.resize(1400, 860)
        self._build()
        self._set_user(user)
        self._timer = QTimer(self, interval=REFRESH_MS)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        if standalone and user is not None:
            self._activity = _Activity(self)
            QApplication.instance().installEventFilter(self._activity)
            self._idle = QTimer(self, interval=30_000)
            self._idle.timeout.connect(self._check_idle)
            self._idle.start()

    # ------------------------------------------------------------------ UI
    @property
    def can_act(self) -> bool:
        return not self.locked

    def _build(self):
        tb = QToolBar("Laboratorija")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.addToolBar(tb)
        self.lab_label = QLabel()
        self.lab_label.setContentsMargins(6, 0, 6, 0)
        tb.addWidget(self.lab_label)
        self.scope_box = QComboBox()
        self.scope_box.activated.connect(self._scope_picked)
        self.a_scope = tb.addWidget(self.scope_box)
        tb.addSeparator()

        def act(text, slot, shortcut=None, tip=""):
            a = QAction(text, self)
            a.triggered.connect(slot)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            a.setToolTip(tip or text)
            tb.addAction(a)
            return a
        self.a_services = act("Analize…", self.show_services, tip="Analize koje laboratorija nudi lekarima")
        self.a_antibodies = act("Antitela…", self.show_antibodies,
                                tip="Spisak antitela: nova antitela, dostupno / nije trenutno dostupno")
        self.a_refresh = act("Osveži", lambda: self.reload(force=True), "F5")
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)
        self.user_btn = QToolButton()
        self.user_btn.setPopupMode(QToolButton.InstantPopup)
        umenu = QMenu(self)
        umenu.addAction("Promeni korisnika…", self.sign_in)
        self.a_password = umenu.addAction("Promeni lozinku…", self.change_password)
        umenu.addAction("Zaključaj (Ctrl+L)", self.lock, QKeySequence("Ctrl+L"))
        umenu.addSeparator()
        umenu.addAction(f"Sinoptik {__version__}").setEnabled(False)
        self.user_btn.setMenu(umenu)
        self.a_user = tb.addWidget(self.user_btn)
        self.a_user.setVisible(self.standalone and self.user is not None)

        central = QWidget()
        outer = QVBoxLayout(central)
        outer.setContentsMargins(4, 4, 4, 4)
        self.banner = QLabel(LOCKED)
        self.banner.setObjectName("banner")
        self.banner.setProperty("warn", True)
        self.banner.setWordWrap(True)
        self.signin_btn = QPushButton("Prijava")
        self.signin_btn.clicked.connect(self.sign_in)
        brow = QHBoxLayout()
        brow.setContentsMargins(0, 0, 0, 0)
        brow.addWidget(self.banner, 1)
        brow.addWidget(self.signin_btn)
        self.banner_box = QWidget()
        self.banner_box.setLayout(brow)
        self.banner_box.hide()
        outer.addWidget(self.banner_box)
        cols = QHBoxLayout()
        cols.setSpacing(4)
        self.columns: dict[str, Column] = {}
        for key, title, empty in COLUMNS:
            c = Column(key, title, empty)
            self.columns[key] = c
            cols.addWidget(c, 1)                  # three equal thirds
        outer.addLayout(cols, 1)
        self.setCentralWidget(central)

        # the finished column: today's cards; older ones by day or by PH number
        done = self.columns["done"]
        self.done_day = QDateEdit(QDate.currentDate())
        self.done_day.setCalendarPopup(True)
        self.done_day.setDisplayFormat("dd.MM.yyyy.")
        self.done_day.setToolTip("Dan za koji se prikazuju završene kartice")
        self.done_day.dateChanged.connect(lambda _d: self.reload(force=True))
        self.done_today = QPushButton("Danas")
        self.done_today.clicked.connect(lambda: self.done_day.setDate(QDate.currentDate()))
        self.done_number = QLineEdit(placeholderText="ili PH broj / ID pacijenta")
        self.done_number.setClearButtonEnabled(True)
        self.done_number.setToolTip("Završene kartice jednog slučaja (PH broj, npr. 1234/26) ili jednog pacijenta "
                                    "(ID pacijenta), bez obzira na dan")
        self._number_timer = QTimer(self, singleShot=True, interval=350)
        self._number_timer.timeout.connect(lambda: self.reload(force=True))
        self.done_number.textChanged.connect(lambda _t: self._number_timer.start())
        done.extra.addWidget(self.done_day)
        done.extra.addWidget(self.done_today)
        done.extra.addWidget(self.done_number, 1)
        self._shown_today = date.today()

    def _set_user(self, user: User | None):
        """Whoever works at the board now: his laboratory, his name on what he takes over and finishes."""
        self.user = user
        labs = L.user_labs(user)
        self.scope_box.blockSignals(True)
        self.scope_box.clear()
        for k in labs:
            self.scope_box.addItem(L.LABS[k], k)
        if len(labs) > 1:
            self.scope_box.addItem("Obe laboratorije", "both")
        if len(labs) > 1 and self.scope not in labs:
            self.scope = "both"
        elif len(labs) == 1:
            self.scope = labs[0]
        self.scope_box.setCurrentIndex(max(0, self.scope_box.findData(self.scope)))
        self.scope_box.blockSignals(False)
        self.a_scope.setVisible(len(labs) > 1)
        self.lab_label.setText("Laboratorija:" if len(labs) > 1 else
                               f"<b>{L.LABS[labs[0]] if labs else 'Laboratorija'}</b>")
        catalog = user is None or user.can("lab_catalog")
        self.a_services.setVisible(catalog)
        self.a_antibodies.setVisible(catalog and "imuno" in labs)
        if user is not None:
            self.user_btn.setText(f"{user.display} · {user.level_label} ▾")
        self.locked = False
        self.banner_box.hide()
        self.last_activity = datetime.now()
        self._title()
        self.reload(force=True)

    def _title(self):
        self.setWindowTitle("Sinoptik – Laboratorija"
                            + (f" ({L.LABS[self.scope]})" if self.scope in L.LABS else ""))

    def _scope_picked(self, _i=None):
        self.scope = self.scope_box.currentData() or "both"
        self._title()
        self.reload(force=True)

    # ------------------------------------------------------------------ the board
    def _tick(self):
        self._check_account()
        self.reload()

    def showEvent(self, e):
        super().showEvent(e)
        if not self._timer.isActive():            # the administrator closed the board and opened it again
            self._timer.start()

    def reload(self, force: bool = False):
        """Reads the three columns again – only when something changed in the register (or the day did)."""
        if not force and QApplication.activeModalWidget() is not None:
            return                                    # a dialog of this board is open: do not move the cards under it
        try:
            today = date.today()
            if today != self._shown_today:            # midnight: the finished column moves on to the new day
                if self.done_day.date().toString(Qt.ISODate) == self._shown_today.isoformat():
                    self.done_day.blockSignals(True)
                    self.done_day.setDate(QDate.currentDate())
                    self.done_day.blockSignals(False)
                self._shown_today = today
                force = True
            number = self.done_number.text().strip()
            day = self.done_day.date().toString(Qt.ISODate)
            stamp = (self.db.lab.stamp(), self.scope, day, number, self.locked)
            if not force and stamp == self._stamp:
                return
            data = self.db.lab.board(self.scope, done_day=day, done_number=number)
            self._stamp = stamp
        except Exception as e:  # noqa: BLE001 - the share is away for a moment: try again at the next tick
            self.statusBar().showMessage(f"Baza trenutno nije dostupna: {e}", REFRESH_MS)
            try:
                self.db.reconnect()
            except Exception:  # noqa: BLE001
                pass
            return
        self.done_day.setEnabled(not number)
        self.done_today.setEnabled(not number and day != today.isoformat())
        for key, col in self.columns.items():
            shown, total = len(data[key]), data["total"][key]
            suffix, empty, more = "", None, ""
            if key == "done":
                suffix = f" – {number}" if number else "" if day == today.isoformat() else \
                    f" – {self.done_day.date().toString('dd.MM.yyyy.')}"
                if number:
                    empty = f"Nema završenih kartica za „{number}”."
                if total > shown:
                    more = (f"Prikazano je poslednjih {shown} od {total} završenih kartica. Ostale nađite po PH "
                            "broju ili po ID-u pacijenta.")
            elif total > shown:
                more = (f"Prikazano je najstarijih {shown} od {total} kartica. Ostale dolaze na tablu kako se ove "
                        "obrađuju.")
            col.set_orders(data[key], self, suffix, total=total, empty=empty, more=more)
        self.statusBar().showMessage(f"Osveženo u {datetime.now():%H:%M:%S}")

    def _db_away(self):
        """Another computer is writing, or the share dropped for a moment: nothing was changed."""
        try:
            self.db.reconnect()
        except Exception:  # noqa: BLE001 - still away; the next reload tries again
            pass
        QMessageBox.information(self, "Laboratorija", DB_AWAY)

    def _run(self, fn, *args, **kw):
        """A change of an order: tells the user when someone else was faster, and shows the new state."""
        if not self.can_act:                          # the board locked itself while a question was open
            QMessageBox.information(self, "Laboratorija", "Tabla je zaključana, pa izmena nije sačuvana. "
                                                          "Prijavite se i ponovite.")
            return None
        try:
            return fn(*args, **kw) or True
        except L.LabError as e:
            QMessageBox.information(self, "Laboratorija", str(e))
            return None
        except storage.Errors:
            self._db_away()
            return None
        finally:
            self.reload(force=True)

    # A card passes the order as it shows it (seen): what was taken over by a colleague meanwhile is not changed
    # from an out-of-date card – the technician gets the new state instead.
    def take(self, order_id: int, seen: dict | None = None):
        if not self.can_act:
            return
        if self._run(self.db.lab.take, order_id, self.user):
            self.edit_eta(order_id)

    def edit_eta(self, order_id: int, seen: dict | None = None):
        if not self.can_act:
            return
        try:
            o = self.db.lab.get(order_id)
        except storage.Errors:
            self._db_away()
            return
        held = lambda x: (x.get("taken_by"), x.get("taken_at"))      # noqa: E731
        if o is None or o["status"] != "working" or (seen is not None and held(seen) != held(o)):
            self.reload(force=True)                    # the card on the screen was out of date
            if o is not None and o["status"] == "working":
                QMessageBox.information(self, "Laboratorija", "Kartica je u međuvremenu promenjena – sada je: "
                                                              f"{L.state_text(o)}.")
            return
        d = EtaDialog(o, self._last_eta, self)
        if not d.exec() or d.result_values is None:
            return
        v = d.result_values
        if self._run(self.db.lab.set_eta, order_id, self.user, seen=o, **v) and v["day"]:
            if o["kind"] == "antibodies":                   # the next card of the same round: one Enter
                self._last_eta.update(round=v["round_"], day=v["day"])
            else:
                tomorrow = v["day"] != date.today().isoformat()
                self._last_eta["tomorrow"] = tomorrow
                if tomorrow:
                    self._last_eta["time_tomorrow"] = v["time"]

    def finish(self, order_id: int, seen: dict | None = None):
        self._run(self.db.lab.finish, order_id, self.user, seen=seen)

    def give_back(self, order_id: int, seen: dict | None = None):
        self._run(self.db.lab.give_back, order_id, self.user, seen=seen)

    def impossible(self, order_id: int, seen: dict | None = None):
        if not self.can_act:
            return
        reason, ok = QInputDialog.getText(self, "Nije moguće",
                                          "Razlog (patolog ga vidi na slučaju), npr. u kalupu više nema tkiva:")
        if ok:
            self._run(self.db.lab.impossible, order_id, self.user, reason, seen=seen)

    def show_services(self):
        if self.can_act:
            ServicesDialog(self.db, self.user, self.scope, self).exec()
            self.reload(force=True)

    def show_antibodies(self):
        if self.can_act:
            AntibodiesDialog(self.db, self.user, self).exec()

    # ------------------------------------------------------------------ who is at the board
    def _check_idle(self):
        if not self.locked and (datetime.now() - self.last_activity).total_seconds() > AUTO_LOCK_MINUTES * 60:
            self.lock()

    def _check_account(self):
        """The account the board works under, as it is now: the administrator may have switched it off or moved
        the technician to the other laboratory while the board is open."""
        if not self.standalone or self.user is None or self.locked:
            return
        try:
            now = self.db.users.by_id(self.user.id)
        except Exception:  # noqa: BLE001 - the share is away for a moment; reload() says so
            return
        if now is None or not now.active or (now.role, now.lab) != (self.user.role, self.user.lab):
            self.lock("Nalog pod kojim je tabla otvorena je isključen ili izmenjen. Za rad se prijavite ponovo.")
        elif now.display != self.user.display:       # only the name was corrected
            self._set_user(now)

    def _owns(self, widget) -> bool:
        while widget is not None:
            if widget is self:
                return True
            widget = widget.parentWidget()
        return False

    def lock(self, reason: str = ""):
        """The board stays readable and keeps reloading; its buttons wait for a sign-in. A dialog of the board
        that was left open closes without saving – it would work on under the name of whoever left it."""
        if self.locked or not self.standalone or self.user is None:
            return
        self.locked = True
        self.banner.setText(reason or LOCKED)
        self.banner_box.show()
        for _ in range(6):                           # e.g. the import preview over „Antitela” over the board
            d = QApplication.activeModalWidget()
            if not isinstance(d, QDialog) or not self._owns(d):
                break
            d.reject()
        self.reload(force=True)

    def sign_in(self):
        """Unlocks the board, or hands it to the next technician under his own name."""
        d = LoginDialog(self.db.users, self, "Laboratorija – prijava")
        if not d.exec():
            return
        user = d.user
        if user.must_change:
            if not ChangePasswordDialog(self.db.users, user, self, forced=True).exec():
                return
            user = self.db.users.by_id(user.id)
        if not user.can("lab_work") or not L.user_labs(user):
            QMessageBox.information(self, "Laboratorija",
                                    "Ovaj nalog radi u okruženju Izveštavanje. Za rad sa nalazima zatvorite program "
                                    "i prijavite se ponovo.")
            return
        self._set_user(user)

    def change_password(self):
        if self.user is not None and self.can_act and ChangePasswordDialog(self.db.users, self.user, self).exec():
            self.statusBar().showMessage("Lozinka je promenjena.", 4000)

    def closeEvent(self, e):
        self._timer.stop()
        if getattr(self, "_activity", None) is not None:
            QApplication.instance().removeEventFilter(self._activity)
        b = self.backups                             # the board is the whole program here: the copy on exit, as
        if self.standalone and b is not None and b.active and b.folder and b.needed():   # the reporting window does
            try:
                b.run("auto")
            except Exception:  # noqa: BLE001 - the copy is retried at the next exit; closing must not fail
                pass
        e.accept()
