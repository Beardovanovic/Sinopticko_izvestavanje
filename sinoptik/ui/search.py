"""Search screen: free text + variable conditions (AND / OR), filters, result table, Excel / CSV export."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QDate, QSettings, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QCompleter, QDateEdit, QDialog,
                               QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton,
                               QRadioButton, QScrollArea, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout,
                               QWidget)

from .. import search_export as SE
from .. import xlsx_out
from . import dbguard

OPS = {"number": [("=", "="), ("≠", "!="), (">", ">"), ("≥", ">="), ("<", "<"), ("≤", "<="), ("odgovoreno", "answered")],
       "category": [("=", "="), ("≠", "!="), ("sadrži", "contains"), ("odgovoreno", "answered")],
       "text": [("sadrži", "contains"), ("odgovoreno", "answered")]}


def _variable_combo(db, parent) -> QComboBox:
    cb = QComboBox(parent)
    cb.setEditable(True)
    cb.setInsertPolicy(QComboBox.NoInsert)
    cb.addItem("", None)
    for v in sorted(db.variables.values(), key=lambda v: (-len({s.split(':')[0] for s in v.sources}), v.label)):
        n = len({s.split(':')[0] for s in v.sources})
        cb.addItem(f"{v.label}  [{v.group}{', ' + str(n) + ' prot.' if n > 1 else ''}]", v.name)
    comp = QCompleter(cb.model(), cb)
    comp.setCaseSensitivity(Qt.CaseInsensitive)
    comp.setFilterMode(Qt.MatchContains)
    cb.setCompleter(comp)
    cb.setMinimumWidth(340)
    return cb


class ConditionRow(QWidget):
    removed = Signal(object)

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.var = _variable_combo(db, self)
        self.op = QComboBox(self)
        self.value = QComboBox(self)
        self.value.setEditable(True)
        self.value.setMinimumWidth(220)
        self.unit = QLabel(self)
        rm = QToolButton(self, text="✕")
        rm.setToolTip("Ukloni uslov")
        rm.clicked.connect(lambda: self.removed.emit(self))
        for w in (self.var, self.op, self.value, self.unit, rm):
            lay.addWidget(w)
        lay.addStretch()
        self.var.currentIndexChanged.connect(self._var_changed)
        self.op.currentIndexChanged.connect(lambda: self.value.setEnabled(self.op.currentData() != "answered"))

    @dbguard.guard()
    def _var_changed(self):
        name = self.var.currentData()
        v = self.db.variables.get(name) if name else None
        vtype = v.vtype if v else "category"
        self.op.clear()
        for label, op in OPS[vtype]:
            self.op.addItem(label, op)
        self.value.clear()
        self.unit.setText(v.unit or "" if v else "")
        if v and vtype == "category":
            for code, text, n in self.db.distinct_values(name):
                self.value.addItem(f"{text}  ({n})", code)

    def condition(self) -> dict | None:
        name = self.var.currentData()
        if not name:
            return None
        op = self.op.currentData()
        if op == "answered":
            return {"variable": name, "op": op}
        idx = self.value.currentIndex()
        typed = self.value.currentText().strip()
        val = self.value.itemData(idx) if idx >= 0 and self.value.itemText(idx) == typed else typed
        if val in (None, ""):
            return None
        return {"variable": name, "op": op, "value": val}


class SearchWindow(QDialog):
    openCase = Signal(int)

    @dbguard.opening()
    def __init__(self, db, protocols: dict, parent=None):
        super().__init__(parent)
        self.db, self.protocols = db, protocols
        self.settings = QSettings("IOV", "Sinoptik")
        self.setWindowTitle("Pretraga slučajeva")
        self.resize(1250, 760)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        lay = QVBoxLayout(self)

        self.text = QLineEdit(placeholderText="Tekst u izveštaju, broj slučaja ili ID pacijenta "
                                              "(bez obzira na dijakritike; „adeno” nalazi „adenokarcinom”)")
        # ENT1 (code review 2): Enter here reaches the default button „Traži” – connecting returnPressed as well ran
        # every search twice
        lay.addWidget(self.text)

        # conditions
        self.cond_box = QVBoxLayout()
        holder = QWidget()
        holder.setLayout(self.cond_box)
        self.cond_box.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(holder)
        scroll.setMaximumHeight(170)
        lay.addWidget(QLabel("<b>Uslovi po varijablama</b> (ista varijabla u svim protokolima)"))
        lay.addWidget(scroll)
        row = QHBoxLayout()
        add = QPushButton("+ Dodaj uslov")
        add.clicked.connect(lambda: self.add_condition())
        row.addWidget(add)
        self.all_rb, self.any_rb = QRadioButton("svi uslovi (I)"), QRadioButton("bar jedan uslov (ILI)")
        self.all_rb.setChecked(True)
        grp = QButtonGroup(self)
        grp.addButton(self.all_rb)
        grp.addButton(self.any_rb)
        row.addWidget(self.all_rb)
        row.addWidget(self.any_rb)
        row.addSpacing(24)
        row.addWidget(QLabel("Dodatna kolona:"))
        self.extra = _variable_combo(db, self)
        row.addWidget(self.extra)
        addc = QPushButton("Dodaj")
        addc.clicked.connect(self.add_column)
        row.addWidget(addc)
        self.extra_cols: list[str] = []
        self.extra_label = QLabel()
        row.addWidget(self.extra_label, 1)
        lay.addLayout(row)

        # filters
        row = QHBoxLayout()
        self.protocol = QComboBox()
        self.protocol.addItem("Svi protokoli", None)
        for p in sorted(protocols.values(), key=lambda p: (p.category, p.title)):
            self.protocol.addItem(f"{p.title}  [{p.category}]", p.id)
        self.status = QComboBox()
        for label, val in (("Svi statusi", None), ("Finalizovani", "final"), ("Nacrti", "draft")):
            self.status.addItem(label, val)
        self.path = QComboBox()
        self.path.addItem("Svi patolozi", None)
        for u in db.users.all():
            self.path.addItem(u.display, u.username)
        self.d_from, self.d_to = QDateEdit(QDate.currentDate().addYears(-1)), QDate.currentDate()
        self.d_to = QDateEdit(self.d_to)
        for d in (self.d_from, self.d_to):
            d.setCalendarPopup(True)
            d.setDisplayFormat("dd.MM.yyyy.")
        self.use_from, self.use_to = QCheckBox("od"), QCheckBox("do")
        for w in (QLabel("Protokol:"), self.protocol, self.status, self.path, self.use_from, self.d_from,
                  self.use_to, self.d_to):
            row.addWidget(w)
        row.addStretch()
        go = QPushButton("Traži")
        go.setDefault(True)
        go.clicked.connect(self.run)
        row.addWidget(go)
        lay.addLayout(row)

        self.count = QLabel()
        lay.addWidget(self.count)
        self.table = QTableWidget(0, 0)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSortingEnabled(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.doubleClicked.connect(self._open)
        lay.addWidget(self.table, 1)

        row = QHBoxLayout()
        self.pseudo = QCheckBox("Zameni ID pacijenta šifrom (izvoz za istraživanje)")
        self.pseudo.setChecked(True)
        row.addWidget(self.pseudo)
        row.addStretch()
        for text, kind in (("Izvoz u Excel", "xlsx"), ("Izvoz u CSV", "csv")):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, k=kind: self.export(k))
            row.addWidget(b)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.close)
        row.addWidget(close)
        lay.addLayout(row)

        self.rows: list[ConditionRow] = []
        self.case_ids: list[int] = []
        self.add_condition()

    # ------------------------------------------------------------ conditions
    @dbguard.guard()
    def add_condition(self):
        r = ConditionRow(self.db, self)
        r.removed.connect(self._remove)
        self.cond_box.insertWidget(self.cond_box.count() - 1, r)
        self.rows.append(r)
        return r

    def _remove(self, r):
        self.rows.remove(r)
        r.setParent(None)
        r.deleteLater()

    @dbguard.guard()
    def add_column(self):
        name = self.extra.currentData()
        if name and name not in self.extra_cols:
            self.extra_cols.append(name)
            self.extra_label.setText("Kolone: " + ", ".join(self.db.variables[n].label for n in self.extra_cols))
            if self.case_ids:
                self._fill()

    def conditions(self) -> list[dict]:
        return [c for c in (r.condition() for r in self.rows) if c]

    def columns(self) -> list[str]:
        cols = []
        for c in self.conditions():
            if c["variable"] not in cols:
                cols.append(c["variable"])
        return cols + [c for c in self.extra_cols if c not in cols]

    # ------------------------------------------------------------ search
    @dbguard.guard()
    def run(self):
        conds = self.conditions()
        try:
            self.case_ids = self.db.search_values(
                conds, "all" if self.all_rb.isChecked() else "any", protocol_id=self.protocol.currentData(),
                status=self.status.currentData(), pathologist=self.path.currentData(), text=self.text.text(),
                date_from=self.d_from.date().toString("yyyy-MM-dd") if self.use_from.isChecked() else None,
                date_to=self.d_to.date().toString("yyyy-MM-dd") + "T23:59:59" if self.use_to.isChecked() else None)
        except (ValueError, TypeError) as e:
            QMessageBox.warning(self, "Pretraga", f"Neispravan uslov: {e}")
            return
        self._fill()

    def _fill(self):
        kept: list[int] = []
        self.header, self.data = SE.build_table(self.db, self.case_ids, self.columns(), self.protocols, kept=kept)
        self.case_ids = kept                     # SR2: a found draft deleted meanwhile no longer shifts the ids
        self.table.setSortingEnabled(False)
        self.table.clear()
        self.table.setColumnCount(len(self.header))
        self.table.setHorizontalHeaderLabels(self.header)
        self.table.setRowCount(len(self.data))
        for i, (cid, row) in enumerate(zip(self.case_ids, self.data)):
            for j, v in enumerate(row):
                it = QTableWidgetItem(v)
                if j == 0:
                    it.setData(Qt.UserRole, cid)
                self.table.setItem(i, j, it)
        self.table.resizeColumnsToContents()
        self.table.setSortingEnabled(True)
        self.count.setText(f"Pronađeno slučajeva: {len(self.data)}")

    def _open(self, index):
        it = self.table.item(index.row(), 0)
        if it is not None:
            self.openCase.emit(it.data(Qt.UserRole))

    # ------------------------------------------------------------ export
    def export(self, kind: str):
        if not self.case_ids:
            QMessageBox.information(self, "Izvoz", "Nema rezultata za izvoz – prvo pokrenite pretragu.")
            return
        header, rows = SE.build_table(self.db, self.case_ids, self.columns(), self.protocols,
                                      pseudonymize=self.pseudo.isChecked())
        start = Path(self.settings.value("export_dir", str(Path.home()))) / f"pretraga.{kind}"
        path, _ = QFileDialog.getSaveFileName(self, "Izvoz rezultata", str(start), f"*.{kind}")
        if not path:
            return
        try:
            if kind == "xlsx":           # C39: only the number variables become Excel numbers, codes stay text
                SE.to_xlsx(path, header, rows, numeric=SE.numeric_columns(self.db, self.columns()))
            else:
                SE.to_csv(path, header, rows)
        except ImportError:
            QMessageBox.warning(self, "Izvoz", "Za Excel izvoz potreban je paket openpyxl – koristite CSV.")
            return
        except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
            QMessageBox.warning(self, "Izvoz", xlsx_out.failure(e))
            return
        self.settings.setValue("export_dir", str(Path(path).parent))
        QMessageBox.information(self, "Izvoz", f"Sačuvano {len(rows)} slučajeva:\n{path}")
