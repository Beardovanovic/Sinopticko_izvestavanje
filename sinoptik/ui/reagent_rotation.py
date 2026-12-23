"""„Rotacija reagenasa…” in the lab window (L8; the rules are in sinoptik/reagent_rotation.py).

- The entry point in the toolbar of the lab window (Administrator and Histolab) carries a quiet counter of stations
  at or over a limit: „Rotacija reagenasa (2)…”. It rereads only when something was booked (stamp) or the day changed.
- The window: per processor its stations against their limits (runs, cassettes, days since fresh reagent), the
  bookings (Ciklus, Zamenjen reagens, Rotacija, Dopunjeno, Storno), the Administrator's „Stanice i granice…”, the
  history with Excel export, and „Upiši neusaglašenost…” on a station over its limit when the non-conformance log is
  in the program. Nothing here blocks lab work.
No colours here (tones from theme.py).
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import QDate, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget,
                               QVBoxLayout, QWidget)

from .. import lab as L
from .. import reagent_rotation as R
from .. import storage
from .. import xlsx_out
from . import theme
from . import dbguard

ENTRY = "Rotacija reagenasa"
CHECK_MS = 30_000             # the database is read at most this often (one MAX(id))
TICK_MS = 2_000
TONES = {R.OVER: "alarm", R.NEAR: "warn", R.OK: None}


def _nonconformance():
    """The non-conformance log (L5) when it is in the program, else None."""
    try:
        from . import nonconformance as N
    except ImportError:
        return None
    return N if hasattr(N, "open_entry") else None


# ---------------------------------------------------------------- the entry point in the lab window
def shown_to(user) -> bool:
    """Administrator and whoever works on the Histolab board (the processors are there)."""
    if user is None:
        return True
    return user.can("settings") or "histo" in L.user_labs(user)


def install(win, tb, after=None) -> None:
    """„Rotacija reagenasa…” in the toolbar of the lab window (after `after`), with its counter."""
    a = win.a_rotation = QAction(ENTRY + "…", win)
    a.setToolTip("Stanice procesora tkiva: ciklusi, kasetice i dani od zamene reagensa prema granicama; zamena, "
                 "rotacija, dopuna i istorija")
    a.triggered.connect(lambda: open_window(win))
    actions = tb.actions()
    nxt = actions[actions.index(after) + 1] if after in actions and actions.index(after) + 1 < len(actions) else None
    tb.insertAction(nxt, a) if nxt is not None else tb.addAction(a)
    win._rot_seen = None
    win._rot_ticks = 0
    timer = win._rot_timer = QTimer(win, interval=TICK_MS)
    timer.timeout.connect(dbguard.unless_away(lambda: _tick(win)))     # H1S: not while the server is away
    timer.start()
    QTimer.singleShot(0, win, lambda: update_counter(win, force=True))     # once the window knows its user


def _tick(win) -> None:
    """Every 2 s: who is signed in (no database read); the database only every CHECK_MS or for a new user."""
    win._rot_ticks += 1
    user = getattr(win, "user", None)
    seen = win._rot_seen
    if win._rot_ticks * TICK_MS >= CHECK_MS or seen is None or seen[2] != getattr(user, "username", None) \
            or win.a_rotation.isEnabled() != bool(getattr(win, "can_act", True)):
        win._rot_ticks = 0
        update_counter(win)


def update_counter(win, force: bool = False) -> None:
    a = getattr(win, "a_rotation", None)
    if a is None:
        return
    user = getattr(win, "user", None)
    visible = shown_to(user)
    a.setVisible(visible)
    a.setEnabled(bool(getattr(win, "can_act", True)))
    if not visible:
        win._rot_seen = (None, None, getattr(user, "username", None))
        return
    try:
        seen = (R.stamp(win.db.conn), date.today(), getattr(user, "username", None))
        if not force and seen == win._rot_seen:
            return
        n = R.over_count(win.db.conn)
    except storage.Errors:
        return
    win._rot_seen = seen
    a.setText(f"{ENTRY} ({n})…" if n else ENTRY + "…")
    a.setToolTip((f"Stanica na granici ili preko granice: {n}. " if n else "")
                 + "Stanice procesora tkiva: ciklusi, kasetice i dani od zamene reagensa prema granicama")


def open_window(win, device_id: int | None = None) -> None:
    if not getattr(win, "can_act", True):
        return
    RotationDialog(win.db, getattr(win, "user", None), win, device_id).exec()
    update_counter(win, force=True)


# ---------------------------------------------------------------- small dialogs
def _date_edit(d: date | None = None) -> QDateEdit:
    e = QDateEdit(QDate(*(d or date.today()).timetuple()[:3]))
    e.setCalendarPopup(True)
    e.setDisplayFormat("dd.MM.yyyy.")
    return e


def _buttons(dlg, ok_text: str) -> QDialogButtonBox:
    bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    bb.button(QDialogButtonBox.Ok).setText(ok_text)
    bb.button(QDialogButtonBox.Cancel).setText("Odustani")
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    return bb


class RunDialog(QDialog):
    """„Upiši ciklus”: date, program, cassettes; the cassettes of the day only as a suggestion."""

    @dbguard.opening()
    def __init__(self, processor: str, programs: list[str], suggestion: int | None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Ciklus – {processor}")
        form = QFormLayout(self)
        self.day = _date_edit()
        form.addRow("Datum ciklusa:", self.day)
        self.program = QComboBox()
        self.program.setEditable(True)
        self.program.addItems(programs)
        self.program.setCurrentText(programs[0] if programs else "")
        form.addRow("Program:", self.program)
        self.cassettes = QSpinBox()
        self.cassettes.setRange(0, R.MAX_CASSETTES)
        row = QHBoxLayout()
        row.addWidget(self.cassettes)
        self.suggest_btn = QPushButton(f"Predlog: {suggestion}" if suggestion else "")
        self.suggest_btn.setToolTip("Broj kasetica čije su nalepnice danas prvi put odštampane u BRPIS-u – samo "
                                    "predlog, proverite pre upisa")
        self.suggest_btn.clicked.connect(lambda: self.cassettes.setValue(suggestion or 0))
        self.suggest_btn.setVisible(bool(suggestion))
        row.addWidget(self.suggest_btn)
        row.addStretch(1)
        form.addRow("Broj kasetica:", row)
        form.addRow(_buttons(self, "Upiši ciklus"))

    def values(self) -> dict:
        return {"run_date": self.day.date().toPython(), "program": self.program.currentText(),
                "cassettes": self.cassettes.value()}


class ReagentDialog(QDialog):
    """„Zamenjen reagens” of one station, or „Rotacija” of a group: lot and expiry of the fresh reagent."""

    @dbguard.opening()
    def __init__(self, title: str, text: str, groups: list[str] | None = None, group: str | None = None,
                 explain=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        lay = QVBoxLayout(self)
        self.head = QLabel(text)
        self.head.setWordWrap(True)
        lay.addWidget(self.head)
        form = QFormLayout()
        self.group = None
        if groups is not None:
            self.group = QComboBox()
            self.group.addItems(groups)
            if group in groups:
                self.group.setCurrentText(group)
            form.addRow("Grupa:", self.group)
            if explain is not None:
                self.group.currentTextChanged.connect(lambda g: self.head.setText(explain(g)))
                self.head.setText(explain(self.group.currentText()))
        self.lot = QLineEdit()
        self.lot.setMaxLength(R.MAX_TEXT)
        self.lot.setPlaceholderText("nije obavezno")
        form.addRow("Lot svežeg reagensa:", self.lot)
        self.has_expiry = QCheckBox("Rok trajanja:")
        self.expiry = _date_edit()
        self.expiry.setEnabled(False)
        self.has_expiry.toggled.connect(self.expiry.setEnabled)
        form.addRow(self.has_expiry, self.expiry)
        lay.addLayout(form)
        lay.addWidget(_buttons(self, "Upiši"))

    def values(self) -> dict:
        out = {"lot": self.lot.text(), "expiry": self.expiry.date().toPython() if self.has_expiry.isChecked()
               else None}
        if self.group is not None:
            out["group"] = self.group.currentText()
        return out


class StationDialog(QDialog):
    """The Administrator: one station (number, reagent, rotation group, limits; 0 = no limit)."""

    def __init__(self, station: dict | None, groups: list[str], next_number: int = 1, parent=None):
        super().__init__(parent)
        s = station or {}
        self.setWindowTitle("Izmena stanice" if station else "Nova stanica")
        form = QFormLayout(self)
        self.number = QSpinBox()
        self.number.setRange(1, 99)
        self.number.setValue(s.get("number") or next_number)
        form.addRow("Broj stanice:", self.number)
        self.reagent = QComboBox()
        self.reagent.setEditable(True)
        self.reagent.addItems(R.REAGENT_HINTS)
        self.reagent.setCurrentText(s.get("reagent") or "")
        form.addRow("Reagens:", self.reagent)
        self.grp = QComboBox()
        self.grp.setEditable(True)
        self.grp.addItems([""] + groups)
        self.grp.setCurrentText(s.get("grp") or "")
        self.grp.setToolTip("Stanice iste grupe se rotiraju zajedno (npr. „Alkohol 100%”); bez grupe stanica se "
                            "samo menja")
        form.addRow("Grupa rotacije:", self.grp)
        self.limits = {}
        for key, label in (("max_runs", "Najviše ciklusa:"), ("max_cassettes", "Najviše kasetica:"),
                           ("max_days", "Najviše dana:")):
            sp = QSpinBox()
            sp.setRange(0, R.MAX_LIMIT)
            sp.setSpecialValueText("bez granice")
            sp.setValue(s.get(key) or 0)
            self.limits[key] = sp
            form.addRow(label, sp)
        form.addRow(_buttons(self, "Sačuvaj"))

    def values(self) -> dict:
        return {"number": self.number.value(), "reagent": self.reagent.currentText(), "grp": self.grp.currentText(),
                **{k: (sp.value() or None) for k, sp in self.limits.items()}}


class StationsDialog(QDialog):
    """„Stanice i granice…” of one processor (Administrator)."""

    @dbguard.opening()
    def __init__(self, db, user, device: dict, parent=None):
        super().__init__(parent)
        self.db, self.user, self.device = db, user, device
        self.setWindowTitle(f"Stanice i granice – {device['name']}")
        lay = QVBoxLayout(self)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Stanica", "Reagens", "Grupa rotacije", "Granice", "Na procesoru"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._sync)
        self.table.itemDoubleClicked.connect(lambda _i: self.edit())
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        add = QPushButton("Nova stanica…")
        add.clicked.connect(self.add)
        row.addWidget(add)
        self.edit_btn = QPushButton("Izmeni…")
        self.edit_btn.clicked.connect(self.edit)
        row.addWidget(self.edit_btn)
        self.toggle_btn = QPushButton("Ukloni sa procesora")
        self.toggle_btn.clicked.connect(self.toggle)
        row.addWidget(self.toggle_btn)
        row.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        note = QLabel("Nova stanica počinje sa svežim reagensom. Izmena granica ne menja brojanje; uklonjena stanica "
                      "ostaje u istoriji.")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.resize(720, 460)
        self.load()

    @dbguard.guard()
    def load(self) -> None:
        self.rows = R.stations(self.db.conn, self.device["id"], active_only=False)
        self.rows.sort(key=lambda s: (not s["active"], s["number"], s["id"]))
        self.table.setRowCount(len(self.rows))
        for i, s in enumerate(self.rows):
            for j, v in enumerate((str(s["number"]), s["reagent"], s["grp"] or "", R.limits_text(s) or "bez granica",
                                   "da" if s["active"] else "uklonjena")):
                it = QTableWidgetItem(v)
                if not s["active"]:
                    theme.set_item_tone(it, "inactive")
                self.table.setItem(i, j, it)
        self.table.resizeColumnsToContents()
        self._sync()

    def selected(self) -> dict | None:
        rows = {i.row() for i in self.table.selectedItems()}
        return self.rows[rows.pop()] if len(rows) == 1 else None

    def _sync(self) -> None:
        s = self.selected()
        self.edit_btn.setEnabled(bool(s and s["active"]))
        self.toggle_btn.setEnabled(s is not None)
        self.toggle_btn.setText("Vrati na procesor" if s and not s["active"] else "Ukloni sa procesora")

    def _groups(self) -> list[str]:
        return sorted({s["grp"] for s in self.rows if s["grp"] and s["active"]})

    def _ask(self, station: dict | None) -> None:
        nxt = max([s["number"] for s in self.rows if s["active"]] + [0]) + 1
        d = StationDialog(station, self._groups(), min(nxt, 99), self)
        while d.exec():
            try:
                if station is None:
                    R.add_station(self.db.conn, self.device["id"], self.user, **d.values())
                else:
                    R.edit_station(self.db.conn, station["id"], self.user, **d.values())
            except (R.RotationError, *storage.Errors) as e:
                QMessageBox.warning(self, "Stanica", str(e))
                continue
            break
        self.load()

    def add(self) -> None:
        self._ask(None)

    def edit(self) -> None:
        s = self.selected()
        if s and s["active"]:
            self._ask(s)

    def toggle(self) -> None:
        s = self.selected()
        if s is None:
            return
        try:
            R.set_station_active(self.db.conn, s["id"], self.user, not s["active"])
        except (R.RotationError, *storage.Errors) as e:
            QMessageBox.warning(self, "Stanica", str(e))
        self.load()


# ---------------------------------------------------------------- the window
class RotationDialog(QDialog):
    """„Rotacija reagenasa procesora”."""

    @dbguard.opening()
    def __init__(self, db, user, parent=None, device_id: int | None = None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.state: list[dict] = []
        self.hist: list[dict] = []
        self.setWindowTitle(R.TITLE)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("Procesor:"))
        self.proc = QComboBox()
        self.proc.currentIndexChanged.connect(lambda _i: self.load())
        top.addWidget(self.proc, 1)
        self.add_proc_btn = QPushButton("Dodaj procesor…")
        self.add_proc_btn.setToolTip("Aparat sa spiska „Aparati…” postaje procesor kada mu se podese stanice")
        self.add_proc_btn.clicked.connect(self.add_processor)
        top.addWidget(self.add_proc_btn)
        self.stations_btn = QPushButton("Stanice i granice…")
        self.stations_btn.clicked.connect(self.edit_stations)
        top.addWidget(self.stations_btn)
        for b in (self.add_proc_btn, self.stations_btn):
            b.setVisible(R.may_edit(user))
        lay.addLayout(top)
        self.empty = QLabel("Nema podešenih procesora tkiva." + (" Dodajte procesor: „Dodaj procesor…”." if
                                                                R.may_edit(user) else " Procesore podešava "
                                                                "administrator."))
        self.empty.setWordWrap(True)
        lay.addWidget(self.empty)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        self.tabs = QTabWidget()
        # stations
        st = QWidget()
        sl = QVBoxLayout(st)
        self.table = QTableWidget(0, len(R.STATE_HEADER))
        self.table.setHorizontalHeaderLabels(R.STATE_HEADER)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._sync)
        sl.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.run_btn = QPushButton("Upiši ciklus…")
        self.run_btn.clicked.connect(self.book_run)
        self.change_btn = QPushButton("Zamenjen reagens…")
        self.change_btn.clicked.connect(self.change)
        self.rotate_btn = QPushButton("Rotacija…")
        self.rotate_btn.clicked.connect(self.rotate)
        self.topup_btn = QPushButton("Dopunjeno…")
        self.topup_btn.clicked.connect(self.topup)
        for b in (self.run_btn, self.change_btn, self.rotate_btn, self.topup_btn):
            row.addWidget(b)
        row.addStretch(1)
        self.nc = _nonconformance()
        self.nc_btn = QPushButton("Upiši neusaglašenost…")
        self.nc_btn.setToolTip("Stanica je na granici ili preko granice: upišite neusaglašenost")
        self.nc_btn.clicked.connect(self.nonconformance)
        self.nc_btn.setVisible(self.nc is not None)
        row.addWidget(self.nc_btn)
        sl.addLayout(row)
        self.tabs.addTab(st, "Stanice")
        # history
        ht = QWidget()
        hl = QVBoxLayout(ht)
        self.history = QTableWidget(0, len(R.HISTORY_HEADER))
        self.history.setHorizontalHeaderLabels(R.HISTORY_HEADER)
        self.history.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.history.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.history.setSelectionMode(QAbstractItemView.SingleSelection)
        self.history.horizontalHeader().setStretchLastSection(True)
        self.history.itemSelectionChanged.connect(self._sync)
        hl.addWidget(self.history, 1)
        hrow = QHBoxLayout()
        self.cancel_btn = QPushButton("Storniraj ciklus…")
        self.cancel_btn.setToolTip("Ciklus upisan greškom: storno sa razlogom (ništa se ne briše)")
        self.cancel_btn.clicked.connect(self.cancel_run)
        hrow.addWidget(self.cancel_btn)
        hrow.addStretch(1)
        self.excel_btn = QPushButton("Izvoz u Excel…")
        self.excel_btn.clicked.connect(self.export)
        hrow.addWidget(self.excel_btn)
        hl.addLayout(hrow)
        self.tabs.addTab(ht, "Istorija")
        lay.addWidget(self.tabs, 1)
        note = QLabel("Ciklusi, kasetice i dani se broje od svežeg reagensa u stanici. Oznaka granice je samo "
                      "upozorenje – rad laboratorije se nikad ne zaustavlja.")
        note.setWordWrap(True)
        lay.addWidget(note)
        brow = QHBoxLayout()
        brow.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        brow.addWidget(close)
        lay.addLayout(brow)
        self.resize(1100, 640)
        self.fill_processors(device_id)

    # ------------------------------------------------------------ data
    def device_id(self) -> int | None:
        return self.proc.currentData()

    def fill_processors(self, select: int | None = None) -> None:
        try:
            procs = R.processors(self.db.conn)
        except storage.Errors as e:
            QMessageBox.warning(self, R.TITLE, f"Baza nije dostupna: {e}")
            procs = []
        keep = select if select is not None else self.device_id()
        self.proc.blockSignals(True)
        self.proc.clear()
        for p in procs:
            self.proc.addItem(p["name"] + (f" ({p['model']})" if p.get("model") else ""), p["id"])
        i = self.proc.findData(keep)
        self.proc.setCurrentIndex(i if i >= 0 else 0)
        self.proc.blockSignals(False)
        has = bool(procs)
        self.empty.setVisible(not has)
        self.tabs.setVisible(has)
        self.proc.setEnabled(has)
        self.stations_btn.setEnabled(has)
        self.load()

    def load(self) -> None:
        did = self.device_id()
        try:
            self.state = R.state(self.db.conn, did) if did is not None else []
            self.hist = R.history(self.db.conn, did) if did is not None else []
        except storage.Errors as e:
            QMessageBox.warning(self, R.TITLE, f"Baza nije dostupna: {e}")
            self.state, self.hist = [], []
        rows = R.state_rows(self.state)
        self.table.setRowCount(len(rows))
        for i, (row, s) in enumerate(zip(rows, self.state)):
            for j, v in enumerate(row):
                it = QTableWidgetItem(str(v))
                theme.set_item_tone(it, TONES.get(s.get("status")))    # TH2: an unknown status has no colour
                self.table.setItem(i, j, it)
        self.table.resizeColumnsToContents()
        hrows = R.history_rows(self.hist)
        self.history.setRowCount(len(hrows))
        for i, (row, h) in enumerate(zip(hrows, self.hist)):
            for j, v in enumerate(row):
                it = QTableWidgetItem(str(v))
                if h.get("cancelled") or h["kind"] == "cancel":
                    theme.set_item_tone(it, "inactive")
                self.history.setItem(i, j, it)
        self.history.resizeColumnsToContents()
        over = sum(1 for s in self.state if s["status"] == R.OVER)
        near = sum(1 for s in self.state if s["status"] == R.NEAR)
        self.summary.setText(f"Stanica: {len(self.state)}  ·  na granici ili preko: {over}  ·  blizu granice: {near}"
                             if did is not None else "")
        self._sync()

    def selected_station(self) -> dict | None:
        rows = {i.row() for i in self.table.selectedItems()}
        return self.state[rows.pop()] if len(rows) == 1 else None

    def selected_history(self) -> dict | None:
        rows = {i.row() for i in self.history.selectedItems()}
        return self.hist[rows.pop()] if len(rows) == 1 else None

    @dbguard.quietly("rotacija reagenasa")
    def _sync(self) -> None:
        book = R.may_book(self.user) and self.device_id() is not None
        s = self.selected_station()
        groups = R.groups(self.db.conn, self.device_id()) if self.device_id() is not None else []
        self.run_btn.setEnabled(book and bool(self.state))
        self.change_btn.setEnabled(book and s is not None)
        self.topup_btn.setEnabled(book and s is not None)
        self.rotate_btn.setEnabled(book and bool(groups))
        self.nc_btn.setEnabled(self.nc is not None and s is not None and s["status"] == R.OVER)
        h = self.selected_history()
        self.cancel_btn.setEnabled(book and h is not None and h["kind"] == "run" and not h["cancelled"])
        self.excel_btn.setEnabled(self.device_id() is not None)

    def _name(self) -> str:
        return self.proc.currentText()

    def _try(self, title: str, fn) -> bool:
        try:
            fn()
        except (R.RotationError, *storage.Errors) as e:
            QMessageBox.warning(self, title, str(e))
            return False
        self.load()
        return True

    # ------------------------------------------------------------ bookings
    def book_run(self) -> None:
        did = self.device_id()
        if did is None:
            return
        try:
            progs = R.programs(self.db.conn, did)
            suggestion = R.cassettes_suggestion(self.db.conn)
        except storage.Errors:
            progs, suggestion = [], None
        d = RunDialog(self._name(), progs, suggestion, self)
        while d.exec():
            if self._try("Ciklus", lambda: R.book_run(self.db.conn, did, self.user, **d.values())):
                break

    @dbguard.guard(text=dbguard.AWAY_SAVE)
    def change(self) -> None:
        s = self.selected_station()
        if s is None:
            return
        d = ReagentDialog("Zamenjen reagens", f"Stanica {s['number']} ({s['reagent']}) dobija svež reagens: "
                          "brojanje ciklusa, kasetica i dana počinje ispočetka.", parent=self)
        while d.exec():
            if self._try("Zamenjen reagens", lambda: R.change(self.db.conn, s["id"], self.user, **d.values())):
                break

    def _explain(self, group: str) -> str:
        members = [s for s in self.state if s["grp"] == group]
        if len(members) < 2:
            return ""
        order = " → ".join(f"{s['number']}" for s in members)
        return (f"Rotacija grupe „{group}” (stanice {order}): reagens iz stanice {members[0]['number']} se baca, "
                f"ostale boce se pomeraju za jednu stanicu napred sa svojim brojanjem, a stanica "
                f"{members[-1]['number']} dobija svež reagens.")

    @dbguard.guard(text=dbguard.AWAY_SAVE)
    def rotate(self) -> None:
        did = self.device_id()
        groups = R.groups(self.db.conn, did) if did is not None else []
        if not groups:
            return
        s = self.selected_station()
        d = ReagentDialog("Rotacija", "", groups=groups, group=s["grp"] if s else None, explain=self._explain,
                          parent=self)
        while d.exec():
            v = d.values()
            group = v.pop("group")
            if self._try("Rotacija", lambda: R.rotate(self.db.conn, did, group, self.user, **v)):
                break

    @dbguard.guard(text=dbguard.AWAY_SAVE)
    def topup(self) -> None:
        s = self.selected_station()
        if s is None:
            return
        note, ok = QInputDialog.getText(self, "Dopunjeno", f"Stanica {s['number']} ({s['reagent']}) je dopunjena. "
                                        "Napomena (nije obavezna):")
        if ok:
            self._try("Dopunjeno", lambda: R.topup(self.db.conn, s["id"], self.user, note))

    @dbguard.guard(text=dbguard.AWAY_SAVE)
    def cancel_run(self) -> None:
        h = self.selected_history()
        if h is None or h["kind"] != "run" or h["cancelled"]:
            return
        reason, ok = QInputDialog.getText(self, "Storno ciklusa", f"Ciklus od {R._date(h['run_date'])} "
                                          f"({h['cassettes']} kasetica) se stornira. Razlog:")
        if ok:
            self._try("Storno ciklusa", lambda: R.cancel_run(self.db.conn, h["id"], self.user, reason))

    def nonconformance(self) -> None:
        s = self.selected_station()
        if self.nc is None or s is None or s["status"] != R.OVER:
            return
        text = (f"{self._name()}, stanica {s['number']} ({s['reagent']}): {'; '.join(s['reasons'])} – reagens nije "
                "na vreme zamenjen ili rotiran.")
        try:
            self.nc.open_entry(self, self.db, self.user, place="histo", description=text, source="processor")
        except Exception as e:  # noqa: BLE001 - the other module's own error must not close this window
            QMessageBox.warning(self, "Neusaglašenost", f"Neusaglašenost nije upisana: {e}")

    # ------------------------------------------------------------ the Administrator
    def add_processor(self) -> None:
        try:
            cands = R.candidates(self.db.conn)
        except storage.Errors as e:
            QMessageBox.warning(self, R.TITLE, f"Baza nije dostupna: {e}")
            return
        if not cands:
            QMessageBox.information(self, "Dodaj procesor", "Na spisku „Aparati…” nema aparata koji nije stainer i "
                                    "nije već procesor. Dodajte aparat u „Aparati…”, vrsta „Drugo”.")
            return
        names = [c["name"] + (f" ({c['model']})" if c.get("model") else "") for c in cands]
        name, ok = QInputDialog.getItem(self, "Dodaj procesor", "Aparat:", names, 0, False)
        if not ok:
            return
        device = cands[names.index(name)]
        StationsDialog(self.db, self.user, device, self).exec()
        self.fill_processors(device["id"])

    @dbguard.guard(text=dbguard.AWAY_SAVE)
    def edit_stations(self) -> None:
        did = self.device_id()
        if did is None:
            return
        device = next((p for p in R.processors(self.db.conn) if p["id"] == did), None)
        if device is None:
            return
        StationsDialog(self.db, self.user, device, self).exec()
        self.fill_processors(did)

    @dbguard.guard()
    def export(self) -> None:
        did = self.device_id()
        if did is None:
            return
        default = str(Path.home() / f"rotacija_reagenasa_{self._name().split(' (')[0]}_{date.today().isoformat()}"
                                    ".xlsx".replace(" ", "_"))
        path, _ = QFileDialog.getSaveFileName(self, "Izvoz u Excel", default, "Excel (*.xlsx)")
        if not path:
            return
        try:
            R.to_xlsx(path, self.db.conn, did)
        except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
            QMessageBox.warning(self, "Izvoz u Excel", xlsx_out.failure(e))
            return
        QMessageBox.information(self, "Izvoz u Excel", f"Sačuvano: {path}")
