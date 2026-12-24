"""„Saopšteno” in the windows (1a; the rules are in sinoptik/communications.py).

- The check box „Hitan ili neočekivan nalaz” in the row of the pathologist (a saved case; pathologist, resident and
  Administrator, the levels that write the report).
- „Saopšteno…” in the toolbar and in the right tab „Saopšteno (n)”: the dialog of one record; the tab lists the
  records of the case and shows the department's list of urgent and unexpected diagnoses.
- Finalizing: the reminder when the flag is ticked and nobody was reached (sign_reminder); after an ex tempore is
  signed, the record is offered pre-filled as „Ex tempore rezultat” (after_signed).
- Podešavanja → „Saopštenja nalaza…” (Administrator): every record of a period with Excel export, the switch of the
  report line and the list of urgent and unexpected diagnoses.
No colours here: the windows use the theme of the program.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import QDate, QDateTime, Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDateTimeEdit, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel,
                               QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ..auth import AuthError
from .. import communications as C
from .. import storage
from .. import xlsx_out

TITLE = "Saopštenje nalaza"


def allowed(win) -> bool:
    """The levels that write the report (pathologist, resident, Administrator); never the grossing window."""
    return not getattr(win, "grossing", False) and win.can("edit")


# ---------------------------------------------------------------- the dialog of one record
class CommDialog(QDialog):
    """One record. The window writes it itself on OK (communications.add) and stays open when something is
    missing, so nothing typed is lost."""

    def __init__(self, conn, case_id: int, user=None, kind: str | None = None, number: str = "", parent=None):
        super().__init__(parent)
        self.conn, self.case_id, self.user = conn, case_id, user
        self.record_id: int | None = None
        self.setWindowTitle(f"{TITLE} – {number}" if number else TITLE)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.kind = QComboBox()
        for key, label in C.KINDS.items():
            self.kind.addItem(label, key)
        if kind in C.KINDS:
            self.kind.setCurrentIndex(self.kind.findData(kind))
        form.addRow("Vrsta nalaza:", self.kind)
        self.told_to = QComboBox()
        self.told_to.setEditable(True)
        self.told_to.setInsertPolicy(QComboBox.NoInsert)
        self.told_to.addItems(C.told_to_choices(conn))
        self.told_to.setCurrentIndex(-1)
        self.told_to.lineEdit().setPlaceholderText("Odeljenje i ime lekara, npr. Hirurgija, dr Petrović")
        self.told_to.lineEdit().setMaxLength(C.MAX_TOLD_TO)
        self.told_to.completer().setFilterMode(Qt.MatchContains)
        self.told_to.completer().setCaseSensitivity(Qt.CaseInsensitive)
        form.addRow("Kome:", self.told_to)
        self.channel = QComboBox()
        for key, label in C.CHANNELS.items():
            self.channel.addItem(label, key)
        form.addRow("Način:", self.channel)
        self.when = QDateTimeEdit(QDateTime.currentDateTime())
        self.when.setDisplayFormat("dd.MM.yyyy. HH:mm")
        self.when.setCalendarPopup(True)
        self.when.setMaximumDateTime(QDateTime.currentDateTime())
        form.addRow("Datum i vreme:", self.when)
        self.read_back = QCheckBox("Ponovio/la nalaz")
        self.read_back.setToolTip("Sagovornik je ponovio saopšteni nalaz (provera da je tačno primljen)")
        form.addRow("", self.read_back)
        self.attempt = QCheckBox(f"Pokušaj – {C.ATTEMPT_TEXT}")
        self.attempt.setToolTip("Upisuje se pokušaj: osoba nije dobijena. Vreme je vreme pokušaja. Podsetnik pri "
                                "potpisu ostaje dok se ne upiše saopštenje.")
        self.attempt.toggled.connect(self._attempt_toggled)
        form.addRow("", self.attempt)
        self.note = QPlainTextEdit()
        self.note.setPlaceholderText("Kratko: šta je saopšteno (bez imena pacijenta)")
        self.note.setMaximumHeight(80)
        form.addRow("Napomena:", self.note)
        lay.addLayout(form)
        info = QLabel("Upis se čuva uz slučaj i ne menja potpisan izveštaj. Upisano se ne može menjati ni brisati.")
        info.setWordWrap(True)
        lay.addWidget(info)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Upiši")
        bb.button(QDialogButtonBox.Cancel).setText("Odustani")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(480, 0)

    def _attempt_toggled(self, on: bool) -> None:
        self.read_back.setEnabled(not on)
        if on:
            self.read_back.setChecked(False)

    def values(self) -> dict:
        return {"kind": self.kind.currentData(), "told_to": self.told_to.currentText(),
                "channel": self.channel.currentData(),
                "told_at": self.when.dateTime().toPython().replace(second=0, microsecond=0).isoformat(),
                "read_back": self.read_back.isChecked(), "reached": not self.attempt.isChecked(),
                "note": self.note.toPlainText()}

    def accept(self) -> None:
        try:
            self.record_id = C.add(self.conn, self.case_id, user=self.user, **self.values())
        except (ValueError, AuthError) as e:
            QMessageBox.warning(self, TITLE, str(e))
            return
        except storage.Errors as e:
            QMessageBox.critical(self, TITLE, f"Baza trenutno nije dostupna ({e}). Pokušajte ponovo.")
            return
        super().accept()


# ---------------------------------------------------------------- the case: flag, tab, toolbar action
class CommPanel(QWidget):
    """The right tab „Saopšteno (n)”: the records of the open case and the button for a new one."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        self.head = QLabel()
        self.head.setWordWrap(True)
        lay.addWidget(self.head)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.setSelectionMode(QAbstractItemView.NoSelection)
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.add_btn = QPushButton("Upiši saopštenje…")
        self.add_btn.setToolTip(C.BUTTON_TIP)
        self.add_btn.clicked.connect(lambda: record(win))
        row.addWidget(self.add_btn)
        row.addStretch(1)
        lay.addLayout(row)
        self.help = QLabel()
        self.help.setWordWrap(True)
        self.help.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.help)

    def fill(self, recs: list[dict], flagged: bool, case_saved: bool, may: bool) -> None:
        self.list.clear()
        for r in recs:
            self.list.addItem(QListWidgetItem(C.describe(r)))
        if not case_saved:
            self.head.setText("Saopštenje se upisuje kada je slučaj sačuvan.")
        elif not recs:
            self.head.setText("Nalaz još nije saopšten." + (" Slučaj je označen kao hitan ili neočekivan nalaz."
                                                             if flagged else ""))
        else:
            self.head.setText(f"Upisano saopštenja: {len(recs)}."
                              + (" Slučaj je označen kao hitan ili neočekivan nalaz." if flagged else ""))
        self.add_btn.setEnabled(case_saved and may)
        self.help.setText("<b>Hitni i neočekivani nalazi odeljenja:</b><br>"
                          + "<br>".join(f"• {_html(x)}" for x in C.urgent_list(self.win.db.conn).splitlines()
                                        if x.strip()))


def _html(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def build_flag(win, row) -> QCheckBox:
    """The check box in the row of the pathologist."""
    box = win.f_urgent = QCheckBox(C.FLAG_LABEL)
    box.setObjectName("urgentFindingBox")
    box.toggled.connect(lambda on: _flag_toggled(win, on))
    row.addWidget(box)
    return box


def build_tab(win, tabs) -> CommPanel:
    panel = win.comm_panel = CommPanel(win)
    tabs.addTab(panel, C.TAB)
    return panel


def _flag_tip(win) -> str:
    items = "\n".join(f"• {x}" for x in C.urgent_list(win.db.conn).splitlines() if x.strip())
    return C.FLAG_TIP + ("\n\n" + items if items else "")


def _flag_toggled(win, on: bool) -> None:
    if getattr(win, "_comm_loading", False) or win.case_id is None:
        return
    try:
        C.set_flag(win.db.conn, win.case_id, on, win.user)
    except (ValueError, *storage.Errors) as e:
        QMessageBox.warning(win, C.FLAG_LABEL, str(e))
    refresh(win)


def refresh(win) -> bool:
    """Flag, toolbar action and tab of the open case (open_case, new case, a change on another PC). True when the
    records of the open case are not the ones shown before (the preview then needs its line again)."""
    panel = getattr(win, "comm_panel", None)
    box = getattr(win, "f_urgent", None)
    if panel is None or box is None:
        return False
    may = allowed(win)
    saved = win.case_id is not None
    try:
        recs = C.records(win.db.conn, win.case_id)
        flagged = C.flagged(win.db.conn, win.case_id)
    except storage.Errors:
        return False
    key = (win.case_id, tuple(r["id"] for r in recs))
    changed = key != getattr(win, "_comm_key", None)
    win._comm_key = key
    win._comm_loading = True
    try:
        box.setChecked(flagged)
    finally:
        win._comm_loading = False
    box.setVisible(may)
    box.setEnabled(may and saved)
    box.setToolTip(_flag_tip(win) if saved else "Slučaj se označava kada je sačuvan.")
    action = getattr(win, "a_comm", None)
    if action is not None:
        action.setVisible(may)
        action.setEnabled(may and saved)
    panel.fill(recs, flagged, saved, may)
    offer = getattr(win, "_comm_offer", None)
    if offer is not None and getattr(offer, "case_id", None) != win.case_id:
        close_offer(win)                             # the ex tempore offer belongs to the case it was made for
    tabs = win.right_tabs
    idx = tabs.indexOf(panel)
    if idx >= 0:
        tabs.setTabVisible(idx, may)
        tabs.setTabText(idx, f"{C.TAB} ({len(recs)})" if recs else C.TAB)
    return changed


def record(win, kind: str | None = None) -> bool:
    """Opens the dialog for the open case; True when a record was written."""
    if win.case_id is None or not allowed(win):
        return False
    if kind is None:
        from .. import case_sections
        kind = C.ET_KIND if case_sections.frozen_active(win.answers) else None
    d = CommDialog(win.db.conn, win.case_id, win.user, kind=kind, number=win.f_case.text().strip(), parent=win)
    if not d.exec():
        return False
    refresh(win)
    win.update_preview()
    win.statusBar().showMessage("Saopštenje je upisano.", 5000)
    return True


# ---------------------------------------------------------------- finalizing
def sign_reminder(win) -> bool:
    """Before the signature: a flagged case nobody was told of yet. True = go on signing."""
    try:
        needed = C.needs_reminder(win.db.conn, win.case_id)
    except storage.Errors:
        return True
    if not needed:
        return True
    box = QMessageBox(QMessageBox.Warning, TITLE,
                      "Slučaj je označen kao hitan ili neočekivan nalaz, a saopštenje nije upisano.\n\n"
                      "Upišite kome je nalaz saopšten, ili potpišite bez toga.", parent=win)
    write = box.addButton("Upiši saopštenje", QMessageBox.AcceptRole)
    sign = box.addButton("Potpiši bez toga", QMessageBox.DestructiveRole)
    box.addButton("Odustani", QMessageBox.RejectRole)
    box.setDefaultButton(write)
    choice = _ask(box, {write: "write", sign: "sign"})
    if choice == "sign":
        return True
    if choice == "write":
        return record(win)
    return False


def _ask(box: QMessageBox, choices: dict) -> str | None:
    """Shows the box and returns the choice of the button clicked (None: closed); tests replace it."""
    box.exec()
    return choices.get(box.clickedButton())


def after_signed(win, was_frozen: bool) -> QMessageBox | None:
    """An ex tempore was just signed: offer the record pre-filled as „Ex tempore rezultat” (one click to skip).
    The offer does not hold the window (it is not modal): it closes by itself when another case is opened."""
    if not was_frozen or win.case_id is None or not allowed(win):
        return None
    close_offer(win)
    box = QMessageBox(QMessageBox.Question, TITLE, "Ex tempore nalaz je potpisan. Upisati kome je rezultat saopšten?",
                      parent=win)
    box.setWindowModality(Qt.NonModal)
    write = box.addButton("Upiši saopštenje…", QMessageBox.AcceptRole)
    box.addButton("Preskoči", QMessageBox.RejectRole)
    box.setDefaultButton(write)
    box.case_id = win.case_id

    def clicked(button) -> None:
        win._comm_offer = None
        if button is write and win.case_id == box.case_id and record(win, C.ET_KIND):
            win.copy_report(silent=True)             # the copied report gets the line „Nalaz saopšten: …”
    box.buttonClicked.connect(lambda b: QTimer.singleShot(0, win, lambda: clicked(b)))
    box.write_button = write
    win._comm_offer = box
    box.show()
    return box


def close_offer(win) -> None:
    box = getattr(win, "_comm_offer", None)
    win._comm_offer = None
    if box is not None:
        try:
            box.close()
            box.deleteLater()
        except RuntimeError:                         # already gone
            pass


# ---------------------------------------------------------------- the Administrator
class CommAdminDialog(QDialog):
    """Podešavanja → „Saopštenja nalaza…”: the records of a period (Excel for accreditation), the report line
    switch and the department's list of urgent and unexpected diagnoses."""

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.recs: list[dict] = []
        self.setWindowTitle("Saopštenja nalaza")
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        today = date.today()
        self.d_from = QDateEdit(QDate(today.year, today.month, 1))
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
        self.table = QTableWidget(0, len(C.HEADER))
        self.table.setHorizontalHeaderLabels(C.HEADER)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        lay.addWidget(self.table, 1)
        self.line_box = QCheckBox("Na kraju izveštaja red „Nalaz saopšten: kome, datum i vreme, način” "
                                  "(hitan, neočekivan i ex tempore nalaz)")
        self.line_box.setChecked(C.report_line_on(db.conn))
        self.line_box.toggled.connect(lambda on: db.set_setting(C.REPORT_LINE_KEY, "1" if on else "0"))
        lay.addWidget(self.line_box)
        lay.addWidget(QLabel("Hitni i neočekivani nalazi odeljenja (jedan u redu; prikazuje se kao pomoć uz oznaku "
                             "na slučaju):"))
        self.urgent = QPlainTextEdit(C.urgent_list(db.conn))
        self.urgent.setMaximumHeight(120)
        lay.addWidget(self.urgent)
        brow = QHBoxLayout()
        save = QPushButton("Sačuvaj spisak")
        save.clicked.connect(self.save_list)
        reset = QPushButton("Vrati predloženi spisak")
        reset.clicked.connect(lambda: self.urgent.setPlainText(C.DEFAULT_URGENT_LIST))
        brow.addWidget(save)
        brow.addWidget(reset)
        brow.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        brow.addWidget(close)
        lay.addLayout(brow)
        self.resize(1100, 650)
        self.load()

    def _range(self) -> tuple[str, str]:
        a, b = self.d_from.date().toPython(), self.d_to.date().toPython()
        if a > b:
            a, b = b, a
        return a.isoformat(), b.isoformat()

    def load(self) -> None:
        self.recs = C.period(self.db.conn, *self._range())
        rows = C.table_rows(self.recs)
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, v in enumerate(row):
                self.table.setItem(i, j, QTableWidgetItem(v))
        self.table.resizeColumnsToContents()
        counts = {}
        for r in self.recs:
            counts[r["kind"]] = counts.get(r["kind"], 0) + 1
        self.count.setText(f"Upisa: {len(self.recs)}" + ("  (" + ", ".join(
            f"{C.KINDS[k]}: {n}" for k, n in counts.items() if k in C.KINDS) + ")" if counts else ""))
        self.excel_btn.setEnabled(bool(self.recs))

    def export(self) -> None:
        a, b = self._range()
        default = str(Path.home() / f"saopstenja_{a}_{b}.xlsx")
        path, _ = QFileDialog.getSaveFileName(self, "Izvoz u Excel", default, "Excel (*.xlsx)")
        if not path:
            return
        try:
            C.to_xlsx(path, self.recs)
        except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
            QMessageBox.warning(self, "Izvoz u Excel", xlsx_out.failure(e))
            return
        QMessageBox.information(self, "Izvoz u Excel", f"Sačuvano: {path}")

    def save_list(self) -> None:
        text = "\n".join(x.rstrip() for x in self.urgent.toPlainText().splitlines() if x.strip())
        self.db.set_setting(C.URGENT_LIST_KEY, text)
        self.urgent.setPlainText(text)
        parent = self.parent()
        if parent is not None:
            refresh(parent)


def show_admin(win) -> None:
    if not win._settings_allowed():
        return
    CommAdminDialog(win.db, win).exec()
