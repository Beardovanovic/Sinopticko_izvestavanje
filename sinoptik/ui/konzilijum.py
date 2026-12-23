"""Konzilijum in the windows (the rules are in sinoptik/konzilijum.py).

- „Konzilijum ▾” on the toolbar of the reporting window: „Za konzilijum…” puts the open (saved) case on a board's
  meeting with an optional question; „Konzilijum…” opens the window of the meetings.
- The window „Konzilijum”: a board and a meeting date, the cases of that meeting with organ, diagnosis, pTNM / stage,
  key markers, question and conclusion. Add (by PH number), remove, up, down, question, „Zaključak konzilijuma”;
  „Štampaj listu…” and „Sačuvaj PDF…” (levels that may print). Double click opens the case.
- The strip on the case (under the earlier results): the case's boards and meetings with the question and the
  conclusion; „Zaključak…” next to each for a pathologist or the Administrator.
- Podešavanja → „Konzilijumi…” (Administrator): add, rename, retire, bring back a board.
Residents look but change nothing; other levels do not see it. No colours here.
"""
from __future__ import annotations

from html import escape
from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QToolButton, QVBoxLayout)

from .. import konzilijum as K
from .. import storage
from . import theme

DB_AWAY = "Baza podataka trenutno nije dostupna. Pokušajte ponovo za trenutak."
NO_BOARDS = ("Administrator još nije uneo nazive konzilijuma (Podešavanja → Konzilijumi…).")


def guarded(parent, title: str, fn, *args, **kw) -> tuple[bool, object]:
    """(True, result) or (False, None) after the user was told why not."""
    try:
        return True, fn(*args, **kw)
    except K.KonzError as e:
        QMessageBox.warning(parent, title, str(e))
    except storage.Errors:
        QMessageBox.information(parent, title, DB_AWAY)
    return False, None


def _user(win):
    return getattr(win, "user", None)


def _qdate(iso: str | None) -> QDate:
    d = QDate.fromString(str(iso or "")[:10], "yyyy-MM-dd")
    return d if d.isValid() else QDate.currentDate()


def _iso(d: QDate) -> str:
    return d.toString("yyyy-MM-dd")


def _date_edit(iso: str | None = None) -> QDateEdit:
    e = QDateEdit(_qdate(iso))
    e.setCalendarPopup(True)
    e.setDisplayFormat("dd.MM.yyyy.")
    e.setKeyboardTracking(False)      # TE3: a typed date counts once it is finished (Enter, Tab), not at every digit
    return e


class LimitCounter(QLabel):
    """TE3: „123 / 2000 znakova” under a free text; it warns when the text is over its limit (the dialog then
    refuses to save instead of cutting the text)."""

    def __init__(self, edit: QPlainTextEdit, limit: int, parent=None):
        super().__init__(parent)
        self.edit, self.limit = edit, limit
        self.setAlignment(Qt.AlignRight)
        edit.textChanged.connect(self.update_count)
        self.update_count()

    def count(self) -> int:
        return len(K._text(self.edit.toPlainText()))

    def over(self) -> bool:
        return self.count() > self.limit

    def update_count(self) -> None:
        n = self.count()
        if n > self.limit:
            self.setText(f"{n} / {self.limit} znakova – {n - self.limit} više od dozvoljenog")
            theme.set_tone(self, "alarm")
        else:
            self.setText(f"{n} / {self.limit} znakova")
            theme.set_tone(self, "muted")


def _refuse_long(parent, title: str, counter: LimitCounter, what: str) -> bool:
    """True (after a message) when the text is over its limit: the dialog stays open, nothing is cut."""
    if not counter.over():
        return False
    QMessageBox.warning(parent, title, f"{what} može imati najviše {counter.limit} znakova (sada {counter.count()}). "
                                       "Skratite tekst pa sačuvajte.")
    counter.edit.setFocus()
    return True


# ---------------------------------------------------------------- the reporting window: toolbar, strip
def install(win) -> None:
    """„Konzilijum ▾” before „Laboratorija” and Podešavanja → „Konzilijumi…”; shown by apply_role through
    win._role_options (konzilijum, konz_edit, konz_boards)."""
    menu = QMenu(win)
    a_for = win.a_konz_for = menu.addAction(K.FOR_CASE, lambda: for_case(win))
    a_for.setToolTip("Prijavi otvoreni slučaj za konzilijum (konzilijum, datum, pitanje)")
    a_win = win.a_konz_window = menu.addAction(K.WINDOW, lambda: show_window(win))
    btn = win.konz_btn = QToolButton(text="Konzilijum ▾")
    btn.setToolTip("Konzilijum: slučajevi po sastancima, lista za štampu, zaključak konzilijuma")
    btn.setMenu(menu)
    btn.setPopupMode(QToolButton.InstantPopup)
    a_btn = win.a_konz = win.toolbar.insertWidget(win.a_lab, btn)
    a_boards = win.a_konz_boards = win.settings_menu.addAction(K.BOARDS, lambda: show_boards(win))
    win._role_options["konzilijum"] = [a_btn, a_win]
    win._role_options["konz_edit"] = [a_for]
    win._role_options["konz_boards"] = [a_boards]
    try:
        from . import live as live_ui
        live_ui.shared(win.db).changed.connect(lambda areas: _live(win, areas))
    except Exception:                                  # noqa: BLE001 - no live refresh (tests without a QApplication)
        pass


def _live(win, areas) -> None:
    from .. import live
    if live.CASES in areas:
        try:
            refresh(win)
        except RuntimeError:                           # the window was closed
            pass


def build(win, meta) -> QLabel:
    """The strip, as a row of the form under the earlier results."""
    label = win.l_konz = QLabel()
    label.setObjectName("labTag")
    label.setWordWrap(True)
    label.setTextFormat(Qt.RichText)
    label.setTextInteractionFlags(Qt.LinksAccessibleByMouse | Qt.LinksAccessibleByKeyboard)
    label.linkActivated.connect(lambda link: _strip_link(win, link))
    label.setToolTip("Konzilijumi na koje je slučaj prijavljen, pitanje i zaključak konzilijuma. "
                     "Zaključak nije deo izveštaja i ne štampa se na njemu.")
    label.hide()
    meta.addRow("", label)
    return label


def visible(win) -> bool:
    return K.may_view(_user(win)) and not getattr(win, "grossing", False)


def strip_html(entries: list[dict], editable: bool) -> str:
    if not entries:
        return ""
    lines = []
    for e in entries:
        line = escape(K.entry_line(e))
        if editable:
            line += f" · <a href=\"konz:{e['id']}\">Zaključak…</a>"
        lines.append(line)
    return f"<b>{K.TITLE} ({len(entries)}):</b><br>" + "<br>".join(lines)


def refresh(win) -> None:
    """The strip and „Za konzilijum…” of the open case (after every open, save, new case and live change)."""
    a_for = getattr(win, "a_konz_for", None)
    if a_for is not None:
        a_for.setEnabled(getattr(win, "case_id", None) is not None)
    label = getattr(win, "l_konz", None)
    if label is None:
        return
    entries = []
    if visible(win) and getattr(win, "case_id", None) is not None:
        try:
            entries = K.case_entries(win.db.conn, win.case_id)
        except storage.Errors:
            return
    label.setText(strip_html(entries, K.may_edit(_user(win))))
    label.setVisible(bool(entries))


def _strip_link(win, link: str) -> None:
    try:
        eid = int(str(link).split(":", 1)[1])
    except (IndexError, ValueError):
        return
    if edit_conclusion(win, win.db, _user(win), eid):
        refresh(win)


# ---------------------------------------------------------------- dialogs
class ForCaseDialog(QDialog):
    """„Za konzilijum…”: board, meeting date, question."""

    def __init__(self, boards: list[dict], case_number: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{K.FOR_CASE.rstrip('…')} – {case_number}")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.board = QComboBox()
        for b in boards:
            self.board.addItem(b["name"], b["id"])
        self.date = _date_edit()
        self.question = QPlainTextEdit()
        self.question.setPlaceholderText("Pitanje ili napomena za konzilijum (nije obavezno)")
        self.question.setFixedHeight(90)
        form.addRow("Konzilijum:", self.board)
        form.addRow("Datum sastanka:", self.date)
        form.addRow("Pitanje:", self.question)
        self.counter = LimitCounter(self.question, K.MAX_QUESTION)
        form.addRow("", self.counter)
        lay.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Prijavi")
        bb.button(QDialogButtonBox.Cancel).setText("Odustani")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def accept(self) -> None:
        if not _refuse_long(self, self.windowTitle(), self.counter, "Pitanje za konzilijum"):
            super().accept()

    def values(self) -> tuple[int, str, str]:
        return self.board.currentData(), _iso(self.date.date()), self.question.toPlainText()


def for_case(win) -> None:
    user = _user(win)
    if not K.may_edit(user):
        return
    if win.case_id is None:
        QMessageBox.information(win, K.TITLE, "Sačuvajte slučaj pre prijave za konzilijum.")
        return
    try:
        boards = K.boards(win.db.conn)
    except storage.Errors:
        QMessageBox.information(win, K.TITLE, DB_AWAY)
        return
    if not boards:
        QMessageBox.information(win, K.TITLE, NO_BOARDS)
        return
    dlg = ForCaseDialog(boards, win.f_case.text().strip(), win)
    if dlg.exec() != QDialog.Accepted:
        return
    board_id, day, question = dlg.values()
    ok, _ = guarded(win, K.TITLE, K.add_case, win.db.conn, win.case_id, board_id, day, question, user)
    if ok:
        refresh(win)
        win.statusBar().showMessage(f"Slučaj je prijavljen za konzilijum ({dlg.board.currentText()}, "
                                    f"{K.fmt_date(day)}).", 5000)


class TextDialog(QDialog):
    """A longer free text (the conclusion, the question), with a counter; over the limit it refuses to save with a
    message and keeps the text (TE3: never cut silently)."""

    def __init__(self, title: str, head: str, text: str, limit: int, parent=None, read_only: bool = False,
                 what: str = "Tekst"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.what = what
        lay = QVBoxLayout(self)
        lab = self.head = QLabel(head)
        lab.setWordWrap(True)
        lay.addWidget(lab)
        self.edit = QPlainTextEdit(text or "")
        self.edit.setReadOnly(read_only)
        self.limit = limit
        lay.addWidget(self.edit, 1)
        self.counter = LimitCounter(self.edit, limit)
        self.counter.setVisible(not read_only)
        lay.addWidget(self.counter)
        bb = QDialogButtonBox(QDialogButtonBox.Close if read_only else QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        if not read_only:
            bb.button(QDialogButtonBox.Save).setText("Sačuvaj")
            bb.button(QDialogButtonBox.Cancel).setText("Odustani")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(520, 340)

    def accept(self) -> None:
        if self.edit.isReadOnly() or not _refuse_long(self, self.windowTitle(), self.counter, self.what):
            super().accept()

    def text(self) -> str:
        return self.edit.toPlainText()


def _conclusion_head(e: dict) -> str:
    head = (f"{e.get('board_name') or ''}, sastanak {K.fmt_date(e['meeting_date'])}. Zaključak se čuva uz slučaj i "
            "vidi se na slučaju i na listi konzilijuma; izveštaj se ne menja i zaključak se ne štampa na njemu.")
    if e.get("concluded_at"):
        head += (f"\nUpisao/la: {e.get('concluded_name') or e.get('concluded_by') or ''}, "
                 f"{e['concluded_at'][:16].replace('T', ' ')}")
    return head


def edit_conclusion(parent, db, user, entry_id: int) -> bool:
    """The conclusion of one case at one meeting. TE3: the save checks that nobody changed the conclusion since the
    dialog opened; if somebody did, the user is told, nothing of theirs is lost (it is in the message's details)
    and the dialog opens again with the conclusion as it is now."""
    try:
        e = K.entry(db.conn, entry_id)
    except storage.Errors:
        QMessageBox.information(parent, K.CONCLUSION, DB_AWAY)
        return False
    if e is None:
        return False
    editable = K.may_edit(user)
    seen = e.get("conclusion") or ""
    shown = seen
    while True:
        dlg = TextDialog(K.CONCLUSION, _conclusion_head(e), shown, K.MAX_CONCLUSION, parent,
                         read_only=not editable, what="Zaključak konzilijuma")
        if dlg.exec() != QDialog.Accepted or not editable:
            return False
        mine = dlg.text()
        try:
            return bool(K.set_conclusion(db.conn, entry_id, mine, user, expected=seen))
        except K.KonzConflict as c:
            box = QMessageBox(QMessageBox.Warning, K.CONCLUSION, str(c), QMessageBox.Ok, parent)
            box.setDetailedText("Vaš tekst (nije sačuvan):\n\n" + mine)
            box.exec()
            try:
                e = K.entry(db.conn, entry_id) or e
            except storage.Errors:
                pass
            seen = shown = c.fresh
        except K.KonzError as err:
            QMessageBox.warning(parent, K.CONCLUSION, str(err))
            return False
        except storage.Errors:
            QMessageBox.information(parent, K.CONCLUSION, DB_AWAY)
            return False


def edit_question(parent, db, user, entry_id: int) -> bool:
    try:
        e = K.entry(db.conn, entry_id)
    except storage.Errors:
        QMessageBox.information(parent, K.TITLE, DB_AWAY)
        return False
    if e is None or not K.may_edit(user):
        return False
    dlg = TextDialog("Pitanje za konzilijum", f"{e.get('board_name') or ''}, {K.fmt_date(e['meeting_date'])}",
                     e.get("question") or "", K.MAX_QUESTION, parent, what="Pitanje za konzilijum")
    if dlg.exec() != QDialog.Accepted:
        return False
    ok, changed = guarded(parent, K.TITLE, K.set_question, db.conn, entry_id, dlg.text(), user)
    return bool(ok and changed)


# ---------------------------------------------------------------- the window of the meetings
COLUMNS = ("R. br.", "PH broj", "ID pacijenta", "Organ", "Dijagnoza", "pTNM / stadijum", "Markeri", "Pitanje",
           K.CONCLUSION)


class KonzilijumWindow(QDialog):
    """Board and meeting date, the cases of that meeting; double click opens the case in the reporting window."""

    def __init__(self, db, protocols: dict, user=None, parent=None, open_case=None):
        super().__init__(parent)
        self.db, self.protocols, self.user, self.open_case = db, protocols, user, open_case
        self.rows: list[dict] = []
        self.setWindowTitle(K.TITLE)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.board = QComboBox()
        self.board.setMinimumWidth(180)
        self.date = _date_edit()
        self.meetings = QComboBox()
        self.meetings.setToolTip("Sastanci ovog konzilijuma na koje su prijavljeni slučajevi")
        top.addWidget(QLabel("Konzilijum:"))
        top.addWidget(self.board)
        top.addWidget(QLabel("Datum:"))
        top.addWidget(self.date)
        top.addWidget(QLabel("Sastanci:"))
        top.addWidget(self.meetings, 1)
        lay.addLayout(top)
        self.note = QLabel()
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setWordWrap(True)
        hh = self.table.horizontalHeader()
        for c in range(len(COLUMNS)):
            hh.setSectionResizeMode(c, QHeaderView.Interactive)
        hh.setStretchLastSection(True)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.open_row(r))
        self.table.itemSelectionChanged.connect(self._sync_buttons)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        mk = lambda text, slot: (b := QPushButton(text), b.clicked.connect(slot), row.addWidget(b))[0]
        self.b_add = mk("Dodaj slučaj…", self.add_case)
        self.b_remove = mk("Ukloni", self.remove)
        self.b_up = mk("Gore", lambda: self.move(-1))
        self.b_down = mk("Dole", lambda: self.move(1))
        self.b_question = mk("Pitanje…", self.question)
        self.b_conclusion = mk("Zaključak…", self.conclusion)
        row.addStretch(1)
        self.b_print = mk("Štampaj listu…", self.print_list)
        self.b_pdf = mk("Sačuvaj PDF…", self.save_pdf)
        self.b_boards = mk(K.BOARDS, self.boards_dialog)
        self.b_close = mk("Zatvori", self.close)
        lay.addLayout(row)
        editable = K.may_edit(user)
        for b in (self.b_add, self.b_remove, self.b_up, self.b_down, self.b_question):
            b.setVisible(editable)
        self.b_conclusion.setText("Zaključak…" if editable else "Prikaži zaključak…")
        printing = user is None or user.can("print")
        self.b_print.setVisible(printing)
        self.b_pdf.setVisible(printing)
        self.b_boards.setVisible(K.may_manage(user))
        self.board.currentIndexChanged.connect(self._board_changed)
        self.date.dateChanged.connect(lambda _d: self.reload())
        self.meetings.activated.connect(self._meeting_picked)
        self.resize(1200, 640)
        self.load_boards()
        try:
            from . import live as live_ui
            live_ui.shared(db).changed.connect(self._live)
        except Exception:                              # noqa: BLE001 - no live refresh
            pass

    # ---- data
    def _live(self, areas) -> None:
        from .. import live
        if live.CASES in areas and self.isVisible():
            self.reload(keep=True)

    def load_boards(self, select: int | None = None) -> None:
        current = select if select is not None else self.board.currentData()
        self.board.blockSignals(True)
        self.board.clear()
        try:
            boards = K.boards(self.db.conn, include_retired=True)
        except storage.Errors:
            boards = []
        self._names = {b["id"]: b["name"] for b in boards}  # TE3: the name comes from the data, not the combo text
        for b in sorted(boards, key=lambda b: (b["retired"], b["name"].casefold())):
            self.board.addItem(b["name"] + (" (ukinut)" if b["retired"] else ""), b["id"])
        i = self.board.findData(current)
        self.board.setCurrentIndex(i if i >= 0 else 0)
        self.board.blockSignals(False)
        self._board_changed()

    def board_id(self) -> int | None:
        return self.board.currentData()

    def board_name(self) -> str:
        """The chosen board's name as stored (a retired board's „(ukinut)” is only on the screen)."""
        return getattr(self, "_names", {}).get(self.board_id(), "")

    def meeting_date(self) -> str:
        return _iso(self.date.date())

    def _board_changed(self) -> None:
        self._fill_meetings()
        self.reload()

    def _fill_meetings(self) -> None:
        self.meetings.blockSignals(True)
        self.meetings.clear()
        bid = self.board_id()
        try:
            found = K.meetings(self.db.conn, bid) if bid is not None else []
        except storage.Errors:
            found = []
        for day, n in found:
            self.meetings.addItem(f"{K.fmt_date(day)} ({n})", day)
        i = self.meetings.findData(self.meeting_date())
        self.meetings.setCurrentIndex(i)
        self.meetings.blockSignals(False)

    def _meeting_picked(self, i: int) -> None:
        day = self.meetings.itemData(i)
        if day:
            self.date.setDate(_qdate(day))

    def reload(self, keep: bool = False) -> None:
        sel = self.selected()
        keep_id = sel["id"] if keep and sel else None
        bid = self.board_id()
        if bid is None:
            self.rows = []
            self.note.setText(NO_BOARDS)
        else:
            try:
                self.rows = K.meeting_rows(self.db.conn, self.protocols, bid, self.meeting_date())
            except storage.Errors:
                return
            self.note.setText(f"{len(self.rows)} slučaj(eva) na sastanku {K.fmt_date(self.meeting_date())}."
                              if self.rows else "Na ovom sastanku još nema prijavljenih slučajeva.")
        if keep:
            self._fill_meetings()
        self.table.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            s = r["s"]
            number = r["case_number"] or ""
            dx = s["diagnosis"] + ("" if s["signed"] else f" ({K.UNSIGNED})")
            cells = (f"{i + 1}.", number, r.get("patient_id") or "", s["organ"], dx, s["stage"], "; ".join(s["markers"]),
                     r.get("question") or "", r.get("conclusion") or "")
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setToolTip(text)
                if c == 0:
                    it.setData(Qt.UserRole, r["id"])
                self.table.setItem(i, c, it)
        self.table.resizeRowsToContents()
        if keep_id is not None:
            self.select_entry(keep_id)
        self._sync_buttons()

    def select_entry(self, entry_id: int) -> None:
        for i, r in enumerate(self.rows):
            if r["id"] == entry_id:
                self.table.selectRow(i)
                return

    def selected(self) -> dict | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows or rows[0].row() >= len(self.rows):
            return None
        return self.rows[rows[0].row()]

    def _sync_buttons(self) -> None:
        sel = self.selected()
        for b in (self.b_remove, self.b_up, self.b_down, self.b_question, self.b_conclusion):
            b.setEnabled(sel is not None)
        self.b_add.setEnabled(self.board_id() is not None)
        for b in (self.b_print, self.b_pdf):
            b.setEnabled(self.board_id() is not None and bool(self.rows))

    # ---- actions
    def add_case(self) -> None:
        bid = self.board_id()
        if bid is None:
            return
        number, ok = QInputDialog.getText(self, "Dodaj slučaj", "Broj patohistološkog protokola (npr. 1234/26):")
        number = (number or "").strip()
        if not ok or not number:
            return
        try:
            found = self.db.numbered_cases(number)
        except storage.Errors:
            QMessageBox.information(self, K.TITLE, DB_AWAY)
            return
        if not found:
            QMessageBox.information(self, K.TITLE, f"Slučaj sa brojem „{number}” ne postoji.")
            return
        case = found[0]
        if len(found) > 1:
            names = [f"{c['case_number']} · {c.get('patient_id') or ''}" for c in found]
            pick, ok = QInputDialog.getItem(self, "Dodaj slučaj", "Više slučajeva ima ovaj broj:", names, 0, False)
            if not ok:
                return
            case = found[names.index(pick)]
        board = self.board_name()
        q = TextDialog("Pitanje za konzilijum", f"{case['case_number']} – {board}, {K.fmt_date(self.meeting_date())}",
                       "", K.MAX_QUESTION, self, what="Pitanje za konzilijum")
        if q.exec() != QDialog.Accepted:
            return
        ok, eid = guarded(self, K.TITLE, K.add_case, self.db.conn, case["id"], bid, self.meeting_date(), q.text(),
                          self.user)
        if ok:
            self.reload()
            self._fill_meetings()
            self.select_entry(eid)

    def remove(self) -> None:
        sel = self.selected()
        if sel is None:
            return
        if QMessageBox.question(self, K.TITLE, f"Ukloniti slučaj {sel['case_number']} sa ovog konzilijuma?") \
                != QMessageBox.Yes:
            return
        if guarded(self, K.TITLE, K.remove, self.db.conn, sel["id"], self.user)[0]:
            self.reload()
            self._fill_meetings()

    def move(self, delta: int) -> None:
        sel = self.selected()
        if sel is None:
            return
        ok, moved = guarded(self, K.TITLE, K.move, self.db.conn, sel["id"], delta, self.user)
        if ok and moved:
            self.reload()
            self.select_entry(sel["id"])

    def question(self) -> None:
        sel = self.selected()
        if sel is not None and edit_question(self, self.db, self.user, sel["id"]):
            self.reload(keep=True)

    def conclusion(self) -> None:
        sel = self.selected()
        if sel is not None and edit_conclusion(self, self.db, self.user, sel["id"]):
            self.reload(keep=True)

    def open_row(self, row: int) -> None:
        if 0 <= row < len(self.rows) and self.open_case is not None:
            self.open_case(self.rows[row]["case_id"])

    def html(self) -> str:
        who = getattr(self.user, "display", "") if self.user is not None else ""
        return K.print_html(self.board_name(), self.meeting_date(), self.rows, who)

    def print_list(self) -> None:
        if not self.rows:
            return
        try:
            from PySide6.QtPrintSupport import QPrintDialog, QPrinter
        except ImportError:
            QMessageBox.warning(self, K.LIST_TITLE, "Štampa nije dostupna u ovoj instalaciji programa.")
            return
        from .lab_orders import _document
        printer = QPrinter(QPrinter.HighResolution)
        dlg = QPrintDialog(printer, self)
        dlg.setWindowTitle(K.LIST_TITLE)
        if dlg.exec() == QDialog.Accepted:
            _document(self.html()).print_(printer)

    def save_pdf(self, path: str | None = None) -> None:
        if not self.rows:
            return
        if not path:
            path, _ = QFileDialog.getSaveFileName(
                self, "Sačuvaj PDF", str(Path.home() / K.export_name(self.board_name(), self.meeting_date())),
                "PDF (*.pdf)")
        if not path:
            return
        from .. import lab as L
        from .lab_orders import html_to_pdf
        try:
            Path(path).write_bytes(html_to_pdf(self.html()))
        except (OSError, L.LabError) as e:
            QMessageBox.warning(self, K.LIST_TITLE, f"PDF nije sačuvan: {e}")

    def boards_dialog(self) -> None:
        BoardsDialog(self.db, self.user, self).exec()
        self.load_boards()


def show_window(win) -> KonzilijumWindow | None:
    if not K.may_view(_user(win)):
        return None
    w = getattr(win, "_konz_window", None)
    if w is None:
        def open_case(cid):
            if cid != win.case_id:
                if not win._confirm_discard():
                    return
                win.open_case(cid)
            win.raise_()
            win.activateWindow()
        w = win._konz_window = KonzilijumWindow(win.db, win.protocols, _user(win), win, open_case=open_case)
        w.setModal(False)
    else:
        w.user = _user(win)
        w.load_boards()
    w.show()
    w.raise_()
    w.activateWindow()
    return w


# ---------------------------------------------------------------- the Administrator's boards
class BoardsDialog(QDialog):
    """Podešavanja → „Konzilijumi…”: the department's boards."""

    def __init__(self, db, user=None, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle("Konzilijumi")
        lay = QVBoxLayout(self)
        head = QLabel("Nazivi konzilijuma odeljenja (npr. dojka, digestivni, ginekološki). Ukinut konzilijum ne prima "
                      "nove slučajeve, a njegovi raniji sastanci ostaju.")
        head.setWordWrap(True)
        lay.addWidget(head)
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda _it: self.rename())
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        for text, slot in (("Dodaj…", self.add), ("Preimenuj…", self.rename), ("Ukini / vrati", self.toggle)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self.resize(420, 380)
        self.load()

    def load(self, select: int | None = None) -> None:
        self.list.clear()
        try:
            boards = K.boards(self.db.conn, include_retired=True)
        except storage.Errors:
            boards = []
        for b in boards:
            it = QListWidgetItem(b["name"] + (" (ukinut)" if b["retired"] else ""))
            it.setData(Qt.UserRole, b["id"])
            self.list.addItem(it)
            if b["id"] == select:
                self.list.setCurrentItem(it)

    def _current(self) -> int | None:
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else None

    def add(self) -> None:
        name, ok = QInputDialog.getText(self, "Novi konzilijum", "Naziv konzilijuma:")
        if ok and name.strip():
            ok, bid = guarded(self, "Konzilijumi", K.add_board, self.db.conn, name, self.user)
            if ok:
                self.load(bid)

    def rename(self) -> None:
        bid = self._current()
        if bid is None:
            return
        b = K.board(self.db.conn, bid)
        name, ok = QInputDialog.getText(self, "Preimenuj konzilijum", "Naziv konzilijuma:", text=b["name"] if b else "")
        if ok and name.strip() and guarded(self, "Konzilijumi", K.rename_board, self.db.conn, bid, name, self.user)[0]:
            self.load(bid)

    def toggle(self) -> None:
        bid = self._current()
        b = K.board(self.db.conn, bid) if bid is not None else None
        if b is None:
            return
        if guarded(self, "Konzilijumi", K.set_retired, self.db.conn, bid, not b["retired"], self.user)[0]:
            self.load(bid)


def show_boards(win) -> None:
    if not K.may_manage(_user(win)):
        return
    BoardsDialog(win.db, _user(win), win).exec()
