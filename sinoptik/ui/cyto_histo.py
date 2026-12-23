"""Cytology versus histology in the windows (the rules are in sinoptik/cyto_histo.py).

- Signing a histology case with open pairs: the pathologist judges each pair (sign_check). Nothing is preselected.
  „Kasnije” signs without an answer and keeps the pairs as „Čeka”; „Odustani od potpisa” cancels the signing.
  The answers are written once the case is signed (after_signed).
- Both cases show the record in a line under the number of the case; on a signed histology case with open pairs the
  line has „Oceni korelaciju…”, which answers them at any time.
- Podešavanja → „Citologija – histologija…” (Administrator): a period with Excel export and a total.
No colours here.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QDateEdit, QDialog, QDialogButtonBox, QFileDialog,
                               QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QRadioButton, QScrollArea, QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from .. import cyto_histo as X
from .. import storage
from .. import xlsx_out
from . import dbguard

LATER = "Kasnije"
ACTION = "Oceni korelaciju…"


class CorrelationDialog(QDialog):
    """One box per open pair: the cytology (number, date, template, category), four choices, a reason."""

    @dbguard.opening()
    def __init__(self, pairs: list[dict], number: str = "", protocols: dict | None = None, parent=None,
                 signing: bool = True):
        super().__init__(parent)
        self.setWindowTitle(X.TITLE)
        self.pairs = pairs
        self.later = False
        self.result_value: dict | None = None
        lay = QVBoxLayout(self)
        head = QLabel((f"Pacijent slučaja {number} ima citološki nalaz istog organa. " if number else "") +
                      ("Pre potpisa ocenite da li se citologija slaže sa histologijom, ili izaberite „Kasnije”."
                       if signing else "Ocenite da li se citologija slaže sa histologijom."))
        head.setWordWrap(True)
        lay.addWidget(head)
        body = QWidget()
        blay = QVBoxLayout(body)
        self.groups: dict[int, QButtonGroup] = {}
        self.buttons: dict[int, dict[str, QRadioButton]] = {}
        self.reasons: dict[int, QLineEdit] = {}
        for p in pairs:
            box = QGroupBox(f"Citologija {p['case_number']} · {X._date(p.get('finalized_at'))} · "
                            f"{X.template_title(p.get('protocol_id'), protocols)}")
            g = QGridLayout(box)
            cat = X.category_text(p, protocols)
            g.addWidget(QLabel(f"Dijagnostička kategorija: {cat or '(nije izabrana)'}"), 0, 0, 1, 2)
            group = QButtonGroup(box)
            self.groups[p["id"]] = group
            self.buttons[p["id"]] = {}
            for i, key in enumerate(X.ASKED):
                b = QRadioButton(X.CATEGORIES[key])
                group.addButton(b)
                self.buttons[p["id"]][key] = b
                g.addWidget(b, 1 + i // 2, i % 2)
                b.toggled.connect(self._sync)
            reason = QLineEdit()
            reason.setMaxLength(X.MAX_REASON)
            reason.setPlaceholderText("Razlog (obavezan za manju i veću razliku), npr. uzorkovanje, tumačenje")
            self.reasons[p["id"]] = reason
            g.addWidget(reason, 3, 0, 1, 2)
            blay.addWidget(box)
        blay.addStretch(1)
        if len(pairs) > 2:
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setWidget(body)
            lay.addWidget(area, 1)
        else:
            lay.addWidget(body)
        bb = QDialogButtonBox()
        ok = bb.addButton("Potvrdi i nastavi" if signing else "Sačuvaj", QDialogButtonBox.AcceptRole)
        self.later_btn = bb.addButton(LATER, QDialogButtonBox.ActionRole)
        self.later_btn.setToolTip("Potpisuje bez ocene; par ostaje „Čeka” i nudi se ponovo pri sledećem potpisu, "
                                  "a može se oceniti i iz reda na slučaju.")
        bb.addButton("Odustani od potpisa" if signing else "Zatvori", QDialogButtonBox.RejectRole)
        ok.clicked.connect(self.accept)
        self.later_btn.clicked.connect(self._later)
        bb.rejected.connect(self.reject)
        if not signing:
            self.later_btn.hide()
        lay.addWidget(bb)
        self._sync()
        self.resize(620, 0)

    def category(self, cid: int) -> str | None:
        return next((k for k, b in self.buttons[cid].items() if b.isChecked()), None)

    def _sync(self, _on=False) -> None:
        for cid, r in self.reasons.items():
            r.setEnabled(self.category(cid) in X.REASON_NEEDED or bool(r.text()))

    def answers(self) -> dict:
        """{cyto_case: (category, reason)} of the pairs judged (a pair without a choice is left open)."""
        return {cid: (self.category(cid), self.reasons[cid].text()) for cid in self.buttons if self.category(cid)}

    def _later(self) -> None:
        self.later = True
        self.result_value = {}
        super().accept()

    def accept(self) -> None:
        got = self.answers()
        if not got:
            QMessageBox.warning(self, X.TITLE, "Izaberite ocenu za bar jednu citologiju, ili „Kasnije”.")
            return
        for cid, (cat, reason) in got.items():
            try:
                X.check(cat, reason)
            except ValueError as e:
                QMessageBox.warning(self, X.TITLE, str(e))
                self.reasons[cid].setEnabled(True)
                self.reasons[cid].setFocus()
                return
        self.result_value = got
        super().accept()


def _now_fields(win) -> dict:
    proto = getattr(win, "protocol", None)
    return {"protocol_id": getattr(proto, "id", None), "patient_id": win.f_pid.text()}


def sign_check(win) -> bool:
    """In the sign-out chain (after the ex tempore agreement): True = go on signing (the answer waits in
    win._ch_answer; {} = „Kasnije”)."""
    win._ch_answer = None
    try:
        pairs = X.candidates(win.db.conn, win.case_id, **_now_fields(win))
    except storage.Errors:
        return True
    if not pairs:
        return True
    d = CorrelationDialog(pairs, win.f_case.text().strip(), getattr(win.db, "protocols", None), win)
    if not d.exec() or d.result_value is None:
        return False
    win._ch_answer = d.result_value
    return True


def signing_record(win):
    """SO1: the answers of sign_check (the pairs left out stay „Čeka”), written by CaseDB.save in the transaction of
    the signature, or None."""
    answer, user = getattr(win, "_ch_answer", None), win.user
    if answer is None:
        return None
    return lambda conn, case_id: X.record(conn, case_id, answer, user=user)


def after_signed(win) -> None:
    """The case is signed (the answers went in with the signature): the line is drawn again."""
    win._ch_answer = None
    refresh(win)


def signing_cancelled(win) -> None:
    win._ch_answer = None


def build(win, meta) -> None:
    """The line of the record under the number of the case, with „Oceni korelaciju…” for open pairs."""
    w = QWidget()
    row = QHBoxLayout(w)
    row.setContentsMargins(0, 0, 0, 0)
    label = win.l_cyto_histo = QLabel()
    label.setObjectName("labTag")
    label.setWordWrap(True)
    row.addWidget(label, 1)
    btn = win.ch_answer_btn = QPushButton(ACTION)
    btn.clicked.connect(lambda: answer_now(win))
    row.addWidget(btn)
    win.ch_row = w
    w.hide()
    meta.addRow("", w)


def _open_on_signed(win) -> list[dict]:
    if win.case_id is None or getattr(win, "status", None) != "final":
        return []
    return X.candidates(win.db.conn, win.case_id)


def refresh(win) -> None:
    w = getattr(win, "ch_row", None)
    if w is None:
        return
    try:
        text = X.line(win.db.conn, win.case_id)
        pending = _open_on_signed(win)
    except storage.Errors:
        return
    show_btn = bool(pending) and win.can("finalize")
    if pending and not text:
        text = f"{X.TITLE}: čeka ocenu ({len(pending)})"
    win.l_cyto_histo.setText(text)
    win.ch_answer_btn.setVisible(show_btn)
    w.setVisible(bool(text) and not getattr(win, "grossing", False))


def answer_now(win) -> None:
    if win.case_id is None or not win.can("finalize"):
        return
    try:
        pairs = _open_on_signed(win)
    except storage.Errors:
        return
    if not pairs:
        refresh(win)
        return
    d = CorrelationDialog(pairs, win.f_case.text().strip(), getattr(win.db, "protocols", None), win, signing=False)
    if not d.exec() or not d.result_value:
        return
    try:
        X.record(win.db.conn, win.case_id, d.result_value, user=win.user)
    except (ValueError, *storage.Errors) as e:
        QMessageBox.warning(win, X.TITLE, str(e))
    refresh(win)


class CorrelationAdminDialog(QDialog):
    """Podešavanja → „Citologija – histologija…”: a period, the records, a total, Excel."""

    @dbguard.opening()
    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.recs: list[dict] = []
        self.setWindowTitle(X.TITLE)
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
        lay.addWidget(self.count)
        self.table = QTableWidget(0, len(X.HEADER))
        self.table.setHorizontalHeaderLabels(X.HEADER)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        lay.addWidget(self.table, 1)
        note = QLabel("Evidencija za kvalitet rada (akreditacija): nije recenzija nalaza. „Čeka” = par ponuđen pri "
                      "potpisu i ostavljen za kasnije.")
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
        self.recs = X.period(self.db.conn, *self._range())
        rows = X.table_rows(self.recs)
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for j, v in enumerate(r):
                self.table.setItem(i, j, QTableWidgetItem(v))
        self.table.resizeColumnsToContents()
        self.count.setText(f"Ukupno: {len(self.recs)}")
        self.excel_btn.setEnabled(bool(self.recs))

    def export(self) -> None:
        a, b = self._range()
        default = str(Path.home() / f"citologija_histologija_{a}_{b}.xlsx")
        path, _ = QFileDialog.getSaveFileName(self, "Izvoz u Excel", default, "Excel (*.xlsx)")
        if not path:
            return
        try:
            X.to_xlsx(path, self.recs)
        except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
            QMessageBox.warning(self, "Izvoz u Excel", xlsx_out.failure(e))
            return
        QMessageBox.information(self, "Izvoz u Excel", f"Sačuvano: {path}")


def show_admin(win) -> None:
    if not win._settings_allowed():
        return
    CorrelationAdminDialog(win.db, win).exec()
