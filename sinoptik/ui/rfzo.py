"""RFZO 4a-1 windows: „RFZO usluge…” (the code sheet for BIRPIS) and „RFZO šifre…” (the Administrator's codes per
workplace and per event). The logic is in sinoptik/rfzo.py; see that module for what is counted and how."""
from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
                               QTabWidget, QVBoxLayout, QWidget)

from .. import lab as L
from .. import rfzo as R
from .. import storage
from ..auth import AuthError, ui_visible
from .. import xlsx_out
from .lab_window import DB_AWAY, PlainDialog
from . import dbguard

ADMIN_TITLE = "RFZO šifre"


def _qdate(day: date) -> QDate:
    return QDate(day.year, day.month, day.day)


def _iso(edit: QDateEdit) -> str:
    return edit.date().toString("yyyy-MM-dd")


def _table(columns) -> QTableWidget:
    t = QTableWidget(0, len(columns))
    t.setHorizontalHeaderLabels(columns)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.verticalHeader().setVisible(False)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    return t


def start_workplace(user) -> str:
    """The technician's own laboratory, else Histolab."""
    labs = L.user_labs(user)
    return R.LAB_WORKPLACE.get(labs[0], "histolab") if len(labs) == 1 else "histolab"


class SheetDialog(PlainDialog):
    """„RFZO usluge”: per PH number and patient ID the codes and counts of a workplace for a day or a period."""

    @dbguard.opening(R.TITLE)
    def __init__(self, db, user, parent=None, today: date | None = None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle(R.TITLE)
        self.resize(1000, 640)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.wp = QComboBox()
        for w in R.workplaces(db.conn):
            self.wp.addItem(w["name"], w["key"])
        self.wp.setCurrentIndex(max(0, self.wp.findData(start_workplace(user))))
        today = today or date.today()
        self.d_from, self.d_to = QDateEdit(_qdate(today)), QDateEdit(_qdate(today))
        for d in (self.d_from, self.d_to):
            d.setCalendarPopup(True)
            d.setDisplayFormat("dd.MM.yyyy.")
            d.dateChanged.connect(lambda _d: self.reload())
        self.wp.currentIndexChanged.connect(lambda _i: self.reload())
        for w in (QLabel("Radno mesto:"), self.wp, QLabel("od"), self.d_from, QLabel("do"), self.d_to):
            top.addWidget(w)
        top.addStretch(1)
        lay.addLayout(top)
        self.table = _table(R.HEADER)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        lay.addWidget(self.table, 3)
        self.fix_label = QLabel("<b>Ispravke</b> – slučajevi uneti u BIRPIS čije su se šifre posle promenile")
        lay.addWidget(self.fix_label)
        self.fixes = _table(("PH broj", "ID pacijenta", "Šifra", "Naziv usluge", "Uneto", "Sada", "Uneto kada"))
        self.fixes.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        lay.addWidget(self.fixes, 1)
        self.miss_label = QLabel("<b>Bez šifre pregleda</b> – dvoklik otvara izbor šifre (4c)")
        lay.addWidget(self.miss_label)
        self.missing = _table(("PH broj", "ID pacijenta", "Šablon"))
        self.missing.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.missing.doubleClicked.connect(lambda _i: self.pick_missing())
        lay.addWidget(self.missing, 1)
        note = QLabel("Šifre se računaju iz završenih narudžbenica laboratorije, odštampanih nalepnica kasetica i "
                      "pločica, ex tempore slučajeva i spoljašnjeg materijala, bez cena. Prikazuju se samo šifre koje "
                      "su označene za ovo radno mesto.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.since = QLabel()                         # 4b: from which day blocks and slides are complete
        self.since.setObjectName("hint")
        self.since.setWordWrap(True)
        lay.addWidget(self.since)
        buttons = QHBoxLayout()
        self.b_mark = QPushButton("Označi kao uneto u BIRPIS")
        self.b_mark.setToolTip("Svi slučajevi sa liste; kasnija promena se pojavljuje među ispravkama")
        self.b_mark.clicked.connect(self.mark_all)
        self.b_fix = QPushButton("Ispravka uneta")
        self.b_fix.setToolTip("Izabrani slučaj iz ispravki je ispravljen u BIRPIS-u")
        self.b_fix.clicked.connect(self.mark_fix)
        self.b_export = QPushButton("Izvoz u Excel…")
        self.b_export.clicked.connect(lambda: self.export())
        self.b_print = QPushButton("Štampa…")
        self.b_print.clicked.connect(self.print_sheet)
        self.b_paste = QPushButton("RFZO unos…")
        self.b_paste.setToolTip("Mali prozor iznad BIRPIS-a: šifre i količine jedna po jedna na klipbordu, svaka "
                                "nalepljena u BIRPIS se sklanja sa liste (4a-2)")
        self.b_paste.clicked.connect(lambda: self.open_paste())
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        for b in (self.b_paste, self.b_mark, self.b_fix, self.b_export, self.b_print):
            buttons.addWidget(b)
        buttons.addStretch(1)
        buttons.addWidget(close)
        lay.addLayout(buttons)
        self.rows, self.fix_rows, self.miss_rows = [], [], []
        self.reload()

    def period(self) -> tuple[str, str]:
        a, b = _iso(self.d_from), _iso(self.d_to)
        return (a, b) if a <= b else (b, a)

    @dbguard.guard(R.TITLE)
    def reload(self):
        wp = self.wp.currentData()
        try:
            self.rows = R.sheet(self.db.conn, wp, *self.period())
            self.fix_rows = R.corrections(self.db.conn, wp)
            from .. import rfzo_pregled as P
            self.miss_rows = P.missing(self.db.conn, *self.period()) if wp == P.WORKPLACE else []
        except storage.Errors:
            QMessageBox.information(self, R.TITLE, DB_AWAY)
            return
        flat = R.flat(self.rows)
        self.table.setRowCount(len(flat))
        for i, row in enumerate(flat):
            for j, v in enumerate(row):
                item = QTableWidgetItem(str(v))
                if j == 5:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(i, j, item)
        self.fixes.setRowCount(len(self.fix_rows))
        for i, f in enumerate(self.fix_rows):
            for j, v in enumerate((f["case_number"], f["patient_id"] or "", f["code"], f["name"], f["was"], f["now"],
                                   f"{f['entered_at'].replace('T', ' ')} · {f['entered_name'] or ''}")):
                self.fixes.setItem(i, j, QTableWidgetItem(str(v)))
        self.missing.setRowCount(len(self.miss_rows))
        for i, m in enumerate(self.miss_rows):
            number = m["num"] + (f" ({m['case_number']})" if m["case_number"] != m["num"] else "")
            for j, v in enumerate((number, m["patient_id"], m["protocol_id"])):
                self.missing.setItem(i, j, QTableWidgetItem(v))
        self.miss_label.setVisible(bool(self.miss_rows))
        self.missing.setVisible(bool(self.miss_rows))
        self.since.setText(R.since_text(self.db.conn))
        self.fix_label.setVisible(bool(self.fix_rows))
        self.fixes.setVisible(bool(self.fix_rows))
        self.b_fix.setVisible(bool(self.fix_rows))
        self.b_mark.setEnabled(any(not r["entered"] or r["changed"] for r in self.rows))

    @dbguard.guard(R.TITLE, default=False)
    def pick_missing(self, code: str | None = None) -> bool:
        """4c: the Pregled code of the chosen number „bez šifre pregleda” (code: picked without the dialog)."""
        from .rfzo_pregled import PickDialog, context_of
        rows = sorted({i.row() for i in self.missing.selectedIndexes()})
        if not rows or rows[0] >= len(self.miss_rows):
            return False
        m = self.miss_rows[rows[0]]
        try:
            case = self.db.get(m["case_id"])
        except storage.Errors:
            QMessageBox.information(self, R.TITLE, DB_AWAY)
            return False
        d = PickDialog(self.db, self.user, m["case_number"], context_of(self.db, case, m["num"]), m["num"], self)
        ok = d.save(code) is not None if code else bool(d.exec())
        self.reload()
        return ok

    def _mark(self, numbers: dict) -> bool:
        """numbers: {PH number: the codes listed for it when the sheet was read} (RF1: stored as they were shown)."""
        try:
            R.mark_entered(self.db.conn, self.user, self.wp.currentData(), numbers)
        except AuthError as e:
            QMessageBox.warning(self, R.TITLE, str(e))
            return False
        except storage.Errors:
            QMessageBox.information(self, R.TITLE, DB_AWAY)
            return False
        self.reload()
        return True

    def mark_all(self, ask: bool = True) -> bool:
        numbers = {r["case_number"]: r["seen"] for r in self.rows if not r["entered"] or r["changed"]}
        if not numbers:
            return False
        if ask and QMessageBox.question(self, R.TITLE, f"Označiti {len(numbers)} slučaj(eva) kao uneto u BIRPIS?") \
                != QMessageBox.Yes:
            return False
        return self._mark(numbers)

    def mark_fix(self) -> bool:
        rows = sorted({i.row() for i in self.fixes.selectedIndexes()})
        numbers = {self.fix_rows[i]["case_number"]: self.fix_rows[i]["seen"] for i in rows if i < len(self.fix_rows)}
        return bool(numbers) and self._mark(numbers)

    def export(self, path: str | None = None) -> str | None:
        wp, (a, b) = self.wp.currentData(), self.period()
        if path is None:
            path, _ = QFileDialog.getSaveFileName(self, "Izvoz u Excel",
                                                  str(Path.home() / R.export_name(self.wp.currentText(), a, b)),
                                                  "Excel (*.xlsx)")
            if not path:
                return None
        try:
            R.export_xlsx(self.db.conn, path, wp, a, b)
        except storage.Errors:
            QMessageBox.information(self, R.TITLE, DB_AWAY)
            return None
        except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
            QMessageBox.warning(self, R.TITLE, xlsx_out.failure(e))
            return None
        return path

    def open_paste(self, **kw):
        """„RFZO unos”: the panel stays open on top of BIRPIS after this window closes."""
        from .rfzo_unos import PastePanel
        panel = PastePanel(self.db, self.user, self.wp.currentData(), *self.period(), parent=self.parentWidget(),
                           **kw)
        if not dbguard.opened(panel):                # OP1: the database was away; this window stays open
            return
        panel.setAttribute(Qt.WA_DeleteOnClose)
        panel.show()
        self.accept()
        return panel

    def html(self) -> str:
        return R.sheet_html(self.db.conn, self.wp.currentData(), *self.period())

    @dbguard.guard(R.TITLE, default=False)
    def print_sheet(self, printer=None) -> bool:
        from PySide6.QtGui import QTextDocument
        from PySide6.QtPrintSupport import QPrintDialog, QPrinter
        if printer is None:
            printer = QPrinter(QPrinter.HighResolution)
            if QPrintDialog(printer, self).exec() != QDialog.Accepted:
                return False
        doc = QTextDocument()
        doc.setHtml(self.html())
        doc.print_(printer)
        return True


class CodeDialog(QDialog):
    """The code (and the unit) of one event."""

    @dbguard.opening(ADMIN_TITLE)
    def __init__(self, conn, row: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("RFZO šifra")
        lay = QFormLayout(self)
        lay.addRow(QLabel(f"<b>{row['label']}</b>"))
        self.code = QComboBox()
        self.code.setEditable(True)
        self.code.setInsertPolicy(QComboBox.NoInsert)
        self.code.addItem("— bez šifre —", "")
        for c in R.codes(conn):
            self.code.addItem(f"{c['code']} – {c['name']}", c["code"])
        self.code.setCurrentIndex(max(0, self.code.findData(row["code"])))
        self.code.completer().setFilterMode(Qt.MatchContains)
        self.code.completer().setCompletionMode(self.code.completer().CompletionMode.PopupCompletion)
        lay.addRow("Šifra:", self.code)
        self.unit = QComboBox()
        for k, text in R.UNITS.items():
            if k != "level" or row["kind"] == "levels":
                self.unit.addItem(text, k)
        self.unit.setCurrentIndex(max(0, self.unit.findData(row["unit"])))
        self.unit.setEnabled(row.get("unit_free", False))
        lay.addRow("Količina:", self.unit)
        bb = QDialogButtonBox()
        bb.addButton("Sačuvaj", QDialogButtonBox.AcceptRole).setDefault(True)
        bb.addButton("Odustani", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addRow(bb)

    def values(self) -> tuple[str, str]:
        i = self.code.findText(self.code.currentText())
        code = self.code.itemData(i) if i >= 0 else self.code.currentText().split(" ")[0]
        return (code or ""), (self.unit.currentData() or "order")


class AdminDialog(QDialog):
    """„RFZO šifre”: which codes each workplace uses, and the code of each BRPIS event."""

    @dbguard.opening(ADMIN_TITLE)
    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle(ADMIN_TITLE)
        self.resize(980, 640)
        lay = QVBoxLayout(self)
        tabs = QTabWidget()
        lay.addWidget(tabs)
        # -- codes per workplace
        page = QWidget()
        h = QHBoxLayout(page)
        left = QVBoxLayout()
        self.wp_list = QListWidget()
        self.wp_list.currentRowChanged.connect(lambda _r: self._show_ticks())
        left.addWidget(QLabel("Radna mesta"))
        left.addWidget(self.wp_list)
        b_add = QPushButton("Novo radno mesto…")
        b_add.clicked.connect(lambda: self.add_workplace())
        left.addWidget(b_add)
        h.addLayout(left, 1)
        right = QVBoxLayout()
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Traži šifru ili naziv…")
        self.filter.textChanged.connect(self._filter)
        right.addWidget(self.filter)
        self.code_list = QListWidget()
        right.addWidget(self.code_list)
        b_save = QPushButton("Sačuvaj šifre radnog mesta")
        b_save.clicked.connect(lambda: self.save_ticks())
        right.addWidget(b_save)
        h.addLayout(right, 3)
        tabs.addTab(page, "Šifre po radnim mestima")
        # -- code of each event
        page2 = QWidget()
        v = QVBoxLayout(page2)
        self.events = _table(("Događaj u BRPIS-u", "Šifra", "Naziv usluge", "Količina"))
        self.events.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.events.doubleClicked.connect(lambda _i: self.edit_event())
        v.addWidget(self.events)
        b_edit = QPushButton("Promeni šifru…")
        b_edit.clicked.connect(lambda: self.edit_event())
        v.addWidget(b_edit, 0, Qt.AlignLeft)
        tabs.addTab(page2, "Šifre događaja")
        # -- BIRPIS (4a-2, „RFZO unos”)
        from .. import rfzo_unos as RU
        cfg = RU.settings(db.conn)
        page3 = QWidget()
        f = QFormLayout(page3)
        self.birpis_title = QLineEdit(cfg["title"])
        self.birpis_exe = QLineEdit(cfg["exe"])
        self.birpis_exe.setPlaceholderText("nije obavezno, npr. birpis.exe")
        self.qty_step = QCheckBox("Posle šifre se lepi i količina (BIRPIS ima polje za količinu)")
        self.qty_step.setChecked(cfg["quantity"])
        f.addRow("Naslov prozora BIRPIS-a sadrži:", self.birpis_title)
        f.addRow("Program BIRPIS-a:", self.birpis_exe)
        f.addRow(self.qty_step)
        hint = QLabel("Šifra se skida sa liste u „RFZO unos” samo kada je nalepljena u prozor čiji naslov sadrži ovaj "
                      "tekst (velika i mala slova svejedno) ili koji pripada ovom programu.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        f.addRow(hint)
        b_birpis = QPushButton("Sačuvaj")
        b_birpis.clicked.connect(lambda: self.save_birpis())
        f.addRow(b_birpis)
        tabs.addTab(page3, "BIRPIS")
        from .rfzo_pregled import SuggestionsTab           # 4c
        self.suggestions = SuggestionsTab(db, user)
        tabs.addTab(self.suggestions, "Predlozi pregleda")
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        lay.addWidget(close, 0, Qt.AlignRight)
        self.names = R.code_names(db.conn)
        self._load_workplaces()
        self._load_events()

    def save_birpis(self) -> bool:
        from .. import rfzo_unos as RU
        try:
            RU.save_settings(self.db.conn, self.user, self.birpis_title.text(), self.birpis_exe.text(),
                             self.qty_step.isChecked())
        except (AuthError, R.RfzoError) as e:
            QMessageBox.warning(self, ADMIN_TITLE, str(e))
            return False
        except storage.Errors:
            QMessageBox.information(self, ADMIN_TITLE, DB_AWAY)
            return False
        return True

    def _load_workplaces(self, select: str | None = None):
        self.wps = R.workplaces(self.db.conn)
        self.wp_list.clear()
        for w in self.wps:
            self.wp_list.addItem(w["name"])
        keys = [w["key"] for w in self.wps]
        self.wp_list.setCurrentRow(keys.index(select) if select in keys else 0)

    @dbguard.guard(ADMIN_TITLE)
    def _show_ticks(self):
        row = self.wp_list.currentRow()
        if row < 0 or row >= len(self.wps):
            return
        chosen = R.ticks(self.db.conn, self.wps[row]["key"])
        self.code_list.clear()
        for c in R.codes(self.db.conn):
            item = QListWidgetItem(f"{c['code']} – {c['name']}  ({c['grp']})")
            item.setData(Qt.UserRole, c["code"])
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if c["code"] in chosen else Qt.Unchecked)
            self.code_list.addItem(item)
        self._filter(self.filter.text())

    def _filter(self, text: str):
        t = (text or "").strip().lower()
        for i in range(self.code_list.count()):
            item = self.code_list.item(i)
            item.setHidden(bool(t) and t not in item.text().lower())

    def checked(self) -> list[str]:
        return [self.code_list.item(i).data(Qt.UserRole) for i in range(self.code_list.count())
                if self.code_list.item(i).checkState() == Qt.Checked]

    def save_ticks(self) -> bool:
        row = self.wp_list.currentRow()
        if row < 0:
            return False
        try:
            R.set_ticks(self.db.conn, self.user, self.wps[row]["key"], self.checked())
        except (AuthError, R.RfzoError) as e:
            QMessageBox.warning(self, ADMIN_TITLE, str(e))
            return False
        except storage.Errors:
            QMessageBox.information(self, ADMIN_TITLE, DB_AWAY)
            return False
        return True

    @dbguard.guard(ADMIN_TITLE)
    def add_workplace(self, name: str | None = None) -> str | None:
        if name is None:
            name, ok = QInputDialog.getText(self, ADMIN_TITLE, "Naziv radnog mesta:")
            if not ok:
                return None
        try:
            key = R.add_workplace(self.db.conn, self.user, name)
        except (AuthError, R.RfzoError) as e:
            QMessageBox.warning(self, ADMIN_TITLE, str(e))
            return None
        self._load_workplaces(key)
        return key

    def _load_events(self):
        self.event_rows = R.event_rows(self.db.conn)
        self.events.setRowCount(len(self.event_rows))
        for i, r in enumerate(self.event_rows):
            unit = R.UNITS[r["unit"]] if r["code"] else ""
            for j, v in enumerate((r["label"], r["code"] or "— bez šifre —", self.names.get(r["code"], ""), unit)):
                self.events.setItem(i, j, QTableWidgetItem(v))

    @dbguard.guard(ADMIN_TITLE, default=False)
    def edit_event(self, values: tuple[str, str] | None = None) -> bool:
        rows = sorted({i.row() for i in self.events.selectedIndexes()})
        if not rows:
            return False
        row = self.event_rows[rows[0]]
        if values is None:
            d = CodeDialog(self.db.conn, row, self)
            if not d.exec():
                return False
            values = d.values()
        try:
            R.set_code(self.db.conn, self.user, row["key"], *values)
        except (AuthError, R.RfzoError) as e:
            QMessageBox.warning(self, ADMIN_TITLE, str(e))
            return False
        except storage.Errors:
            QMessageBox.information(self, ADMIN_TITLE, DB_AWAY)
            return False
        self._load_events()
        self.events.selectRow(rows[0])
        return True


def show_sheet(parent, db, user) -> None:
    if ui_visible(user, "rfzo_sheet"):
        SheetDialog(db, user, parent).exec()


def show_admin(parent, db, user) -> None:
    if ui_visible(user, "rfzo_admin"):
        AdminDialog(db, user, parent).exec()
