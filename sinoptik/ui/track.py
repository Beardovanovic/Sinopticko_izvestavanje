"""„Praćenje uzoraka…” in the windows (the rules are in sinoptik/track.py).

- The laboratory board's toolbar (technician and Administrator): „Praćenje uzoraka…”; with items not seen for longer
  than the Administrator's number of hours it reads „Praćenje uzoraka (N)…” – a quiet counter; once a minute only a cheap
  fingerprint is read and the count is read again when something changed or the next item reaches the limit.
- The window (TrackDialog), in tabs:
    „Skeniranje”      the station of this PC (remembered per PC) and one field for continuous scanning: each scan is
                      stored at once with a clear confirmation line; an unreadable label or an unknown PH number gives
                      a warning line and stores nothing. A row for typing a case, block or slide by hand.
    „Pregled slučaja” the timeline: every block and slide (and the case as a whole) with its events in time order
                      and the last place it was seen (TimelineView, also shown in the archive's lookup for doctors).
    „Nije viđeno”     scanned items not seen for longer than the set number of hours and not handed over or filed;
                      v0.156.0: „Provereno…” takes the chosen item off the list with a short note (name and time
                      are recorded) until it is scanned again.
    „Mesta rada”      the Administrator: the ordered list of stations and the number of hours.
No colours here: the windows use the theme of the program (tones "ok", "warn", "muted").
"""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialogButtonBox, QHBoxLayout, QHeaderView,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from .. import archive as A
from .. import storage
from .. import track as T
from . import theme
from .lab_window import DB_AWAY, PlainDialog
from . import dbguard

REFRESH_MS = 60_000


def guarded(parent, title: str, fn, *args, **kw) -> tuple[bool, object]:
    try:
        return True, fn(*args, **kw)
    except T.TrackError as e:
        QMessageBox.warning(parent, title, str(e))
    except storage.Errors:
        QMessageBox.information(parent, title, DB_AWAY)
    return False, None


# ---------------------------------------------------------------- the board's hook
def _shown(board) -> bool:
    from ..lab import user_labs
    user = getattr(board, "user", None)
    return user is not None and T.may_scan(user) and bool(user_labs(user))


def install_board(board, toolbar) -> QAction:
    a = QAction(T.BUTTON, board)
    a.setToolTip(T.BUTTON_TIP)
    a.triggered.connect(lambda: board.can_act and _open(board))
    toolbar.addAction(a)
    board.a_track = a
    a.setVisible(False)
    timer = board.track_timer = QTimer(board)
    timer.setInterval(REFRESH_MS)
    timer.timeout.connect(dbguard.unless_away(lambda: update_board(board)))     # H1S: not while the server is away
    timer.start()
    return a


def update_board(board, force: bool = False) -> None:
    """The counter on the board's action. v0.156.0 (TR1): the timer only reads a cheap fingerprint
    (T.unseen_state); the count is read again only when that changed, when the next item reaches the hours limit
    (T.next_due), or when forced – not recomputed from the whole history every minute."""
    a = getattr(board, "a_track", None)
    if a is None:
        return
    if not force and (dbguard.server_away() or dbguard.resting()):
        return                                 # SL3: every caller, not only the timer, rests while away or resting
    try:
        on = _shown(board)
        a.setVisible(on)
    except RuntimeError:                       # the board or its action is already gone (the program closes)
        return
    if not on:
        return
    conn = board.db.conn
    now = datetime.now()
    cache = getattr(board, "track_cache", None) or {}
    try:
        state = T.unseen_state(conn)
        if force or cache.get("state") != state or (cache.get("due") is not None and now >= cache["due"]):
            cache = {"state": state, "n": T.unseen_count(conn, now), "due": T.next_due(conn, now),
                     "hours": T.unseen_hours(conn)}
            board.track_cache = cache
    except storage.Errors as e:                # SL3: logged (never swallowed without a trace), the counter kept
        dbguard.note(e, "Praćenje uzoraka – brojač")
        return
    n = cache["n"]
    a.setText(f"Praćenje uzoraka ({n})…" if n else T.BUTTON)
    a.setToolTip(T.BUTTON_TIP + (f"\nNije viđeno duže od {cache['hours']} h: {n}" if n else ""))


def _open(board) -> None:
    TrackDialog(board.db, board.user, board).exec()
    update_board(board, force=True)


# ---------------------------------------------------------------- the timeline (also in the archive's lookup)
class TimelineView(QTreeWidget):
    """Every block and slide of a case: the last place seen on its line, its events below in time order."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setHeaderLabels(["Materijal / događaj", "Poslednje viđeno / mesto", "Vreme", "Ko"])
        self.setRootIsDecorated(True)
        self.setUniformRowHeights(True)

    def show_case(self, conn, case_text: str) -> str:
        """Fills the tree; returns a one-line summary (or the reason it could not)."""
        self.clear()
        try:
            rows = T.timeline(conn, case_text)
        except T.TrackError as e:
            return str(e)
        except storage.Errors:
            return DB_AWAY
        for r in rows:
            top = QTreeWidgetItem([f"{r['item'].case} · {r['material']}", r["last_place"], A.when_text(r["last_at"]),
                                   ""])
            for e in reversed(r["events"]):
                ch = QTreeWidgetItem([e["text"], e["where"], A.when_text(e["at"]), e["who"]])
                if e["kind"] != T.EV_SCAN:
                    theme.set_item_tone(ch, "muted")
                top.addChild(ch)
            self.addTopLevelItem(top)
        self.expandToDepth(-1)
        for c in range(4):
            self.resizeColumnToContents(c)
        return f"Praćenje: {len(rows)} " + ("stavka" if len(rows) == 1 else "stavki") if rows else \
            "Za ovaj broj nema skeniranja ni zapisa."


# ---------------------------------------------------------------- the window
def _table(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    return t


def _item(text, data=None) -> QTableWidgetItem:
    it = QTableWidgetItem("" if text is None else str(text))
    if data is not None:
        it.setData(Qt.UserRole, data)
    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
    return it


class TrackDialog(PlainDialog):
    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle(T.TITLE)
        self.resize(1000, 680)
        lay = QVBoxLayout(self)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)
        self._build_scan()
        self._build_case()
        self._build_unseen()
        self._build_stations()
        self.tabs.currentChanged.connect(self._tab_changed)
        close = QDialogButtonBox()
        close.addButton("Zatvori", QDialogButtonBox.RejectRole)
        close.rejected.connect(self.reject)
        lay.addWidget(close)
        self.refresh_stations()
        self.refresh_unseen()
        self.scan.setFocus()

    @property
    def conn(self):
        return self.db.conn

    def _tab_changed(self, _i):
        w = self.tabs.currentWidget()
        if w is self.unseen_tab:
            self.refresh_unseen()
        elif w is self.scan_tab:
            self.refresh_stations()
            self.scan.setFocus()

    # ------------------------------------------------------------ „Skeniranje”
    def _build_scan(self):
        self.scan_tab = w = QWidget()
        lay = QVBoxLayout(w)
        row = QHBoxLayout()
        row.addWidget(QLabel("Mesto rada ovog računara:"))
        self.station = QComboBox()
        self.station.setMinimumWidth(260)
        self.station.activated.connect(self._station_picked)
        row.addWidget(self.station)
        row.addStretch(1)
        lay.addLayout(row)
        self.scan = QLineEdit(placeholderText="Skenirajte nalepnicu kasetice, pločice ili kod slučaja – svaka se "
                                              "odmah zapisuje")
        self.scan.returnPressed.connect(self._scanned)
        lay.addWidget(self.scan)
        manual = QHBoxLayout()
        self.m_case = QLineEdit(placeholderText="PH broj, npr. 1234/26")
        self.m_kind = QComboBox()
        for k, label in T.KINDS.items():
            self.m_kind.addItem(label, k)
        self.m_mark = QLineEdit(placeholderText="oznaka kalupa (2, EXT1)")
        self.m_slide = QSpinBox()
        self.m_slide.setRange(1, A.MAX_SLIDE)
        self.m_slide.setPrefix("pločica ")
        self.m_btn = QPushButton("Zapiši")
        self.m_btn.clicked.connect(self._typed)
        for x in (QLabel("Ručno:"), self.m_case, self.m_kind, self.m_mark, self.m_slide, self.m_btn):
            manual.addWidget(x)
        self.m_kind.currentIndexChanged.connect(self._kind)
        self._kind()
        lay.addLayout(manual)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self.done = QListWidget()
        lay.addWidget(self.done, 1)
        self.tabs.addTab(w, "Skeniranje")
        self.tabs.setTabVisible(self.tabs.indexOf(w), T.may_scan(self.user))

    def _kind(self):
        k = self.m_kind.currentData()
        self.m_mark.setEnabled(k != T.CASE)
        self.m_slide.setEnabled(k == A.SLIDE)

    def _station_picked(self, _i):
        ok, _ = guarded(self, T.TITLE, T.set_pc_station, self.conn, self.user, self.station.currentData())
        if ok:
            self._said(f"Mesto rada ovog računara: {self.station.currentText()}.", None)
        self.scan.setFocus()

    def _said(self, text: str, tone: str | None):
        self.status.setText(text)
        theme.set_tone(self.status, tone)

    def record(self, it: T.Item, manual: bool = False) -> bool:
        try:
            row = T.record(self.conn, self.user, self.station.currentData(), it, manual=manual)
        except T.TrackError as e:
            self._said("⚠ " + str(e), "warn")
            return False
        except storage.Errors:
            self._said("⚠ " + DB_AWAY, "warn")
            return False
        line = f"✓ {A.when_text(row['at'])[-5:]}  {it.text()} → {row['station']}"
        li = QListWidgetItem(line)
        theme.set_item_tone(li, "ok")
        self.done.insertItem(0, li)
        self._said(f"Zapisano: {it.text()} – {row['station']}.", "ok")
        return True

    def _scanned(self):
        text = self.scan.text()
        self.scan.clear()
        try:
            it = T.parse(text)
        except T.TrackError as e:
            self._said("⚠ " + str(e), "warn")
            return
        self.record(it)

    def _typed(self):
        try:
            it = T.typed(self.m_case.text(), self.m_kind.currentData(), self.m_mark.text(), self.m_slide.value())
        except T.TrackError as e:
            self._said("⚠ " + str(e), "warn")
            return
        if self.record(it, manual=True):
            self.m_mark.clear()

    # ------------------------------------------------------------ „Pregled slučaja”
    def _build_case(self):
        self.case_tab = w = QWidget()
        lay = QVBoxLayout(w)
        self.c_field = QLineEdit(placeholderText="Skenirajte nalepnicu ili upišite broj slučaja, pa Enter")
        self.c_field.returnPressed.connect(lambda: self.show_case(self.c_field.text()))
        lay.addWidget(self.c_field)
        self.c_info = QLabel("")
        lay.addWidget(self.c_info)
        self.timeline = TimelineView()
        lay.addWidget(self.timeline, 1)
        self.tabs.addTab(w, "Pregled slučaja")

    def show_case(self, text: str) -> None:
        text = (text or "").strip()
        try:
            case = T.parse(text).case
        except T.TrackError:
            case = text
        self.c_info.setText(self.timeline.show_case(self.conn, case))
        self.c_field.clear()
        self.tabs.setCurrentWidget(self.case_tab)

    # ------------------------------------------------------------ „Nije viđeno”
    def _build_unseen(self):
        self.unseen_tab = w = QWidget()
        lay = QVBoxLayout(w)
        self.u_info = QLabel("")
        lay.addWidget(self.u_info)
        self.u_table = _table(["PH broj", "Materijal", "Poslednje mesto", "Viđeno", "Pre (sati)", "Ko"])
        self.u_table.cellDoubleClicked.connect(lambda r, _c: self.show_case(self.u_table.item(r, 0).text()))
        self.u_table.itemSelectionChanged.connect(self._unseen_picked)
        lay.addWidget(self.u_table, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel("Dvoklik na red otvara pregled slučaja."), 1)
        self.u_check = QPushButton("Provereno…")          # v0.156.0 (TR1): off the list with a note, name and time
        self.u_check.setToolTip("Stavka je proverena (npr. nađena, nije ni postojala, vraćena na drugi način): "
                                "uz kratku napomenu skida se sa spiska dok se ponovo ne skenira. Zapisuje se ko i "
                                "kada je proverio.")
        self.u_check.setEnabled(False)
        self.u_check.setVisible(T.may_scan(self.user))
        self.u_check.clicked.connect(self._check_unseen)
        row.addWidget(self.u_check)
        lay.addLayout(row)
        self.tabs.addTab(w, "Nije viđeno")

    def refresh_unseen(self):
        try:
            rows = T.unseen(self.conn)
            hours = T.unseen_hours(self.conn)
        except storage.Errors:
            self.u_info.setText(DB_AWAY)
            return
        self.u_table.setRowCount(0)
        for i, r in enumerate(rows):
            self.u_table.insertRow(i)
            for c, v in enumerate((r["item"].case, r["item"].material(), r["station"], A.when_text(r["at"]),
                                   r["hours"], r["who"])):
                it = _item(v, r["item"] if c == 0 else None)
                theme.set_item_tone(it, "warn")
                self.u_table.setItem(i, c, it)
        self.u_table.resizeColumnsToContents()
        self.u_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.u_info.setText(f"Skenirano, a nije viđeno duže od {hours} h (nije predato patologu ni arhivirano): "
                            f"{len(rows)}")
        theme.set_tone(self.u_info, "warn" if rows else None)
        self._unseen_picked()

    def _unseen_picked(self):
        self.u_check.setEnabled(self.u_table.currentRow() >= 0 and bool(self.u_table.selectedItems()))

    def _check_unseen(self):
        r = self.u_table.currentRow()
        cell = self.u_table.item(r, 0) if r >= 0 else None
        it = cell.data(Qt.UserRole) if cell is not None else None
        if it is None:
            return
        note, ok = QInputDialog.getText(self, "Provereno", f"{it.text()}\nKratka napomena (šta je provereno):")
        if not ok:
            return
        if guarded(self, "Provereno", T.mark_checked, self.conn, self.user, it, note)[0]:
            self.refresh_unseen()

    # ------------------------------------------------------------ „Mesta rada”
    def _build_stations(self):
        self.stations_tab = w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(QLabel("Redosled mesta rada; poslednje mesto na spisku znači „predato” (ne ulazi u „Nije "
                             "viđeno”)."))
        self.s_list = QListWidget()
        lay.addWidget(self.s_list, 1)
        row = QHBoxLayout()
        self.b_add = QPushButton("Novo mesto rada…")
        self.b_add.clicked.connect(self._add)
        self.b_rename = QPushButton("Preimenuj…")
        self.b_rename.clicked.connect(self._rename)
        self.b_up = QPushButton("Gore")
        self.b_up.clicked.connect(lambda: self._move(-1))
        self.b_down = QPushButton("Dole")
        self.b_down.clicked.connect(lambda: self._move(1))
        self.b_active = QPushButton("Izbaci / vrati u upotrebu")
        self.b_active.clicked.connect(self._toggle)
        for b in (self.b_add, self.b_rename, self.b_up, self.b_down, self.b_active):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        hrow = QHBoxLayout()
        hrow.addWidget(QLabel("„Nije viđeno” posle:"))
        self.s_hours = QSpinBox()
        self.s_hours.setRange(T.MIN_HOURS, T.MAX_HOURS)
        self.s_hours.setSuffix(" h")
        hrow.addWidget(self.s_hours)
        b_hours = QPushButton("Sačuvaj")
        b_hours.clicked.connect(self._save_hours)
        hrow.addWidget(b_hours)
        hrow.addStretch(1)
        lay.addLayout(hrow)
        self.tabs.addTab(w, "Mesta rada")
        self.tabs.setTabVisible(self.tabs.indexOf(w), T.may_manage(self.user))

    def refresh_stations(self):
        try:
            rows = T.stations(self.conn, active_only=False)
            mine = T.pc_station(self.conn)
            self.s_hours.setValue(T.unseen_hours(self.conn))
        except storage.Errors:
            return
        keep = self._sel_station()
        self.s_list.clear()
        for r in rows:
            li = QListWidgetItem(r["name"] + ("" if r["active"] else "  (van upotrebe)"))
            li.setData(Qt.UserRole, r["id"])
            if not r["active"]:
                theme.set_item_tone(li, "muted")
            self.s_list.addItem(li)
            if r["id"] == keep:
                self.s_list.setCurrentItem(li)
        self.station.blockSignals(True)
        self.station.clear()
        self.station.addItem("— izaberite —", None)
        for r in rows:
            if r["active"]:
                self.station.addItem(r["name"], r["id"])
        self.station.setCurrentIndex(max(0, self.station.findData(mine["id"])) if mine else 0)
        self.station.blockSignals(False)

    def _sel_station(self):
        li = self.s_list.currentItem() if hasattr(self, "s_list") else None
        return li.data(Qt.UserRole) if li is not None else None

    def _add(self):
        name, ok = QInputDialog.getText(self, "Novo mesto rada", "Naziv:")
        if ok and guarded(self, "Novo mesto rada", T.add_station, self.conn, self.user, name)[0]:
            self.refresh_stations()

    @dbguard.guard(T.TITLE)
    def _rename(self):
        sid = self._sel_station()
        s = T.station(self.conn, sid) if sid else None
        if s is None:
            return
        name, ok = QInputDialog.getText(self, "Preimenuj mesto rada", "Naziv:", text=s["name"])
        if ok and guarded(self, "Preimenuj mesto rada", T.rename_station, self.conn, self.user, sid, name)[0]:
            self.refresh_stations()

    def _move(self, step: int):
        sid = self._sel_station()
        if sid and guarded(self, "Mesta rada", T.move_station, self.conn, self.user, sid, step)[0]:
            self.refresh_stations()

    @dbguard.guard(T.TITLE)
    def _toggle(self):
        sid = self._sel_station()
        s = T.station(self.conn, sid) if sid else None
        if s and guarded(self, "Mesta rada", T.set_station_active, self.conn, self.user, sid, not s["active"])[0]:
            self.refresh_stations()

    def _save_hours(self):
        if guarded(self, "Mesta rada", T.set_unseen_hours, self.conn, self.user, self.s_hours.value())[0]:
            self.refresh_unseen()
