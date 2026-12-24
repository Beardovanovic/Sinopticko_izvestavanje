"""Neusaglašenosti in the windows (L5; the rules are in sinoptik/nonconformance.py).

- „Neusaglašenost…”: the quick entry where the work happens – a card of the laboratory board (the right click; a
  card „Nije moguće” also gets „Upiši kao neusaglašenost…”), the technician's grossing window and the
  reception of outside material, prefilled with what they show. The dialog has a button per kind that saves at once:
  two clicks for the common kinds. It never blocks any work.
- „Neusaglašenosti…” (board toolbar; Laboratorija ▾ of the Administrator): the list with filters, open records
  first, the record with its cause and corrective action, statistics per kind, per place and per month, Excel.
  The Administrator's board button shows the number of open records.
- open_entry(parent, db, user, **prefill) is the one call other parts use (e.g. a failed stain run control).
No colours here.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QDate, Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
                               QMenu, QMessageBox, QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem,
                               QTabWidget, QVBoxLayout, QWidget)

from .. import nonconformance as N
from .. import storage
from ..auth import ui_visible
from .. import xlsx_out
from . import theme
from . import dbguard

DB_AWAY = "Baza trenutno nije dostupna, pa izmena nije sačuvana. Pokušajte ponovo za nekoliko trenutaka."
ENTRY_TIP = ("Upišite neusaglašenost (grešku u procesu rada): vrsta, mesto i šta je odmah urađeno. Ne zaustavlja "
             "rad – uzrok i korektivna mera mogu i kasnije.")
LIST_TIP = "Spisak neusaglašenosti (grešaka u procesu rada laboratorije), uzrok i korektivna mera, statistika i Excel"
LIVE_MS = 15_000


def _do(parent, fn, *args, **kw) -> tuple[bool, object]:
    """Runs a change: (True, result), or (False, None) after the user was told why not."""
    try:
        return True, fn(*args, **kw)
    except N.NcError as e:
        QMessageBox.warning(parent, N.TITLE, str(e))
    except storage.Errors:
        QMessageBox.information(parent, N.TITLE, DB_AWAY)
    return False, None


class _Plain(QDialog):
    """Enter in a text field never presses a button (a kind button would save the record)."""

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            e.accept()
            return
        super().keyPressEvent(e)


def _places_combo(selected: str | None = None, with_all: str | None = None, keys=None) -> QComboBox:
    box = QComboBox()
    if with_all:
        box.addItem(with_all, None)
    for key in keys if keys is not None else N.PLACES:
        box.addItem(N.PLACES[key], key)
    if selected is not None:
        box.setCurrentIndex(max(0, box.findData(selected)))
    return box


def _short(text: str | None, n: int = 80) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[:n - 1] + "…"


# ---------------------------------------------------------------- the quick entry
class EntryDialog(_Plain):
    """Prefilled fields, then one button per kind: a click saves the record (status open)."""

    def __init__(self, db, user, parent=None, place: str | None = None, case_number: str = "", block: str = "",
                 slide: str = "", description: str = "", immediate_action: str = "", order_id: int | None = None,
                 source: str = "general", kind_id: int | None = None, head: str = ""):
        super().__init__(parent)
        self.db, self.user = db, user
        self.order_id, self.source = order_id, source
        self.saved_id: int | None = None
        self.setWindowTitle(N.ONE)
        lay = QVBoxLayout(self)
        intro = QLabel(head or "Greška u procesu rada. Polja su popunjena iz onoga na čemu radite – proverite ih, "
                               "pa kliknite vrstu neusaglašenosti: upis je odmah sačuvan.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        form = QFormLayout()
        self.place = _places_combo(place or self._own_place())
        form.addRow("Gde se desilo:", self.place)
        self.number = QLineEdit(case_number or "")
        self.number.setPlaceholderText("npr. 1234/26 (ako se odnosi na slučaj)")
        self.number.setMaxLength(N.MAX_NUMBER)
        form.addRow("PH broj:", self.number)
        marks = QHBoxLayout()
        self.block = QLineEdit(block or "")
        self.block.setMaxLength(N.MAX_MARK)
        self.block.setPlaceholderText("npr. A2")
        self.slide = QLineEdit(slide or "")
        self.slide.setMaxLength(N.MAX_MARK)
        self.slide.setPlaceholderText("npr. 3")
        marks.addWidget(self.block)
        marks.addWidget(QLabel("Pločica:"))
        marks.addWidget(self.slide)
        form.addRow("Blok:", marks)
        self.description = QPlainTextEdit(description or "")
        self.description.setPlaceholderText("Kratak opis (obavezan za vrste označene *)")
        self.description.setMaximumHeight(70)
        self.description.setTabChangesFocus(True)
        form.addRow("Opis:", self.description)
        self.action = QLineEdit(immediate_action or "")
        self.action.setPlaceholderText("npr. presečeno ponovo, uzorak vraćen, obavešten patolog")
        self.action.setMaxLength(N.MAX_TEXT)
        form.addRow("Preduzeto odmah:", self.action)
        lay.addLayout(form)
        note = QLabel("Bez imena pacijenta i matičnog broja – samo PH broj, blok i pločica.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addWidget(QLabel("<b>Vrsta – klik upisuje:</b>"))
        grid = QGridLayout()
        self.kind_buttons: dict[int, QPushButton] = {}
        try:
            kinds = N.kinds(db.conn)
        except storage.Errors:
            kinds = []
        for i, k in enumerate(kinds):
            b = QPushButton(k["name"] + (" *" if k["reason_required"] else ""))
            b.setAutoDefault(False)
            b.setToolTip("Upisuje neusaglašenost ove vrste" + (" (potreban kratak opis)" if k["reason_required"]
                                                                else ""))
            b.clicked.connect(lambda _=False, kid=k["id"]: self.save_as(kid))
            if k["id"] == kind_id:
                b.setDefault(True)
                b.setFocus()
            self.kind_buttons[k["id"]] = b
            grid.addWidget(b, i // 2, i % 2)
        lay.addLayout(grid)
        bb = QDialogButtonBox(QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Cancel).setText("Odustani")
        bb.button(QDialogButtonBox.Cancel).setAutoDefault(False)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.setMinimumWidth(560)

    def _own_place(self) -> str:
        """The technician's own bench (the first of them); the Administrator: Drugo until he picks."""
        from ..lab import user_labs
        labs = user_labs(self.user) if self.user is not None and not N.is_admin(self.user) else ()
        return labs[0] if labs else "other"

    def ask_reason(self, kind_name: str) -> str | None:
        text, ok = QInputDialog.getText(self, N.ONE, f"„{kind_name}”: upišite razlog (kratak opis):")
        return text if ok else None

    @dbguard.guard(N.ONE)
    def save_as(self, kind_id: int) -> int | None:
        description = self.description.toPlainText()
        k = N.kind(self.db.conn, kind_id)
        if k is not None and k["reason_required"] and not description.strip():
            reason = self.ask_reason(k["name"])
            if not reason or not reason.strip():
                return None
            self.description.setPlainText(reason)
            description = reason
        ok, nc_id = _do(self, N.record, self.db.conn, self.user, kind_id, self.place.currentData(),
                        self.number.text(), self.block.text(), self.slide.text(), description, self.action.text(),
                        order_id=self.order_id, source=self.source)
        if ok:
            self.saved_id = nc_id
            self.accept()
        return nc_id if ok else None


def open_entry(parent, db, user, **prefill) -> int | None:
    """The quick entry, prefilled (place, case_number, block, slide, description, immediate_action, order_id, source,
    kind_id, head). Returns the id of the saved record, None when nothing was saved."""
    if not N.may_record(user):
        QMessageBox.information(parent, N.ONE, "Neusaglašenost upisuju laboratorija i administrator.")
        return None
    d = EntryDialog(db, user, parent, **prefill)
    if d.exec() and d.saved_id is not None:
        bar = getattr(parent, "statusBar", None)
        if callable(bar):
            bar().showMessage("Neusaglašenost je upisana.", 8000)
        return d.saved_id
    return None


# ---------------------------------------------------------------- one record
class DetailDialog(_Plain):
    """The record: what was entered (the Administrator may correct it), cause and corrective action, closing."""

    @dbguard.opening(N.ONE)
    def __init__(self, db, user, rec: dict, parent=None):
        super().__init__(parent)
        self.db, self.user, self.rec = db, user, rec
        self.admin = N.is_admin(user)
        self.setWindowTitle(f"{N.ONE} – {rec.get('kind_name') or ''}")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        if self.admin:
            self.kind = QComboBox()
            for k in N.kinds(db.conn, active_only=False):
                if k["active"] or k["id"] == rec["kind_id"]:
                    self.kind.addItem(k["name"] + ("" if k["active"] else " (van upotrebe)"), k["id"])
            self.kind.setCurrentIndex(max(0, self.kind.findData(rec["kind_id"])))
            self.place = _places_combo(rec["place"])
            self.number = QLineEdit(rec.get("case_number") or "")
            self.block = QLineEdit(rec.get("block") or "")
            self.slide = QLineEdit(rec.get("slide") or "")
            self.description = QPlainTextEdit(rec.get("description") or "")
            self.description.setMaximumHeight(70)
            self.description.setTabChangesFocus(True)
            self.action = QLineEdit(rec.get("immediate_action") or "")
            marks = QHBoxLayout()
            marks.addWidget(self.block)
            marks.addWidget(QLabel("Pločica:"))
            marks.addWidget(self.slide)
            form.addRow("Vrsta:", self.kind)
            form.addRow("Gde se desilo:", self.place)
            form.addRow("PH broj:", self.number)
            form.addRow("Blok:", marks)
            form.addRow("Opis:", self.description)
            form.addRow("Preduzeto odmah:", self.action)
        else:
            def shown(text):
                lab = QLabel(text or "—")
                lab.setWordWrap(True)
                lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
                return lab
            form.addRow("Vrsta:", shown(rec.get("kind_name")))
            form.addRow("Gde se desilo:", shown(N.PLACES.get(rec["place"], rec["place"])))
            form.addRow("Slučaj:", shown(N.where_text(rec)))
            form.addRow("Opis:", shown(rec.get("description")))
            form.addRow("Preduzeto odmah:", shown(rec.get("immediate_action")))
        who = f"{rec.get('by_name') or rec.get('by_user') or '?'}, {N.fmt_dt(rec['at'])}"
        if rec.get("source") and rec["source"] != "general":
            who += f" ({N.SOURCES.get(rec['source'], rec['source'])})"
        form.addRow("Upisao/la:", QLabel(who))
        editable = rec["status"] == "open" or self.admin
        self.cause = QPlainTextEdit(rec.get("cause") or "")
        self.cause.setMaximumHeight(70)
        self.cause.setTabChangesFocus(True)
        self.cause.setReadOnly(not editable)
        self.corrective = QPlainTextEdit(rec.get("corrective_action") or "")
        self.corrective.setMaximumHeight(70)
        self.corrective.setTabChangesFocus(True)
        self.corrective.setReadOnly(not editable)
        form.addRow("Uzrok:", self.cause)
        form.addRow("Korektivna mera:", self.corrective)
        if rec.get("cause_at"):
            form.addRow("", QLabel(f"Uzrok i meru upisao/la: {rec.get('cause_name') or rec.get('cause_by') or '?'}, "
                                   f"{N.fmt_dt(rec['cause_at'])}"))
        state = N.STATUS[rec["status"]]
        if rec["status"] == "closed":
            state += f" – {rec.get('closed_name') or rec.get('closed_by') or '?'}, {N.fmt_dt(rec.get('closed_at'))}"
        form.addRow("Status:", QLabel(f"<b>{state}</b>"))
        lay.addLayout(form)
        row = QHBoxLayout()
        self.b_close = QPushButton("Zatvori neusaglašenost")
        self.b_close.setToolTip("Sačuvaj i zatvori (administrator)")
        self.b_close.clicked.connect(self.close_record)
        self.b_close.setVisible(self.admin and rec["status"] == "open")
        self.b_reopen = QPushButton("Ponovo otvori")
        self.b_reopen.clicked.connect(self.reopen_record)
        self.b_reopen.setVisible(self.admin and rec["status"] == "closed")
        row.addWidget(self.b_close)
        row.addWidget(self.b_reopen)
        row.addStretch(1)
        self.b_save = QPushButton("Sačuvaj")
        self.b_save.clicked.connect(self.save_and_close)
        self.b_save.setVisible(editable)
        cancel = QPushButton("Otkaži" if editable else "Zatvori")
        cancel.clicked.connect(self.reject)
        row.addWidget(self.b_save)
        row.addWidget(cancel)
        lay.addLayout(row)
        self.setMinimumWidth(600)

    def save(self) -> bool:
        if self.admin:
            ok, _ = _do(self, N.correct, self.db.conn, self.user, self.rec["id"], kind_id=self.kind.currentData(),
                        place=self.place.currentData(), case_number=self.number.text(), block=self.block.text(),
                        slide=self.slide.text(), description=self.description.toPlainText(),
                        immediate_action=self.action.text())
            if not ok:
                return False
        ok, _ = _do(self, N.follow_up, self.db.conn, self.user, self.rec["id"], self.cause.toPlainText(),
                    self.corrective.toPlainText())
        return ok

    def save_and_close(self):
        if self.save():
            self.accept()

    def close_record(self):
        if self.save() and _do(self, N.close, self.db.conn, self.user, self.rec["id"])[0]:
            self.accept()

    def reopen_record(self):
        if _do(self, N.reopen, self.db.conn, self.user, self.rec["id"])[0]:
            self.accept()


# ---------------------------------------------------------------- the Administrator's list of kinds
class KindsDialog(_Plain):
    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle("Vrste neusaglašenosti")
        lay = QVBoxLayout(self)
        info = QLabel("Redosled je redosled dugmadi pri upisu. Vrsta van upotrebe ostaje u starim upisima i "
                      "statistici. Za vrste sa obaveznim razlogom upis traži kratak opis.")
        info.setWordWrap(True)
        lay.addWidget(info)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Naziv", "Razlog obavezan", "U upotrebi"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.table.itemSelectionChanged.connect(self._selection)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.buttons = {}
        for key, text, slot in (("add", "Dodaj…", self.add), ("rename", "Preimenuj…", self.rename),
                                ("reason", "Razlog obavezan", self.toggle_reason),
                                ("active", "Van upotrebe", self.toggle_active),
                                ("up", "Gore", lambda: self.move(-1)), ("down", "Dole", lambda: self.move(1))):
            b = QPushButton(text)
            b.setAutoDefault(False)
            b.clicked.connect(slot)
            self.buttons[key] = b
            row.addWidget(b)
        row.addStretch(1)
        done = QPushButton("Zatvori")
        done.setAutoDefault(False)
        done.clicked.connect(self.accept)
        row.addWidget(done)
        lay.addLayout(row)
        self.rows: list[dict] = []
        self.resize(640, 420)
        self.refresh()

    @dbguard.guard(N.TITLE)
    def refresh(self, select: int | None = None):
        cur = self.selected()
        select = select if select is not None else (cur["id"] if cur else None)
        self.rows = N.kinds(self.db.conn, active_only=False)
        self.table.setRowCount(len(self.rows))
        for i, k in enumerate(self.rows):
            for c, v in enumerate((k["name"], "da" if k["reason_required"] else "ne",
                                   "da" if k["active"] else "van upotrebe")):
                item = QTableWidgetItem(v)
                if not k["active"]:
                    theme.set_item_tone(item, "inactive")
                self.table.setItem(i, c, item)
            if k["id"] == select:
                self.table.selectRow(i)
        self._selection()

    def selected(self) -> dict | None:
        i = self.table.currentRow()
        return self.rows[i] if 0 <= i < len(self.rows) and self.table.selectedItems() else None

    def _selection(self):
        k = self.selected()
        for key in ("rename", "reason", "active", "up", "down"):
            self.buttons[key].setEnabled(k is not None)
        self.buttons["active"].setText("Vrati u upotrebu" if k is not None and not k["active"] else "Van upotrebe")

    def add(self):
        name, ok = QInputDialog.getText(self, "Nova vrsta", "Naziv vrste neusaglašenosti:")
        if ok and name.strip():
            done, kid = _do(self, N.add_kind, self.db.conn, name, False, self.user)
            if done:
                self.refresh(kid)

    def rename(self):
        k = self.selected()
        if k is None:
            return
        name, ok = QInputDialog.getText(self, "Preimenuj", "Novi naziv (stari upisi dobijaju novi naziv):",
                                        text=k["name"])
        if ok and _do(self, N.update_kind, self.db.conn, k["id"], self.user, name=name)[0]:
            self.refresh()

    def toggle_reason(self):
        k = self.selected()
        if k is not None and _do(self, N.update_kind, self.db.conn, k["id"], self.user,
                                 reason_required=not k["reason_required"])[0]:
            self.refresh()

    def toggle_active(self):
        k = self.selected()
        if k is not None and _do(self, N.update_kind, self.db.conn, k["id"], self.user, active=not k["active"])[0]:
            self.refresh()

    def move(self, step: int):
        k = self.selected()
        if k is not None and _do(self, N.move_kind, self.db.conn, k["id"], step, self.user)[0]:
            self.refresh(k["id"])


# ---------------------------------------------------------------- the list and the statistics
LIST_COLUMNS = ["Datum", "Vrsta", "Mesto", "Slučaj", "Opis", "Status", "Upisao/la"]


def _table(columns: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(columns))
    t.setHorizontalHeaderLabels(columns)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.verticalHeader().hide()
    return t


def _fill(table: QTableWidget, rows: list, tones: list | None = None) -> None:
    table.setRowCount(len(rows))
    for i, row in enumerate(rows):
        for c, v in enumerate(row):
            item = QTableWidgetItem(str(v))
            if isinstance(v, int):
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            if tones and tones[i]:
                theme.set_item_tone(item, tones[i])
            table.setItem(i, c, item)


class ListDialog(_Plain):
    """„Neusaglašenosti”: the records the user sees, with filters; statistics of the same period; Excel."""

    @dbguard.opening(N.TITLE)
    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.admin = N.is_admin(user)
        self.setWindowTitle(N.TITLE)
        lay = QVBoxLayout(self)
        filters = QHBoxLayout()
        first, last = N.default_period()
        self.date_from = self._date(first)
        self.date_to = self._date(last)
        self.kind = QComboBox()
        self.place = _places_combo(None, "Sva mesta", N.places_seen(user))
        self.status = QComboBox()
        for text, key in (("Svi statusi", None), ("Otvoreno", "open"), ("Zatvoreno", "closed")):
            self.status.addItem(text, key)
        self.source = QComboBox()
        self.source.addItem("Svi izvori", None)
        for key, text in N.SOURCES.items():
            self.source.addItem(text, key)
        for label, w in (("Od:", self.date_from), ("Do:", self.date_to), ("Vrsta:", self.kind),
                         ("Mesto:", self.place), ("Status:", self.status), ("Izvor:", self.source)):
            filters.addWidget(QLabel(label))
            filters.addWidget(w)
        filters.addStretch(1)
        lay.addLayout(filters)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)
        # the list
        page = QWidget()
        pl = QVBoxLayout(page)
        pl.setContentsMargins(0, 4, 0, 0)
        self.table = _table(LIST_COLUMNS)
        head = self.table.horizontalHeader()
        for c in range(len(LIST_COLUMNS)):
            head.setSectionResizeMode(c, QHeaderView.Stretch if c == 4 else QHeaderView.ResizeToContents)
        self.table.doubleClicked.connect(lambda _i: self.open_selected())
        self.table.itemSelectionChanged.connect(self._selection)
        pl.addWidget(self.table, 1)
        self.summary = QLabel()
        pl.addWidget(self.summary)
        self.tabs.addTab(page, "Spisak")
        # the statistics
        page = QWidget()
        sl = QGridLayout(page)
        sl.setContentsMargins(0, 4, 0, 0)
        sl.addWidget(QLabel("<b>Po vrsti</b>"), 0, 0)
        sl.addWidget(QLabel("<b>Po mestu</b>"), 0, 1)
        self.by_kind = _table(["Vrsta", "Ukupno", "Otvoreno"])
        self.by_kind.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.by_place = _table(["Mesto", "Ukupno", "Otvoreno"])
        self.by_place.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        sl.addWidget(self.by_kind, 1, 0)
        sl.addWidget(self.by_place, 1, 1)
        mrow = QHBoxLayout()
        mrow.addWidget(QLabel("<b>Po mesecima</b> za vrstu:"))
        self.month_kind = QComboBox()
        mrow.addWidget(self.month_kind, 1)
        sl.addLayout(mrow, 2, 0, 1, 2)
        self.by_month = _table(["Mesec", "Broj"])
        self.by_month.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        sl.addWidget(self.by_month, 3, 0, 1, 2)
        sl.setRowStretch(1, 3)                         # the two count tables get most of the height
        sl.setRowStretch(3, 2)
        note = QLabel("Brojevi su po vrsti, mestu i mesecu – nikada po osobi (ovo je evidencija grešaka u procesu, "
                      "ne ocena rada).")
        note.setObjectName("hint")
        note.setWordWrap(True)
        sl.addWidget(note, 4, 0, 1, 2)
        self.tabs.addTab(page, "Statistika")
        # the buttons
        row = QHBoxLayout()
        self.b_new = QPushButton("Nova…")
        self.b_new.clicked.connect(self.new_record)
        self.b_open = QPushButton("Otvori…")
        self.b_open.clicked.connect(self.open_selected)
        self.b_excel = QPushButton("Izvoz u Excel…")
        self.b_excel.clicked.connect(lambda: self.export())
        self.b_kinds = QPushButton("Vrste…")
        self.b_kinds.setToolTip("Spisak vrsta neusaglašenosti (administrator)")
        self.b_kinds.clicked.connect(self.edit_kinds)
        self.b_kinds.setVisible(self.admin)
        for b in (self.b_new, self.b_open, self.b_excel, self.b_kinds):
            b.setAutoDefault(False)
            row.addWidget(b)
        row.addStretch(1)
        done = QPushButton("Zatvori")
        done.setAutoDefault(False)
        done.clicked.connect(self.close)
        row.addWidget(done)
        lay.addLayout(row)
        self.recs: list[dict] = []
        self._fill_kinds()
        for w in (self.kind, self.place, self.status, self.source, self.month_kind):
            w.currentIndexChanged.connect(lambda _i: self.refresh())
        for w in (self.date_from, self.date_to):
            w.dateChanged.connect(lambda _d: self.refresh())
        self._counter = None
        self._timer = QTimer(self, interval=LIVE_MS)     # a record of another PC appears without „Osveži”
        self._timer.timeout.connect(dbguard.unless_away(self._live))     # H1S: not while the server is away
        self._timer.start()
        self.resize(1100, 640)
        self.refresh()

    @staticmethod
    def _date(iso: str) -> QDateEdit:
        d = QDateEdit(QDate.fromString(iso, Qt.ISODate))
        d.setCalendarPopup(True)
        d.setDisplayFormat("dd.MM.yyyy.")
        return d

    def _fill_kinds(self):
        """Every kind (retired ones too: their old records can be filtered)."""
        all_kinds = N.kinds(self.db.conn, active_only=False)
        for box, first in ((self.kind, "Sve vrste"), (self.month_kind, "Sve vrste")):
            cur = box.currentData()
            box.blockSignals(True)
            box.clear()
            box.addItem(first, None)
            for k in all_kinds:
                box.addItem(k["name"] + ("" if k["active"] else " (van upotrebe)"), k["id"])
            box.setCurrentIndex(max(0, box.findData(cur)))
            box.blockSignals(False)

    def period(self) -> tuple[str, str]:
        a, b = self.date_from.date().toString(Qt.ISODate), self.date_to.date().toString(Qt.ISODate)
        return (a, b) if a <= b else (b, a)

    def _live(self):
        if not self.isVisible():
            return
        try:
            from .. import live
            n = live.counters(self.db.conn).get(live.LAB)
        except storage.Errors:
            return
        if self._counter is not None and n != self._counter:
            self.refresh()
        self._counter = n

    def refresh(self):
        first, last = self.period()
        cur = self.selected()
        try:
            self.recs = N.query(self.db.conn, self.user, first, last, self.kind.currentData(),
                                self.place.currentData(), self.status.currentData(), self.source.currentData())
        except storage.Errors:
            self.summary.setText("Baza trenutno nije dostupna – pokušajte ponovo.")
            return
        rows, tones = [], []
        for r in self.recs:
            rows.append([N.fmt_dt(r["at"]), r.get("kind_name") or "", N.PLACES.get(r["place"], r["place"]),
                         N.where_text(r), _short(r.get("description")), N.STATUS[r["status"]],
                         r.get("by_name") or r.get("by_user") or ""])
            tones.append("inactive" if r["status"] == "closed" else None)
        _fill(self.table, rows, tones)
        for i, r in enumerate(self.recs):
            if cur and r["id"] == cur["id"]:
                self.table.selectRow(i)
        n_open = sum(r["status"] == "open" for r in self.recs)
        self.summary.setText(f"Ukupno: {len(self.recs)} · otvoreno: {n_open}")
        by_kind = dbguard.quiet(N.by_kind, self.db.conn, self.recs, default=[], where=N.TITLE,
                                show=self.summary.setText)
        _fill(self.by_kind, [list(x) for x in by_kind])
        _fill(self.by_place, [list(x) for x in N.by_place(self.recs) if x[1] or x[0] in self._place_names()])
        _fill(self.by_month, [list(x) for x in N.by_month(self.recs, first, last, self.month_kind.currentData())])
        self._selection()

    def _place_names(self) -> set[str]:
        return {N.PLACES[k] for k in N.places_seen(self.user)}

    def selected(self) -> dict | None:
        i = self.table.currentRow()
        return self.recs[i] if 0 <= i < len(self.recs) and self.table.selectedItems() else None

    def _selection(self):
        self.b_open.setEnabled(self.selected() is not None)

    def new_record(self):
        if open_entry(self, self.db, self.user) is not None:
            self.refresh()

    @dbguard.guard(N.TITLE)
    def open_selected(self):
        r = self.selected()
        if r is None:
            return
        rec = N.get(self.db.conn, r["id"])
        if rec is not None and DetailDialog(self.db, self.user, rec, self).exec():
            self.refresh()

    @dbguard.guard(N.TITLE)
    def edit_kinds(self):
        KindsDialog(self.db, self.user, self).exec()
        self._fill_kinds()
        self.refresh()

    def export(self, path: str | None = None) -> str | None:
        first, last = self.period()
        if path is None:
            path, _ = QFileDialog.getSaveFileName(self, "Izvoz u Excel",
                                                  str(Path.home() / f"neusaglasenosti_{first}_{last}.xlsx"),
                                                  "Excel (*.xlsx)")
        if not path:
            return None
        try:
            N.to_xlsx(path, self.db.conn, self.recs, first, last, self.month_kind.currentData())
        except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
            QMessageBox.warning(self, N.TITLE, xlsx_out.failure(e))
            return None
        return path


def show_list(parent, db, user) -> ListDialog | None:
    """One list per window, not modal (the board keeps working under it)."""
    if not N.may_record(user):
        return None
    d = getattr(parent, "_nc_list", None)
    if d is None or not d.isVisible() or d.user is not user:
        if d is not None:
            d.close()
        d = ListDialog(db, user, parent)
        d.setAttribute(Qt.WA_DeleteOnClose)
        d.destroyed.connect(lambda *_: setattr(parent, "_nc_list", None))
        parent._nc_list = d
    d.show()
    d.raise_()
    d.activateWindow()
    return d


# ---------------------------------------------------------------- hooks: the laboratory board
def _card_prefill(order: dict, source: str = "card") -> dict:
    return {"place": order.get("lab") if order.get("lab") in N.PLACES else None,
            "case_number": order.get("num") or order.get("case_number") or "", "block": order.get("block") or "",
            "order_id": order.get("id"), "source": source}


def attach_card(card, board) -> None:
    """„Neusaglašenost…” on the right click of every card (the „Još ▾” menus stay as they are); a card „Nije moguće”
    also gets a button „Upiši kao neusaglašenost…” prefilled with the reason."""
    user = board.user
    if not N.may_record(user) or not ui_visible(user, "nonconformance"):
        return
    order = card.order

    def entry(source="card", **more):
        if board.can_act:
            open_entry(board, board.db, board.user, **{**_card_prefill(order, source), **more})
    card.setContextMenuPolicy(Qt.CustomContextMenu)
    if not card.toolTip():
        card.setToolTip("Desni klik: Neusaglašenost… (greška u procesu rada za ovu karticu)")

    def context(pos):
        if not board.can_act:
            return
        menu = QMenu(card)
        menu.addAction(N.ONE + "…", entry)
        menu.exec(card.mapToGlobal(pos))
    card.customContextMenuRequested.connect(context)
    if order.get("status") == "impossible":
        b = QPushButton("Upiši kao neusaglašenost…")
        b.setToolTip("„Nije moguće” ostaje na kartici; ovo ga upisuje i u evidenciju neusaglašenosti")
        b.setEnabled(board.can_act)
        b.clicked.connect(lambda _=False: entry("impossible", description=f"Nije moguće: {order.get('reason') or ''}"
                                                .strip()))
        card.layout().addWidget(b, 0, Qt.AlignLeft)
        card.nc_button = b                             # not in card.buttons: a finished card has no work buttons


def install_board(board, toolbar) -> QAction:
    """„Neusaglašenosti…” on the board's toolbar (its number of open records for the Administrator)."""
    a = QAction("Neusaglašenosti…", board)
    a.setToolTip(LIST_TIP)
    a.triggered.connect(lambda: board.can_act and show_list(board, board.db, board.user))
    toolbar.addAction(a)
    board.a_nc = a
    a.setVisible(False)
    return a


def update_board(board) -> None:
    """Shown to whoever works at the board; the Administrator sees how many records are open."""
    a = getattr(board, "a_nc", None)
    if a is None:
        return
    from ..lab import user_labs
    user = board.user
    on = user is not None and N.may_record(user) and ui_visible(user, "nonconformance") and bool(user_labs(user))
    a.setVisible(on)
    if not on:
        return
    text = "Neusaglašenosti…"
    if N.is_admin(user):
        try:
            n = N.open_count(board.db.conn, user)
        except storage.Errors:
            return                                     # the share is away for a moment: keep the last text
        text = f"Neusaglašenosti ({n})…" if n else text
    a.setText(text)


# ---------------------------------------------------------------- hooks: the reporting window, Spoljašnji materijal
def install_main(win) -> None:
    """Laboratorija ▾ → „Neusaglašenosti…” (the Administrator) and „Neusaglašenost…” for the open case (the
    technician's grossing window, the Administrator). Shown by apply_role through win._role_options (lab_work)."""
    a_list = win.lab_menu.addAction("Neusaglašenosti…", lambda: show_list(win, win.db, win.user))
    a_list.setToolTip(LIST_TIP)
    a_gross = QAction(N.ONE + "…", win)
    a_gross.setToolTip(ENTRY_TIP)
    a_gross.triggered.connect(lambda: open_entry(win, win.db, win.user, place="gross",
                                                 case_number=win.f_case.text(), source="gross"))
    win.toolbar.insertAction(win.a_lab, a_gross)
    win.a_nc_list, win.a_nc_gross = a_list, a_gross
    win._role_options["nonconformance"] = [a_list, a_gross]


def install_external(win, toolbar) -> QAction:
    """„Neusaglašenost…” in the reception of outside material, prefilled with the number being received."""
    from . import lockguard                        # B5: not on the locked reception window
    a = toolbar.addAction(N.ONE + "…", lockguard.guarded(lambda: open_entry(win, win.db, win.user, place="external",
                                                                            case_number=win.number.text(),
                                                                            source="external"), win))
    a.setToolTip(ENTRY_TIP)
    win.a_nc = a
    return a
