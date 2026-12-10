"""Nuklearna medicina, v0.124.0: the „Laboratorijski nalazi” section of the thyroid form and the Administrator's
„Referentni opsezi (hormoni i antitela)…” dialog. Logic and rules: sinoptik/thyroid_lab.py. Colours from the theme
only (theme.set_tone)."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox, QGridLayout, QGroupBox,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from .. import thyroid_lab as TL
from . import theme

TITLE = "Laboratorijski nalazi (po potrebi)"
HINT = ("Hormoni i antitela – samo za opis; vrednosti ne menjaju kategoriju ni preporuku. Prazni redovi se ne štampaju. "
        "Decimalni zarez; prihvata se i „<0,01” ili „>1000”.")


class _Row:
    """The widgets of one analyte; the row dict keeps the name, unit and limits it was made with."""

    def __init__(self, grid: QGridLayout, r: int, row: dict, changed):
        self.row = dict(row)
        self.name = QLabel(row.get("name") or "")
        self.value = QLineEdit(str(row.get("value") or ""))
        self.value.setPlaceholderText("vrednost")
        self.value.setMaximumWidth(110)
        self.unit = QLineEdit(str(row.get("unit") or ""))
        self.unit.setMaximumWidth(90)
        self.rng = QLabel()
        self.ref = QLineEdit(str(row.get("ref") or ""))
        self.ref.setPlaceholderText("referentni opseg (tekst)")
        self.out = QCheckBox(TL.MANUAL_TEXT)
        self.out.setChecked(bool(row.get("out")))
        self.date = QLineEdit(str(row.get("date") or ""))
        self.date.setPlaceholderText("datum, npr. 03.12.2026.")
        self.date.setMaximumWidth(130)
        self.flag = QLabel()
        has_range = TL.limit(row.get("low")) is not None or TL.limit(row.get("high")) is not None
        self.rng.setText(f"({TL.row_range(row)})" if has_range else "")
        self.rng.setVisible(has_range)
        self.ref.setVisible(not has_range)                 # no range from the Administrator: the manual way
        self.out.setVisible(not has_range)
        for c, w in enumerate((self.name, self.value, self.unit, self.rng, self.ref, self.out, self.date, self.flag)):
            grid.addWidget(w, r, c)
        for w in (self.value, self.unit, self.ref, self.date):
            w.textEdited.connect(lambda _t: changed())
        self.out.toggled.connect(lambda _on: changed())
        self.update_flag()

    def collect(self) -> dict:
        self.row.update(value=self.value.text().strip(), unit=self.unit.text().strip(), ref=self.ref.text().strip(),
                        date=self.date.text().strip(), out=self.out.isChecked())
        return dict(self.row)

    def update_flag(self):
        fl = TL.row_flag(self.collect())
        self.flag.setText(TL.FLAG_TEXT.get(fl, "") if fl in TL.FLAG_TEXT else "")
        theme.set_tone(self.flag, "warn" if fl in TL.FLAG_TEXT else None)

    def widgets(self):
        return (self.name, self.value, self.unit, self.rng, self.ref, self.out, self.date, self.flag)


class LabSection(QGroupBox):
    """set_rows(thyroid_lab.form_rows(...)); rows() -> the rows (filled or not; the store keeps the filled ones)."""
    changed = Signal()

    def __init__(self, parent=None, title: str = TITLE, hint: str = HINT):
        super().__init__(title, parent)
        v = QVBoxLayout(self)
        hint = QLabel(hint)
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(8)
        self.grid.setVerticalSpacing(2)
        v.addLayout(self.grid)
        self.hints = QLabel()                    # v0.125.0: thyroid.lab_hints – on screen only, never printed
        self.hints.setObjectName("hint")
        self.hints.setWordWrap(True)
        self.hints.hide()
        v.addWidget(self.hints)
        self._rows: list[_Row] = []

    def _changed(self):
        for r in self._rows:
            r.update_flag()
        self.changed.emit()

    def set_rows(self, rows: list[dict]):
        for r in self._rows:
            for w in r.widgets():
                w.setParent(None)
                w.deleteLater()
        self._rows = [_Row(self.grid, i, row, self._changed) for i, row in enumerate(rows)]
        self.grid.setColumnStretch(4, 1)

    def rows(self) -> list[dict]:
        return [r.collect() for r in self._rows]

    def set_hints(self, lines: list[str]):
        self.hints.setText("\n".join(lines))
        self.hints.setVisible(bool(lines))
        theme.set_tone(self.hints, "warn" if lines else None)

    def row(self, analyte_id: str) -> _Row | None:
        return next((r for r in self._rows if r.row.get("id") == analyte_id), None)


# ---------------------------------------------------------------- the Administrator's list
COLS = ("Analit", "Jedinica", "Donja granica", "Gornja granica", "Aktivan")


class RangesDialog(QDialog):
    """„Referentni opsezi (hormoni i antitela)” – Administrator only; saved in the shared settings (every PC the same).
    Limits may stay empty (the program invents none); a switched-off analyte is hidden on new reports only."""

    def __init__(self, db, user, parent=None, key: str = TL.RANGES_KEY, base=TL.DEFAULTS,
                 title: str = "Referentni opsezi (hormoni i antitela)"):
        super().__init__(parent)
        self.db, self.user = db, user
        self.key, self.base = key, base                  # O-RADS (v0.137.0) keeps its own list under its own key
        self.setWindowTitle(title)
        self.resize(640, 420)
        v = QVBoxLayout(self)
        hint = QLabel("Referentni opsezi laboratorije čije se vrednosti upisuju. Granica može ostati prazna (npr. anti-TPO "
                      "ima samo gornju). Promena važi za nove unose; sačuvani i potpisani nalazi zadržavaju opseg s kojim "
                      "su sačuvani. Isključen analit se ne nudi na novim nalazima, a ostaje na starim.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        v.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.add_btn = QPushButton("Dodaj analit")
        self.add_btn.clicked.connect(self.add)
        self.up_btn = QPushButton("Gore")
        self.up_btn.clicked.connect(lambda: self.move(-1))
        self.down_btn = QPushButton("Dole")
        self.down_btn.clicked.connect(lambda: self.move(1))
        for b in (self.add_btn, self.up_btn, self.down_btn):
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Save).setText("Sačuvaj")
        bb.button(QDialogButtonBox.Cancel).setText("Otkaži")
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self._ids: list[str] = []
        self.load(TL.ranges(db.setting, key, base))

    def load(self, rows: list[dict]):
        self.table.setRowCount(0)
        self._ids = []
        for r in rows:
            self._append(r)

    def _append(self, r: dict):
        i = self.table.rowCount()
        self.table.insertRow(i)
        for c, key in enumerate(("name", "unit", "low", "high")):
            self.table.setItem(i, c, QTableWidgetItem(str(r.get(key) or "")))
        on = QTableWidgetItem()
        on.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        on.setCheckState(Qt.Checked if r.get("active", True) else Qt.Unchecked)
        self.table.setItem(i, 4, on)
        self._ids.append(r["id"])

    def add(self):
        rows = self.rows()
        self._append({"id": TL.new_id(rows), "name": "Novi analit", "unit": "", "low": "", "high": "", "active": True})
        self.table.setCurrentCell(self.table.rowCount() - 1, 0)
        self.table.editItem(self.table.item(self.table.rowCount() - 1, 0))

    def move(self, step: int):
        i = self.table.currentRow()
        j = i + step
        if i < 0 or not 0 <= j < self.table.rowCount():
            return
        rows = self.rows()
        rows[i], rows[j] = rows[j], rows[i]
        self.load(rows)
        self.table.setCurrentCell(j, 0)

    def rows(self) -> list[dict]:
        out = []
        for i, rid in enumerate(self._ids):
            def text(c):
                it = self.table.item(i, c)
                return it.text().strip() if it is not None else ""
            on = self.table.item(i, 4)
            out.append({"id": rid, "name": text(0), "unit": text(1), "low": text(2), "high": text(3),
                        "active": on is None or on.checkState() == Qt.Checked})
        return out

    def save(self):
        try:
            TL.save_ranges(self.db.set_setting, self.user, self.rows(), self.key)
        except TL.LabError as e:
            QMessageBox.warning(self, self.windowTitle(), str(e))
            return
        self.accept()


def open_ranges(db, user, parent=None, **kind) -> bool:
    """The Administrator's dialog; True when the list was saved. kind: key / base / title of another report kind."""
    if not TL.may_edit(user):
        QMessageBox.information(parent, "Referentni opsezi", "Referentne opsege menja samo administrator.")
        return False
    return RangesDialog(db, user, parent, **kind).exec() == QDialog.Accepted
