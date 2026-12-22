"""„Podsetnici” in the windows (part 2; the rules are in sinoptik/reminders.py).

- The strip above the form: one row per reminder the answers trigger, „Podsetnik: <šta> (<izvor>)” with „Naruči”,
  „Već urađeno” and „Nije potrebno”; a reminder answered by an order of another case of the patient says „već urađeno
  na <PH broj>” and needs no click; answered ones leave the strip.
- „Naruči” fills the strip „Dodatna obrada materijala” (Imunohistohemija and the panel's antibodies, or the analysis
  of the rule); the doctor adds the block and sends it there as usual. The order is then found by the lookback.
- Finalizing: unanswered reminders in one warning that never blocks (sign_warning).
- Podešavanja → „Podsetnici…” (Administrator): each rule on or off, and the antibody panels.
No colours here.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QDoubleSpinBox, QFrame, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QPlainTextEdit, QPushButton, QSplitter, QSpinBox, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget, QHeaderView)

from ..auth import AuthError
from .. import fixation as F
from .. import reminders as R
from .. import storage

TITLE = "Podsetnik"


def allowed(win) -> bool:
    return not getattr(win, "grossing", False) and win.can("edit")


class ReminderStrip(QFrame):
    """The rows of the open form's reminders."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setObjectName("labStrip")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(6, 3, 6, 3)
        self.lay.setSpacing(2)
        self.rows: dict[str, QWidget] = {}
        self.note = QLabel()                                      # P6: the fixation times of a breast specimen
        self.note.setObjectName("suggestion")
        self.note.setWordWrap(True)
        self.note.hide()
        self.lay.addWidget(self.note)
        self.hide()

    def set_note(self, text: str) -> None:
        self.note.setText(f"Podsetnik: {text}" if text else "")
        self.note.setVisible(bool(text))
        self.setVisible(bool(self.rows) or bool(text))

    def fill(self, sts: list[dict], may_answer: bool) -> None:
        shown = [s for s in sts if not s["own"] and (s["before"] or not s["outcome"])]
        key = (tuple((s["rule"]["id"], s["before"], s["found_on"]) for s in shown), may_answer)
        if key == getattr(self, "_key", None):
            return                                               # nothing new: the rows stay as they are
        self._key = key
        for w in self.rows.values():
            w.setParent(None)
            w.deleteLater()
        self.rows = {}
        conn = self.win.db.conn
        for s in shown:                                          # ordered here or answered: off the strip
            r = s["rule"]
            row = QWidget()
            hl = QHBoxLayout(row)
            hl.setContentsMargins(0, 0, 0, 0)
            what = R.suggestion(conn, r)
            text = f"Podsetnik: {what}" + (f" – već urađeno na {s['found_on']}" if s["before"] else "")
            label = QLabel(text + (f"  <span>({r.get('izvor')})</span>" if r.get("izvor") else ""))
            label.setObjectName("hint" if s["before"] else "suggestion")
            label.setTextFormat(Qt.RichText)
            label.setWordWrap(True)
            label.setToolTip(r.get("izvor") or "")
            hl.addWidget(label, 1)
            row.buttons = {}
            if not s["before"]:
                for name, slot in (("Naruči", lambda _=False, rule=r: order(self.win, rule)),
                                   ("Već urađeno", lambda _=False, rule=r: answer(self.win, rule, "vec_uradjeno")),
                                   ("Nije potrebno", lambda _=False, rule=r: answer(self.win, rule, "nije_potrebno"))):
                    b = QPushButton(name)
                    b.setEnabled(may_answer)
                    b.clicked.connect(slot)
                    hl.addWidget(b)
                    row.buttons[name] = b
            self.lay.insertWidget(self.lay.indexOf(self.note), row)
            self.rows[r["id"]] = row
        self.setVisible(bool(self.rows) or self.note.isVisibleTo(self))


def build(win, layout) -> ReminderStrip:
    strip = win.reminder_strip = ReminderStrip(win)
    layout.addWidget(strip)
    if getattr(win, "lab_panel", None) is not None:      # an order sent from the strip answers its reminder
        win.lab_panel.orders_changed.connect(lambda: refresh(win))
    return strip


def current(win) -> list[dict]:
    try:
        return R.states(win.db.conn, win.case_id, win.f_pid.text().strip(), win.protocol.id, win.answers)
    except (storage.StorageError, *storage.Errors):
        return []


def refresh(win) -> list[dict]:
    """After every change of the form (update_preview) and of the case."""
    strip = getattr(win, "reminder_strip", None)
    if strip is None or win.form is None:
        return []
    from . import fixation as fix_ui
    strip.set_note(fix_ui.reminder(win))                         # P6: also at the grossing table
    if not allowed(win) or win.status == "final":
        strip.fill([], False)
        return []
    sts = current(win)
    written = getattr(win, "_reminders_written", None)       # PR B: written once per (case, rule) per open case
    if written is None or written[0] != win.case_id:
        written = (win.case_id, set())
        win._reminders_written = written
    try:
        R.remember(win.db.conn, win.case_id, sts, written[1])
    except (storage.StorageError, *storage.Errors):
        pass
    strip.fill(sts, win.case_id is not None)
    win._reminders = sts
    return sts


def _need_saved(win) -> bool:
    if win.case_id is None:
        QMessageBox.information(win, TITLE, "Najpre sačuvajte slučaj.")
        return False
    return True


def answer(win, rule: dict, outcome: str) -> None:
    if not _need_saved(win):
        return
    reason = ""
    if outcome == "nije_potrebno":
        reason, ok = QInputDialog.getText(win, TITLE, f"Zašto {R.suggestion(win.db.conn, rule)} nije potrebno?"
                                                       " (kratko)")
        if not ok:
            return
    try:
        R.answer(win.db.conn, win.case_id, rule["id"], outcome, win.user, reason)
    except (ValueError, AuthError, *storage.Errors) as e:
        QMessageBox.warning(win, TITLE, str(e))
        return
    refresh(win)


def order(win, rule: dict) -> None:
    """Fills the strip „Dodatna obrada materijala”; the order itself is sent there."""
    if not _need_saved(win):
        return
    panel = getattr(win, "lab_panel", None)
    if panel is None:
        QMessageBox.information(win, TITLE, "Narudžbenice za laboratoriju šalje patolog.")
        return
    conn = win.db.conn
    note = ""
    if panel.editing is not None:
        panel.reset_form()
    if not panel.toggle.isChecked():
        panel.toggle.setChecked(True)
    service, ids = None, []
    if rule.get("panel"):
        ids, missing = R.match_antibodies(conn, R.panel_antibodies(conn, rule["panel"]))
        service = "antibodies"
        if missing:
            note = "Nema na spisku antitela: " + ", ".join(missing) + "."
    else:
        found = R.service_for(conn, rule)
        if found is not None:
            service = found["id"]
        else:
            ids, missing = R.match_antibodies(conn, rule.get("antitelo") or ())
            if ids:
                service = "antibodies"
            else:
                note = f"Laboratorija nema analizu za: {rule.get('naziv')}. Izaberite analizu u traci."
    if service is not None:
        for i in range(panel.service.count()):
            s = panel.service.itemData(i)
            if s and (s["id"] == service if isinstance(service, int) else s["kind"] == service):
                panel.service.setCurrentIndex(i)
                break
        if ids:
            panel.grid.set_picked(ids)
    panel.block.setFocus()
    win.statusBar().showMessage(f"Podsetnik: {R.suggestion(conn, rule)} – upišite kalup i pošaljite narudžbenicu."
                                + (f" {note}" if note else ""), 12_000)


def sign_warning(win) -> bool:
    """Before the signature: True = go on signing."""
    if not allowed(win):
        return True
    from . import fixation as fix_ui
    items = [R.suggestion(win.db.conn, s["rule"]) for s in R.unanswered(current(win))]
    fix = fix_ui.reminder(win)                                   # P6: missing or out-of-range fixation times
    if fix:
        items.append(fix)
    if not items:
        return True
    names = "\n• ".join(items)
    return QMessageBox.warning(win, "Podsetnici", f"Na podsetnik nije odgovoreno:\n• {names}\n\nPotpisati ipak?",
                               QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes


# ---------------------------------------------------------------- the Administrator
class RemindersDialog(QDialog):
    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Podsetnici")
        lay = QVBoxLayout(self)
        split = QSplitter(Qt.Vertical)
        top = QWidget()
        tl = QVBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.addWidget(QLabel("<b>Podsetnici odeljenja</b> (štiklirani se prikazuju lekarima):"))
        self.rules = QTableWidget(0, 4)
        self.rules.setHorizontalHeaderLabels(["Podsetnik", "Predlog", "Jačina", "Izvor"])
        self.rules.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.rules.horizontalHeader().setStretchLastSection(True)
        self.rules.itemChanged.connect(self._rule_changed)
        tl.addWidget(self.rules)
        split.addWidget(top)
        bottom = QWidget()
        bl = QVBoxLayout(bottom)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.addWidget(QLabel("<b>Paneli antitela</b> (imena kao u spisku antitela, jedno u redu):"))
        prow = QHBoxLayout()
        self.panels = QListWidget()
        self.panels.currentItemChanged.connect(self._panel_picked)
        prow.addWidget(self.panels, 1)
        right = QVBoxLayout()
        self.p_name = QLineEdit()
        self.p_name.setPlaceholderText("Ime panela")
        self.p_abs = QPlainTextEdit()
        self.p_abs.setPlaceholderText("MLH1\nPMS2\nMSH2\nMSH6")
        right.addWidget(self.p_name)
        right.addWidget(self.p_abs, 1)
        brow = QHBoxLayout()
        for text, slot in (("Sačuvaj panel", self.save_panel), ("Novi panel", self.new_panel),
                           ("Obriši panel", self.remove_panel)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            brow.addWidget(b)
        right.addLayout(brow)
        prow.addLayout(right, 2)
        bl.addLayout(prow)
        split.addWidget(bottom)
        lay.addWidget(split, 1)
        lay.addLayout(self._fixation_row())                       # P6: fixation times of breast specimens
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        crow = QHBoxLayout()
        crow.addStretch(1)
        crow.addWidget(close)
        lay.addLayout(crow)
        self.resize(900, 650)
        self.load()

    def _fixation_row(self) -> QHBoxLayout:
        lim = F.limits(self.db.conn)
        row = QHBoxLayout()
        self.f_on = QCheckBox("Fiksacija tkiva dojke (ER, PR, HER2): hladna ishemija do")
        self.f_on.setChecked(lim["on"])
        self.f_ci = QSpinBox()
        self.f_ci.setRange(1, 24 * 60)
        self.f_ci.setSuffix(" min")
        self.f_ci.setValue(int(lim["ci_max"]))
        self.f_min, self.f_max = QDoubleSpinBox(), QDoubleSpinBox()
        for w, v in ((self.f_min, lim["fix_min"]), (self.f_max, lim["fix_max"])):
            w.setRange(0, 24 * 30)
            w.setDecimals(1)
            w.setSuffix(" h")
            w.setValue(v)
        save = QPushButton("Sačuvaj")
        save.clicked.connect(self.save_fixation)
        self.f_note = QLabel()
        for w in (self.f_on, self.f_ci, QLabel("; fiksacija od"), self.f_min, QLabel("do"), self.f_max, save,
                  self.f_note):
            row.addWidget(w)
        row.addStretch(1)
        return row

    def save_fixation(self) -> None:
        try:
            F.set_limits(self.db.conn, self.f_on.isChecked(), self.f_ci.value(), self.f_min.value(), self.f_max.value())
        except ValueError as e:
            QMessageBox.warning(self, "Fiksacija", str(e))
            return
        self.f_note.setText("Sačuvano.")

    def load(self) -> None:
        rules = R.load_rules()
        self.rules.blockSignals(True)
        self.rules.setRowCount(len(rules))
        for i, r in enumerate(rules):
            it = QTableWidgetItem(r.get("naziv") or r["id"])
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if R.is_on(self.db.conn, r) else Qt.Unchecked)
            it.setData(Qt.UserRole, r["id"])
            self.rules.setItem(i, 0, it)
            for j, v in enumerate((R.suggestion(self.db.conn, r), r.get("jacina") or "", r.get("izvor") or ""), 1):
                self.rules.setItem(i, j, QTableWidgetItem(v))
        self.rules.resizeColumnsToContents()
        self.rules.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.rules.blockSignals(False)
        keep = self.p_name.text()
        self.panels.clear()
        for p in R.panels(self.db.conn):
            li = QListWidgetItem(f"{p['name']}: {', '.join(p['antibodies'])}")
            li.setData(Qt.UserRole, p)
            self.panels.addItem(li)
            if p["name"] == keep:
                self.panels.setCurrentItem(li)

    def _rule_changed(self, it) -> None:
        if it.column() == 0:
            R.set_rule_on(self.db.conn, it.data(Qt.UserRole), it.checkState() == Qt.Checked)

    def _panel_picked(self, li, _prev=None) -> None:
        p = li.data(Qt.UserRole) if li else None
        self._editing = p["name"] if p else None
        self.p_name.setText(p["name"] if p else "")
        self.p_abs.setPlainText("\n".join(p["antibodies"]) if p else "")

    def new_panel(self) -> None:
        self.panels.setCurrentItem(None)
        self._editing = None
        self.p_name.clear()
        self.p_abs.clear()
        self.p_name.setFocus()

    def save_panel(self) -> None:
        try:
            R.save_panel(self.db.conn, self.p_name.text(), self.p_abs.toPlainText().splitlines(),
                         getattr(self, "_editing", None))
        except ValueError as e:
            QMessageBox.warning(self, "Paneli antitela", str(e))
            return
        self._editing = " ".join(self.p_name.text().split())
        self.load()

    def remove_panel(self) -> None:
        name = getattr(self, "_editing", None)
        if not name:
            return
        used = [r.get("naziv") for r in R.load_rules() if (r.get("panel") or "").lower() == name.lower()]
        if used and QMessageBox.question(self, "Paneli antitela", f"Panel „{name}” koristi podsetnik: "
                                         f"{', '.join(used)}. Obrisati ipak?") != QMessageBox.Yes:
            return
        R.remove_panel(self.db.conn, name)
        self.new_panel()
        self.load()


def show_admin(win) -> None:
    if not win._settings_allowed():
        return
    RemindersDialog(win.db, win).exec()
    if getattr(win, "_fix", None):
        win._fix["key"] = None                                    # the fixation limits are read again
    win.update_preview() if win.form is not None else refresh(win)
