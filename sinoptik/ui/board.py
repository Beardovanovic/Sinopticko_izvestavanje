"""„Oglasna tabla” in the windows (L14; the rules are in sinoptik/board.py).

- „Oglasna tabla (N)” on the toolbar of the window the program opens: N notices the user has not read yet; the
  warning tone while one of them must be read. When the window has the „Pomoć ▾” button (help_button.add_action,
  „Prijavi grešku…”), the menu also gets „Oglasna tabla…”.
- After the sign-in a non-modal box lists the unread notices marked „Obavezno pročitati”; it never blocks.
- The board itself (BoardWindow, non-modal): the archive with a word search and the filters unread / must-read /
  mine, the chosen notice, „Pročitao/la sam”; for whoever may post: „Novo obaveštenje…”, and for the author or the
  Administrator „Ispravi…”, „Povuci…” and „Ko je pročitao…” (with Excel export).
- The counter follows the live refresh (area „board”), so a notice posted or read on another PC shows within seconds.
No colours here (theme.set_tone only).
"""
from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtCore import QDate, Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDateEdit, QDialog, QDialogButtonBox, QFileDialog,
                               QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QRadioButton,
                               QSplitter, QTableWidget, QTableWidgetItem, QToolBar, QToolButton, QVBoxLayout, QWidget)

from .. import auth, live, storage, workplace
from .. import board as B
from .. import xlsx_out
from . import theme
from . import dbguard

_state: dict = {}


def _toolbar(win) -> QToolBar | None:
    tb = getattr(win, "toolbar", None)
    if isinstance(tb, QToolBar):
        return tb
    bars = win.findChildren(QToolBar)
    return bars[0] if bars else None


# ---------------------------------------------------------------- the editor
class NoticeEditor(QDialog):
    """A new notice, or a corrected one (prefilled from `base`; posting it withdraws the old one)."""

    def __init__(self, base: dict | None = None, parent=None):
        super().__init__(parent)
        self.base = base
        self.setWindowTitle("Ispravka obaveštenja" if base else "Novo obaveštenje")
        self.resize(640, 560)
        lay = QVBoxLayout(self)
        if base:
            note = QLabel(f"Ispravljeno obaveštenje se objavljuje kao novo, a „{base['title']}” se povlači i ostaje "
                          "u arhivi. Ko ga je već pročitao, videće i ispravku kao nepročitanu.")
            note.setWordWrap(True)
            lay.addWidget(note)
        hint = QLabel("⚠ " + B.PRIVACY_HINT)
        hint.setWordWrap(True)
        theme.set_tone(hint, "warn")
        lay.addWidget(hint)
        lay.addWidget(QLabel("Naslov:"))
        self.title = QLineEdit(base["title"] if base else "")
        self.title.setMaxLength(B.MAX_TITLE)
        lay.addWidget(self.title)
        lay.addWidget(QLabel("Tekst:"))
        self.body = QPlainTextEdit(base["body"] if base else "")
        lay.addWidget(self.body, 1)
        row = QHBoxLayout()
        self.must = QCheckBox(B.MUST_READ_LABEL)
        self.must.setToolTip("Posle prijave korisnik dobija spisak nepročitanih obaveznih obaveštenja "
                             "(ne sprečava rad)")
        self.must.setChecked(bool(base and base["must_read"]))
        row.addWidget(self.must)
        row.addStretch(1)
        self.has_until = QCheckBox("Važi do:")
        self.until = QDateEdit()
        self.until.setCalendarPopup(True)
        self.until.setDisplayFormat("dd.MM.yyyy.")
        self.until.setMinimumDate(QDate.currentDate())
        self.until.setDate(QDate.currentDate().addDays(7))
        if base and base.get("valid_until") and base["valid_until"] >= QDate.currentDate().toString(Qt.ISODate):
            self.has_until.setChecked(True)
            self.until.setDate(QDate.fromString(base["valid_until"], Qt.ISODate))
        self.until.setEnabled(self.has_until.isChecked())
        self.has_until.toggled.connect(self.until.setEnabled)
        row.addWidget(self.has_until)
        row.addWidget(self.until)
        lay.addLayout(row)
        box = QGroupBox("Kome je namenjeno")
        bl = QVBoxLayout(box)
        self.everyone = QRadioButton("Svima")
        self.chosen = QRadioButton("Izabranim nivoima naloga i radnim mestima")
        bl.addWidget(self.everyone)
        bl.addWidget(self.chosen)
        grid = QGridLayout()
        grid.addWidget(QLabel("<b>Nivo naloga</b>"), 0, 0)
        grid.addWidget(QLabel("<b>Radno mesto računara</b>"), 0, 1)
        levels = set(B._keys(base.get("audience_levels"))) if base else set()
        places = set(B._keys(base.get("audience_places"))) if base else set()
        self.level_boxes: dict[str, QCheckBox] = {}
        for i, (k, text) in enumerate(auth.ROLES.items(), 1):
            c = self.level_boxes[k] = QCheckBox(text)
            c.setChecked(k in levels)
            grid.addWidget(c, i, 0)
        self.place_boxes: dict[str, QCheckBox] = {}
        for i, (k, text) in enumerate(workplace.ROLES.items(), 1):
            c = self.place_boxes[k] = QCheckBox(text.split(" (")[0])
            c.setToolTip(text)
            c.setChecked(k in places)
            grid.addWidget(c, i, 1)
        self.picks = QWidget()
        self.picks.setLayout(grid)
        bl.addWidget(self.picks)
        lay.addWidget(box)
        (self.chosen if levels or places else self.everyone).setChecked(True)
        self.picks.setEnabled(self.chosen.isChecked())
        self.chosen.toggled.connect(self.picks.setEnabled)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Objavi ispravku" if base else "Objavi")
        bb.button(QDialogButtonBox.Cancel).setText("Odustani")
        bb.accepted.connect(self._check)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def values(self) -> dict:
        chosen = self.chosen.isChecked()
        return {"title": self.title.text(), "body": self.body.toPlainText(), "must_read": self.must.isChecked(),
                "valid_until": self.until.date().toString(Qt.ISODate) if self.has_until.isChecked() else None,
                "levels": [k for k, c in self.level_boxes.items() if chosen and c.isChecked()],
                "places": [k for k, c in self.place_boxes.items() if chosen and c.isChecked()]}

    def problem(self) -> str | None:
        v = self.values()
        if not B._clean_title(v["title"]):
            return "Upišite naslov obaveštenja."
        if not v["body"].strip():
            return "Upišite tekst obaveštenja."
        if self.chosen.isChecked() and not v["levels"] and not v["places"]:
            return "Izaberite bar jedan nivo naloga ili radno mesto (ili „Svima”)."
        return None

    def _check(self) -> None:
        why = self.problem()
        if why:
            QMessageBox.warning(self, self.windowTitle(), why)
            return
        self.accept()


# ---------------------------------------------------------------- who read
class ReadersDialog(QDialog):
    def __init__(self, conn, notice: dict, user, parent=None):
        super().__init__(parent)
        self.notice = notice
        self.rows = B.readers(conn, notice["id"], user)
        self.setWindowTitle(f"Ko je pročitao – {notice['title']}")
        self.resize(620, 480)
        lay = QVBoxLayout(self)
        n_read = sum(1 for r in self.rows if r["read_at"])
        self.summary = QLabel(f"Pročitalo: {n_read}    Nije pročitalo: {len(self.rows) - n_read}    "
                              f"(publika: {B.audience_text(notice)})")
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        self.table = QTableWidget(len(self.rows), len(B.HEADER))
        self.table.setHorizontalHeaderLabels(B.HEADER)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        for i, (r, vals) in enumerate(zip(self.rows, B.reader_rows(self.rows))):
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if j == 2:
                    theme.set_item_tone(it, "ok" if r["read_at"] else "warn")
                self.table.setItem(i, j, it)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.xlsx_btn = QPushButton("Izvoz u Excel…")
        self.xlsx_btn.clicked.connect(self.export)
        row.addWidget(self.xlsx_btn)
        row.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)

    def export(self, path: str | None = None) -> str | None:
        if not path:
            default = str(Path.home() / f"oglasna_tabla_procitali_{self.notice['id']}.xlsx")
            path, _ = QFileDialog.getSaveFileName(self, "Izvoz u Excel", default, "Excel (*.xlsx)")
        if not path:
            return None
        try:
            B.to_xlsx(path, self.notice, self.rows)
        except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
            QMessageBox.warning(self, "Izvoz u Excel", xlsx_out.failure(e))
            return None
        return path


# ---------------------------------------------------------------- the board
def _item_text(n: dict) -> str:
    mark = "● " if n.get("unread") else ""
    must = " [obavezno]" if n["must_read"] else ""
    state = B.state_text(n)
    tail = "" if state == "važeće" else f" – {state}"
    return f"{mark}{n['title']}{must}{tail}\n{B.when_text(n['created_at'])} · {n.get('author_name') or ''}"


class BoardWindow(QDialog):
    """The archive and the chosen notice. Non-modal: the user keeps working next to it."""

    def __init__(self, db, user_fn, parent=None):
        super().__init__(parent)
        self.db, self.user_fn = db, user_fn
        self.setWindowTitle(B.TITLE)
        self.setModal(False)
        self.resize(980, 620)
        self.rows: list[dict] = []
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Pretraga po reči u naslovu, tekstu ili autoru")
        self.search.setClearButtonEnabled(True)
        dbguard.on_typing(self, self.search, self.reload)          # SU1: one read after the typing stops
        top.addWidget(self.search, 1)
        self.f_unread = QCheckBox("Nepročitana")
        self.f_must = QCheckBox(B.MUST_READ_LABEL)
        self.f_mine = QCheckBox("Moja")
        self.f_mine.setToolTip("Obaveštenja koja sam ja objavio/la")
        for c in (self.f_unread, self.f_must, self.f_mine):
            c.toggled.connect(self.reload)
            top.addWidget(c)
        self.new_btn = QPushButton("Novo obaveštenje…")
        self.new_btn.clicked.connect(self.new_notice)
        top.addWidget(self.new_btn)
        lay.addLayout(top)
        split = QSplitter(Qt.Horizontal)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.currentRowChanged.connect(self.show_current)
        split.addWidget(self.list)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        self.head = QLabel()
        self.head.setWordWrap(True)
        self.head.setTextFormat(Qt.RichText)
        rl.addWidget(self.head)
        self.status = QLabel()
        self.status.setWordWrap(True)
        rl.addWidget(self.status)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        rl.addWidget(self.text, 1)
        buttons = QHBoxLayout()
        self.read_btn = QPushButton(B.READ_BUTTON)
        self.read_btn.clicked.connect(self.mark_read)
        buttons.addWidget(self.read_btn)
        buttons.addStretch(1)
        self.readers_btn = QPushButton("Ko je pročitao…")
        self.readers_btn.clicked.connect(self.show_readers)
        self.fix_btn = QPushButton("Ispravi…")
        self.fix_btn.setToolTip("Objavljuje ispravljeno obaveštenje i povlači ovo (ostaje u arhivi)")
        self.fix_btn.clicked.connect(self.correct)
        self.withdraw_btn = QPushButton("Povuci…")
        self.withdraw_btn.setToolTip("Obaveštenje ostaje u arhivi, označeno kao povučeno")
        self.withdraw_btn.clicked.connect(self.withdraw)
        for b in (self.readers_btn, self.fix_btn, self.withdraw_btn):
            buttons.addWidget(b)
        rl.addLayout(buttons)
        split.addWidget(right)
        split.setSizes([380, 600])
        lay.addWidget(split, 1)
        self.empty = QLabel("Nema obaveštenja.")
        lay.addWidget(self.empty)
        self.reload()

    @property
    def user(self):
        return self.user_fn()

    def current(self) -> dict | None:
        i = self.list.currentRow()
        return self.rows[i] if 0 <= i < len(self.rows) else None

    def reload(self, *_args, keep: int | None = None) -> None:
        dbguard.settle(self)
        cur = self.current()
        keep = keep if keep is not None else (cur["id"] if cur else None)
        user = self.user
        self.new_btn.setVisible(B.may_post(user))
        self.f_mine.setVisible(B.may_post(user))
        try:
            self.rows = B.notices(self.db.conn, user, text=self.search.text(), unread_only=self.f_unread.isChecked(),
                                  must_read_only=self.f_must.isChecked(), mine_only=self.f_mine.isChecked())
        except storage.Errors as e:
            self.status.setText(f"Baza trenutno nije dostupna: {e}")
            return
        self.list.blockSignals(True)
        self.list.clear()
        pick = 0
        for i, n in enumerate(self.rows):
            it = QListWidgetItem(_item_text(n))
            if n.get("unread"):
                f = it.font()
                f.setBold(True)
                it.setFont(f)
            if not B.is_current(n):
                theme.set_item_tone(it, "inactive")
            elif n.get("unread") and n["must_read"]:
                theme.set_item_tone(it, "warn")
            self.list.addItem(it)
            if n["id"] == keep:
                pick = i
        self.list.blockSignals(False)
        self.empty.setVisible(not self.rows)
        if self.rows:
            self.list.setCurrentRow(pick)
        self.show_current()

    def show_current(self, *_args) -> None:
        n = self.current()
        user = self.user
        for b in (self.read_btn, self.readers_btn, self.fix_btn, self.withdraw_btn):
            b.setVisible(False)
        if n is None:
            self.head.setText("")
            self.status.setText("")
            self.text.setPlainText("")
            return
        line = f"Objavio/la: {n.get('author_name') or n.get('author') or ''}, " \
               f"{B.when_text(n['created_at'])}    Publika: {B.audience_text(n)}"
        if n.get("valid_until"):
            line += f"    Važi do: {B.when_text(n['valid_until'])}"
        if n["must_read"]:
            line += f"    · {B.MUST_READ_LABEL}"
        self.head.setText(f"<b>{html.escape(n['title'])}</b><br>{html.escape(line)}")
        self.text.setPlainText(n["body"])
        tone, state = None, ""
        if n.get("withdrawn_at"):
            state = f"Povučeno {B.when_text(n['withdrawn_at'])}: {n.get('withdrawn_reason') or ''}"
            tone = "inactive"
        elif not B.is_current(n):
            state, tone = "Isteklo – ostaje u arhivi.", "inactive"
        elif n.get("read_at"):
            state, tone = f"Pročitali ste {B.when_text(n['read_at'])}.", "ok"
        elif n.get("unread"):
            state, tone = "Niste još potvrdili da ste pročitali.", "warn" if n["must_read"] else None
        if n.get("replaces"):
            state = (state + "  " if state else "") + f"(ispravka obaveštenja br. {n['replaces']})"
        self.status.setText(state)
        theme.set_tone(self.status, tone)
        self.read_btn.setVisible(bool(n.get("unread")))
        manage = B.may_manage(user, n)
        self.readers_btn.setVisible(manage)
        self.fix_btn.setVisible(manage and not n.get("withdrawn_at") and B.may_post(user))
        self.withdraw_btn.setVisible(manage and not n.get("withdrawn_at"))

    def _changed(self, keep: int | None = None) -> None:
        self.reload(keep=keep)
        refresh_all()

    def _error(self, e) -> None:
        QMessageBox.warning(self, B.TITLE, str(e))

    def mark_read(self) -> None:
        n = self.current()
        if n is None:
            return
        try:
            B.mark_read(self.db.conn, n["id"], self.user)
        except (ValueError, *storage.Errors) as e:
            self._error(e)
        self._changed(n["id"])

    def _post(self, base: dict | None) -> int | None:
        d = NoticeEditor(base, self)
        if d.exec() != QDialog.Accepted:
            return None
        try:
            nid = B.post(self.db.conn, user=self.user, replaces=base["id"] if base else None, **d.values())
        except (ValueError, PermissionError, *storage.Errors) as e:
            self._error(e)
            return None
        self._changed(nid)
        return nid

    def new_notice(self) -> int | None:
        return self._post(None)

    def correct(self) -> int | None:
        n = self.current()
        return self._post(n) if n else None

    def withdraw(self) -> None:
        n = self.current()
        if n is None:
            return
        reason, ok = QInputDialog.getText(self, "Povlačenje obaveštenja",
                                          f"Razlog povlačenja obaveštenja „{n['title']}”:")
        if not ok:
            return
        try:
            B.withdraw(self.db.conn, n["id"], self.user, reason)
        except (ValueError, PermissionError, *storage.Errors) as e:
            self._error(e)
        self._changed(n["id"])

    def show_readers(self) -> None:
        n = self.current()
        if n is None:
            return
        try:
            d = ReadersDialog(self.db.conn, n, self.user, self)
        except (ValueError, PermissionError, *storage.Errors) as e:
            self._error(e)
            return
        d.exec()


# ---------------------------------------------------------------- the box after the sign-in
class MustReadBox(QDialog):
    """Non-modal: the unread notices to be read; „Otvori oglasnu tablu” or „Kasnije”."""

    def __init__(self, rows: list[dict], open_board, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Obavezna obaveštenja")
        self.setModal(False)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Imate nepročitana obavezna obaveštenja na oglasnoj tabli ({len(rows)}):"))
        self.list = QListWidget()
        for n in rows:
            self.list.addItem(f"{n['title']}  ({B.when_text(n['created_at'])}, {n.get('author_name') or ''})")
        lay.addWidget(self.list)
        note = QLabel("Ovo ne sprečava rad – možete ih pročitati i kasnije.")
        theme.set_tone(note, "muted")
        lay.addWidget(note)
        bb = QDialogButtonBox()
        self.open_btn = bb.addButton("Otvori oglasnu tablu", QDialogButtonBox.AcceptRole)
        self.later_btn = bb.addButton("Kasnije", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        self.accepted.connect(open_board)
        lay.addWidget(bb)


# ---------------------------------------------------------------- the button
class BoardButton(QToolButton):
    """„Oglasna tabla (N)” on the toolbar; opens the board."""

    def __init__(self, win, db, user_fn, parent=None):
        super().__init__(parent)
        self.win, self.db, self.user_fn = win, db, user_fn
        self.setObjectName("boardButton")
        self.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.clicked.connect(self.open_board)
        self.window_ = None
        self.help_action = None
        self.counts = (0, 0)
        self.refresh()

    def open_board(self) -> BoardWindow | None:
        from . import lockguard
        if lockguard.blocked(self.win):            # B5: not from a locked window, nor under the name of who left
            return None
        w = self.window_
        try:
            if w is not None:
                w.reload()
                w.show()
                w.raise_()
                w.activateWindow()
                return w
        except RuntimeError:          # closed with its parent
            pass
        w = self.window_ = BoardWindow(self.db, self.user_fn, self.win)
        w.finished.connect(lambda *_: self.refresh())
        w.show()
        return w

    def refresh(self) -> None:
        try:
            self.counts = B.unread_count(self.db.conn, self.user_fn())
        except storage.Errors:
            pass
        n, must = self.counts
        self.setText(f"{B.TITLE} ({n})" if n else B.TITLE)
        self.setToolTip(f"Nepročitana obaveštenja: {n}" + (f", od toga obavezna: {must}" if must else "")
                        if n else "Obaveštenja odeljenja")
        theme.set_tone(self, "warn" if must else None)
        if self.help_action is not None:
            try:
                self.help_action.setText(f"{B.MENU_TEXT[:-1]} ({n})…" if n else B.MENU_TEXT)
            except RuntimeError:
                self.help_action = None
        w = self.window_
        if w is not None:
            try:
                if w.isVisible():
                    w.reload()
            except RuntimeError:
                self.window_ = None


def attach(win, db, user_fn) -> BoardButton | None:
    """Puts „Oglasna tabla” on the window's toolbar (once) and in its „Pomoć ▾” menu when it has one."""
    old = getattr(win, "board_button", None)
    if isinstance(old, BoardButton):
        return old
    tb = _toolbar(win)
    if tb is None:
        return None
    btn = BoardButton(win, db, user_fn, tb)
    btn.action = tb.addWidget(btn)
    help_btn = getattr(win, "help_button", None)
    if help_btn is not None and hasattr(help_btn, "add_action"):
        try:
            btn.help_action = help_btn.add_action(B.MENU_TEXT, btn.open_board, before_reports=True)
        except (TypeError, RuntimeError):
            btn.help_action = None
    win.board_button = btn
    btn.refresh()
    return btn


def _buttons() -> list[BoardButton]:
    out = []
    for b in list(_state.get("buttons", [])):
        try:
            b.objectName()
            out.append(b)
        except RuntimeError:
            _state["buttons"].remove(b)
    return out


def refresh_all() -> None:
    for b in _buttons():
        b.refresh()


def _on_live(areas) -> None:
    if live.BOARD in areas:
        refresh_all()


def must_read_box(btn: BoardButton) -> MustReadBox | None:
    """The box after the sign-in, when there is anything to be read; None otherwise."""
    try:
        rows = B.must_read_unread(btn.db.conn, btn.user_fn())
        if rows and not btn.win.isVisible():
            return None
    except (RuntimeError, *storage.Errors):     # the window is gone already, or the share is slow
        return None
    if not rows:
        return None
    box = MustReadBox(rows, btn.open_board, btn.win)
    box.setAttribute(Qt.WA_DeleteOnClose)
    box.show()
    return box


def install(win, db, user=None, box: bool = True) -> BoardButton | None:
    """Once, for the window the program opens (main.py): the button, the live counter and the box of must-read
    notices shortly after the window shows."""
    user_fn = lambda: getattr(win, "user", None) or user        # noqa: E731
    btn = attach(win, db, user_fn)
    if btn is None:
        return None
    _state.setdefault("buttons", []).append(btn)
    if _state.get("live") is None:
        try:
            from . import live as live_ui
            r = live_ui.shared(db)
            r.changed.connect(_on_live)
            _state["live"] = r
        except storage.Errors:
            pass
    if box:
        QTimer.singleShot(800, btn, lambda: must_read_box(btn))      # DW1: never after the button is gone
    return btn


def uninstall() -> None:
    """Takes the live connection away again (tests)."""
    r = _state.pop("live", None)
    if r is not None:
        try:
            r.changed.disconnect(_on_live)
        except (RuntimeError, TypeError):
            pass
    _state.pop("buttons", None)
