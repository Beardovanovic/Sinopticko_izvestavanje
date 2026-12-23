"""„Temperature” in the windows (L4; the rules are in sinoptik/temp_log.py).

- The board's toolbar: „Temperature…” and, next to it, the badge „Temperature: N nije upisano” while today's readings
  of the user's benches are missing (no pop-ups). Both open the entry window.
- The entry window (EntryDialog): today's points of the user's benches with a number field each; a value out of
  range turns the warning colour and asks for „Preduzeta mera”. From it: „Mesečni list…” and, for the Administrator,
  „Merna mesta…” and „Preduzete mere…”.
- The monthly sheet (SheetDialog): per point or per bench, print, PDF, Excel and the sign-off „Pregledao/la”.
No colours here: the windows use the theme of the program (tone "warn").
"""
from __future__ import annotations

import socket
from datetime import date
from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QTableWidget,
                               QTableWidgetItem, QTextBrowser, QVBoxLayout, QWidget)

from .. import temp_log as T
from ..auth import ui_visible
from .. import xlsx_out
from . import theme
from .lab_window import PlainDialog, guarded
from . import dbguard

TITLE = "Temperature"


def may_enter(user) -> bool:
    return bool(T.user_benches(user)) and (user is None or user.can("lab_work"))


def may_manage(user) -> bool:
    return user is None or user.can("lab_registry")


def _host() -> str:
    try:
        return socket.gethostname()
    except OSError:
        return ""


# ---------------------------------------------------------------- the board's hook
class Badge(QLabel):
    """„Temperature: N nije upisano” on the board's toolbar; a click opens the entry window."""

    def __init__(self, board):
        super().__init__()
        self.board = board
        self.setObjectName("tempBadge")
        self.setContentsMargins(8, 0, 8, 0)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Današnja merenja temperature koja još nisu upisana – kliknite za upis")
        theme.set_tone(self, "warn")
        self.action = None
        self.count = 0

    def mousePressEvent(self, e):
        open_entry(self.board)

    @dbguard.quietly("tabla laboratorije")
    def refresh(self) -> None:
        board = self.board
        try:
            self.count = len(T.missing(board.db.conn, board.user)) if may_enter(board.user) else 0
        except Exception:  # noqa: BLE001 - the share is away for a moment; the board says so itself
            return
        self.setText(f"<b>{T.badge_text(self.count)}</b>" if self.count else "")
        if self.action is not None:
            self.action.setVisible(bool(self.count))


def install(board, toolbar, before=None):
    """Puts „Temperature…” and its badge on the board's toolbar (lab_window.LabWindow._build)."""
    from PySide6.QtGui import QAction
    a = QAction(T.BUTTON, board)
    a.setToolTip(T.BUTTON_TIP)
    a.triggered.connect(lambda: open_entry(board))
    if before is not None:
        toolbar.insertAction(before, a)
    else:
        toolbar.addAction(a)
    badge = Badge(board)
    badge.action = toolbar.insertWidget(before, badge) if before is not None else toolbar.addWidget(badge)
    badge.action.setVisible(False)
    board.a_temp, board.temp_badge = a, badge
    return a


def update_board(board) -> None:
    """After a change of the user (or the database): the action's visibility and the badge."""
    if getattr(board, "a_temp", None) is None:
        return
    board.a_temp.setVisible(may_enter(board.user))
    board.temp_badge.refresh()


def open_entry(board) -> None:
    if not getattr(board, "can_act", True) or not may_enter(board.user):
        return
    EntryDialog(board.db, board.user, board).exec()
    update_board(board)


# ---------------------------------------------------------------- the entry window
class _Row:
    def __init__(self, p: dict):
        self.p = p
        r = p["reading"]
        self.name = QLabel(f"<b>{p['label']}</b><br><small>{p['kind_label']} · {p['frequency_label'].lower()}</small>")
        self.range = QLabel(p["range_label"] + (f"<br>{p['humidity_label']}" if p["humidity_label"] else ""))
        self.value = QLineEdit(T.fmt(r["value"], "") if r else "")
        self.value.setPlaceholderText("°C")
        self.value.setMaximumWidth(90)
        self.value.setToolTip(f"Temperatura u °C, dozvoljeno {p['range_label']}")
        self.humidity = None
        if p["h_min"] is not None:
            self.humidity = QLineEdit(T.fmt(r["humidity"], "") if r and r["humidity"] is not None else "")
            self.humidity.setPlaceholderText("%")
            self.humidity.setMaximumWidth(70)
            self.humidity.setToolTip(f"Vlažnost u %, dozvoljeno {p['humidity_label']}")
        self.action = QComboBox()
        self.action.setEditable(True)
        self.action.setInsertPolicy(QComboBox.NoInsert)
        self.action.lineEdit().setMaxLength(T.MAX_ACTION)
        self.action.lineEdit().setPlaceholderText(T.ACTION_LABEL + " (obavezno van opsega)")
        self.action.setMinimumWidth(240)
        self.state = QLabel()
        self.state.setWordWrap(True)

    def texts(self) -> tuple[str, str, str]:
        return (self.value.text().strip(), self.humidity.text().strip() if self.humidity else "",
                self.action.currentText().strip())

    def is_out(self) -> bool:
        try:
            v = T.parse_number(self.value.text())
            h = T.parse_number(self.humidity.text()) if self.humidity else None
        except T.TempError:
            return False
        return T.out_of_range(v, self.p["t_min"], self.p["t_max"]) or \
            T.out_of_range(h, self.p["h_min"], self.p["h_max"])

    def changed(self) -> bool:
        r = self.p["reading"]
        v, h, a = self.texts()
        if r is None:
            return bool(v or h)
        try:
            nv = T.parse_number(v)
            nh = T.parse_number(h) if self.humidity else None
        except T.TempError:
            return True
        return nv != r["value"] or (self.humidity is not None and nh != r["humidity"]) or \
            (self.is_out() and a != (r["action"] or ""))


class EntryDialog(PlainDialog):
    """Today's readings of the user's benches. „Sačuvaj” writes every row that changed; a row that cannot be
    written keeps the window open with its text, so nothing typed is lost."""

    @dbguard.opening()
    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.rows: list[_Row] = []
        self.setWindowTitle(f"{TITLE} – {date.today():%d.%m.%Y.}")
        self.resize(980, 620)
        lay = QVBoxLayout(self)
        self.intro = QLabel("Upišite današnja merenja. Vreme i korisnik se čuvaju sami. Današnje merenje može da se "
                            "ispravi; prethodna vrednost ostaje zapisana.")
        self.intro.setWordWrap(True)
        lay.addWidget(self.intro)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        lay.addWidget(self.scroll, 1)
        bottom = QHBoxLayout()
        self.sheet_btn = QPushButton("Mesečni list…")
        self.sheet_btn.clicked.connect(self.show_sheet)
        bottom.addWidget(self.sheet_btn)
        self.points_btn = QPushButton("Merna mesta…")
        self.points_btn.clicked.connect(self.show_points)
        self.actions_btn = QPushButton("Preduzete mere…")
        self.actions_btn.clicked.connect(self.show_actions)
        for b in (self.points_btn, self.actions_btn):
            b.setVisible(may_manage(user))
            bottom.addWidget(b)
        bottom.addStretch(1)
        self.save_btn = QPushButton("Sačuvaj")
        self.save_btn.clicked.connect(self.save)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.reject)
        bottom.addWidget(self.save_btn)
        bottom.addWidget(close)
        lay.addLayout(bottom)
        self.load()

    @dbguard.guard()
    def load(self) -> None:
        self.rows = []
        items = T.today_list(self.db.conn, self.user)
        choices = T.actions(self.db.conn)
        body = QWidget()
        grid = QGridLayout(body)
        grid.setColumnStretch(4, 1)
        line = 0
        if not items:
            grid.addWidget(QLabel("Nema mernih mesta za vaše radno mesto. Merna mesta dodaje administrator "
                                  "(„Merna mesta…”)."), 0, 0)
        bench = None
        for p in items:
            if p["bench"] != bench:
                bench = p["bench"]
                head = QLabel(f"<b>{T.BENCHES[bench]}</b>")
                head.setContentsMargins(0, 8 if line else 0, 0, 2)
                grid.addWidget(head, line, 0, 1, 6)
                line += 1
            row = _Row(p)
            row.action.addItems(choices)
            row.action.setCurrentText(p["reading"]["action"] or "" if p["reading"] else "")
            grid.addWidget(row.name, line, 0)
            grid.addWidget(row.range, line, 1)
            grid.addWidget(row.value, line, 2)
            if row.humidity is not None:
                grid.addWidget(row.humidity, line, 3)
            grid.addWidget(row.action, line, 4)
            grid.addWidget(row.state, line, 5)
            row.value.textEdited.connect(lambda _t, r=row: self._check(r))
            if row.humidity is not None:
                row.humidity.textEdited.connect(lambda _t, r=row: self._check(r))
            self.rows.append(row)
            self._check(row)
            line += 1
        grid.setRowStretch(line, 1)
        self.scroll.setWidget(body)
        self.save_btn.setEnabled(bool(items))

    def _check(self, row: _Row) -> None:
        """The value's colour, the „Preduzeta mera” field and the line of state, as the user types."""
        out = row.is_out()
        theme.set_tone(row.value, "warn" if out else None)
        if row.humidity is not None:
            theme.set_tone(row.humidity, "warn" if out else None)
        row.action.setEnabled(out)
        r, p = row.p["reading"], row.p
        if out:
            text, tone = f"<b>{T.OUT_TEXT}</b> – upišite „{T.ACTION_LABEL}”", "warn"
        elif r is not None:
            text, tone = (f"upisano {T.time_text(r['at'])}, {r['by_name'] or r['by_user'] or ''}"
                          + (" (ispravljeno)" if r["corrects"] else "")), "ok"
        elif p["missing"]:
            text, tone = T.MISSING_TEXT, "warn"
        else:
            text, tone = "danas nije obavezno", "muted"
        row.state.setText(text)
        theme.set_tone(row.state, tone)

    def save(self) -> bool:
        conn, host, saved = self.db.conn, _host(), 0
        for row in self.rows:
            if not row.changed():
                continue
            v, h, a = row.texts()
            if row.p["reading"] is not None and not v:
                QMessageBox.warning(self, TITLE, f"„{row.p['label']}”: upisana vrednost se ne briše, samo ispravlja.")
                row.value.setFocus()
                return False
            ok, rid = guarded(self, TITLE, T.record, conn, self.user, row.p["id"], v, h or None, a, host=host)
            if not ok:
                (row.action if row.is_out() and not a else row.value).setFocus()
                self._reload_keep()
                return False
            saved += rid is not None
        self.load()
        if saved:
            self.intro.setText(f"Sačuvano: {saved}. " + ("Sva današnja merenja su upisana."
                                                         if not any(r.p["missing"] for r in self.rows) else
                                                         "Neka današnja merenja još nisu upisana."))
        return True

    def _reload_keep(self) -> None:
        """After a refused row: the rows already written show as written; what is typed stays."""
        typed = {row.p["id"]: row.texts() for row in self.rows}
        self.load()
        for row in self.rows:
            v, h, a = typed.get(row.p["id"], ("", "", ""))
            row.value.setText(v)
            if row.humidity is not None:
                row.humidity.setText(h)
            row.action.setCurrentText(a)
            self._check(row)

    def reject(self):
        if any(r.changed() for r in self.rows):
            if QMessageBox.question(self, TITLE, "Neka merenja nisu sačuvana. Zatvoriti bez čuvanja?") \
                    != QMessageBox.Yes:
                return
        super().reject()

    def show_sheet(self) -> None:
        benches = T.user_benches(self.user)
        SheetDialog(self.db, self.user, f"bench:{benches[0]}" if benches else None, self).exec()

    def show_points(self) -> None:
        PointsDialog(self.db, self.user, self).exec()
        self._reload_keep()

    def show_actions(self) -> None:
        ActionsDialog(self.db, self.user, self).exec()
        self._reload_keep()


# ---------------------------------------------------------------- the Administrator: measuring points
class PointDialog(QDialog):
    """One measuring point. Written on OK (temp_log.add_point / edit_point); stays open when something is wrong."""

    @dbguard.opening()
    def __init__(self, db, user, p: dict | None = None, parent=None):
        super().__init__(parent)
        self.db, self.user, self.p = db, user, p
        self.point_id = p["id"] if p else None
        self.setWindowTitle("Merno mesto" if p is None else f"Merno mesto – {p['label']}")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.kind = QComboBox()
        for k, label in T.KINDS.items():
            self.kind.addItem(label, k)
        form.addRow("Vrsta:", self.kind)
        self.bench = QComboBox()
        for k, label in T.BENCHES.items():
            self.bench.addItem(label, k)
        form.addRow("Radno mesto:", self.bench)
        self.device = QComboBox()
        self.device.addItem("— nije aparat sa spiska —", None)
        try:
            devices = db.lab.devices(active_only=False)
        except Exception:  # noqa: BLE001
            devices = []
        for d in devices:
            if d["active"] or (p and p["device_id"] == d["id"]):
                self.device.addItem(d["name"] + ("" if d["active"] else " (uklonjen sa spiska)"), d["id"])
        self.device.setToolTip("Aparat sa spiska „Aparati…”: naziv se ne upisuje ponovo")
        form.addRow("Aparat:", self.device)
        self.name = QLineEdit()
        self.name.setMaxLength(T.MAX_NAME)
        self.name.setPlaceholderText("npr. Frižider za antitela 1, Sala za sečenje")
        form.addRow("Naziv:", self.name)
        self.t_min, self.t_max = self._spin(-100, 300, "°C"), self._spin(-100, 300, "°C")
        trow = QHBoxLayout()
        trow.addWidget(QLabel("od"))
        trow.addWidget(self.t_min)
        trow.addWidget(QLabel("do"))
        trow.addWidget(self.t_max)
        trow.addStretch(1)
        form.addRow("Dozvoljena temperatura:", trow)
        self.humidity_box = QGroupBox("Vlažnost (samo prostorija, nije obavezno)")
        self.humidity_box.setCheckable(True)
        self.humidity_box.setChecked(False)
        self.h_min, self.h_max = self._spin(0, 100, "%"), self._spin(0, 100, "%")
        hrow = QHBoxLayout(self.humidity_box)
        hrow.addWidget(QLabel("od"))
        hrow.addWidget(self.h_min)
        hrow.addWidget(QLabel("do"))
        hrow.addWidget(self.h_max)
        hrow.addStretch(1)
        form.addRow(self.humidity_box)
        self.frequency = QComboBox()
        for k, label in T.FREQUENCIES.items():
            self.frequency.addItem(label, k)
        form.addRow("Merenje:", self.frequency)
        self.note = QLineEdit()
        self.note.setMaxLength(T.MAX_NOTE)
        form.addRow("Napomena:", self.note)
        lay.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self.device.currentIndexChanged.connect(self._device_changed)
        if p is None:
            self._kind_changed()
            self.h_min.setValue(T.DEFAULT_HUMIDITY[0])
            self.h_max.setValue(T.DEFAULT_HUMIDITY[1])
        else:
            self.kind.setCurrentIndex(max(0, self.kind.findData(p["kind"])))
            self.bench.setCurrentIndex(max(0, self.bench.findData(p["bench"])))
            self.device.setCurrentIndex(max(0, self.device.findData(p["device_id"])) if p["device_id"] else 0)
            self.name.setText(p["name"] or "")
            self.t_min.setValue(p["t_min"])
            self.t_max.setValue(p["t_max"])
            self.humidity_box.setChecked(p["h_min"] is not None)
            self.h_min.setValue(p["h_min"] if p["h_min"] is not None else T.DEFAULT_HUMIDITY[0])
            self.h_max.setValue(p["h_max"] if p["h_max"] is not None else T.DEFAULT_HUMIDITY[1])
            self.frequency.setCurrentIndex(max(0, self.frequency.findData(p["frequency"])))
            self.note.setText(p["note"] or "")
        self._device_changed()
        self.humidity_box.setVisible(self.kind.currentData() == T.ROOM)

    @staticmethod
    def _spin(lo, hi, unit):
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setDecimals(1)
        s.setSingleStep(0.5)
        s.setSuffix(f" {unit}")
        return s

    def _kind_changed(self, _i=None):
        kind = self.kind.currentData()
        self.humidity_box.setVisible(kind == T.ROOM)
        if self.p is None and kind in T.DEFAULT_RANGES:       # a new point: the usual range, the Admin corrects it
            lo, hi = T.DEFAULT_RANGES[kind]
            self.t_min.setValue(lo)
            self.t_max.setValue(hi)

    def _device_changed(self, _i=None):
        linked = self.device.currentData() is not None
        self.name.setEnabled(not linked)
        if linked:
            self.name.setText(self.device.currentText())

    def values(self) -> dict:
        room = self.kind.currentData() == T.ROOM and self.humidity_box.isChecked()
        return {"name": self.name.text(), "kind": self.kind.currentData(), "bench": self.bench.currentData(),
                "device_id": self.device.currentData(), "t_min": self.t_min.value(), "t_max": self.t_max.value(),
                "h_min": self.h_min.value() if room else None, "h_max": self.h_max.value() if room else None,
                "frequency": self.frequency.currentData(), "note": self.note.text()}

    def accept(self):
        if self.point_id is None:
            ok, pid = guarded(self, "Merno mesto", T.add_point, self.db.conn, self.user, **self.values())
            if ok:
                self.point_id = pid
        else:
            ok, _ = guarded(self, "Merno mesto", T.edit_point, self.db.conn, self.point_id, self.user, **self.values())
        if ok:
            super().accept()


class PointsDialog(PlainDialog):
    """„Merna mesta”: the Administrator's list of measuring points."""

    COLUMNS = ("Merno mesto", "Vrsta", "Radno mesto", "Opseg", "Vlažnost", "Merenje", "Stanje")

    @dbguard.opening()
    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle("Merna mesta temperature")
        self.resize(900, 480)
        lay = QVBoxLayout(self)
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.itemSelectionChanged.connect(self._enable)
        self.table.cellDoubleClicked.connect(lambda *_a: self.edit())
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.add_btn = QPushButton("Dodaj…")
        self.add_btn.clicked.connect(self.add)
        self.edit_btn = QPushButton("Izmeni…")
        self.edit_btn.clicked.connect(self.edit)
        self.toggle_btn = QPushButton("Povuci iz upotrebe")
        self.toggle_btn.clicked.connect(self.toggle)
        self.remove_btn = QPushButton("Obriši")
        self.remove_btn.setToolTip("Merno mesto bez merenja se briše; sa merenjima se samo povlači iz upotrebe")
        self.remove_btn.clicked.connect(self.remove)
        for b in (self.add_btn, self.edit_btn, self.toggle_btn, self.remove_btn):
            row.addWidget(b)
        row.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self.load()

    @dbguard.guard()
    def load(self, select: int | None = None) -> None:
        self.items = T.points(self.db.conn, active_only=False)
        self.table.setRowCount(len(self.items))
        for i, p in enumerate(self.items):
            for j, text in enumerate((p["label"], p["kind_label"], p["bench_label"], p["range_label"],
                                      p["humidity_label"], p["frequency_label"],
                                      "u upotrebi" if p["active"] else "povučeno")):
                item = QTableWidgetItem(text)
                if not p["active"]:
                    theme.set_item_tone(item, "inactive")
                self.table.setItem(i, j, item)
            if p["id"] == select:
                self.table.selectRow(i)
        self.table.resizeColumnsToContents()
        self._enable()

    def current(self) -> dict | None:
        i = self.table.currentRow()
        return self.items[i] if 0 <= i < len(self.items) and self.table.selectedItems() else None

    def _enable(self):
        p = self.current()
        for b in (self.edit_btn, self.toggle_btn, self.remove_btn):
            b.setEnabled(p is not None)
        self.toggle_btn.setText("Vrati u upotrebu" if p is not None and not p["active"] else "Povuci iz upotrebe")

    def add(self):
        d = PointDialog(self.db, self.user, None, self)
        if d.exec():
            self.load(d.point_id)

    def edit(self):
        p = self.current()
        if p is not None:
            d = PointDialog(self.db, self.user, p, self)
            if d.exec():
                self.load(p["id"])

    def toggle(self):
        p = self.current()
        if p is not None and guarded(self, "Merna mesta", T.set_point_active, self.db.conn, p["id"],
                                     not p["active"], self.user)[0]:
            self.load(p["id"])

    def remove(self):
        p = self.current()
        if p is None or QMessageBox.question(self, "Merna mesta", f"Ukloniti merno mesto „{p['label']}”?") \
                != QMessageBox.Yes:
            return
        ok, how = guarded(self, "Merna mesta", T.remove_point, self.db.conn, p["id"], self.user)
        if ok:
            if how == "retired":
                QMessageBox.information(self, "Merna mesta", "Merno mesto ima upisana merenja, pa je samo povučeno "
                                                             "iz upotrebe; merenja ostaju u mesečnim listovima.")
            self.load(p["id"])


class ActionsDialog(QDialog):
    """„Preduzete mere”: the pick-list, one per line (the Administrator)."""

    @dbguard.opening()
    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle("Preduzete mere")
        self.resize(480, 360)
        lay = QVBoxLayout(self)
        hint = QLabel("Ponuđene mere kada je vrednost van opsega, jedna u redu. Tehničar može da upiše i svoj tekst.")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.text = QPlainTextEdit("\n".join(T.actions(db.conn)))
        lay.addWidget(self.text, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def accept(self):
        if guarded(self, "Preduzete mere", T.set_actions, self.db.conn, self.text.toPlainText(), self.user)[0]:
            super().accept()


# ---------------------------------------------------------------- the monthly sheet
class SheetDialog(PlainDialog):
    """„Mesečni list”: a month of one point or one bench; Štampaj…, PDF…, Excel… and „Pregledao/la”."""

    @dbguard.opening()
    def __init__(self, db, user, scope: str | None = None, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.sheet: dict | None = None
        self.setWindowTitle("Temperature – mesečni list")
        self.resize(1000, 720)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.scope = QComboBox()
        benches = T.user_benches(user)
        for b in benches:
            self.scope.addItem(f"{T.BENCHES[b]} – sva merna mesta", f"bench:{b}")
        for p in T.points(db.conn, benches, active_only=False):
            self.scope.addItem(f"{p['label']} ({p['bench_label']})" + ("" if p["active"] else " – povučeno"),
                               f"point:{p['id']}")
        if scope:
            self.scope.setCurrentIndex(max(0, self.scope.findData(scope)))
        top.addWidget(QLabel("Prikaz:"))
        top.addWidget(self.scope, 1)
        self.month = QDateEdit(QDate.currentDate())
        self.month.setDisplayFormat("MM.yyyy.")
        self.month.setCalendarPopup(True)
        self.month.setMaximumDate(QDate.currentDate())
        top.addWidget(QLabel("Mesec:"))
        top.addWidget(self.month)
        lay.addLayout(top)
        self.view = QTextBrowser()
        lay.addWidget(self.view, 1)
        row = QHBoxLayout()
        self.print_btn = QPushButton("Štampaj…")
        self.print_btn.clicked.connect(self.print_sheet)
        self.pdf_btn = QPushButton("Sačuvaj PDF…")
        self.pdf_btn.clicked.connect(self.save_pdf)
        self.excel_btn = QPushButton("Izvoz u Excel…")
        self.excel_btn.clicked.connect(self.save_excel)
        self.sign_btn = QPushButton(f"{T.SIGN_LABEL}…")
        self.sign_btn.setToolTip("Administrator potvrđuje da je pregledao mesečni list")
        self.sign_btn.clicked.connect(self.sign)
        self.sign_btn.setVisible(may_manage(user))
        for b in (self.print_btn, self.pdf_btn, self.excel_btn, self.sign_btn):
            row.addWidget(b)
        row.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self.scope.currentIndexChanged.connect(lambda _i: self.load())
        self.month.dateChanged.connect(lambda _d: self.load())
        self.print_btn.setVisible(ui_visible(user, "print") if user is not None else True)
        self.load()

    def month_key(self) -> str:
        return self.month.date().toString("yyyy-MM")

    @dbguard.guard()
    def load(self) -> None:
        scope = self.scope.currentData()
        if not scope:
            self.sheet = None
            self.view.setHtml("<p>Nema mernih mesta.</p>")
        else:
            self.sheet = T.month_sheet(self.db.conn, scope, self.month_key())
            self.view.setHtml(T.sheet_html(self.sheet))
        has = self.sheet is not None
        for b in (self.print_btn, self.pdf_btn, self.excel_btn):
            b.setEnabled(has)
        self.sign_btn.setEnabled(has and not self.sheet["signoff"])
        self.sign_btn.setText(T.SIGN_LABEL + ("" if has and self.sheet["signoff"] else "…"))

    def print_sheet(self) -> None:
        if self.sheet is None:
            return
        from PySide6.QtPrintSupport import QPrintDialog, QPrinter
        from .lab_orders import _document
        printer = QPrinter(QPrinter.HighResolution)
        dlg = QPrintDialog(printer, self)
        dlg.setWindowTitle("Štampa mesečnog lista temperatura")
        if dlg.exec() == QDialog.Accepted:
            _document(T.sheet_html(self.sheet)).print_(printer)

    def save_pdf(self) -> None:
        if self.sheet is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Sačuvaj PDF", str(Path.home() / T.export_name(self.sheet)
                                                                      .replace(".xlsx", ".pdf")), "PDF (*.pdf)")
        if path:
            from .lab_orders import html_to_pdf
            ok, data = guarded(self, TITLE, html_to_pdf, T.sheet_html(self.sheet))
            if ok:
                Path(path).write_bytes(data)

    def save_excel(self) -> None:
        if self.sheet is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Izvoz u Excel", str(Path.home() / T.export_name(self.sheet)),
                                              "Excel (*.xlsx)")
        if path:
            try:
                T.export_xlsx(self.sheet, path)
            except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
                QMessageBox.warning(self, TITLE, xlsx_out.failure(e))

    def sign(self) -> None:
        if self.sheet is None:
            return
        if QMessageBox.question(self, T.SIGN_LABEL,
                                f"Potvrditi pregled mesečnog lista „{self.sheet['label']}” za "
                                f"{self.sheet['month_label']}?") != QMessageBox.Yes:
            return
        if guarded(self, T.SIGN_LABEL, T.sign_off, self.db.conn, self.user, self.sheet["scope"],
                   self.sheet["month"])[0]:
            self.load()
