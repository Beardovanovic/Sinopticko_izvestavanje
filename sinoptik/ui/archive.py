"""„Arhiva kalupa i pločica…” in the windows (the rules are in sinoptik/archive.py).

- The laboratory board's toolbar: „Arhiva kalupa i pločica…”; with loans past their return date it reads
  „Arhiva kalupa i pločica (N)…” – a quiet counter, no pop-ups, refreshed once a minute and after the window closes.
- The reporting window: Laboratorija ▾ → „Arhiva kalupa i pločica…” (pathologists and residents look things up).
- The window (ArchiveDialog), in tabs:
    „Pretraga”      a scanned label or a typed PH number: every block and slide of the case, where it is, whether it
                    is out (and with whom, until when), labels printed in BRPIS that were never filed, the history.
    „Arhiviranje”   pick a place, then scan labels one after another (or type the PH number and the mark of old
                    material): each is filed at once, a line per scan, no pop-ups.
    „Izdato”        the issues (open ones, or all), past-due marked with the theme's alarm tone; „Novo
                    izdavanje…”, return by scan or for the selected items, „Ne vraća se…”, the receipt („Revers”)
                    printed or saved as PDF.
    „Mesta čuvanja” the tree of places and what each holds; the Administrator adds, renames, takes out of use.
  Only the laboratory technician and the Administrator see the tabs and buttons that change something.
No colours here: the windows use the theme of the program (tones "warn", "alarm", "muted", "ok").
"""
from __future__ import annotations

from datetime import date, timedelta

from PySide6.QtCore import QDate, Qt, QTimer
from PySide6.QtGui import QAction, QFont, QTextDocument
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QCompleter, QDateEdit, QDialogButtonBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox,
                               QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from .. import archive as A
from .. import storage
from ..auth import ui_visible
from . import theme
from .lab_window import DB_AWAY, PlainDialog
from . import dbguard

REFRESH_MS = 60_000
DUE_DAYS = 30                     # the return date offered for a new issue
SCAN_TEXT = "Skenirajte nalepnicu kasetice ili pločice, ili upišite broj slučaja (npr. 1234/26), pa Enter"
STATE_TONES = {A.S_OVERDUE: "alarm", A.S_OUT: "warn", A.S_GONE: "muted", A.S_NOT_FILED: "muted",
               A.S_NO_PLACE: "warn"}


def guarded(parent, title: str, fn, *args, **kw) -> tuple[bool, object]:
    """(True, result) or (False, None) after the user was told why not."""
    try:
        return True, fn(*args, **kw)
    except A.ArchiveError as e:
        QMessageBox.warning(parent, title, str(e))
    except storage.Errors:
        QMessageBox.information(parent, title, DB_AWAY)
    return False, None


# ---------------------------------------------------------------- the hooks
def install_board(board, toolbar) -> QAction:
    """„Arhiva kalupa i pločica…” on the board's toolbar (lab_window.LabWindow._build) and its quiet counter."""
    a = QAction(A.BUTTON, board)
    a.setToolTip(A.BUTTON_TIP)
    a.triggered.connect(lambda: board.can_act and open_archive(board, board.db, board.user, after=update_board))
    toolbar.addAction(a)
    board.a_archive = a
    a.setVisible(False)
    timer = board.archive_timer = QTimer(board)
    timer.setInterval(REFRESH_MS)
    timer.timeout.connect(dbguard.unless_away(lambda: update_board(board)))     # H1S: not while the server is away
    timer.start()
    return a


def update_board(board) -> None:
    a = getattr(board, "a_archive", None)
    if a is None:
        return
    user = getattr(board, "user", None)
    shown = user is not None and ui_visible(user, "archive")
    a.setVisible(shown)
    if not shown or not A.may_work(user):
        a.setText(A.BUTTON)
        return
    try:
        n = A.overdue_count(board.db.conn)
    except storage.Errors:
        return                                         # the share is away for a moment: keep the last text
    a.setText(f"Arhiva kalupa i pločica ({n})…" if n else A.BUTTON)
    a.setToolTip(A.BUTTON_TIP + (f"\nIzdavanja kojima je prošao rok povraćaja: {n}" if n else ""))


CASE_MENU_TEXT = "Kalupi i pločice u arhivi…"


def install_main(win) -> QAction:
    """The reporting window (coordinator, 10 Dec 2026): Laboratorija ▾ → „Arhiva kalupa i pločica…” for the
    Administrator only (option archive_menu: a doctor's „Laboratorija” stays the plain button of his orders). For
    everyone who may look (option archive) the case list's right-click opens the lookup filled with that case
    (install_case_menu)."""
    a = win.lab_menu.addAction(A.BUTTON, lambda: open_archive(win, win.db, win.user))
    a.setToolTip(A.BUTTON_TIP)
    win.a_archive = a
    win._role_options["archive_menu"] = [a]
    return a


def install_case_menu(win) -> None:
    """The case list's right-click „Kalupi i pločice u arhivi…" (MainWindow.__init__, once the list exists)."""
    add_case_menu_entry(win, CASE_MENU_TEXT, lambda case_id: open_case_archive(win, case_id),
                        lambda: ui_visible(win.user, "archive"))


def add_case_menu_entry(win, text: str, slot, shown=None) -> None:
    """One entry of the right-click menu of the case list (win.case_list): slot(case_id) of the clicked case;
    shown() decides each time whether the entry is offered. The menu is made once; other features add their own
    entries through this same function (win.case_menu_entries)."""
    from PySide6.QtWidgets import QMenu
    entries = getattr(win, "case_menu_entries", None)
    if entries is None:
        entries = win.case_menu_entries = []
        win.case_list.setContextMenuPolicy(Qt.CustomContextMenu)

        def popup(pos):
            li = win.case_list.itemAt(pos)
            if li is None:
                return
            case_id = li.data(Qt.UserRole)
            menu = QMenu(win.case_list)
            for t, fn, show in win.case_menu_entries:
                if show is None or show():
                    menu.addAction(t, lambda fn=fn: fn(case_id))
            if menu.actions():
                menu.exec(win.case_list.viewport().mapToGlobal(pos))
        win.case_list.customContextMenuRequested.connect(popup)
    entries.append((text, slot, shown))


def open_case_archive(win, case_id) -> None:
    """„Kalupi i pločice u arhivi…” of a case in the list: the lookup with every number of the case."""
    try:
        r = win.db.conn.execute("SELECT case_number FROM cases WHERE id=?", (case_id,)).fetchone()
    except storage.Errors:
        QMessageBox.information(win, A.TITLE, DB_AWAY)
        return
    if r is not None:
        open_archive(win, win.db, win.user, case_text=A.casenum.saved_text(r[0]))


def open_archive(parent, db, user, case_text: str = "", after=None) -> None:
    if not A.may_view(user):
        return
    d = ArchiveDialog(db, user, parent)
    if case_text:
        d.lookup(case_text)
    d.exec()
    if after is not None:
        after(parent)


# ---------------------------------------------------------------- small helpers
def _item(text, data=None) -> QTableWidgetItem:
    it = QTableWidgetItem("" if text is None else str(text))
    if data is not None:
        it.setData(Qt.UserRole, data)
    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
    return it


def _table(headers: list[str], multi: bool = False) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.ExtendedSelection if multi else QAbstractItemView.SingleSelection)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    return t


def _fill(t: QTableWidget, rows: list[tuple], tones: list[str | None] | None = None, stretch: int | None = None):
    """rows: (data for column 0, value, value, ...); tones: one tone per row (or None)."""
    t.setRowCount(0)
    for i, (data, *vals) in enumerate(rows):
        t.insertRow(i)
        for c, v in enumerate(vals):
            it = _item(v, data if c == 0 else None)
            tone = tones[i] if tones else None
            if tone:
                theme.set_item_tone(it, tone)
            t.setItem(i, c, it)
    t.resizeColumnsToContents()
    if stretch is not None:
        t.horizontalHeader().setSectionResizeMode(stretch, QHeaderView.Stretch)


def _selected_data(t: QTableWidget) -> list:
    sel = t.selectionModel()
    rows = sorted(r.row() for r in (sel.selectedRows() if sel else []))
    return [t.item(r, 0).data(Qt.UserRole) for r in rows if t.item(r, 0) is not None]


def _date_edit(day: date) -> QDateEdit:
    w = QDateEdit(QDate(day.year, day.month, day.day))
    w.setCalendarPopup(True)
    w.setDisplayFormat("dd.MM.yyyy.")
    return w


def _iso(w: QDateEdit) -> str:
    return w.date().toString(Qt.ISODate)


def _loan_line(loan: dict | None) -> str:
    if not loan:
        return ""
    due = f", rok {A.day_text(loan['due_day'])}" if loan.get("due_day") else ""
    return f"{A.recipient_text(loan)} ({A.REASONS.get(loan['reason'], loan['reason'])}), {A.day_text(loan['out_day'])}{due}"


class EntryRow(QWidget):
    """A block or slide typed by hand: PH number, kalup / pločica, the block's mark, the slide's number."""

    def __init__(self, button_text: str, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.case = QLineEdit(placeholderText="PH broj, npr. 1234/26")
        self.kind = QComboBox()
        for k, label in A.KINDS.items():
            self.kind.addItem(label, k)
        self.mark = QLineEdit(placeholderText="oznaka kalupa (2, EXT1, A1)")
        self.mark.setToolTip("Broj kalupa sa BRPIS nalepnice ili oznaka sa starog kalupa bez nalepnice")
        self.slide = QSpinBox()
        self.slide.setRange(1, A.MAX_SLIDE)
        self.slide.setPrefix("pločica ")
        self.button = QPushButton(button_text)
        for w in (QLabel("Ručno:"), self.case, self.kind, self.mark, self.slide, self.button):
            lay.addWidget(w)
        self.kind.currentIndexChanged.connect(self._kind)
        self._kind()

    def _kind(self):
        self.slide.setEnabled(self.kind.currentData() == A.SLIDE)

    def entry(self) -> A.Entry:
        return A.entry(self.case.text(), self.kind.currentData(), self.mark.text(), self.slide.value())

    def clear_mark(self):
        self.mark.clear()
        self.mark.setFocus()


def print_revers(parent, html: str) -> bool:
    """The receipt through the Windows print dialog."""
    from PySide6.QtPrintSupport import QPrintDialog, QPrinter
    printer = QPrinter(QPrinter.HighResolution)
    dlg = QPrintDialog(printer, parent)
    if dlg.exec() != QPrintDialog.Accepted:
        return False
    _document(html).print_(printer)
    return True


def _document(html: str) -> QTextDocument:
    doc = QTextDocument()
    doc.setDefaultFont(QFont("Segoe UI", 11))
    doc.setHtml(html)
    return doc


def save_revers_pdf(parent, html: str, loan_id: int) -> str | None:
    path, _ = QFileDialog.getSaveFileName(parent, "Revers kao PDF", f"Revers-{loan_id}.pdf", "PDF (*.pdf)")
    if not path:
        return None
    from .lab_orders import html_to_pdf
    try:
        data = html_to_pdf(html)
        with open(path, "wb") as f:
            f.write(data)
    except Exception as e:  # noqa: BLE001 - the user is told, nothing else depends on it
        QMessageBox.warning(parent, "Revers", f"PDF nije sačuvan: {e}")
        return None
    return path


# ---------------------------------------------------------------- the window
class ArchiveDialog(PlainDialog):
    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.work = A.may_work(user)
        self.admin_places = A.may_places(user)
        self.setWindowTitle(A.TITLE)
        self.resize(1100, 720)
        lay = QVBoxLayout(self)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)
        self._build_lookup()
        self._build_filing()
        self._build_loans()
        self._build_places()
        self.tabs.currentChanged.connect(self._tab_changed)
        close = QDialogButtonBox()
        close.addButton("Zatvori", QDialogButtonBox.RejectRole)
        close.rejected.connect(self.reject)
        lay.addWidget(close)
        self.refresh_places()
        self.refresh_loans()

    @property
    def conn(self):
        return self.db.conn

    def _tab_changed(self, _i):
        w = self.tabs.currentWidget()
        if w is self.loans_tab:
            self.refresh_loans()
        elif w is self.places_tab or w is self.filing_tab:
            self.refresh_places()
        elif w is self.lookup_tab and self.shown_case:
            self.lookup(self.shown_case)

    # ------------------------------------------------------------ „Pretraga”
    def _build_lookup(self):
        self.lookup_tab = w = QWidget()
        lay = QVBoxLayout(w)
        self.l_scan = QLineEdit(placeholderText=SCAN_TEXT)
        self.l_scan.returnPressed.connect(lambda: self.lookup(self.l_scan.text()))
        lay.addWidget(self.l_scan)
        self.l_info = QLabel("Skenirajte nalepnicu ili upišite broj slučaja.")
        lay.addWidget(self.l_info)
        self.l_table = _table(["PH broj", "Materijal", "Stanje", "Mesto", "Arhivirano", "Izdato"], multi=True)
        lay.addWidget(self.l_table, 1)
        row = QHBoxLayout()
        self.b_issue_sel = QPushButton("Izdaj izabrano…")
        self.b_issue_sel.setToolTip("Novo izdavanje sa izabranim kalupima i pločicama")
        self.b_issue_sel.clicked.connect(self._issue_selected)
        self.b_remove = QPushButton("Ukloni iz arhive…")
        self.b_remove.setToolTip("Samo za stavku unetu greškom (npr. pogrešno skenirano) koja nikad nije izdata")
        self.b_remove.clicked.connect(self._remove)
        for b in (self.b_issue_sel, self.b_remove):
            b.setVisible(self.work)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        from .track import TimelineView               # „Praćenje uzoraka”: scans and events of the case
        self.l_tabs = QTabWidget()
        self.l_tabs.setMaximumHeight(230)
        self.l_history = QPlainTextEdit(readOnly=True)
        self.l_tabs.addTab(self.l_history, "Istorija arhive")
        self.l_timeline = TimelineView()
        self.l_tabs.addTab(self.l_timeline, "Praćenje uzoraka")
        lay.addWidget(self.l_tabs)
        self.shown_case = ""
        self.tabs.addTab(w, "Pretraga")

    @dbguard.guard(A.TITLE, default=False)
    def lookup(self, text: str) -> bool:
        """A scanned label or a typed PH number: the case's blocks and slides (the scanned one selected)."""
        text = (text or "").strip()
        if not text:
            return False
        picked = None
        try:
            picked = A.parse_scan(text)
            case = picked.case
        except A.ArchiveError:
            case = text
        try:
            rows = A.case_items(self.conn, case)
        except A.ArchiveError as e:
            self.l_info.setText(str(e))
            theme.set_tone(self.l_info, "warn")
            return False
        except storage.Errors:
            self.l_info.setText(DB_AWAY)
            theme.set_tone(self.l_info, "warn")
            return False
        theme.set_tone(self.l_info, None)
        self.shown_case = case
        self.l_scan.clear()
        _fill(self.l_table, [(r, r["case_number"], r["material"], r["state"], r["place"],
                              (f"{A.when_text(r['filed_at'])} · {r['filed_name'] or r['filed_by'] or ''}"
                               if r["filed_at"] else ""), _loan_line(r["loan"])) for r in rows],
              [STATE_TONES.get(r["state"]) for r in rows], stretch=5)
        counts: dict[str, int] = {}
        for r in rows:
            counts[r["state"]] = counts.get(r["state"], 0) + 1
        head = case if rows or picked is None else picked.case
        self.l_info.setText(f"{head}: " + (", ".join(f"{k.lower()} {v}" for k, v in counts.items())
                                           if rows else "nema evidentiranih kalupa ni pločica."))
        if picked is not None:
            for i in range(self.l_table.rowCount()):
                if self.l_table.item(i, 0).data(Qt.UserRole)["entry"] == picked:
                    self.l_table.selectRow(i)
                    break
            else:
                self.l_info.setText(self.l_info.text() + f" Skenirani materijal ({picked.text()}) nije u arhivi.")
        nums = {r["case_number"] for r in rows} or {A.casenum.first_key(case)}
        lines = []
        for n in sorted(n for n in nums if n):
            lines += [f"{A.when_text(h['at'])}  {h['user_name'] or h['username'] or ''} – {h['action']}: {h['text']}"
                      for h in A.log_rows(self.conn, n)]
        self.l_history.setPlainText("\n".join(lines) or "Nema zapisa.")
        self.l_timeline.show_case(self.conn, case)
        return True

    def _issue_selected(self):
        rows = [r for r in _selected_data(self.l_table) if r is not None]
        if not rows:
            QMessageBox.information(self, "Izdavanje", "Izaberite kalupe ili pločice u tabeli.")
            return
        self.new_loan([r["entry"] for r in rows])

    def _remove(self):
        rows = _selected_data(self.l_table)
        if len(rows) != 1 or not rows[0]["filed"]:
            QMessageBox.information(self, "Ukloni iz arhive", "Izaberite jednu stavku koja je u arhivi.")
            return
        reason, ok = QInputDialog.getText(self, "Ukloni iz arhive",
                                          f"{rows[0]['entry'].text()}\nRazlog (npr. pogrešno skenirano):")
        if not ok:
            return
        done, _ = guarded(self, "Ukloni iz arhive", A.remove_item, self.conn, self.user, rows[0]["id"], reason)
        if done:
            self.lookup(self.shown_case)

    # ------------------------------------------------------------ „Arhiviranje”
    def _build_filing(self):
        self.filing_tab = w = QWidget()
        lay = QVBoxLayout(w)
        form = QFormLayout()
        self.f_place = QComboBox()
        self.f_place.setMinimumWidth(420)
        form.addRow("Mesto čuvanja:", self.f_place)
        self.f_note = QLineEdit(placeholderText="po želji, upisuje se uz svaku stavku")
        form.addRow("Napomena:", self.f_note)
        lay.addLayout(form)
        self.f_scan = QLineEdit(placeholderText="Skenirajte nalepnicu kasetice ili pločice – svaka se odmah arhivira")
        self.f_scan.returnPressed.connect(self._file_scanned)
        lay.addWidget(self.f_scan)
        self.f_manual = EntryRow("Arhiviraj")
        self.f_manual.button.clicked.connect(self._file_manual)
        lay.addWidget(self.f_manual)
        self.f_status = QLabel("")
        lay.addWidget(self.f_status)
        self.f_done = QListWidget()
        lay.addWidget(self.f_done, 1)
        self.tabs.addTab(w, "Arhiviranje")
        self.tabs.setTabVisible(self.tabs.indexOf(w), self.work)

    def _place_id(self):
        return self.f_place.currentData()

    def file_entry(self, e: A.Entry) -> bool:
        pid = self._place_id()
        if pid is None:
            self._file_said("Prvo izaberite mesto čuvanja (mesta dodaje administrator u „Mesta čuvanja”).", "warn")
            return False
        try:
            _iid, how = A.file_item(self.conn, self.user, pid, e, self.f_note.text())
        except A.ArchiveError as err:
            self._file_said(str(err), "warn")
            return False
        except storage.Errors:
            self._file_said(DB_AWAY, "warn")
            return False
        what = {"new": "arhivirano", "moved": "premešteno", "same": "već je na tom mestu"}[how]
        line = f"{e.text()} → {self.f_place.currentText()} ({what})"
        it = QListWidgetItem(line)
        theme.set_item_tone(it, "ok" if how != "same" else "muted")
        self.f_done.insertItem(0, it)
        self._file_said(f"{e.text()}: {what}.", "ok")
        return True

    def _file_said(self, text: str, tone: str | None):
        self.f_status.setText(text)
        theme.set_tone(self.f_status, tone)

    def _file_scanned(self):
        text = self.f_scan.text()
        self.f_scan.clear()
        try:
            e = A.parse_scan(text)
        except A.ArchiveError as err:
            self._file_said(str(err), "warn")
            return
        self.file_entry(e)

    def _file_manual(self):
        try:
            e = self.f_manual.entry()
        except A.ArchiveError as err:
            self._file_said(str(err), "warn")
            return
        if self.file_entry(e):
            self.f_manual.clear_mark()

    # ------------------------------------------------------------ „Izdato”
    def _build_loans(self):
        self.loans_tab = w = QWidget()
        lay = QVBoxLayout(w)
        top = QHBoxLayout()
        self.o_all = QCheckBox("Prikaži i zatvorena izdavanja")
        self.o_all.toggled.connect(self.refresh_loans)
        self.o_text = QLineEdit(placeholderText="Traži: PH broj ili primalac")
        dbguard.on_typing(self, self.o_text, self.refresh_loans)   # SU1: one read after the typing stops
        self.b_new_loan = QPushButton("Novo izdavanje…")
        self.b_new_loan.clicked.connect(lambda: self.new_loan([]))
        self.b_new_loan.setVisible(self.work)
        top.addWidget(self.o_text, 1)
        top.addWidget(self.o_all)
        top.addWidget(self.b_new_loan)
        lay.addLayout(top)
        self.o_info = QLabel("")
        lay.addWidget(self.o_info)
        split = QSplitter(Qt.Vertical)
        self.o_table = _table(["Revers", "Primalac", "Razlog", "PH broj", "Izdato", "Rok povraćaja", "Vraćeno",
                               "Stanje"])
        self.o_table.itemSelectionChanged.connect(self._loan_picked)
        split.addWidget(self.o_table)
        self.o_items = _table(["PH broj", "Materijal", "Povraćaj", "Napomena"], multi=True)
        split.addWidget(self.o_items)
        lay.addWidget(split, 1)
        self.o_scan = QLineEdit(placeholderText="Povraćaj: skenirajte vraćeni kalup ili pločicu (bilo koje izdavanje)")
        self.o_scan.returnPressed.connect(self._return_scanned)
        self.o_status = QLabel("")
        row = QHBoxLayout()
        self.b_return = QPushButton("Vraćeno (izabrane stavke)")
        self.b_return.clicked.connect(self._return_selected)
        self.b_gone = QPushButton("Ne vraća se…")
        self.b_gone.setToolTip("Materijal je potrošen ili ga primalac zadržava")
        self.b_gone.clicked.connect(self._not_returning)
        self.b_print = QPushButton("Štampaj revers…")
        self.b_print.clicked.connect(lambda: self._revers(pdf=False))
        self.b_pdf = QPushButton("Revers kao PDF…")
        self.b_pdf.clicked.connect(lambda: self._revers(pdf=True))
        for b in (self.b_return, self.b_gone, self.b_print, self.b_pdf):
            row.addWidget(b)
        row.addStretch(1)
        for wdg in (self.o_scan, self.o_status):
            wdg.setVisible(self.work)
            lay.addWidget(wdg)
        for b in (self.b_return, self.b_gone, self.b_print, self.b_pdf):
            b.setVisible(self.work)
        lay.addLayout(row)
        self.tabs.addTab(w, "Izdato")

    def refresh_loans(self):
        dbguard.settle(self)
        keep = self._loan_id()
        try:
            rows = A.loans(self.conn, open_only=not self.o_all.isChecked(), text=self.o_text.text())
        except storage.Errors:
            self.o_info.setText(DB_AWAY)
            return
        tones = []
        data = []
        for r in rows:
            n = len(r["items"])
            if r["closed_at"]:
                state, tone = "Zatvoreno", "muted"
            elif r["overdue"]:
                state, tone = "Rok je prošao", "alarm"
            else:
                state, tone = "Izdato", None
            tones.append(tone)
            data.append((r["id"], r["id"], r["recipient_text"], A.REASONS.get(r["reason"], r["reason"]),
                         ", ".join(r["cases"]), A.day_text(r["out_day"]), A.day_text(r["due_day"]) or "–",
                         f"{n - r['open_items']}/{n}", state))
        self.o_table.blockSignals(True)
        _fill(self.o_table, data, tones, stretch=1)
        self.o_table.blockSignals(False)
        late = sum(1 for r in rows if r["overdue"])
        self.o_info.setText(f"Izdavanja: {len(rows)}" + (f", rok povraćaja je prošao: {late}" if late else ""))
        theme.set_tone(self.o_info, "alarm" if late else None)
        for i in range(self.o_table.rowCount()):
            if self.o_table.item(i, 0).data(Qt.UserRole) == keep:
                self.o_table.selectRow(i)
                break
        else:
            if self.o_table.rowCount():
                self.o_table.selectRow(0)
        self._loan_picked()

    def _loan_id(self):
        d = _selected_data(self.o_table) if hasattr(self, "o_table") else []
        return d[0] if d else None

    @dbguard.guard(A.TITLE)
    def _loan_picked(self):
        lid = self._loan_id()
        d = A.loan(self.conn, lid) if lid is not None else None
        rows, tones = [], []
        for x in (d["items"] if d else []):
            if x["outcome"] == A.RETURNED:
                st, tone = f"vraćeno {A.day_text(x['outcome_day'])} · {x['outcome_name'] or ''}", "muted"
            elif x["outcome"] == A.NOT_RETURNING:
                st, tone = "ne vraća se", "muted"
            else:
                st, tone = ("izdato – rok je prošao", "alarm") if d["overdue"] else ("izdato", "warn")
            rows.append((x["id"], x["case_number"], x["material"], st, x["note"] or ""))
            tones.append(tone)
        _fill(self.o_items, rows, tones, stretch=3)
        for b in (self.b_return, self.b_gone, self.b_print, self.b_pdf):
            b.setEnabled(d is not None)

    def _return_scanned(self):
        text = self.o_scan.text()
        self.o_scan.clear()
        try:
            e = A.parse_scan(text)
            out = A.return_scanned(self.conn, self.user, e)
        except A.ArchiveError as err:
            self.o_status.setText(str(err))
            theme.set_tone(self.o_status, "warn")
            return
        except storage.Errors:
            self.o_status.setText(DB_AWAY)
            theme.set_tone(self.o_status, "warn")
            return
        self.o_status.setText(f"{e.text()}: vraćeno (revers {out['loan_id']}, {out['recipient']}).")
        theme.set_tone(self.o_status, "ok")
        self.refresh_loans()

    def _open_selected(self) -> list[int]:
        ids = _selected_data(self.o_items)
        if not ids:
            QMessageBox.information(self, "Povraćaj", "Izaberite stavke u donjoj tabeli.")
        return ids

    def _return_selected(self):
        ids = self._open_selected()
        if ids and guarded(self, "Povraćaj", A.return_items, self.conn, self.user, ids)[0]:
            self.refresh_loans()

    def _not_returning(self):
        ids = self._open_selected()
        if not ids:
            return
        note, ok = QInputDialog.getText(self, "Ne vraća se",
                                        "Zašto se materijal ne vraća (npr. potrošen za molekularnu analizu, "
                                        "zadržan u drugoj ustanovi)?")
        if ok and guarded(self, "Ne vraća se", A.mark_not_returning, self.conn, self.user, ids, note)[0]:
            self.refresh_loans()

    def _revers(self, pdf: bool):
        lid = self._loan_id()
        if lid is None:
            return
        ok, page = guarded(self, "Revers", A.revers_html, self.conn, lid)
        if not ok:
            return
        if pdf:
            save_revers_pdf(self, page, lid)
        else:
            print_revers(self, page)

    def new_loan(self, entries: list[A.Entry]) -> int | None:
        d = LoanDialog(self.db, self.user, entries, self)
        d.exec()
        if d.loan_id is None:
            return None
        self.tabs.setCurrentWidget(self.loans_tab)
        self.refresh_loans()
        if QMessageBox.question(self, "Revers", "Izdavanje je sačuvano. Štampati revers sada?") == QMessageBox.Yes:
            ok, page = guarded(self, "Revers", A.revers_html, self.conn, d.loan_id)
            if ok:
                print_revers(self, page)
        return d.loan_id

    # ------------------------------------------------------------ „Mesta čuvanja”
    def _build_places(self):
        self.places_tab = w = QWidget()
        lay = QHBoxLayout(w)
        left = QVBoxLayout()
        self.p_tree = QTreeWidget()
        self.p_tree.setHeaderLabels(["Mesto", "Nivo"])
        self.p_tree.itemSelectionChanged.connect(self._place_picked)
        left.addWidget(self.p_tree, 1)
        self.p_all = QCheckBox("Prikaži i mesta van upotrebe")
        self.p_all.toggled.connect(self.refresh_places)
        left.addWidget(self.p_all)
        row = QHBoxLayout()
        self.b_room = QPushButton("Nova prostorija…")
        self.b_room.clicked.connect(lambda: self._add_place(None))
        self.b_child = QPushButton("Novo mesto unutar izabranog…")
        self.b_child.clicked.connect(lambda: self._add_place(self._tree_place()))
        self.b_rename = QPushButton("Preimenuj…")
        self.b_rename.clicked.connect(self._rename_place)
        self.b_active = QPushButton("Izbaci iz upotrebe")
        self.b_active.clicked.connect(self._toggle_place)
        for b in (self.b_room, self.b_child, self.b_rename, self.b_active):
            b.setVisible(self.admin_places)
            row.addWidget(b)
        left.addLayout(row)
        holder = QWidget()
        holder.setLayout(left)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        self.p_info = QLabel("Izaberite mesto: ovde je spisak onoga što se na njemu čuva.")
        rl.addWidget(self.p_info)
        self.p_items = _table(["PH broj", "Materijal", "Mesto", "Stanje"])
        rl.addWidget(self.p_items, 1)
        split = QSplitter()
        split.addWidget(holder)
        split.addWidget(right)
        split.setSizes([460, 600])
        lay.addWidget(split)
        self.tabs.addTab(w, "Mesta čuvanja")

    def refresh_places(self):
        keep_tree, keep_combo = self._tree_place(), self._place_id() if hasattr(self, "f_place") else None
        try:
            rows = A.places(self.conn, active_only=not self.p_all.isChecked())
            active = A.places(self.conn)
        except storage.Errors:
            return
        self.p_tree.blockSignals(True)
        self.p_tree.clear()
        nodes: dict[int, QTreeWidgetItem] = {}
        for r in rows:
            it = QTreeWidgetItem([r["name"], r["level_name"]])
            it.setData(0, Qt.UserRole, r["id"])
            if not r["active"]:
                it.setText(1, r["level_name"] + " · van upotrebe")
                theme.set_item_tone(it, "muted")
            parent = nodes.get(r["parent_id"])
            if parent is not None:
                parent.addChild(it)
            else:
                self.p_tree.addTopLevelItem(it)
            nodes[r["id"]] = it
        self.p_tree.expandAll()
        self.p_tree.resizeColumnToContents(0)
        if keep_tree in nodes:
            self.p_tree.setCurrentItem(nodes[keep_tree])
        self.p_tree.blockSignals(False)
        self._place_picked()
        self.f_place.blockSignals(True)
        self.f_place.clear()
        for r in active:
            self.f_place.addItem(r["path"], r["id"])
        if keep_combo is not None and self.f_place.findData(keep_combo) >= 0:
            self.f_place.setCurrentIndex(self.f_place.findData(keep_combo))
        self.f_place.blockSignals(False)

    def _tree_place(self):
        if not hasattr(self, "p_tree"):
            return None
        it = self.p_tree.currentItem()
        return it.data(0, Qt.UserRole) if it is not None else None

    @dbguard.guard(A.TITLE)
    def _place_picked(self):
        pid = self._tree_place()
        p = A.place(self.conn, pid) if pid is not None else None
        self.b_child.setEnabled(p is not None and p["active"] and p["level"] < len(A.LEVELS) - 1)
        self.b_rename.setEnabled(p is not None)
        self.b_active.setEnabled(p is not None)
        self.b_active.setText("Vrati u upotrebu" if p is not None and not p["active"] else "Izbaci iz upotrebe")
        if p is None:
            _fill(self.p_items, [])
            self.p_info.setText("Izaberite mesto: ovde je spisak onoga što se na njemu čuva.")
            return
        rows = A.place_items(self.conn, pid)
        _fill(self.p_items, [(r, r["case_number"], r["material"], r["place"], r["state"]) for r in rows],
              [STATE_TONES.get(r["state"]) for r in rows], stretch=2)
        self.p_info.setText(f"{p['path']}: {len(rows)} " + ("stavka" if len(rows) == 1 else "stavki"))

    @dbguard.guard(A.TITLE)
    def _add_place(self, parent_id):
        level = 0 if parent_id is None else (A.place(self.conn, parent_id) or {"level": -1})["level"] + 1
        if level >= len(A.LEVELS):
            return
        name, ok = QInputDialog.getText(self, "Novo mesto čuvanja", f"Naziv ({A.LEVELS[level].lower()}):")
        if not ok:
            return
        done, pid = guarded(self, "Novo mesto čuvanja", A.add_place, self.conn, self.user, name, parent_id)
        if done:
            self.refresh_places()
            for it in self.p_tree.findItems("*", Qt.MatchWildcard | Qt.MatchRecursive):
                if it.data(0, Qt.UserRole) == pid:
                    self.p_tree.setCurrentItem(it)

    @dbguard.guard(A.TITLE)
    def _rename_place(self):
        pid = self._tree_place()
        p = A.place(self.conn, pid) if pid is not None else None
        if p is None:
            return
        name, ok = QInputDialog.getText(self, "Preimenuj mesto", "Novi naziv:", text=p["name"])
        if ok and guarded(self, "Preimenuj mesto", A.rename_place, self.conn, self.user, pid, name)[0]:
            self.refresh_places()

    @dbguard.guard(A.TITLE)
    def _toggle_place(self):
        pid = self._tree_place()
        p = A.place(self.conn, pid) if pid is not None else None
        if p is None:
            return
        raw_active = bool(self.conn.execute("SELECT active FROM archive_places WHERE id=?", (pid,)).fetchone()[0])
        if guarded(self, "Mesto čuvanja", A.set_place_active, self.conn, self.user, pid, not raw_active)[0]:
            self.refresh_places()


class LoanDialog(PlainDialog):
    """„Novo izdavanje”: the blocks and slides (scanned, typed, or chosen in „Pretraga”), recipient, reason, dates.

    C49 (v0.157.0): the reason comes first. „Zahtev pacijenta” hides the recipient field and shows the hospital patient
    ID of the case (typed only for old material that is not a case in BRPIS) and the required tick „identitet
    proveren”; every other reason asks for an institution or a staff member, with a hint that patient names are not
    entered."""

    def __init__(self, db, user, entries: list[A.Entry] | None = None, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.loan_id: int | None = None
        self.setWindowTitle("Novo izdavanje kalupa i pločica")
        self.resize(760, 600)
        lay = QVBoxLayout(self)
        self.scan = QLineEdit(placeholderText="Skenirajte nalepnicu kasetice ili pločice koja se izdaje")
        self.scan.returnPressed.connect(self._scanned)
        lay.addWidget(self.scan)
        self.manual = EntryRow("Dodaj")
        self.manual.button.clicked.connect(self._typed)
        lay.addWidget(self.manual)
        self.status = QLabel("")
        lay.addWidget(self.status)
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        lay.addWidget(self.list, 1)
        b_drop = QPushButton("Ukloni izabrano sa spiska")
        b_drop.clicked.connect(self._drop)
        lay.addWidget(b_drop, 0, Qt.AlignLeft)
        form = QFormLayout()
        self.form = form
        self.reason = QComboBox()
        self.reason.addItem("— izaberite —", None)
        for k, label in A.REASONS.items():
            self.reason.addItem(label, k)
        form.addRow("Razlog:", self.reason)
        self.recipient = QLineEdit(placeholderText=A.RECIPIENT_HINT)
        self.recipient.setToolTip("Upišite ustanovu (npr. drugu patologiju, sud) ili člana osoblja. "
                                  "Ime pacijenta se ne upisuje: za izdavanje pacijentu izaberite razlog "
                                  "„Zahtev pacijenta”.")
        try:
            # C49: names typed before v0.157.0 for „Zahtev pacijenta” are not offered again
            used = [r[0] for r in db.conn.execute(
                "SELECT DISTINCT recipient FROM archive_loans WHERE reason<>? ORDER BY recipient",
                (A.PATIENT_REASON,))]
        except storage.Errors:
            used = []
        comp = QCompleter(used, self.recipient)
        comp.setCaseSensitivity(Qt.CaseInsensitive)
        comp.setFilterMode(Qt.MatchContains)
        self.recipient.setCompleter(comp)
        form.addRow("Primalac:", self.recipient)
        self.patient_id = QLineEdit(placeholderText="hospitalni ID pacijenta (broj)")
        self.patient_id.setToolTip("Hospitalni ID pacijenta slučaja. Upisuje se samo za stari materijal koji nije "
                                   "slučaj u BRPIS-u; ime pacijenta se ne upisuje nigde.")
        form.addRow("Hospitalni ID pacijenta:", self.patient_id)
        self.identity = QCheckBox("identitet proveren (lična isprava pacijenta ili ovlašćenog lica)")
        form.addRow("Identitet:", self.identity)
        self.reason.currentIndexChanged.connect(self._reason_changed)
        today = date.today()
        self.out_day = _date_edit(today)
        form.addRow("Datum izdavanja:", self.out_day)
        due_row = QHBoxLayout()
        self.has_due = QCheckBox("rok povraćaja:")
        self.has_due.setChecked(True)
        self.due_day = _date_edit(today + timedelta(days=DUE_DAYS))
        self.has_due.toggled.connect(self.due_day.setEnabled)
        due_row.addWidget(self.has_due)
        due_row.addWidget(self.due_day)
        due_row.addStretch(1)
        form.addRow("Povraćaj:", due_row)
        self.note = QLineEdit()
        form.addRow("Napomena:", self.note)
        lay.addLayout(form)
        buttons = QDialogButtonBox()
        self.b_ok = buttons.addButton("Izdaj", QDialogButtonBox.AcceptRole)
        buttons.addButton("Otkaži", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        for e in entries or []:
            self.add(e)
        self._reason_changed()

    def to_patient(self) -> bool:
        return self.reason.currentData() == A.PATIENT_REASON

    def _reason_changed(self, _i=None):
        patient = self.to_patient()
        self.form.setRowVisible(self.recipient, not patient)
        self.form.setRowVisible(self.patient_id, patient)
        self.form.setRowVisible(self.identity, patient)
        if patient:
            self._fill_patient_id()

    def _fill_patient_id(self):
        """The hospital patient ID of the cases on the list (read only); empty and typed for old material."""
        try:
            known = A.case_patient_ids(self.db.conn, self.entries())
        except storage.Errors:
            known = []
        if len(known) == 1:
            self.patient_id.setText(known[0])
            self.patient_id.setReadOnly(True)
        else:
            if self.patient_id.isReadOnly():
                self.patient_id.clear()
            self.patient_id.setReadOnly(False)
            if len(known) > 1:
                self._said("Materijal na spisku pripada različitim pacijentima (hospitalni ID "
                           + ", ".join(known) + "): na zahtev pacijenta izdaje se materijal jednog pacijenta.",
                           "warn")

    def entries(self) -> list[A.Entry]:
        return [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())]

    def _said(self, text: str, tone: str | None):
        self.status.setText(text)
        theme.set_tone(self.status, tone)

    @dbguard.guard(A.TITLE, default=False)
    def add(self, e: A.Entry) -> bool:
        if e in self.entries():
            self._said(f"{e.text()} je već na spisku.", "muted")
            return False
        try:
            it = A.find_item(self.db.conn, e)
            out = A._open_loan_item(self.db.conn, it["id"]) if it else None
        except storage.Errors:
            self._said(DB_AWAY, "warn")
            return False
        if out is not None:
            self._said(f"{e.text()} je već izdat(a): {out['recipient']}, {A.day_text(out['out_day'])}.", "warn")
            return False
        if it is not None and it["status"] == A.NOT_RETURNING:
            self._said(f"{e.text()} je označen(a) kao „ne vraća se”.", "warn")
            return False
        where = A.place_path(self.db.conn, it["place_id"]) if it else ""
        line = QListWidgetItem(f"{e.text()}" + (f"  ({where})" if where else "  (nije u arhivi)"))
        line.setData(Qt.UserRole, e)
        self.list.addItem(line)
        self._said(f"Dodato: {e.text()}.", "ok")
        if self.to_patient():
            self._fill_patient_id()
        return True

    def _scanned(self):
        text = self.scan.text()
        self.scan.clear()
        try:
            self.add(A.parse_scan(text))
        except A.ArchiveError as err:
            self._said(str(err), "warn")

    def _typed(self):
        try:
            e = self.manual.entry()
        except A.ArchiveError as err:
            self._said(str(err), "warn")
            return
        if self.add(e):
            self.manual.clear_mark()

    def _drop(self):
        for it in self.list.selectedItems():
            self.list.takeItem(self.list.row(it))
        if self.to_patient():
            self._fill_patient_id()

    def save(self):
        ok, lid = guarded(self, "Izdavanje", A.create_loan, self.db.conn, self.user, self.entries(),
                          self.recipient.text(), self.reason.currentData(), _iso(self.out_day),
                          _iso(self.due_day) if self.has_due.isChecked() else None, self.note.text(),
                          patient_id=self.patient_id.text(), identity_checked=self.identity.isChecked())
        if ok:
            self.loan_id = lid
            self.accept()
