"""The table „Imunohistohemija” of a report (v0.38).

When the Imunolab finishes an order („Završeno i predato”), its antibodies become rows of the table of the open
case by themselves: kalup, antitelo and klon as the laboratory copied them. The pathologist writes the result of
each row (pozitivno / negativno / fokalno pozitivno / nije interpretabilno) and, in the short field next to it,
the percent and the intensity. The table is printed after the sections of the protocol (case_sections.lines).

IhcTableDialog is the table itself, opened from the strip („Imunohistohemija u nalazu…”). On a signed report
it shows the orders that finished after signing and signs them as an addendum. ihc_ready() is the question at
finalizing about rows without a result.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QCompleter, QDialog, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QTableWidget, QVBoxLayout)

from .. import case_sections as CS

COLUMNS = ("Kalup", "Antitelo", "Klon", "Rezultat", CS.NOTE_LABEL, "")
BLOCK, ANTIBODY, CLONE, RESULT, NOTE, REMOVE = range(6)


def rows_text(n: int) -> str:
    """„1 red nema”, „3 reda nemaju”, „5 redova nema” upisan rezultat."""
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} red nema upisan rezultat"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f"{n} reda nemaju upisan rezultat"
    return f"{n} redova nema upisan rezultat"


def missing_question(names: list[str]) -> str:
    shown = ", ".join(names[:6]) + (" …" if len(names) > 6 else "")
    return f"Imunohistohemija: {rows_text(len(names))} ({shown}). Finalizovati ipak?"


def ihc_ready(win) -> bool:
    """Before a report is signed: the rows of the orders that finished meanwhile are taken into the table, and
    rows without a result are named. True: go on with finalizing."""
    panel = getattr(win, "lab_panel", None)
    if panel is not None:
        panel.reload(force=True)
    names = CS.missing_results(win.answers)
    if not names:
        return True
    return QMessageBox.warning(win, "Imunohistohemija", missing_question(names),
                               QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes


class IhcTableDialog(QDialog):
    """rows: the rows as case_sections keeps them; a row from an order keeps its kalup, antitelo and klon as the
    laboratory gave them. antibodies: the Imunolab's list ({name, clone}) for „Dodaj red”. signed: the report is
    signed, the table goes under it as an addendum."""

    def __init__(self, rows, antibodies=(), parent=None, signed: bool = False):
        super().__init__(parent)
        self.setWindowTitle("Imunohistohemija u nalazu")
        self.resize(900, 420)
        self.antibodies = [a for a in antibodies or [] if (a.get("name") or "").strip()]
        lay = QVBoxLayout(self)
        hint = QLabel("Izveštaj je potpisan, pa se ovi rezultati dodaju ispod njega, kao dodatak sa datumom i "
                      "potpisom. Upišite rezultate, pa „Potpiši kao dodatak…”." if signed else
                      "Tabela ide u nalaz kao odeljak „Imunohistohemija”, posle odeljaka protokola. Redovi iz "
                      "završenih narudžbenica dolaze sami; red koji uklonite ne vraća se.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.verticalHeader().setVisible(False)
        head = self.table.horizontalHeader()
        for c, mode in ((BLOCK, QHeaderView.ResizeToContents), (ANTIBODY, QHeaderView.Stretch),
                        (CLONE, QHeaderView.ResizeToContents), (RESULT, QHeaderView.ResizeToContents),
                        (NOTE, QHeaderView.Stretch), (REMOVE, QHeaderView.ResizeToContents)):
            head.setSectionResizeMode(c, mode)
        head.resizeSection(BLOCK, 70)
        lay.addWidget(self.table, 1)
        for r in rows or []:
            self.add_row(r)
        row = QHBoxLayout()
        self.add_btn = QPushButton("Dodaj red")
        self.add_btn.setToolTip("Antitelo sa spiska Imunolaba (klon se upisuje sam) ili upisano rukom")
        self.add_btn.clicked.connect(lambda _=False: self.add_row(focus=True))
        row.addWidget(self.add_btn)
        row.addStretch(1)
        self.ok = QPushButton("Potpiši kao dodatak…" if signed else "Sačuvaj u nalaz")
        self.ok.setDefault(True)
        self.ok.clicked.connect(self.accept)
        back = QPushButton("Odustani")
        back.clicked.connect(self.reject)
        row.addWidget(self.ok)
        row.addWidget(back)
        lay.addLayout(row)

    # ------------------------------------------------------------------ rows
    def _clone_of(self, name: str) -> str:
        key = " ".join(name.split()).casefold()
        a = next((a for a in self.antibodies if " ".join(a["name"].split()).casefold() == key), None)
        return (a.get("clone") or "") if a else ""

    def add_row(self, row: dict | None = None, focus: bool = False) -> int:
        row = row or {}
        fixed = "order" in row
        i = self.table.rowCount()
        self.table.insertRow(i)

        def line(text: str, most: int, read_only: bool) -> QLineEdit:
            e = QLineEdit(text or "")
            e.setMaxLength(most)
            e.setReadOnly(read_only)
            e.setFrame(not read_only)
            return e
        block = line(row.get("block"), CS.MAX_CELL, fixed)
        block.setProperty("order", row.get("order"))
        self.table.setCellWidget(i, BLOCK, block)
        clone = line(row.get("clone"), CS.MAX_CELL, fixed)
        if fixed:
            antibody = line(row.get("antibody"), CS.MAX_CELL, True)
        else:
            antibody = QComboBox()
            antibody.setEditable(True)
            antibody.setInsertPolicy(QComboBox.NoInsert)
            antibody.addItems([a["name"] for a in self.antibodies])
            antibody.lineEdit().setMaxLength(CS.MAX_CELL)
            antibody.lineEdit().setPlaceholderText("antitelo")
            c = QCompleter([a["name"] for a in self.antibodies], antibody)
            c.setCaseSensitivity(Qt.CaseInsensitive)
            antibody.setCompleter(c)
            antibody.setCurrentIndex(-1)
            antibody.setEditText(row.get("antibody") or "")

            def picked(text: str, clone=clone):
                found = self._clone_of(text)
                if found:
                    clone.setText(found)
            antibody.currentTextChanged.connect(picked)
        self.table.setCellWidget(i, ANTIBODY, antibody)
        self.table.setCellWidget(i, CLONE, clone)
        result = QComboBox()
        result.addItems(["", *CS.RESULTS])
        result.setCurrentIndex(max(0, result.findText(row.get("result") or "")))
        self.table.setCellWidget(i, RESULT, result)
        note = line(row.get("note"), CS.MAX_NOTE, False)
        note.setPlaceholderText("npr. 40%, umeren intenzitet")
        note.setToolTip(f"{CS.NOTE_LABEL}: najviše {CS.MAX_NOTE} znakova")
        self.table.setCellWidget(i, NOTE, note)
        remove = QPushButton("Ukloni")
        remove.clicked.connect(lambda _=False, b=remove: self.remove_row(self._row_of(b)))
        self.table.setCellWidget(i, REMOVE, remove)
        if focus:
            antibody.setFocus()
        return i

    def _row_of(self, button) -> int:
        return next((i for i in range(self.table.rowCount()) if self.table.cellWidget(i, REMOVE) is button), -1)

    def remove_row(self, i: int) -> None:
        if 0 <= i < self.table.rowCount():
            self.table.removeRow(i)

    def _text(self, i: int, c: int) -> str:
        w = self.table.cellWidget(i, c)
        if not isinstance(w, QComboBox):
            return w.text()
        if c == ANTIBODY:                            # „cd20” typed is CD20 of the list
            key = " ".join(w.currentText().split()).casefold()
            return next((a["name"] for a in self.antibodies if " ".join(a["name"].split()).casefold() == key),
                        w.currentText())
        return w.currentText()

    def rows(self) -> list[dict]:
        """The rows as they are kept; a row without an antibody is left out."""
        out = []
        for i in range(self.table.rowCount()):
            r = {"block": self._text(i, BLOCK), "antibody": self._text(i, ANTIBODY), "clone": self._text(i, CLONE),
                 "result": self._text(i, RESULT), "note": self._text(i, NOTE)}
            order = self.table.cellWidget(i, BLOCK).property("order")
            if order is not None:
                r["order"] = int(order)
            r = CS.clean_row(r)
            if r is not None:
                out.append(r)
        return out
