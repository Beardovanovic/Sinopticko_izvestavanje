"""Raniji nalazi in the windows (P12; the rules are in sinoptik/raniji_nalazi.py and sinoptik/data/raniji_nalazi.json).

- The strip under „ID pacijenta”: the patient's earlier signed cases (PH number, date, protocol, diagnosis line);
  a click shows the case read only in the tab „Pacijent”. Its own small strip: the reminder strip of „Podsetnici”
  is not on main yet.
- Sign-out: the disagreements with earlier cases are listed once (sign_check, never blocking). Each line can be
  marked „Provereno” with a short note; a marked line is not listed again.
- Podešavanja → „Raniji nalazi – provereno…” (Administrator): the records of a period with Excel export, and the
  rules switched on or off.
No colours here.
"""
from __future__ import annotations

from datetime import date
from html import escape
from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDateEdit, QDialog, QDialogButtonBox, QFileDialog,
                               QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton,
                               QScrollArea, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from ..auth import AuthError
from .. import raniji_nalazi as R
from .. import storage
from .. import xlsx_out
from . import dbguard

STRIP_MAX = 4                 # cases listed in the strip; the rest are in the tab „Pacijent”


def allowed(win) -> bool:
    """Doctors only (pathologist, resident, Administrator) and not in the grossing view of a technician."""
    user = getattr(win, "user", None)
    return (user is None or user.can("read")) and not getattr(win, "grossing", False)


def build(win, meta) -> QLabel:
    """The strip, as a row of the form under „ID pacijenta”."""
    label = win.l_prior = QLabel()
    label.setObjectName("labTag")
    label.setWordWrap(True)
    label.setTextFormat(Qt.RichText)
    label.setTextInteractionFlags(Qt.LinksAccessibleByMouse | Qt.LinksAccessibleByKeyboard)
    label.linkActivated.connect(lambda link: show_prior(win, link))
    label.setToolTip("Raniji potpisani nalazi istog pacijenta (isti hospitalni ID). Klik na PH broj prikazuje "
                     "nalaz u kartici „Pacijent” (samo čitanje).")
    label.hide()
    meta.addRow("", label)
    return label


def strip_html(rows: list[dict]) -> str:
    if not rows:
        return ""
    lines = []
    for r in rows[:STRIP_MAX]:
        text = f"{escape(r['date'])} · {escape(r['protocol'])}"
        if r["diagnosis"]:
            text += f" · {escape(r['diagnosis'])}"
        lines.append(f"<a href=\"case:{r['id']}\">{escape(r['case_number'])}</a> · {text}")
    if len(rows) > STRIP_MAX:
        lines.append(f"… i još {len(rows) - STRIP_MAX} (kartica „Pacijent”)")
    return f"<b>{R.TITLE} ({len(rows)}):</b><br>" + "<br>".join(lines)


def refresh(win) -> None:
    label = getattr(win, "l_prior", None)
    if label is None:
        return
    rows = []
    if allowed(win):
        try:
            rows = R.strip_rows(win.db.conn, win.protocols, R.rules_data(), win.f_pid.text(), win.case_id)
        except storage.Errors:
            return
    label.setText(strip_html(rows))
    label.setVisible(bool(rows))


def show_prior(win, link: str) -> None:
    """The earlier case in the tab „Pacijent”, read only (the list there holds what the user may read)."""
    try:
        cid = int(str(link).split(":", 1)[1])
    except (IndexError, ValueError):
        return
    lst = win.patient_list
    for i in range(lst.count()):
        if lst.item(i).data(Qt.UserRole) == cid:
            win.right_tabs.setCurrentIndex(win.right_tabs.indexOf(lst.parentWidget()))
            lst.setCurrentRow(i)
            return
    win.statusBar().showMessage("Ovaj nalaz nije dostupan za čitanje.", 5000)


# ---------------------------------------------------------------- sign-out
class CheckDialog(QDialog):
    """The disagreements of the case with earlier results: each can be marked „Provereno”; never blocking."""

    @dbguard.opening()
    def __init__(self, lines: list[dict], parent=None):
        super().__init__(parent)
        self.lines = lines
        self.setWindowTitle(f"{R.TITLE} – neslaganja")
        lay = QVBoxLayout(self)
        head = QLabel("Vrednosti ovog izveštaja se ne slažu sa ranijim potpisanim nalazom istog pacijenta. "
                      "Proverite ih; potpis nije blokiran. Označite „Provereno” (uz kratku napomenu po želji) "
                      "i red se više neće prikazivati.")
        head.setWordWrap(True)
        lay.addWidget(head)
        box = QWidget()
        grid = QGridLayout(box)
        self.checks: list[QCheckBox] = []
        self.notes: list[QLineEdit] = []
        for i, d in enumerate(lines):
            text = QLabel(f"• {escape(d['rule'])}<br>&nbsp;&nbsp;sada: <b>{escape(d['now_text'])}</b><br>"
                          f"&nbsp;&nbsp;{escape(d['prior_number'])} ({escape(d['prior_date'])}): "
                          f"<b>{escape(d['prior_text'])}</b>")
            text.setTextFormat(Qt.RichText)
            text.setWordWrap(True)
            check = QCheckBox(R.CHECKED)
            note = QLineEdit()
            note.setMaxLength(R.MAX_NOTE)
            note.setPlaceholderText("Napomena (nije obavezna)")
            grid.addWidget(text, 2 * i, 0, 1, 2)
            grid.addWidget(check, 2 * i + 1, 0)
            grid.addWidget(note, 2 * i + 1, 1)
            self.checks.append(check)
            self.notes.append(note)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(box)
        lay.addWidget(area, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Nastavi potpis")
        bb.button(QDialogButtonBox.Cancel).setText("Nazad na izveštaj")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(640, min(160 + 90 * len(lines), 560))

    def marked(self) -> list[tuple[dict, str]]:
        return [(d, n.text()) for d, c, n in zip(self.lines, self.checks, self.notes) if c.isChecked()]


def _write(win, marks) -> None:
    for d, note in marks:
        try:
            R.mark(win.db.conn, win.case_id, d, note, win.user)
        except (ValueError, AuthError, *storage.Errors) as e:
            QMessageBox.warning(win, R.TITLE, f"„{R.CHECKED}” nije upisano: {e}")
            return


def sign_check(win) -> bool:
    """In the sign-out chain: True = go on signing. Marks of a case not yet saved wait for after_signed."""
    win._prior_marks = []
    if not allowed(win) or win.protocol is None:
        return True
    try:
        lines = R.open_lines(R.find(win.db.conn, win.protocols, win.case_id, win.protocol.id, win.answers,
                                    win.f_pid.text()))
    except storage.Errors:
        return True
    if not lines:
        return True
    d = CheckDialog(lines, win)
    if not dbguard.opened(d):                        # OP1: the database was away (told): not signed now
        return False
    go = bool(d.exec())
    marks = d.marked()
    if win.case_id is not None:
        _write(win, marks)
    elif go:
        win._prior_marks = marks
    return go


def signing_record(win):
    """SO1: the marks of a case not saved before its signature, written by CaseDB.save in the transaction of the
    signature, or None."""
    marks, user = list(getattr(win, "_prior_marks", None) or []), win.user
    if not marks:
        return None

    def record(conn, case_id: int) -> None:
        for d, note in marks:
            R.mark(conn, case_id, d, note, user)
    return record


def after_signed(win) -> None:
    win._prior_marks = []


def signing_cancelled(win) -> None:
    win._prior_marks = []


# ---------------------------------------------------------------- the Administrator
class PriorAdminDialog(QDialog):
    """Podešavanja → „Raniji nalazi – provereno…”: the records of a period (Excel) and the rules on or off."""

    @dbguard.opening()
    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.recs: list[dict] = []
        self.setWindowTitle(f"{R.TITLE} – provereno i pravila")
        lay = QVBoxLayout(self)
        tabs = self.tabs = QTabWidget()
        lay.addWidget(tabs, 1)
        # records
        page = QWidget()
        pl = QVBoxLayout(page)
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
        pl.addLayout(row)
        self.count = QLabel()
        pl.addWidget(self.count)
        self.table = QTableWidget(0, len(R.HEADER))
        self.table.setHorizontalHeaderLabels(R.HEADER)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        pl.addWidget(self.table, 1)
        tabs.addTab(page, R.CHECKED)
        # rules
        page2 = QWidget()
        rl = QVBoxLayout(page2)
        hint = QLabel("Koja poređenja sa ranijim nalazima se prikazuju pri potpisu. Pravila (parovi protokola, "
                      "polja, rok u danima) su u datoteci sinoptik/data/raniji_nalazi.json.")
        hint.setWordWrap(True)
        rl.addWidget(hint)
        self.rule_boxes: dict[str, QCheckBox] = {}
        for r in R.rules(R.rules_data(), R.rule_choices(db.conn)):
            b = QCheckBox(f"{r.get('label') or r['id']} (rok {r.get('days') or '–'} dana)")
            b.setChecked(r["on"])
            self.rule_boxes[r["id"]] = b
            rl.addWidget(b)
        rl.addStretch(1)
        save = QPushButton("Sačuvaj pravila")
        save.clicked.connect(self.save_rules)
        srow = QHBoxLayout()
        srow.addStretch(1)
        srow.addWidget(save)
        rl.addLayout(srow)
        tabs.addTab(page2, "Pravila")
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        brow = QHBoxLayout()
        brow.addStretch(1)
        brow.addWidget(close)
        lay.addLayout(brow)
        self.resize(980, 600)
        self.load()

    def _range(self) -> tuple[str, str]:
        a, b = self.d_from.date().toPython(), self.d_to.date().toPython()
        if a > b:
            a, b = b, a
        return a.isoformat(), b.isoformat()

    @dbguard.guard()
    def load(self) -> None:
        self.recs = R.period(self.db.conn, *self._range())
        rows = R.table_rows(self.recs)
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, v in enumerate(row):
                self.table.setItem(i, j, QTableWidgetItem(v))
        self.table.resizeColumnsToContents()
        self.count.setText(f"Ukupno: {len(self.recs)}")
        self.excel_btn.setEnabled(bool(self.recs))

    @dbguard.guard(text=dbguard.AWAY_SAVE)
    def save_rules(self) -> None:
        R.set_rule_choices(self.db.conn, {k: b.isChecked() for k, b in self.rule_boxes.items()})
        QMessageBox.information(self, R.TITLE, "Pravila su sačuvana.")

    def export(self) -> None:
        a, b = self._range()
        default = str(Path.home() / f"raniji_nalazi_provereno_{a}_{b}.xlsx")
        path, _ = QFileDialog.getSaveFileName(self, "Izvoz u Excel", default, "Excel (*.xlsx)")
        if not path:
            return
        try:
            R.to_xlsx(path, self.recs)
        except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
            QMessageBox.warning(self, "Izvoz u Excel", xlsx_out.failure(e))
            return
        QMessageBox.information(self, "Izvoz u Excel", f"Sačuvano: {path}")


def show_admin(win) -> None:
    if not win._settings_allowed():
        return
    PriorAdminDialog(win.db, win).exec()
