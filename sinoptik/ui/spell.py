"""Spell check in the windows (P16): the wavy underline, the right-click menu, the two switches and „Rečnik odeljenja…”.

attach(edit) puts a checker on one free-text field (the long text items of the form, the addendum, the ex tempore
result); it is one line at each of those places. Option lists and short fields are never checked. install(win) is
called once by the reporting window: it adds „Provera pravopisa” to the user's menu (per user on this computer,
QSettings, on by default) and rereads the department's word list and the Administrator's master switch every minute.
Three switches must all be on: the Administrator's (whole department, database), this computer's (QSettings, for a
weak PC; in „Rečnik odeljenja…”) and the user's. The dictionaries (about 250 MB) load only when a user with spell
check on first puts the cursor in a checked field, never at start-up.

A field shows only answers that are known already; words not seen before go to the engine in a background thread
after a short pause in typing (PAUSE_MS), and only the paragraphs that had them are underlined again when the answers
are in. Typing therefore never waits for a dictionary. Colours: theme token „spell”.
"""
from __future__ import annotations

import weakref
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QSyntaxHighlighter, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView,
                               QInputDialog, QLabel, QLineEdit, QMenu, QMessageBox, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from .. import spell as S
from .. import xlsx_out
from . import theme

PAUSE_MS = 400                    # after typing stops, the new words go to the engine
PC_KEY = f"{S.USER_KEY}/racunar"  # QSettings: this computer's switch (a weak PC can run without the dictionaries)
REFRESH_MS = 60_000               # the department's list and the master switch are reread every minute
USER_ACTION = "Provera pravopisa"
ADD_ACTION = "Dodaj u rečnik"
IGNORE_ACTION = "Zanemari"
NO_SUGGESTIONS = "(nema predloga)"
SEARCHING = "Tražim predloge…"
SUGGEST_WAIT_MS = int(S.SUGGEST_SECONDS * 1000)   # the engine's suggestions are shown if they come within this
ADMIN_ACTION = f"{S.TITLE}…"

_state = {"master": True, "pc": True, "user": True, "db": None, "user_obj": None, "settings": None}
_live: "weakref.WeakSet[SpellHighlighter]" = weakref.WeakSet()


class _Bridge(QObject):
    """Brings the lookup thread's „new answers are in” to the GUI thread (the bridge lives in the GUI thread)."""
    checked = Signal()

    def __init__(self):
        super().__init__()
        self.checked.connect(self._on_checked, Qt.QueuedConnection)

    def _on_checked(self) -> None:
        _answers_in()


_bridge: _Bridge | None = None


def _get_bridge() -> _Bridge:
    global _bridge
    if _bridge is None:
        _bridge = _Bridge()
        theme.notifier().changed.connect(lambda *_: rehighlight_all())
    return _bridge


def is_on() -> bool:
    return bool(_state["master"] and _state.get("pc", True) and _state["user"])


def _alive(obj) -> bool:
    try:
        obj.document()
        return True
    except RuntimeError:                  # the C++ side is gone (a closed dialog)
        return False


def rehighlight_all() -> None:
    for h in list(_live):
        if _alive(h):
            h.quiet(h.rehighlight)


def _answers_in() -> None:
    for h in list(_live):
        if _alive(h):
            h.answers_in()


class SpellHighlighter(QSyntaxHighlighter):
    """Wavy underline under the misspelled words of one field."""

    def __init__(self, edit):
        super().__init__(edit.document())
        self._edit = weakref.ref(edit)
        self._ask: dict[str, None] = {}       # new words of the last changes (sent after the pause)
        self._blocks: set[int] = set()        # paragraphs waiting for answers
        self._timer = QTimer(self, singleShot=True, interval=PAUSE_MS)
        self._timer.timeout.connect(self._send)
        _live.add(self)
        _get_bridge()

    def forget(self) -> None:
        """Nothing waiting from the field's earlier text (its form is reused for another case, finding 5)."""
        self._timer.stop()
        self._ask = {}
        self._blocks = set()

    def _checks(self) -> bool:
        edit = self._edit()
        return is_on() and edit is not None and not edit.isReadOnly()

    def highlightBlock(self, text: str) -> None:  # noqa: N802 - Qt's name
        if not self._checks():
            return
        c = S.checker()
        fmt = None
        asked = False
        for start, length, word in S.words(text):
            answer = c.cached(word)
            if answer is None:
                self._ask[word] = None
                asked = True
            elif answer is False:
                if fmt is None:
                    fmt = QTextCharFormat()
                    fmt.setUnderlineStyle(QTextCharFormat.SpellCheckUnderline)
                    fmt.setUnderlineColor(theme.color("spell"))
                self.setFormat(start, length, fmt)
        if asked:
            self._blocks.add(self.currentBlock().blockNumber())
            self._timer.start()

    def _send(self) -> None:
        if self._ask:
            ask, self._ask = list(self._ask), {}
            c = S.checker()
            c.on_checked = _get_bridge().checked.emit
            c.request(ask)

    def quiet(self, redo, *args) -> None:
        """Underlining again changes no text, but Qt reports it as a text change: the field's textChanged would
        mark the open case as changed (unsaved). The field stays silent while the underline is redone."""
        edit = self._edit()
        old = edit.blockSignals(True) if edit is not None else None
        try:
            redo(*args)
        finally:
            if edit is not None:
                edit.blockSignals(old)

    def answers_in(self) -> None:
        """Underlines again only the paragraphs that were waiting (the rest of the text is not touched)."""
        if not self._blocks or S.checker().pending():
            return
        doc = self.document()
        blocks, self._blocks = self._blocks, set()
        for n in sorted(blocks):
            block = doc.findBlockByNumber(n)
            if block.isValid():
                self.quiet(self.rehighlightBlock, block)


class _FocusLoader(QObject):
    """The first time the cursor enters a checked field (with spell check on), the dictionaries start loading."""

    def eventFilter(self, obj, event):  # noqa: N802 - Qt's name
        if event.type() == QEvent.FocusIn:
            _start_loading()
        return False


_focus_loader: _FocusLoader | None = None


def attach(edit) -> SpellHighlighter:
    """Spell check on a QPlainTextEdit / QTextEdit (one line at each free-text field)."""
    global _focus_loader
    h = SpellHighlighter(edit)
    edit._spell = h
    if _focus_loader is None:
        _focus_loader = _FocusLoader()
    edit.installEventFilter(_focus_loader)
    edit.setContextMenuPolicy(Qt.CustomContextMenu)
    edit.customContextMenuRequested.connect(lambda pos, e=edit: _context_menu(e, pos))
    return h


# ------------------------------------------------------------------------ the right-click menu
def word_at(edit, pos) -> tuple[QTextCursor, str] | None:
    """The checked word under the mouse: a cursor that selects it and the word, or None."""
    cur = edit.cursorForPosition(pos)
    block = cur.block()
    at = cur.position() - block.position()
    for start, length, word in S.words(block.text()):
        if start <= at <= start + length:
            sel = QTextCursor(block)
            sel.setPosition(block.position() + start)
            sel.setPosition(block.position() + start + length, QTextCursor.KeepAnchor)
            return sel, word
    return None


class _Suggestions(QObject):
    """Fills the engine's suggestions into an open menu when they arrive (the menu never waits for them)."""
    arrived = Signal(object)

    def __init__(self, menu, edit, sel, word, shown):
        super().__init__(menu)
        self.menu, self.edit, self.sel, self.word, self.shown = menu, edit, sel, word, list(shown)
        self.placeholder = None
        self.finished = False
        self.arrived.connect(self._fill, Qt.QueuedConnection)
        self.timer = QTimer(self, singleShot=True, interval=SUGGEST_WAIT_MS)
        self.timer.timeout.connect(lambda: self._fill([]))

    def start(self, placeholder) -> None:
        self.placeholder = placeholder
        self.timer.start()
        S.checker().suggest_async(self.word, self.arrived.emit)

    def _fill(self, found) -> None:
        if self.finished:
            return
        self.finished = True
        self.timer.stop()
        try:
            new = [s for s in found if s not in self.shown][:max(0, S.MAX_SUGGESTIONS - len(self.shown))]
            for s in new:
                a = _suggestion_action(self.menu, s, self.sel, self.edit)
                self.menu.insertAction(self.placeholder, a)
            self.shown += new
            if self.shown:
                self.menu.removeAction(self.placeholder)
            else:
                self.placeholder.setText(NO_SUGGESTIONS)
        except RuntimeError:                  # the menu was closed meanwhile
            pass


def _suggestion_action(menu, text, sel, edit):
    from PySide6.QtGui import QAction
    a = QAction(text, menu)
    a.triggered.connect(lambda _=False, s=text, sel=sel, e=edit: _replace(e, sel, s))
    f = a.font()
    f.setBold(True)
    a.setFont(f)
    return a


def build_menu(edit, pos) -> QMenu:
    """Suggestions, „Dodaj u rečnik”, „Zanemari” (for a misspelled word), then the usual menu and the user's switch.
    The menu opens at once: quick suggestions from our own lists first, the engine's are filled in when they come."""
    menu = edit.createStandardContextMenu(edit.mapToGlobal(pos)) if hasattr(edit, "createStandardContextMenu") \
        else QMenu(edit)
    first = menu.actions()[0] if menu.actions() else None
    hit = word_at(edit, pos) if is_on() and not edit.isReadOnly() else None
    c = S.checker()
    if hit is not None and c.active and c.known(hit[1]) is False:
        sel, word = hit
        mine = []
        quick = c.quick_suggest(word)
        for s in quick:
            mine.append(_suggestion_action(menu, s, sel, edit))
        placeholder = menu.addAction(SEARCHING)
        placeholder.setEnabled(False)
        mine.append(placeholder)
        menu._suggestions = _Suggestions(menu, edit, sel, word, quick)
        if _state["db"] is not None:
            a = menu.addAction(ADD_ACTION)
            a.setToolTip("Reč postaje ispravna za celo odeljenje")
            a.triggered.connect(lambda _=False, w=word: add_word(w))
            mine.append(a)
        a = menu.addAction(IGNORE_ACTION)
        a.setToolTip("Reč se ne podvlači do kraja rada u programu")
        a.triggered.connect(lambda _=False, w=word: ignore_word(w))
        mine.append(a)
        mine.append(menu.addSeparator())
        for a in mine:                      # on top of the usual menu
            menu.removeAction(a)
        if first is not None:
            menu.insertActions(first, mine)
        else:
            menu.addActions(mine)
        menu._suggestions.start(placeholder)
    if _state["master"] and _state.get("pc", True):
        menu.addSeparator()
        toggle = menu.addAction(USER_ACTION)
        toggle.setCheckable(True)
        toggle.setChecked(_state["user"])
        toggle.toggled.connect(set_user_on)
    return menu


def _context_menu(edit, pos) -> None:
    menu = build_menu(edit, pos)
    menu.exec(edit.mapToGlobal(pos))
    menu.deleteLater()


def _replace(edit, sel: QTextCursor, text: str) -> None:
    sel.beginEditBlock()
    sel.insertText(text)
    sel.endEditBlock()
    edit.setTextCursor(sel)


def add_word(word: str) -> None:
    db = _state["db"]
    if db is None:
        return
    try:
        S.add_word(db.conn, word, _state["user_obj"])
    except ValueError as e:
        QMessageBox.information(None, S.TITLE, str(e))
        return
    except Exception as e:  # noqa: BLE001 - the shared database away for a moment
        QMessageBox.warning(None, S.TITLE, f"Reč nije upisana u rečnik odeljenja: {e}")
        return
    S.checker().learned(word)
    rehighlight_all()


def ignore_word(word: str) -> None:
    S.checker().ignore(word)
    rehighlight_all()


# ------------------------------------------------------------------------ the switches
def _settings():
    return _state["settings"] if _state["settings"] is not None else QSettings("IOV", "Sinoptik")


def _user_key() -> str:
    name = getattr(_state["user_obj"], "username", None) or "*"
    return f"{S.USER_KEY}/{name}"


def user_on(settings=None) -> bool:
    s = settings if settings is not None else _settings()
    return str(s.value(_user_key(), "1")) not in ("0", "false", "False")


def pc_on(settings=None) -> bool:
    s = settings if settings is not None else _settings()
    return str(s.value(PC_KEY, "1")) not in ("0", "false", "False")


def _load_if_in_field() -> None:
    """Turned on while the cursor is in a checked field: load now (no new focus event will come)."""
    from PySide6.QtWidgets import QApplication
    w = QApplication.focusWidget()
    if w is not None and hasattr(w, "_spell"):
        _start_loading()


def set_user_on(on: bool) -> None:
    _state["user"] = bool(on)
    s = _settings()
    s.setValue(_user_key(), "1" if on else "0")
    s.sync()
    if on:
        _load_if_in_field()
    rehighlight_all()


def set_pc_on(on: bool) -> None:
    """This computer's switch (QSettings, for every user of this PC)."""
    _state["pc"] = bool(on)
    s = _settings()
    s.setValue(PC_KEY, "1" if on else "0")
    s.sync()
    rehighlight_all()


def set_master(db, on: bool) -> None:
    S.set_enabled(db.conn, on)
    _state["master"] = bool(on)
    rehighlight_all()


def _start_loading() -> None:
    """Loads the dictionaries once per program run, and only while all three switches are on."""
    if is_on():
        c = S.checker()
        if c._thread is None and not _state.get("stop_hooked"):
            app = QApplication.instance()             # GC1: the loading thread stops at the end of the program
            if app is not None:
                app.aboutToQuit.connect(S.shutdown)
                _state["stop_hooked"] = True
        c.start(_state.get("protocols") or {})


def refresh(db=None) -> None:
    """Every minute: the Administrator's master switch and the department's list. SL3 (slow share): one small
    read for both, the list itself only when its stamp changed while the switch is on, and nothing at all on a PC
    whose own switch is off (the menu action is hidden there whatever the master switch says)."""
    db = db or _state["db"]
    if db is None or not _state.get("pc", True):
        return
    try:
        master, stamp = S.state(db.conn)
    except Exception:  # noqa: BLE001 - the share is away for a moment: the next minute reads again
        return
    changed = master != _state["master"]
    _state["master"] = master
    if master and S.checker().refresh_department(db.conn, stamp):
        changed = True
    if changed:
        rehighlight_all()


def install(win, user_menu=None) -> None:
    """The reporting window: the switch in the user's menu and the refresh every minute (no loading here)."""
    _state["db"] = getattr(win, "db", None)
    _state["user_obj"] = getattr(win, "user", None)
    _state["settings"] = getattr(win, "settings", None)
    _state["protocols"] = getattr(win, "protocols", None)
    _state["user"] = user_on()
    _state["pc"] = pc_on()
    if _state["db"] is not None:
        _state["master"] = S.enabled(_state["db"].conn)
        S.checker().refresh_department(_state["db"].conn)
    _get_bridge()
    if user_menu is not None:
        a = user_menu.addAction(USER_ACTION)
        a.setCheckable(True)
        a.setToolTip("Podvlačenje pogrešno napisanih reči u slobodnom tekstu (na ovom računaru, za vas)")
        a.setChecked(_state["user"])
        a.toggled.connect(set_user_on)
        user_menu.aboutToShow.connect(lambda a=a: (a.blockSignals(True), a.setChecked(_state["user"]),
                                                   a.setVisible(_state["master"] and _state["pc"]),
                                                   a.blockSignals(False)))
        win.spell_action = a
    timer = QTimer(win, interval=REFRESH_MS)
    from . import dbguard                             # SL3: not while the server is away or the program rests
    timer.timeout.connect(dbguard.unless_away(lambda: refresh()))
    timer.start()
    win._spell_timer = timer


# ------------------------------------------------------------------------ „Rečnik odeljenja…” (Administrator)
class DictionaryDialog(QDialog):
    """The department's word list: review, remove, add, Excel in and out, and the master switch."""

    HEADER = ["Reč", "Dodao/la", "Dodato", "Izvor"]

    def __init__(self, db, user=None, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.rows: list[dict] = []
        self.setWindowTitle(S.TITLE)
        lay = QVBoxLayout(self)
        self.master = QCheckBox("Provera pravopisa uključena (za sve korisnike i računare)")
        self.master.setChecked(S.enabled(db.conn))
        self.master.toggled.connect(lambda on: set_master(self.db, on))
        lay.addWidget(self.master)
        self.pc = QCheckBox("Provera pravopisa na ovom računaru (isključiti na slabijem računaru: rečnici "
                            "zauzimaju oko 250 MB memorije)")
        self.pc.setChecked(pc_on())
        self.pc.toggled.connect(set_pc_on)
        lay.addWidget(self.pc)
        self.status = QLabel()
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        row = QHBoxLayout()
        self.search = QLineEdit(placeholderText="Traži reč…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        row.addWidget(self.search, 1)
        self.count = QLabel()
        row.addWidget(self.count)
        lay.addLayout(row)
        self.table = QTableWidget(0, len(self.HEADER))
        self.table.setHorizontalHeaderLabels(self.HEADER)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        lay.addWidget(self.table, 1)
        buttons = QHBoxLayout()
        self.add_btn = QPushButton("Dodaj reč…")
        self.add_btn.clicked.connect(self.add)
        self.remove_btn = QPushButton("Ukloni izabrane")
        self.remove_btn.clicked.connect(self.remove)
        self.import_btn = QPushButton("Uvoz iz Excel-a…")
        self.import_btn.clicked.connect(self.import_xlsx)
        self.export_btn = QPushButton("Izvoz u Excel…")
        self.export_btn.clicked.connect(self.export_xlsx)
        for b in (self.add_btn, self.remove_btn, self.import_btn, self.export_btn):
            buttons.addWidget(b)
        buttons.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        lay.addLayout(buttons)
        note = QLabel("Reči koje korisnici dodaju desnim klikom („Dodaj u rečnik”) važe za celo odeljenje. "
                      "Glavni rečnici (srpski latinica, engleski) i spisak latinskih i medicinskih reči se ne menjaju "
                      "ovde. Tekst se proverava samo na ovom računaru; ništa ne izlazi iz bolnice.")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.resize(720, 560)
        self.load()

    def _status_text(self) -> str:
        c = S.checker()
        if c.error and not c.dicts:
            return f"Rečnici nisu učitani: {c.error}"
        if c.active:
            return f"Rečnici učitani ({len(c.dicts)}) za {c.load_seconds or 0:.1f} s."
        if c.ready:
            return "Rečnici nisu dostupni na ovom računaru: provera pravopisa ne podvlači ništa."
        if c._thread is not None:
            return "Rečnici se učitavaju."
        return "Rečnici se učitavaju tek kad korisnik sa uključenom proverom uđe u polje sa slobodnim tekstom."

    def load(self) -> None:
        self.rows = S.dept_words(self.db.conn)
        self.status.setText(self._status_text())
        self._filter()

    def _filter(self) -> None:
        q = S.fold(self.search.text().strip())
        shown = [r for r in self.rows if q in r["folded"]] if q else self.rows
        self.table.setRowCount(len(shown))
        for i, r in enumerate(shown):
            at = r["added_at"] or ""
            values = [r["word"], r["added_by"] or "", f"{at[8:10]}.{at[5:7]}.{at[:4]}." if len(at) >= 10 else at,
                      r["source"] or ""]
            for j, v in enumerate(values):
                item = QTableWidgetItem(v)
                item.setData(Qt.UserRole, r["folded"])
                self.table.setItem(i, j, item)
        self.table.resizeColumnsToContents()
        self.count.setText(f"{len(shown)} od {len(self.rows)}" if q else f"Ukupno: {len(self.rows)}")
        self.export_btn.setEnabled(bool(self.rows))

    def selected(self) -> list[str]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self.table.item(r, 0).data(Qt.UserRole) for r in rows]

    def add(self) -> None:
        word, ok = QInputDialog.getText(self, S.TITLE, "Nova reč:")
        if not ok or not word.strip():
            return
        try:
            S.add_word(self.db.conn, word, self.user, "administrator")
        except ValueError as e:
            QMessageBox.information(self, S.TITLE, str(e))
            return
        self._changed()

    def remove(self, confirm: bool = True) -> None:
        words = self.selected()
        if not words:
            return
        if confirm and QMessageBox.question(
                self, S.TITLE, f"Ukloniti iz rečnika odeljenja {len(words)} reč(i)? Biće ponovo podvučene kao "
                               "greška.") != QMessageBox.Yes:
            return
        S.remove_words(self.db.conn, words)
        S.checker().dept.difference_update(words)
        self._changed()

    def import_xlsx(self, path: str | None = None) -> None:
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "Uvoz iz Excel-a", str(Path.home()), "Excel (*.xlsx)")
            if not path:
                return
        try:
            added, skipped = S.import_words(self.db.conn, S.read_xlsx(path), self.user)
        except Exception as e:  # noqa: BLE001 - a broken or locked file
            QMessageBox.warning(self, "Uvoz iz Excel-a", f"Datoteka nije pročitana: {e}")
            return
        self._changed()
        QMessageBox.information(self, "Uvoz iz Excel-a", f"Dodato reči: {added}. Preskočeno (već u rečniku ili "
                                                         f"nije reč): {skipped}.")

    def export_xlsx(self, path: str | None = None) -> None:
        if path is None:
            default = str(Path.home() / "recnik_odeljenja.xlsx")
            path, _ = QFileDialog.getSaveFileName(self, "Izvoz u Excel", default, "Excel (*.xlsx)")
            if not path:
                return
        try:
            S.to_xlsx(path, self.db.conn)
        except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
            QMessageBox.warning(self, "Izvoz u Excel", xlsx_out.failure(e))
            return
        QMessageBox.information(self, "Izvoz u Excel", f"Sačuvano: {path}")

    def _changed(self) -> None:
        S.checker().refresh_department(self.db.conn)
        rehighlight_all()
        self.load()


def show_admin(win) -> None:
    allowed = getattr(win, "_settings_allowed", None)
    if allowed is not None and not allowed():
        return
    DictionaryDialog(win.db, getattr(win, "user", None), win).exec()
