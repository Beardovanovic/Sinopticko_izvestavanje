"""Ex tempore versus the final diagnosis in the windows (1b; the rules are in sinoptik/et_agreement.py).

- Signing the regular case linked to an ex tempore: the pathologist judges the agreement (sign_check, a required
  choice, „Saglasno” is one click); the answer is written once the case is signed (after_signed).
- A signed ex tempore without a regular case: „Bez daljeg materijala” next to „Dodeli broj za redovnu obradu…”.
- Both cases show the record in a line under the number of the case.
- Podešavanja → „Ex tempore – saglasnost…” (Administrator): a period with counts per category and Excel export.
No colours here.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QDateEdit, QDialog, QDialogButtonBox, QFileDialog,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
                               QRadioButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from ..auth import AuthError
from .. import et_agreement as A
from .. import storage
from .. import xlsx_out
from . import dbguard


class AgreementDialog(QDialog):
    """The required choice of the sign-out of a linked regular case."""

    @dbguard.opening()
    def __init__(self, et_number: str, finding: str, number: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle(A.TITLE)
        lay = QVBoxLayout(self)
        head = QLabel(f"Slučaj {number} je redovna obrada materijala ex tempore {et_number}. Pre potpisa ocenite "
                      "da li se ex tempore nalaz slaže sa definitivnom dijagnozom." if number else
                      f"Ocenite saglasnost ex tempore {et_number} i definitivne dijagnoze.")
        head.setWordWrap(True)
        lay.addWidget(head)
        lay.addWidget(QLabel(f"<b>Ex tempore nalaz ({et_number}):</b>"))
        shown = QPlainTextEdit(finding or "(prazno)")
        shown.setReadOnly(True)
        shown.setMaximumHeight(110)
        lay.addWidget(shown)
        self.group = QButtonGroup(self)
        self.buttons = {}
        for key in A.ASKED:
            b = QRadioButton(A.CATEGORIES[key])
            self.group.addButton(b)
            self.buttons[key] = b
            lay.addWidget(b)
            b.toggled.connect(self._sync)
        self.buttons["saglasno"].setChecked(True)
        lay.addWidget(QLabel("Razlog (obavezan za manju i veću razliku):"))
        self.reason = QLineEdit()
        self.reason.setMaxLength(A.MAX_REASON)
        self.reason.setPlaceholderText("npr. uzorkovanje, tumačenje, tehnički problem smrzavanja")
        lay.addWidget(self.reason)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Potvrdi i nastavi")
        bb.button(QDialogButtonBox.Cancel).setText("Odustani od potpisa")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.result_value: tuple[str, str] | None = None
        self._sync()
        self.resize(520, 0)

    def category(self) -> str | None:
        return next((k for k, b in self.buttons.items() if b.isChecked()), None)

    def _sync(self, _on=False) -> None:
        self.reason.setEnabled(self.category() in A.REASON_NEEDED or bool(self.reason.text()))

    def accept(self) -> None:
        try:
            reason = A.check(self.category() or "", self.reason.text())
        except ValueError as e:
            QMessageBox.warning(self, A.TITLE, str(e))
            self.reason.setEnabled(True)
            self.reason.setFocus()
            return
        self.result_value = (self.category(), reason)
        super().accept()


def sign_check(win) -> bool:
    """In the sign-out chain of a linked regular case: True = go on signing (the answer waits in win._et_answer)."""
    win._et_answer = None
    try:
        if not A.needs_answer(win.db.conn, win.case_id):
            return True
        et = A.et_of(win.db.conn, win.case_id)
    except storage.Errors as e:             # SC1: a required choice is never skipped because the database was away
        QMessageBox.warning(win, A.TITLE, f"Saglasnost ex tempore se trenutno ne može proveriti ({e}). Izveštaj "
                            "nije potpisan – pokušajte ponovo.")
        return False
    d = AgreementDialog(et["case_number"], A.et_finding(et), win.f_case.text().strip(), win)
    if not d.exec() or d.result_value is None:
        return False
    win._et_answer = d.result_value
    return True


def signing_record(win):
    """SO1: the answer of sign_check, written by CaseDB.save in the transaction of the signature (or None)."""
    answer, user = getattr(win, "_et_answer", None), win.user
    if answer is None:
        return None
    return lambda conn, case_id: A.record(conn, case_id, *answer, user=user)


def after_signed(win) -> None:
    """The case is signed (its answer went in with the signature): the line under the number is drawn again."""
    win._et_answer = None
    refresh(win)


def signing_cancelled(win) -> None:
    win._et_answer = None


def build(win, row, meta) -> None:
    """„Bez daljeg materijala” in the row of the number, the line of the record under it."""
    btn = win.et_close_btn = QPushButton(A.CLOSE_BUTTON)
    btn.setToolTip(A.CLOSE_TIP)
    btn.clicked.connect(lambda: close_without_material(win))
    btn.hide()
    row.insertWidget(row.indexOf(win.et_second_btn) + 1, btn)
    label = win.l_et_agree = QLabel()
    label.setObjectName("labTag")
    label.setWordWrap(True)
    label.hide()
    meta.addRow("", label)


def refresh(win) -> None:
    btn = getattr(win, "et_close_btn", None)
    label = getattr(win, "l_et_agree", None)
    if btn is None or label is None:
        return
    try:
        rec = A.for_case(win.db.conn, win.case_id)
        closable = A.may_close(win.db.conn, win.case_id)
    except storage.Errors:
        return
    label.setText(f"{A.TITLE}: {A.describe(rec)}" if rec else "")
    label.setVisible(bool(rec) and not getattr(win, "grossing", False))
    btn.setVisible(closable and not getattr(win, "grossing", False) and win.can("finalize"))


def close_without_material(win) -> None:
    if win.case_id is None or not win.can("finalize"):
        return
    if QMessageBox.question(win, A.CLOSE_BUTTON,
                            f"Ex tempore {win.f_case.text().strip()} nema redovnu obradu (nema daljeg materijala)?\n"
                            "Zatvara se bez ocene saglasnosti.") != QMessageBox.Yes:
        return
    try:
        A.close_without_material(win.db.conn, win.case_id, win.user)
    except (ValueError, *storage.Errors) as e:
        QMessageBox.warning(win, A.CLOSE_BUTTON, str(e))
    refresh(win)


class AgreementAdminDialog(QDialog):
    """Podešavanja → „Ex tempore – saglasnost…”: a period, the counts per category, Excel."""

    @dbguard.opening()
    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.recs: list[dict] = []
        self.setWindowTitle("Ex tempore – saglasnost sa definitivnom dijagnozom")
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        today = date.today()
        self.d_from = QDateEdit(QDate(today.year, 1, 1))
        self.d_to = QDateEdit(QDate(today.year, today.month, today.day))
        for d in (self.d_from, self.d_to):
            d.setCalendarPopup(True)
            d.setDisplayFormat("dd.MM.yyyy.")
        row.addWidget(QLabel("Od:"))
        row.addWidget(self.d_from)
        row.addWidget(QLabel("Do:"))
        row.addWidget(self.d_to)
        show = QPushButton("Prikaži")
        show.clicked.connect(self.load)
        row.addWidget(show)
        row.addStretch(1)
        self.excel_btn = QPushButton("Izvoz u Excel…")
        self.excel_btn.clicked.connect(self.export)
        row.addWidget(self.excel_btn)
        lay.addLayout(row)
        self.count = QLabel()
        self.count.setWordWrap(True)
        lay.addWidget(self.count)
        self.table = QTableWidget(0, len(A.HEADER))
        self.table.setHorizontalHeaderLabels(A.HEADER)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        lay.addWidget(self.table, 1)
        note = QLabel("Evidencija za kvalitet rada (akreditacija): nije recenzija nalaza i ne meri vreme izrade.")
        note.setWordWrap(True)
        lay.addWidget(note)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        brow = QHBoxLayout()
        brow.addStretch(1)
        brow.addWidget(close)
        lay.addLayout(brow)
        self.resize(950, 600)
        self.load()

    def _range(self) -> tuple[str, str]:
        a, b = self.d_from.date().toPython(), self.d_to.date().toPython()
        if a > b:
            a, b = b, a
        return a.isoformat(), b.isoformat()

    @dbguard.guard()
    def load(self) -> None:
        self.recs = A.period(self.db.conn, *self._range())
        rows = A.table_rows(self.recs)
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, v in enumerate(row):
                self.table.setItem(i, j, QTableWidgetItem(v))
        self.table.resizeColumnsToContents()
        self.count.setText(f"Ukupno: {len(self.recs)}  ·  " + "  ·  ".join(
            f"{A.CATEGORIES[k]}: {n}" for k, n in A.counts(self.recs).items()))
        self.excel_btn.setEnabled(bool(self.recs))

    def export(self) -> None:
        a, b = self._range()
        default = str(Path.home() / f"ex_tempore_saglasnost_{a}_{b}.xlsx")
        path, _ = QFileDialog.getSaveFileName(self, "Izvoz u Excel", default, "Excel (*.xlsx)")
        if not path:
            return
        try:
            A.to_xlsx(path, self.recs)
        except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
            QMessageBox.warning(self, "Izvoz u Excel", xlsx_out.failure(e))
            return
        QMessageBox.information(self, "Izvoz u Excel", f"Sačuvano: {path}")


def show_admin(win) -> None:
    if not win._settings_allowed():
        return
    AgreementAdminDialog(win.db, win).exec()
