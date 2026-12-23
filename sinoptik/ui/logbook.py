"""„Dnevnik specijalizanta” in the windows (the rules are in sinoptik/logbook.py).

- User menu (name · level ▾) → „Dnevnik specijalizanta…”: a resident sees their own logbook, a pathologist and the
  Administrator pick any resident; other levels do not see it.
- The window: resident, period (Od – Do); the summary line; counts by organ system and type (a click on a count lists
  its cases below); the cases with the specialist's changes; double click opens the case under the usual access rule;
  „Izmene…” shows item by item the resident's value beside the signed value.
- „Excel…” for everyone who sees the logbook (the resident their own), „Štampaj…” and „Sačuvaj PDF…” (the page for the
  specialisation booklet) only for levels that print.
No colours here: changed rows are in bold.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDateEdit, QDialog,
                               QFileDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton, QSplitter,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import logbook as LB
from .. import storage
from .. import xlsx_out
from . import dbguard

DB_AWAY = "Baza podataka trenutno nije dostupna. Pokušajte ponovo za trenutak."
CASE_COLUMNS = ["Datum", "Broj slučaja", "Organski sistem", "Vrsta", "Makroskopski opis", "Izmene specijaliste"]


def _user(win):
    return getattr(win, "user", None)


def _date_edit(d: QDate) -> QDateEdit:
    e = QDateEdit(d)
    e.setCalendarPopup(True)
    e.setDisplayFormat("dd.MM.yyyy.")
    return e


def _iso(d: QDate) -> str:
    return d.toString("yyyy-MM-dd")


def _table(header: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(header))
    t.setHorizontalHeaderLabels(header)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.verticalHeader().setVisible(False)
    t.horizontalHeader().setStretchLastSection(True)
    return t


def _item(value, bold: bool = False, center: bool = False) -> QTableWidgetItem:
    it = QTableWidgetItem("" if value is None else str(value))
    if bold:
        f = QFont(it.font())
        f.setBold(True)
        it.setFont(f)
    if center:
        it.setTextAlignment(Qt.AlignCenter)
    return it


# ---------------------------------------------------------------- the reporting window
def install(win) -> None:
    """User menu → „Dnevnik specijalizanta…”; shown by apply_role through win._role_options["logbook"]."""
    menu = getattr(win, "user_menu", None)
    if menu is None:                                   # no users (single-user use): no logbook
        return
    first = next((a for a in menu.actions() if a.isSeparator()), None)
    a = win.a_logbook = menu.addAction(LB.ACTION, lambda: show_window(win))
    if first is not None:                              # before the separator and the version line
        menu.removeAction(a)
        menu.insertAction(first, a)
    a.setToolTip("Broj slučajeva specijalizanta po organu i vrsti i izmene specijaliste")
    win._role_options["logbook"] = [a]


class LogbookWindow(QDialog):
    """Resident and period, counts, cases and the specialist's changes."""

    def __init__(self, db, protocols: dict, user=None, parent=None, open_case=None):
        super().__init__(parent)
        self.db, self.protocols, self.user, self.open_case = db, protocols, user, open_case
        self.book: dict | None = None
        self.shown: list[dict] = []
        self.setWindowTitle(LB.TITLE)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.who = QComboBox()
        self.who.setMinimumWidth(220)
        today = QDate.currentDate()
        self.date_from = _date_edit(QDate(today.year(), 1, 1))
        self.date_to = _date_edit(today)
        top.addWidget(QLabel("Specijalizant:"))
        top.addWidget(self.who)
        top.addWidget(QLabel("Od:"))
        top.addWidget(self.date_from)
        top.addWidget(QLabel("Do:"))
        top.addWidget(self.date_to)
        top.addStretch(1)
        lay.addLayout(top)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.summary)
        split = QSplitter(Qt.Vertical)
        self.counts = _table(LB.COUNT_HEADER)
        self.counts.setSelectionMode(QAbstractItemView.SingleSelection)
        self.counts.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.counts.setToolTip("Klik na broj prikazuje te slučajeve ispod")
        self.counts.currentCellChanged.connect(lambda r, c, _r, _c: self._count_picked(r, c))
        split.addWidget(self.counts)
        below = QWidget()
        bl = QVBoxLayout(below)
        bl.setContentsMargins(0, 0, 0, 0)
        self.list_head = QLabel()
        bl.addWidget(self.list_head)
        self.cases = _table(CASE_COLUMNS)
        self.cases.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.cases.setSelectionMode(QAbstractItemView.SingleSelection)
        self.cases.cellDoubleClicked.connect(lambda r, _c: self.open_row(r))
        self.cases.itemSelectionChanged.connect(self._sync_buttons)
        for c in range(len(CASE_COLUMNS) - 1):
            self.cases.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeToContents)
        bl.addWidget(self.cases, 1)
        split.addWidget(below)
        split.setStretchFactor(1, 2)
        lay.addWidget(split, 1)
        note = QLabel("Dvoklik otvara slučaj. „Izmene…” upoređuje poslednju sačuvanu verziju specijalizanta pre "
                      "predaje sa potpisanom verzijom (makroskopski opis se ne broji među stavkama).")
        note.setWordWrap(True)
        lay.addWidget(note)
        row = QHBoxLayout()
        mk = lambda text, slot: (b := QPushButton(text), b.clicked.connect(slot), row.addWidget(b))[0]
        self.b_diff = mk("Izmene…", self.show_diff)
        row.addStretch(1)
        self.b_excel = mk("Excel…", self.save_excel)
        self.b_print = mk("Štampaj…", self.print_page)
        self.b_pdf = mk("Sačuvaj PDF…", self.save_pdf)
        self.b_close = mk("Zatvori", self.close)
        lay.addLayout(row)
        printing = LB.may_print(user)
        self.b_print.setVisible(printing)
        self.b_pdf.setVisible(printing)
        self.fill_residents()
        self.who.currentIndexChanged.connect(lambda _i: self.reload())
        self._dates = dbguard.Debounce(self, self.reload)    # SU1: one read after the date stops changing
        self.date_from.dateChanged.connect(self._dates)
        self.date_to.dateChanged.connect(self._dates)
        self.resize(1100, 720)
        self.reload()

    # ---- data
    def fill_residents(self) -> None:
        current = self.who.currentData()
        self.who.blockSignals(True)
        self.who.clear()
        try:
            people = LB.residents(self.db.conn, self.user)
        except storage.Errors:
            people = []
        for username, name in people:
            self.who.addItem(name, username)
        i = self.who.findData(current) if current is not None else -1
        self.who.setCurrentIndex(i if i >= 0 else 0)
        self.who.setEnabled(LB.may_pick(self.user) and self.who.count() > 1)
        self.who.blockSignals(False)

    def username(self) -> str | None:
        return self.who.currentData()

    def reload(self) -> None:
        dates = getattr(self, "_dates", None)
        if dates is not None and dates.pending:
            dates.timer.stop()                               # this read is the one the date change waited for
        name = self.username()
        self.book = None
        if not name:
            self.summary.setText("Nema specijalizanata sa pripremljenim slučajevima.")
            self._fill_counts()
            self._show_cases(None, None)
            return
        a, b = sorted((_iso(self.date_from.date()), _iso(self.date_to.date())))
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.book = LB.build(self.db.conn, self.protocols, name, a, b, self.user)
        except LB.LogbookError as e:
            self.summary.setText(str(e))
        except storage.Errors:
            self.summary.setText(DB_AWAY)
        finally:
            QApplication.restoreOverrideCursor()
        if self.book is not None:
            self.summary.setText("<br>".join(LB.summary_lines(self.book["summary"])))
        self._fill_counts()
        self._show_cases(None, None)

    def _fill_counts(self) -> None:
        rows = LB.count_rows(self.book["counts"]) if self.book else []
        self.counts.blockSignals(True)
        self.counts.clearSelection()
        self.counts.setRowCount(len(rows))
        for r, values in enumerate(rows):
            last = r == len(rows) - 1
            for c, v in enumerate(values):
                self.counts.setItem(r, c, _item(v, bold=last, center=c > 0))
        self.counts.resizeColumnsToContents()
        self.counts.blockSignals(False)

    def _count_picked(self, row: int, col: int) -> None:
        if not self.book or row < 0:
            return
        organs = [o for o, _ in self.book["counts"]["rows"]]
        organ = organs[row] if row < len(organs) else None          # the last row: every organ
        keys = [None] + [k for k, _ in LB.TYPES] + ["total", LB.GROSS_TYPE[0]]
        kind = keys[col] if 0 <= col < len(keys) else None
        self._show_cases(organ, kind)

    def _show_cases(self, organ: str | None, kind: str | None) -> None:
        cases = LB.cases_of(self.book["cases"], organ, kind) if self.book else []
        self.shown = cases
        what = [organ or "svi organski sistemi",
                LB.TYPE_LABEL.get(kind, "sve vrste") if kind not in (None, "total") else "sve vrste"]
        self.list_head.setText(f"<b>Slučajevi</b> ({len(cases)}) – {', '.join(what)}")
        self.cases.setRowCount(len(cases))
        for r, c in enumerate(cases):
            values = [LB.fmt_date(c["day"]), c["case_number"], c["organ"], LB.TYPE_LABEL.get(c["type"], c["type"]),
                      "da" if c["gross"] else "", LB.change_text(c)]
            for col, v in enumerate(values):
                self.cases.setItem(r, col, _item(v))
        self._sync_buttons()

    def selected(self) -> dict | None:
        r = self.cases.currentRow()
        return self.shown[r] if 0 <= r < len(self.shown) and self.cases.selectedItems() else None

    def _sync_buttons(self) -> None:
        sel = self.selected()
        self.b_diff.setEnabled(sel is not None and sel["cmp"] == LB.CMP_DONE)
        has = bool(self.book and self.book["cases"])
        for b in (self.b_excel, self.b_print, self.b_pdf):
            b.setEnabled(has)

    # ---- actions
    def open_row(self, row: int) -> None:
        if 0 <= row < len(self.shown) and self.open_case is not None:
            self.open_case(self.shown[row]["id"])

    def show_diff(self) -> None:
        sel = self.selected()
        if sel is not None and sel["cmp"] == LB.CMP_DONE:
            DiffDialog(sel, self).exec()

    def save_excel(self, path: str | None = None) -> None:
        if not self.book or not self.book["cases"]:
            return
        if not path:
            path, _ = QFileDialog.getSaveFileName(self, "Sačuvaj Excel",
                                                  str(Path.home() / LB.export_name(self.book, "xlsx")),
                                                  "Excel (*.xlsx)")
        if not path:
            return
        try:
            LB.to_xlsx(path, self.book)
        except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
            QMessageBox.warning(self, LB.TITLE, xlsx_out.failure(e))

    def html(self) -> str:
        who = getattr(self.user, "display", "") if self.user is not None else ""
        return LB.print_html(self.book, who)

    @dbguard.guard(LB.TITLE)
    def print_page(self) -> None:
        if not self.book or not LB.may_print(self.user):
            return
        try:
            from PySide6.QtPrintSupport import QPrintDialog, QPrinter
        except ImportError:
            QMessageBox.warning(self, LB.TITLE, "Štampa nije dostupna u ovoj instalaciji programa.")
            return
        from .lab_orders import _document
        printer = QPrinter(QPrinter.HighResolution)
        dlg = QPrintDialog(printer, self)
        dlg.setWindowTitle(LB.PRINT_TITLE)
        if dlg.exec() == QDialog.Accepted:
            _document(self.html()).print_(printer)

    def save_pdf(self, path: str | None = None) -> None:
        if not self.book or not LB.may_print(self.user):
            return
        if not path:
            path, _ = QFileDialog.getSaveFileName(self, "Sačuvaj PDF",
                                                  str(Path.home() / LB.export_name(self.book, "pdf")), "PDF (*.pdf)")
        if not path:
            return
        from .. import lab as L
        from .lab_orders import html_to_pdf
        try:
            Path(path).write_bytes(html_to_pdf(self.html()))
        except (OSError, L.LabError) as e:
            QMessageBox.warning(self, LB.TITLE, f"PDF nije sačuvan: {e}")


class DiffDialog(QDialog):
    """One case: item, the resident's value, the signed value; the diagnosis of both versions."""

    def __init__(self, case: dict, parent=None):
        super().__init__(parent)
        self.case = case
        d = case["diff"]
        self.setWindowTitle(f"Izmene specijaliste – {case['case_number']}")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        lay = QVBoxLayout(self)
        head = QLabel(f"<b>{case['case_number']}</b> · {case['protocol']}<br>"
                      f"Izmenjeno stavki: <b>{d['changed']}</b> od {d['answered']} · Dijagnoza: "
                      + (f"<b>izmenjena</b> (~{d['dx_share']} % teksta)" if d["dx_changed"] else "bez izmene"))
        head.setWordWrap(True)
        lay.addWidget(head)
        self.only = QCheckBox("Samo izmenjene stavke")
        self.only.setChecked(True)
        self.only.toggled.connect(lambda _on: self.fill())
        lay.addWidget(self.only)
        self.table = _table(LB.ITEM_HEADER[1:])
        self.table.setWordWrap(True)
        hh = self.table.horizontalHeader()
        hh.setStretchLastSection(False)
        for c, width in ((0, 170), (1, 220)):
            hh.setSectionResizeMode(c, QHeaderView.Interactive)
            self.table.setColumnWidth(c, width)
        for c in (2, 3):                               # the two versions side by side, equally wide
            hh.setSectionResizeMode(c, QHeaderView.Stretch)
        lay.addWidget(self.table, 1)
        b = QPushButton("Zatvori")
        b.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(b)
        lay.addLayout(row)
        self.resize(1000, 600)
        self.fill()

    def rows(self) -> list[tuple[list[str], bool]]:
        d = self.case["diff"]
        out = [([i["section"], i["label"], i["before"], i["after"]], i["changed"]) for i in d["items"]
               if i["changed"] or not self.only.isChecked()]
        if d["dx_changed"] or not self.only.isChecked():
            out.append((["Dijagnoza", "Dijagnoza / zaključak", d["dx_before"], d["dx_after"]], d["dx_changed"]))
        return out

    def fill(self) -> None:
        rows = self.rows()
        self.table.setRowCount(len(rows))
        for r, (values, changed) in enumerate(rows):
            for c, v in enumerate(values):
                self.table.setItem(r, c, _item(v, bold=changed))
        self.table.resizeRowsToContents()


def show_window(win) -> LogbookWindow | None:
    if not LB.may_view(_user(win)):
        return None
    w = getattr(win, "_logbook_window", None)
    if w is None:
        def open_case(cid):
            if cid != win.case_id:
                if not win._confirm_discard():
                    return
                win.open_case(cid)
            win.raise_()
            win.activateWindow()
        w = win._logbook_window = LogbookWindow(win.db, win.protocols, _user(win), win, open_case=open_case)
        w.setModal(False)
    else:
        w.user = _user(win)
        w.fill_residents()
        w.reload()
    w.show()
    w.raise_()
    w.activateWindow()
    return w
