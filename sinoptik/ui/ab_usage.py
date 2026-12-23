"""„Potrošnja antitela…” (Imunolab): the window of antibody usage, its settings, the stock and the export.

The logic is in sinoptik/ab_usage.py; this is only the window. See that module for what is counted and how.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
                               QMessageBox, QPushButton, QRadioButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from .. import ab_usage as U
from .. import lab as L
from .. import storage
from .. import xlsx_out
from .lab_window import DB_AWAY, PlainDialog
from . import dbguard

TITLE = "Potrošnja antitela"
PERIOD_NAMES = {1: "Poslednji mesec", 3: "Poslednja 3 meseca", 6: "Poslednjih 6 meseci", 12: "Poslednjih 12 meseci"}
COLUMNS = ("Antitelo", "µl za celu pločicu", "Pločica", "Utrošeno", "Pločica pre", "Utrošeno pre", "Promena", "p",
           "Zaliha", "Dovoljno za")


def _d(day: date) -> str:
    return f"{day:%d.%m.%Y.}"


def area_box(line: dict) -> QComboBox:
    """The mark of one slide: cela pločica / 2/3 / 1/3."""
    box = QComboBox()
    for key, text in U.AREAS.items():
        box.addItem(text, key)
    box.setCurrentIndex(max(0, box.findData(U.area_of(line))))
    box.setToolTip("Koliko pločice pokriva tkivo – toliko se antitela troši (podešava Imunolab u „Potrošnja "
                   "antitela…”)")
    return box


class AreaDialog(QDialog):
    """„Površina…” of a finished IHC card: the mark of each slide."""

    @dbguard.opening()
    def __init__(self, order: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Površina pločica")
        lay = QVBoxLayout(self)
        where = L.place_text(order)
        lay.addWidget(QLabel(f"<b>{order['case_number']}</b>" + (f" · {where}" if where else "")))
        form = QFormLayout()
        self.boxes = {}
        for a in order["antibodies"]:
            self.boxes[a["n"]] = area_box(a)
            form.addRow(f"{a['n']}. {a['name']}:", self.boxes[a["n"]])
        lay.addLayout(form)
        bb = QDialogButtonBox()
        bb.addButton("Sačuvaj", QDialogButtonBox.AcceptRole).setDefault(True)
        bb.addButton("Odustani", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def values(self) -> dict:
        return {"areas": {n: b.currentData() for n, b in self.boxes.items()}}


def edit_areas(board, order_id: int) -> bool:
    """From a finished card of the board."""
    try:
        o = board.db.lab.get(order_id)
    except storage.Errors:
        board._db_away()
        return False
    if o is None or o["kind"] != "antibodies":
        return False

    def save(v):
        try:
            U.set_areas(board.db.lab, order_id, board.user, v["areas"])
        except U.UsageError as e:
            raise L.LabError(str(e)) from None
    return board._ask(AreaDialog(o, board), save)


class VolumeDialog(QDialog):
    """How much one slide of an antibody takes: µl for a whole slide, and the % of it for 1/3 and 2/3."""

    @dbguard.opening()
    def __init__(self, antibody: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Količina po pločici – {antibody['name']}")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.whole = QLineEdit(U.fmt_num(antibody["whole_ul"], 1).removesuffix(",0")
                               if antibody.get("whole_ul") is not None else "")
        self.whole.setPlaceholderText("npr. 150")
        form.addRow("Cela pločica (µl):", self.whole)
        self.third = QLineEdit(U.fmt_num(U.pct_of(antibody, "1/3"), 0))
        form.addRow("1/3 pločice (% cele):", self.third)
        self.two = QLineEdit(U.fmt_num(U.pct_of(antibody, "2/3"), 0))
        form.addRow("2/3 pločice (% cele):", self.two)
        lay.addLayout(form)
        hint = QLabel("Ako 1/3 i 2/3 pločice troše više nego srazmerno (npr. najmanja kap aparata), upišite svoj "
                      "procenat. Promena važi za pločice od sada; završene kartice zadržavaju svoju količinu.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        bb = QDialogButtonBox()
        bb.addButton("Sačuvaj", QDialogButtonBox.AcceptRole).setDefault(True)
        bb.addButton("Odustani", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def values(self) -> dict:
        return {"whole": self.whole.text(), "pct_third": self.third.text(), "pct_two_thirds": self.two.text()}


class StockDialog(QDialog):
    """Stock of an antibody: the amount counted now, or what was received."""

    @dbguard.opening()
    def __init__(self, antibody: dict, left: float | None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Zaliha – {antibody['name']}")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Sada po evidenciji: " + (f"<b>{U.fmt_ul(left)}</b>" if left is not None
                                                       else "zaliha još nije upisana")))
        self.add = QRadioButton("Prijem – stiglo je još (dodaje se)")
        self.count = QRadioButton("Stanje – prebrojano je, ima ukupno (zamenjuje evidenciju)")
        (self.add if left is not None else self.count).setChecked(True)
        lay.addWidget(self.add)
        lay.addWidget(self.count)
        form = QFormLayout()
        self.amount = QLineEdit()
        self.amount.setPlaceholderText("µl, npr. 1000")
        form.addRow("Količina (µl):", self.amount)
        self.note = QLineEdit()
        self.note.setPlaceholderText("npr. nova bočica, lot …")
        form.addRow("Napomena:", self.note)
        self.lot = QLineEdit()                   # L2: a receipt with a new lot – it then needs verification
        self.lot.setMaxLength(L.MAX_DETAIL)
        self.lot.setPlaceholderText(f"sada: {antibody['lot']}" if antibody.get("lot") else "nije obavezno")
        self.lot.setToolTip("Ako je stigao novi lot: upišite ga – zamenjuje lot u upotrebi i čeka verifikaciju")
        form.addRow("Novi lot:", self.lot)
        self.expires = QLineEdit()
        self.expires.setPlaceholderText("rok novog lota, npr. 31.03.2028.")
        form.addRow("Rok trajanja novog lota:", self.expires)
        self.add.toggled.connect(self.lot.setEnabled)
        self.add.toggled.connect(self.expires.setEnabled)
        self.lot.setEnabled(self.add.isChecked())
        self.expires.setEnabled(self.add.isChecked())
        lay.addLayout(form)
        bb = QDialogButtonBox()
        bb.addButton("Sačuvaj", QDialogButtonBox.AcceptRole).setDefault(True)
        bb.addButton("Odustani", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def values(self) -> dict:
        return {"kind": "add" if self.add.isChecked() else "set", "amount": self.amount.text(),
                "note": self.note.text()}

    def new_lot(self) -> tuple[str, str]:
        """(lot, rok) of a receipt with a new lot; ("", "") when none was typed."""
        if not self.add.isChecked():
            return "", ""
        return " ".join(self.lot.text().split()), self.expires.text().strip()


class PeriodDialog(QDialog):
    """The period of the Excel export (from – to)."""

    @dbguard.opening()
    def __init__(self, parent=None, today_: date | None = None):
        super().__init__(parent)
        self.setWindowTitle("Izvoz u Excel")
        today_ = today_ or date.today()
        start = today_.replace(day=1)
        lay = QFormLayout(self)
        self.d_from = QDateEdit(QDate(start.year, start.month, start.day))
        self.d_to = QDateEdit(QDate(today_.year, today_.month, today_.day))
        for d in (self.d_from, self.d_to):
            d.setCalendarPopup(True)
            d.setDisplayFormat("dd.MM.yyyy.")
        lay.addRow("Od:", self.d_from)
        lay.addRow("Do:", self.d_to)
        bb = QDialogButtonBox()
        bb.addButton("Izvezi…", QDialogButtonBox.AcceptRole).setDefault(True)
        bb.addButton("Odustani", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addRow(bb)

    def period(self) -> tuple[str, str]:
        a, b = self.d_from.date().toString(Qt.ISODate), self.d_to.date().toString(Qt.ISODate)
        return (a, b) if a <= b else (b, a)


class UsageDialog(PlainDialog):
    @dbguard.opening()
    def __init__(self, db, user, parent=None, today_: date | None = None):
        super().__init__(parent)
        self.db, self.user, self.today = db, user, today_
        self.rows: list[dict] = []
        self.setWindowTitle(TITLE)
        self.resize(1180, 720)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("Period:"))
        self.months = QComboBox()
        for m in U.WINDOWS:
            self.months.addItem(PERIOD_NAMES[m], m)
        self.months.setCurrentIndex(1)                  # 3 months
        self.months.currentIndexChanged.connect(lambda _i: self.reload())
        top.addWidget(self.months)
        self.range_label = QLabel()
        self.range_label.setObjectName("hint")
        top.addWidget(self.range_label, 1)
        lay.addLayout(top)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self._selection)
        self.table.doubleClicked.connect(lambda _i: self.edit_volume())
        lay.addWidget(self.table, 3)
        lay.addWidget(QLabel("<b>Predlozi</b> – porast potrošnje veći od 10 % ili statistički značajan (p &lt; 0,05) "
                             "prema prethodnom periodu iste dužine"))
        self.suggest = QListWidget()
        self.suggest.setWordWrap(True)
        lay.addWidget(self.suggest, 1)
        note = QLabel(f"Procenat se ne računa dok oba perioda nemaju bar {U.MIN_EACH} pločica, a test dok zajedno "
                      f"nemaju bar {U.MIN_TOTAL}. „Dovoljno za” je prema potrošnji u poslednja 3 meseca. Svako antitelo "
                      "jedne narudžbenice je jedna pločica; računa se dan kada je otišla na bojenje.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        lay.addWidget(note)
        buttons = QHBoxLayout()
        self.b_volume = QPushButton("Količina po pločici…")
        self.b_volume.clicked.connect(self.edit_volume)
        self.b_stock = QPushButton("Zaliha…")
        self.b_stock.clicked.connect(self.edit_stock)
        self.b_export = QPushButton("Izvoz u Excel…")
        self.b_export.clicked.connect(lambda: self.export())
        refresh = QPushButton("Osveži")
        refresh.clicked.connect(self.reload)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        for b in (self.b_volume, self.b_stock, self.b_export, refresh):
            buttons.addWidget(b)
        buttons.addStretch(1)
        buttons.addWidget(close)
        lay.addLayout(buttons)
        self.reload()

    # ------------------------------------------------------------------ the table
    def reload(self):
        m = self.months.currentData()
        try:
            self.rows = U.overview(self.db.conn, m, self.today)
            tips = U.suggestions(self.db.conn, self.today)
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return
        cur, prev = U.periods(m, self.today)
        self.range_label.setText(f"{_d(cur[0])} – {_d(cur[1])}, poređeno sa {_d(prev[0])} – {_d(prev[1])}")
        keep = self._selected()
        self.table.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            change = U.fmt_pct(r["change"]) if r["change"] is not None else ("novo" if r["slides"] else "")
            if r["flags"]:
                change = "▲ " + change
            cells = (r["name"], U.fmt_ul(r["whole_ul"]) or "nije upisano", str(r["slides"]), U.fmt_ul(r["ul"]),
                     str(r["prev_slides"]), U.fmt_ul(r["prev_ul"]), change, U.fmt_p(r["p"]),
                     U.fmt_ul(r["left"]) if r["left"] is not None else "nije upisana", U.days_text(r["days_left"]))
            for j, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if j and j not in (1, 8, 9):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if r["flags"]:
                    f = item.font()
                    f.setBold(True)
                    item.setFont(f)
                    item.setToolTip(U.sentence(r))
                elif j == 6 and r["change"] is not None and not r["by_volume"]:
                    item.setToolTip("Promena po broju pločica (količina po pločici nije upisana)")
                self.table.setItem(i, j, item)
        if keep is not None:
            i = next((i for i, r in enumerate(self.rows) if r["id"] == keep["id"]), -1)
            if i >= 0:
                self.table.selectRow(i)
        self.suggest.clear()
        for t in tips:
            self.suggest.addItem(f"{PERIOD_NAMES[t['months']]}: {t['text']}")
        if not tips:
            self.suggest.addItem("Nijedno antitelo ne pokazuje porast potrošnje.")
        self._selection()

    def _selected(self) -> dict | None:
        rows = {i.row() for i in self.table.selectedIndexes()}
        return self.rows[min(rows)] if rows and min(rows) < len(self.rows) else None

    def _selection(self):
        on = self._selected() is not None
        self.b_volume.setEnabled(on)
        self.b_stock.setEnabled(on)

    @dbguard.guard()
    def _antibody(self) -> dict | None:
        r = self._selected()
        return self.db.lab.antibody(r["id"]) if r else None

    def _ask(self, dialog, save) -> bool:
        while dialog.exec():
            try:
                save(dialog.values())
                self.reload()
                return True
            except (U.UsageError, L.LabError) as e:
                QMessageBox.warning(self, TITLE, str(e))
            except storage.Errors:
                QMessageBox.information(self, TITLE, DB_AWAY)
                return False
        return False

    @dbguard.guard(text=dbguard.AWAY_SAVE)
    def edit_volume(self):
        a = self._antibody()
        if a:
            self._ask(VolumeDialog(a, self), lambda v: U.set_volume(self.db.lab, a["id"], self.user, **v))

    @dbguard.guard(text=dbguard.AWAY_SAVE)
    def edit_stock(self):
        a = self._antibody()
        if a:
            dialog = StockDialog(a, U.left(self.db.conn, a), self)

            def save(v):
                U.parse_amount(v["amount"], "Količina", allow_zero=(v["kind"] == "set"))    # before the lot
                lot, expires = dialog.new_lot()
                if lot and lot != (a.get("lot") or ""):      # L2: the new lot replaces the one in use
                    try:
                        self.db.lab.set_antibody_details(a["id"], self.user, clone=a.get("clone") or "",
                                                         maker=a.get("maker") or "", lot=lot, expires=expires)
                    except L.LabError as e:
                        raise U.UsageError(str(e)) from None
                U.add_stock(self.db.lab, a["id"], self.user, **v)
            self._ask(dialog, save)

    def export(self, path: str | None = None, period: tuple[str, str] | None = None) -> str | None:
        if period is None:
            d = PeriodDialog(self, self.today)
            if not d.exec():
                return None
            period = d.period()
        if path is None:
            path, _ = QFileDialog.getSaveFileName(self, "Izvoz u Excel", str(Path.home() / U.export_name(*period)),
                                                  "Excel (*.xlsx)")
            if not path:
                return None
        try:
            U.export_xlsx(self.db.conn, path, *period)
        except storage.Errors:
            QMessageBox.information(self, TITLE, DB_AWAY)
            return None
        except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
            QMessageBox.warning(self, TITLE, xlsx_out.failure(e))
            return None
        QMessageBox.information(self, TITLE, f"Sačuvano: {path}")
        return path
