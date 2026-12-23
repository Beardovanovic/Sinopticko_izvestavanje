"""Amended reports in the windows (P4; the rules are in sinoptik/amendments.py).

- Signing an amended version that differs from the last signed version: the pathologist picks the kind of change
  (sign_check, a required choice, one click); the answer is written once the case is signed (after_signed).
- meta(): the „IZMENJENI IZVEŠTAJ” line gets the block of the kind of change (amended_line), from the answer waiting
  to be signed or from the stored record of the signed version.
- Podešavanja → „Izmenjeni izveštaji…” (Administrator): a period with counts per kind, Excel export and the setting
  that switches „Prethodno izvešteno kao” off.
No colours here.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QDateEdit, QDialog, QDialogButtonBox,
                               QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
                               QPushButton, QRadioButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from .. import amendments as A
from .. import storage
from .. import xlsx_out


class AmendmentDialog(QDialog):
    """The required choice of the kind of change, in the sign-out of an amended version."""

    def __init__(self, version: int, sections: list[str], previous: list[str], reason: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle(A.TITLE)
        lay = QVBoxLayout(self)
        head = QLabel(f"Potpisujete izmenjeni izveštaj (verzija {version}). Izaberite vrstu izmene – štampa se u "
                      "izveštaju ispod reda „IZMENJENI IZVEŠTAJ”.")
        head.setWordWrap(True)
        lay.addWidget(head)
        changed = QLabel(f"<b>{A.SECTIONS_LABEL}:</b> {', '.join(sections)}")
        changed.setWordWrap(True)
        lay.addWidget(changed)
        lay.addWidget(QLabel(f"<b>Dijagnoza prethodne verzije ({version - 1}):</b>"))
        shown = QPlainTextEdit("\n".join(previous) if previous else
                               "Nije prepoznata. Uz „Izmena dijagnoze” izveštaj tada ne štampa red „Prethodno "
                               "izvešteno kao”, već izmenjene delove. Prethodna verzija je u „Istorija”.")
        shown.setReadOnly(True)
        shown.setMaximumHeight(90)
        lay.addWidget(shown)
        self.group = QButtonGroup(self)
        self.buttons = {}
        for key, label in A.KINDS.items():
            b = QRadioButton(f"{label} – {A.HINTS[key]}")
            self.group.addButton(b)
            self.buttons[key] = b
            lay.addWidget(b)
        lay.addWidget(QLabel("Razlog (obavezan za izmenu dijagnoze i ispravku podataka):"))
        self.reason = QLineEdit(" ".join((reason or "").split())[:A.MAX_REASON])
        self.reason.setMaxLength(A.MAX_REASON)
        lay.addWidget(self.reason)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Potvrdi i nastavi")
        bb.button(QDialogButtonBox.Cancel).setText("Odustani od potpisa")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.result_value: tuple[str, str] | None = None
        self.resize(600, 0)

    def kind(self) -> str | None:
        return next((k for k, b in self.buttons.items() if b.isChecked()), None)

    def accept(self) -> None:
        try:
            reason = A.check(self.kind() or "", self.reason.text())
        except ValueError as e:
            QMessageBox.warning(self, A.TITLE, str(e))
            self.reason.setFocus()
            return
        self.result_value = (self.kind(), reason)
        super().accept()


def _previous_version(win) -> tuple[dict, object, dict] | None:
    """The last signed version the open draft replaces: (row, its protocol, its answers)."""
    versions = win.db.versions(win.case_id)
    if not versions:
        return None
    prev = versions[-1]
    try:
        answers = json.loads(prev.get("answers") or "{}")
    except ValueError:
        answers = {}
    return prev, win.protocols.get(prev.get("protocol_id")), answers


def sign_check(win) -> bool:
    """In the sign-out chain of an amended version: True = go on signing (the answer waits in win._amend_answer)."""
    win._amend_answer = None
    version = win.case_row.get("version") or 1
    if win.case_id is None or version <= 1:
        return True
    try:
        found = _previous_version(win)
    except storage.Errors:
        return True
    if found is None:
        return True
    prev, protocol, answers = found
    meta = {"case_number": win.f_case.text().strip(), "patient_id": win.f_pid.text().strip()}
    sections = A.changed_sections(protocol, answers, prev.get("report_text") or "", win.protocol, win.answers, meta)
    if not sections:                       # the same report signed again: nothing to say
        return True
    previous = A.diagnosis_lines(protocol, answers)
    d = AmendmentDialog(version, sections, previous, win.case_row.get("amend_reason") or prev.get("reason") or "", win)
    if not d.exec() or d.result_value is None:
        return False
    kind, reason = d.result_value
    by = win.user.display if win.user is not None else win.f_path.text().strip()
    win._amend_answer = {"case_id": win.case_id, "to_version": version, "kind": kind, "reason": reason,
                         "sections": sections, "previous": previous, "by_name": by,
                         "at": datetime.now().isoformat(timespec="seconds")}
    return True


def signing_record(win):
    """SO1: the answer of sign_check, written by CaseDB.save in the transaction of the signature, or None."""
    answer, user = getattr(win, "_amend_answer", None), win.user
    if not answer or answer.get("case_id") != win.case_id:
        return None

    def record(conn, case_id: int) -> None:
        A.record(conn, case_id, answer["to_version"], answer["kind"], answer["reason"], answer["sections"],
                 answer["previous"], user=user, at=answer["at"])
    return record


def after_signed(win) -> None:
    """The case is signed (the kind of change went in with it): the window takes the confirmed reason."""
    answer = getattr(win, "_amend_answer", None)
    win._amend_answer = None
    if not answer or answer.get("case_id") != win.case_id:
        return
    try:
        c = win.db.get(win.case_id) or {}
        win.case_row.update(amend_reason=c.get("amend_reason"), rev=c.get("rev", win.case_row.get("rev")))
    except storage.Errors:
        pass
    win.update_preview()


def signing_cancelled(win) -> None:
    win._amend_answer = None


def amended_line(win, line: str) -> str:
    """meta(): the „IZMENJENI” line with the block of the kind of change, when there is one."""
    version = win.case_row.get("version") or 1
    rec = getattr(win, "_amend_answer", None)
    if not rec or rec.get("case_id") != win.case_id or rec.get("to_version") != version:
        rec = None
        if win.case_row.get("status") == "final" or getattr(win, "status", "") == "final":
            try:
                rec = A.for_version(win.db.conn, win.case_id, version)
            except storage.Errors:
                rec = None
    if not rec:
        return line
    try:
        show = A.print_previous(win.db)
    except storage.Errors:
        show = True
    return A.amended_line(line, rec, win.case_row.get("amend_reason"), show)


class AmendmentAdminDialog(QDialog):
    """Podešavanja → „Izmenjeni izveštaji…”: a period, the counts per kind, Excel, the „Prethodno izvešteno kao”
    setting."""

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.recs: list[dict] = []
        self.setWindowTitle("Izmenjeni izveštaji")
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
        self.previous_box = QCheckBox(f"Štampaj red „{A.PREVIOUS_LABEL}” u izveštajima sa izmenom dijagnoze "
                                      "(važi za sve računare)")
        self.previous_box.setChecked(A.print_previous(db))
        self.previous_box.toggled.connect(lambda on: A.set_print_previous(self.db, on))
        lay.addWidget(self.previous_box)
        note = QLabel("Evidencija izmena potpisanih izveštaja: nije recenzija nalaza i ne poredi patologe.")
        note.setWordWrap(True)
        lay.addWidget(note)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        brow = QHBoxLayout()
        brow.addStretch(1)
        brow.addWidget(close)
        lay.addLayout(brow)
        self.resize(1050, 600)
        self.load()

    def _range(self) -> tuple[str, str]:
        a, b = self.d_from.date().toPython(), self.d_to.date().toPython()
        if a > b:
            a, b = b, a
        return a.isoformat(), b.isoformat()

    def load(self) -> None:
        self.recs = A.period(self.db.conn, *self._range())
        rows = A.table_rows(self.recs)
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, v in enumerate(row):
                self.table.setItem(i, j, QTableWidgetItem(v))
        self.table.resizeColumnsToContents()
        self.count.setText(f"Ukupno: {len(self.recs)}  ·  " + "  ·  ".join(
            f"{A.KINDS[k]}: {n}" for k, n in A.counts(self.recs).items()))
        self.excel_btn.setEnabled(bool(self.recs))

    def export(self) -> None:
        a, b = self._range()
        default = str(Path.home() / f"izmenjeni_izvestaji_{a}_{b}.xlsx")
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
    AmendmentAdminDialog(win.db, win).exec()
