"""„Procedure (SOP)” in the windows (L10; the rules are in sinoptik/sop.py).

- „Procedure (N)” on the toolbar of the window the program opens: N procedures whose current version the user must
  still sign (warning tone while N > 0). When the window has the „Pomoć ▾” button (help_button.add_action), the
  menu also gets „Procedure (SOP)…".
- After the sign-in a non-modal box lists the procedures still to be signed; it never blocks.
- The window (SopWindow, non-modal): the procedures with a word search, the area and „Za potpis”; the chosen
  procedure with its current version, „Otvori dokument”, „Pročitao/la sam i razumeo/la” (enabled once the document
  was opened here; the user's own BRPIS password again) and the archive of every version. For the Administrator:
  „Nova procedura…”, „Nova verzija…”, „Ko je potpisao…” (per version, Excel), „Po korisnicima…” (what each user
  has not signed) and „Izvoz u Excel…” of the whole picture.
- The counter follows the live refresh (area „sop”), so a version added or signed on another PC shows within seconds.
No colours here (theme.set_tone only).
"""
from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtCore import QDate, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QPlainTextEdit, QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QToolBar,
                               QToolButton, QVBoxLayout, QWidget)

from .. import auth, live, storage, workplace
from .. import sop as S
from ..auth import AuthError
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


def open_path(path: Path) -> bool:
    """The PC's default viewer (tests replace it)."""
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def _table(header: list[str], rows: list[list], tones: list[str | None] | None = None,
           tone_col: int = -1) -> QTableWidget:
    t = QTableWidget(len(rows), len(header))
    t.setHorizontalHeaderLabels(header)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.verticalHeader().hide()
    for i, vals in enumerate(rows):
        for j, v in enumerate(vals):
            it = QTableWidgetItem(str(v))
            if tones and j == tone_col:
                theme.set_item_tone(it, tones[i])
            t.setItem(i, j, it)
    t.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
    return t


def _save_xlsx(parent, default_name: str, write, path: str | None = None) -> str | None:
    if not path:
        default = str(Path.home() / default_name)
        path, _ = QFileDialog.getSaveFileName(parent, "Izvoz u Excel", default, "Excel (*.xlsx)")
    if not path:
        return None
    try:
        write(path)
    except Exception as e:  # noqa: BLE001 - C64: a failed export says so, never the general error box
        QMessageBox.warning(parent, "Izvoz u Excel", xlsx_out.failure(e))
        return None
    return path


# ---------------------------------------------------------------- the editors (Administrator)
class ProcedureDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Nova procedura")
        lay = QFormLayout(self)
        self.code = QLineEdit()
        self.code.setMaxLength(S.MAX_CODE)
        self.code.setPlaceholderText("npr. SOP-HIS-01")
        self.title = QLineEdit()
        self.title.setMaxLength(S.MAX_TITLE)
        self.area = QComboBox()
        for k, label in S.AREAS.items():
            self.area.addItem(label, k)
        lay.addRow("Šifra:", self.code)
        lay.addRow("Naziv:", self.title)
        lay.addRow("Oblast:", self.area)
        note = QLabel("Dokument i publika se dodaju kao prva verzija („Nova verzija…”).")
        note.setWordWrap(True)
        theme.set_tone(note, "muted")
        lay.addRow(note)
        self.err = QLabel()
        theme.set_tone(self.err, "alarm")
        lay.addRow(self.err)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._check)
        bb.rejected.connect(self.reject)
        lay.addRow(bb)

    def values(self) -> dict:
        return {"code": self.code.text(), "title": self.title.text(), "area": self.area.currentData()}

    def _check(self) -> None:
        if not self.code.text().strip():
            self.err.setText("Upišite šifru procedure.")
        elif not self.title.text().strip():
            self.err.setText("Upišite naziv procedure.")
        else:
            self.accept()


class VersionDialog(QDialog):
    """A new version of a procedure: number, „važi od”, the document, „šta je novo” and the audience. Prefilled
    with the audience of the current version."""

    def __init__(self, proc: dict, current: dict | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Nova verzija – {proc['code']} {proc['title']}")
        self.resize(640, 600)
        self.data: bytes | None = None
        lay = QVBoxLayout(self)
        if current:
            note = QLabel(f"Važeća verzija {current['number']} postaje „{S.SUPERSEDED}” i ostaje u arhivi. "
                          "Svi iz publike potpisuju novu verziju.")
            note.setWordWrap(True)
            lay.addWidget(note)
        form = QFormLayout()
        self.number = QLineEdit(_next_number(current["number"]) if current else "1")
        self.number.setMaxLength(S.MAX_NUMBER)
        form.addRow("Broj verzije:", self.number)
        self.valid_from = QDateEdit(QDate.currentDate())
        self.valid_from.setCalendarPopup(True)
        self.valid_from.setDisplayFormat("dd.MM.yyyy.")
        form.addRow("Važi od:", self.valid_from)
        frow = QHBoxLayout()
        self.file = QLineEdit()
        self.file.setReadOnly(True)
        self.file.setPlaceholderText("PDF ili DOCX")
        pick = QPushButton("Izaberi…")
        pick.clicked.connect(self.pick_file)
        frow.addWidget(self.file, 1)
        frow.addWidget(pick)
        form.addRow("Dokument:", frow)
        lay.addLayout(form)
        lay.addWidget(QLabel("Šta je novo (kratko, nije obavezno):"))
        self.news = QPlainTextEdit()
        self.news.setMaximumHeight(110)
        lay.addWidget(self.news)
        aud = QGroupBox("Ko mora da pročita (ništa izabrano = svi)")
        grid = QGridLayout(aud)
        grid.addWidget(QLabel("Nivoi naloga:"), 0, 0)
        grid.addWidget(QLabel("Radna mesta:"), 0, 1)
        levels = set(S._keys(current.get("audience_levels"))) if current else set()
        places = set(S._keys(current.get("audience_places"))) if current else set()
        self.level_boxes: dict[str, QCheckBox] = {}
        for i, (k, label) in enumerate(auth.ROLES.items()):
            c = QCheckBox(label)
            c.setChecked(k in levels)
            self.level_boxes[k] = c
            grid.addWidget(c, i + 1, 0)
        self.place_boxes: dict[str, QCheckBox] = {}
        for i, (k, label) in enumerate(workplace.ROLES.items()):
            c = QCheckBox(label.split(" (")[0])
            c.setToolTip(label)
            c.setChecked(k in places)
            self.place_boxes[k] = c
            grid.addWidget(c, i + 1, 1)
        lay.addWidget(aud, 1)
        self.err = QLabel()
        self.err.setWordWrap(True)
        theme.set_tone(self.err, "alarm")
        lay.addWidget(self.err)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Dodaj verziju")
        bb.accepted.connect(self._check)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def pick_file(self, path: str | None = None) -> None:
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Dokument procedure", str(Path.home()),
                                                  "Dokumenti (*.pdf *.docx)")
        if not path:
            return
        try:
            data = Path(path).read_bytes()
            S.check_document(path, data)
        except (OSError, ValueError) as e:
            self.err.setText(str(e))
            self.data = None
            self.file.setText("")
            return
        self.err.setText("")
        self.data = data
        self.file.setText(path)

    def values(self) -> dict:
        return {"number": self.number.text(), "valid_from": self.valid_from.date().toString(Qt.ISODate),
                "file_name": Path(self.file.text()).name, "data": self.data or b"",
                "whats_new": self.news.toPlainText(),
                "levels": [k for k, c in self.level_boxes.items() if c.isChecked()],
                "places": [k for k, c in self.place_boxes.items() if c.isChecked()]}

    def _check(self) -> None:
        if not self.number.text().strip():
            self.err.setText("Upišite broj verzije.")
        elif not self.data:
            self.err.setText("Izaberite dokument (PDF ili DOCX).")
        else:
            self.accept()


def _next_number(number: str) -> str:
    """„1” -> „2”, „2.0” -> „3.0”; anything else stays for the Administrator to write."""
    head, _, tail = number.partition(".")
    if head.isdigit():
        return str(int(head) + 1) + (".0" if tail else "")
    return ""


# ---------------------------------------------------------------- who signed, per user
class SignersDialog(QDialog):
    def __init__(self, conn, v: dict, user, parent=None):
        super().__init__(parent)
        self.v = v
        self.rows = S.signers(conn, v["id"], user)
        self.setWindowTitle(f"Ko je potpisao – {v['code']} v{v['number']}")
        self.resize(640, 480)
        lay = QVBoxLayout(self)
        n = sum(1 for r in self.rows if r["signed_at"])
        self.summary = QLabel(f"{v['code']} {v['title']}, verzija {v['number']} ({S.state_text(v)})\n"
                              f"Potpisalo: {n}    Nije potpisalo: {len(self.rows) - n}    "
                              f"(publika: {S.audience_text(v)})")
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        self.table = _table(S.SIGN_HEADER, S.sign_rows(self.rows),
                            ["ok" if r["signed_at"] else "warn" for r in self.rows], 2)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.xlsx_btn = QPushButton("Izvoz u Excel…")
        self.xlsx_btn.clicked.connect(lambda: self.export())
        row.addWidget(self.xlsx_btn)
        row.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)

    def export(self, path: str | None = None) -> str | None:
        name = f"procedura_{S._safe(self.v['code'])}_v{S._safe(self.v['number'])}_potpisi.xlsx"
        return _save_xlsx(self, name, lambda p: S.version_to_xlsx(p, self.v, self.rows), path)


class ByUserDialog(QDialog):
    """Per active user: how many current versions he signed and which he has not."""

    def __init__(self, conn, user, parent=None):
        super().__init__(parent)
        self.conn, self.user = conn, user
        self.rows = S.by_user(conn, user)
        self.setWindowTitle("Procedure po korisnicima")
        self.resize(820, 520)
        lay = QVBoxLayout(self)
        self.only_missing = QCheckBox("Samo korisnici koji nisu sve potpisali")
        self.only_missing.toggled.connect(self.fill)
        lay.addWidget(self.only_missing)
        self.table = _table(["Ime i prezime", "Nivo naloga", "Potpisano", "Nepotpisano", "Šta nije potpisano"], [])
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.xlsx_btn = QPushButton("Izvoz u Excel…")
        self.xlsx_btn.clicked.connect(lambda: self.export())
        row.addWidget(self.xlsx_btn)
        row.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self.fill()

    def shown(self) -> list[dict]:
        return [r for r in self.rows if r["missing"] or not self.only_missing.isChecked()]

    def fill(self, *_args) -> None:
        rows = self.shown()
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            vals = [r["name"], r["level"], str(r["signed"]), str(len(r["missing"])),
                    ", ".join(f"{v['code']} v{v['number']}" for v in r["missing"])]
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if j == 3:
                    theme.set_item_tone(it, "warn" if r["missing"] else "ok")
                self.table.setItem(i, j, it)

    def export(self, path: str | None = None) -> str | None:
        return _save_xlsx(self, "procedure_potpisi.xlsx", lambda p: S.all_to_xlsx(p, self.conn, self.user), path)


# ---------------------------------------------------------------- the window
def _item_text(p: dict) -> str:
    v = p["version"]
    mark = "● " if p.get("outstanding") else ""
    tail = f"v{v['number']}, važi od {S.when_text(v['valid_from'])}" if v else "još nema dokumenta"
    return f"{mark}{p['code']} – {p['title']}\n{S.AREAS.get(p['area'], p['area'])} · {tail}"


ARCHIVE_HEADER = ["Verzija", "Važi od", "Stanje", "Dodato", "Dokument"]


class SopWindow(QDialog):
    """The procedures and the chosen one. Non-modal: the user keeps working next to it."""

    def __init__(self, db, user_fn, parent=None):
        super().__init__(parent)
        self.db, self.user_fn = db, user_fn
        self.setWindowTitle(S.MENU_TEXT[:-1])
        self.setModal(False)
        self.resize(1040, 660)
        self.rows: list[dict] = []
        self.archive: list[dict] = []
        self.opened: set[int] = set()          # versions whose document the present user opened in this window
        self._opened_by = None                 # B5: whose opening that was – a new user at the PC opens it himself
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Pretraga po šifri ili nazivu")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.reload)
        top.addWidget(self.search, 1)
        self.area = QComboBox()
        self.area.addItem("Sve oblasti", "")
        for k, label in S.AREAS.items():
            self.area.addItem(label, k)
        self.area.currentIndexChanged.connect(self.reload)
        top.addWidget(self.area)
        self.f_out = QCheckBox("Za potpis")
        self.f_out.setToolTip("Samo procedure čiju važeću verziju još niste potpisali")
        self.f_out.toggled.connect(self.reload)
        top.addWidget(self.f_out)
        self.new_proc_btn = QPushButton("Nova procedura…")
        self.new_proc_btn.clicked.connect(self.new_procedure)
        self.by_user_btn = QPushButton("Po korisnicima…")
        self.by_user_btn.clicked.connect(self.show_by_user)
        self.xlsx_btn = QPushButton("Izvoz u Excel…")
        self.xlsx_btn.clicked.connect(lambda: self.export())
        for b in (self.new_proc_btn, self.by_user_btn, self.xlsx_btn):
            top.addWidget(b)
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
        self.news = QPlainTextEdit()
        self.news.setReadOnly(True)
        self.news.setMaximumHeight(120)
        rl.addWidget(self.news)
        self.status = QLabel()
        self.status.setWordWrap(True)
        rl.addWidget(self.status)
        buttons = QHBoxLayout()
        self.open_btn = QPushButton("Otvori dokument")
        self.open_btn.clicked.connect(lambda: self.open_document())
        self.sign_btn = QPushButton(S.SIGN_BUTTON)
        self.sign_btn.setToolTip("Prvo otvorite dokument; potpis traži vašu BRPIS lozinku")
        self.sign_btn.clicked.connect(lambda: self.sign())
        buttons.addWidget(self.open_btn)
        buttons.addWidget(self.sign_btn)
        buttons.addStretch(1)
        self.new_ver_btn = QPushButton("Nova verzija…")
        self.new_ver_btn.clicked.connect(self.new_version)
        self.signers_btn = QPushButton("Ko je potpisao…")
        self.signers_btn.clicked.connect(self.show_signers)
        buttons.addWidget(self.new_ver_btn)
        buttons.addWidget(self.signers_btn)
        rl.addLayout(buttons)
        rl.addWidget(QLabel("Arhiva verzija (izaberite red da otvorite stariju verziju):"))
        self.arch = _table(ARCHIVE_HEADER, [])
        self.arch.setSelectionMode(QAbstractItemView.SingleSelection)
        self.arch.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.arch.itemSelectionChanged.connect(self.show_selected)
        rl.addWidget(self.arch, 1)
        split.addWidget(right)
        split.setSizes([380, 660])
        lay.addWidget(split, 1)
        self.empty = QLabel("Nema procedura.")
        lay.addWidget(self.empty)
        self.reload()

    @property
    def user(self):
        return self.user_fn()

    def current(self) -> dict | None:
        i = self.list.currentRow()
        return self.rows[i] if 0 <= i < len(self.rows) else None

    def selected_version(self) -> dict | None:
        i = self.arch.currentRow()
        return self.archive[i] if 0 <= i < len(self.archive) else None

    def reload(self, *_args, keep: int | None = None) -> None:
        cur = self.current()
        keep = keep if keep is not None else (cur["id"] if cur else None)
        manage = S.may_manage(self.user)
        for b in (self.new_proc_btn, self.by_user_btn, self.xlsx_btn):
            b.setVisible(manage)
        try:
            self.rows = S.procedures(self.db.conn, self.user, text=self.search.text(),
                                     area=self.area.currentData() or "", outstanding_only=self.f_out.isChecked())
        except storage.Errors as e:
            self.status.setText(f"Baza trenutno nije dostupna: {e}")
            return
        self.list.blockSignals(True)
        self.list.clear()
        pick = 0
        for i, p in enumerate(self.rows):
            it = QListWidgetItem(_item_text(p))
            if p.get("outstanding"):
                f = it.font()
                f.setBold(True)
                it.setFont(f)
                theme.set_item_tone(it, "warn")
            elif p["version"] is None:
                theme.set_item_tone(it, "inactive")
            self.list.addItem(it)
            if p["id"] == keep:
                pick = i
        self.list.blockSignals(False)
        self.empty.setVisible(not self.rows)
        if self.rows:
            self.list.setCurrentRow(pick)
        self.show_current()

    def show_current(self, *_args) -> None:
        p = self.current()
        manage = S.may_manage(self.user)
        self.new_ver_btn.setVisible(manage and p is not None)
        self.archive = []
        if p is None:
            self.head.setText("")
            self.news.setPlainText("")
            self.status.setText("")
            self.arch.setRowCount(0)
            for b in (self.open_btn, self.sign_btn, self.signers_btn):
                b.setVisible(False)
            return
        try:
            self.archive = S.versions(self.db.conn, p["id"])
        except storage.Errors as e:
            self.status.setText(f"Baza trenutno nije dostupna: {e}")
            return
        self.arch.blockSignals(True)
        self.arch.setRowCount(len(self.archive))
        for i, v in enumerate(self.archive):
            vals = [v["number"], S.when_text(v["valid_from"]), S.state_text(v), S.when_text(v["created_at"]),
                    f"{v['file_name']} ({S.size_text(v['file_size'])})"]
            for j, val in enumerate(vals):
                it = QTableWidgetItem(val)
                if v.get("superseded_at"):
                    theme.set_item_tone(it, "inactive")
                self.arch.setItem(i, j, it)
        self.arch.resizeColumnsToContents()
        self.arch.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.arch.blockSignals(False)
        if self.archive:
            self.arch.selectRow(0)
        self.show_selected()

    @dbguard.guard(S.TITLE)
    def show_selected(self) -> None:
        """The header, „šta je novo”, the state and the buttons for the version chosen in the archive (the current
        one by default)."""
        p, v = self.current(), self.selected_version()
        if p is None:
            return
        manage = S.may_manage(self.user)
        line = f"Oblast: {S.AREAS.get(p['area'], p['area'])}"
        if v:
            line += (f" · Verzija {v['number']} ({S.state_text(v)}), važi od {S.when_text(v['valid_from'])}"
                     f" · Publika: {S.audience_text(v)}")
        self.head.setText(f"<b>{html.escape(p['code'])} – {html.escape(p['title'])}</b><br>{html.escape(line)}")
        self.news.setPlainText(f"Šta je novo: {v['whats_new']}" if v and v.get("whats_new") else "")
        self.news.setVisible(bool(v and v.get("whats_new")))
        self.open_btn.setVisible(v is not None)
        self.signers_btn.setVisible(manage and v is not None)
        is_current = v is not None and not v.get("superseded_at")
        signed = S.signed_at(self.db.conn, v["id"], self.user.username) if (v and self.user) else None
        must = bool(is_current and p.get("outstanding") and not signed)
        self.sign_btn.setVisible(must)
        self.sign_btn.setEnabled(must and self._was_opened(v["id"]))
        tone, state = None, ""
        if v is None:
            state, tone = "Procedura još nema dokument – administrator dodaje prvu verziju.", "inactive"
        elif not is_current:
            state, tone = f"Zamenjena {S.when_text(v['superseded_at'])} – ostaje u arhivi.", "inactive"
        elif signed:
            state, tone = f"Potpisali ste {S.when_text(signed)}.", "ok"
        elif must:
            state = ("Otvorite dokument, pročitajte ga, pa potvrdite potpisom." if not self._was_opened(v["id"])
                     else "Kad ste pročitali dokument, potvrdite potpisom (traži vašu BRPIS lozinku).")
            tone = "warn"
        elif self.user is not None and not S.in_audience(v, self.user):
            state, tone = "Ova verzija nije namenjena vašem nivou naloga ni ovom radnom mestu.", "muted"
        self.status.setText(state)
        theme.set_tone(self.status, tone)

    def _changed(self, keep: int | None = None) -> None:
        self.reload(keep=keep)
        refresh_all()

    def _error(self, e) -> None:
        QMessageBox.warning(self, S.TITLE, str(e))

    def open_document(self) -> Path | None:
        v = self.selected_version()
        if v is None:
            return None
        try:
            path = S.temp_copy(self.db.conn, v["id"])
        except (OSError, ValueError, *storage.Errors) as e:
            self._error(e)
            return None
        if not open_path(path):
            QMessageBox.information(self, S.TITLE, f"Dokument nije otvoren automatski. Nalazi se ovde:\n{path}")
        self._was_opened(v["id"])                # the set belongs to this user from now on
        self.opened.add(v["id"])
        self.show_selected()
        return path

    def _was_opened(self, version_id: int) -> bool:
        """Whether the user at the PC now opened that document in this window (B5, code review of v0.152.1): when
        another user signs in at the board, what the one who left opened does not count for him."""
        who = getattr(self.user, "username", None)
        if who != self._opened_by:
            self.opened = set()
            self._opened_by = who
        return version_id in self.opened

    def ask_password(self) -> str | None:
        user = self.user
        pw, ok = QInputDialog.getText(self, "Potpis procedure",
                                      f"{S.SIGN_BUTTON}\n\nKorisnik: {user.display}\nUnesite svoju BRPIS lozinku:",
                                      QLineEdit.Password)
        return pw if ok else None

    def sign(self) -> bool:
        p, v = self.current(), self.selected_version()
        if p is None or v is None or self.user is None:
            return False
        if not self._was_opened(v["id"]):
            self._error("Prvo otvorite dokument.")
            return False
        while True:
            pw = self.ask_password()
            if pw is None:
                return False
            try:
                S.sign(self.db.conn, v["id"], self.user, pw)
                break
            except AuthError as e:
                self._error(e)
                if "zaključan" in str(e):
                    return False
            except (ValueError, *storage.Errors) as e:
                self._error(e)
                self._changed(p["id"])
                return False
        self._changed(p["id"])
        return True

    def new_procedure(self) -> int | None:
        d = ProcedureDialog(self)
        if d.exec() != QDialog.Accepted:
            return None
        try:
            pid = S.add_procedure(self.db.conn, user=self.user, **d.values())
        except (ValueError, PermissionError, *storage.Errors) as e:
            self._error(e)
            return None
        self._changed(pid)
        return pid

    def new_version(self) -> int | None:
        p = self.current()
        if p is None:
            return None
        d = VersionDialog(p, p["version"], self)
        if d.exec() != QDialog.Accepted:
            return None
        try:
            vid = S.add_version(self.db.conn, p["id"], user=self.user, **d.values())
        except (ValueError, PermissionError, *storage.Errors) as e:
            self._error(e)
            return None
        self._changed(p["id"])
        return vid

    def show_signers(self) -> None:
        v = self.selected_version()
        if v is None:
            return
        try:
            d = SignersDialog(self.db.conn, v, self.user, self)
        except (ValueError, PermissionError, *storage.Errors) as e:
            self._error(e)
            return
        d.exec()

    def show_by_user(self) -> None:
        try:
            d = ByUserDialog(self.db.conn, self.user, self)
        except (PermissionError, *storage.Errors) as e:
            self._error(e)
            return
        d.exec()

    def export(self, path: str | None = None) -> str | None:
        return _save_xlsx(self, "procedure_potpisi.xlsx", lambda p: S.all_to_xlsx(p, self.db.conn, self.user), path)


# ---------------------------------------------------------------- the box after the sign-in
class OutstandingBox(QDialog):
    """Non-modal: the procedures still to be signed; „Otvori procedure” or „Kasnije”."""

    def __init__(self, rows: list[dict], open_window, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Procedure za potpis")
        self.setModal(False)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Imate procedure koje treba da pročitate i potpišete ({len(rows)}):"))
        self.list = QListWidget()
        for p in rows:
            v = p["version"]
            self.list.addItem(f"{p['code']} – {p['title']}  (verzija {v['number']}, važi od "
                              f"{S.when_text(v['valid_from'])})")
        lay.addWidget(self.list)
        note = QLabel("Ovo ne sprečava rad – možete ih pročitati i kasnije.")
        theme.set_tone(note, "muted")
        lay.addWidget(note)
        bb = QDialogButtonBox()
        self.open_btn = bb.addButton("Otvori procedure", QDialogButtonBox.AcceptRole)
        self.later_btn = bb.addButton("Kasnije", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        self.accepted.connect(open_window)
        lay.addWidget(bb)


# ---------------------------------------------------------------- the button
class SopButton(QToolButton):
    """„Procedure (N)” on the toolbar; opens the window."""

    def __init__(self, win, db, user_fn, parent=None):
        super().__init__(parent)
        self.win, self.db, self.user_fn = win, db, user_fn
        self.setObjectName("sopButton")
        self.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.clicked.connect(self.open_window)
        self.window_ = None
        self.help_action = None
        self.count = 0
        self.refresh()

    def open_window(self, *_args) -> SopWindow | None:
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
        w = self.window_ = SopWindow(self.db, self.user_fn, self.win)
        if self.count:
            w.f_out.setChecked(True)
        w.finished.connect(lambda *_: self.refresh())
        w.show()
        return w

    def refresh(self) -> None:
        try:
            self.count = S.outstanding_count(self.db.conn, self.user_fn())
        except storage.Errors:
            pass
        n = self.count
        self.setText(f"{S.TITLE} ({n})" if n else S.TITLE)
        self.setToolTip(f"Procedure koje treba da pročitate i potpišete: {n}" if n
                        else "Standardne operativne procedure odeljenja (SOP)")
        theme.set_tone(self, "warn" if n else None)
        if self.help_action is not None:
            try:
                self.help_action.setText(f"{S.MENU_TEXT[:-1]} ({n})…" if n else S.MENU_TEXT)
            except RuntimeError:
                self.help_action = None
        w = self.window_
        if w is not None:
            try:
                if w.isVisible():
                    w.reload()
            except RuntimeError:
                self.window_ = None


def attach(win, db, user_fn) -> SopButton | None:
    """Puts „Procedure” on the window's toolbar (once) and in its „Pomoć ▾” menu when it has one."""
    old = getattr(win, "sop_button", None)
    if isinstance(old, SopButton):
        return old
    tb = _toolbar(win)
    if tb is None:
        return None
    btn = SopButton(win, db, user_fn, tb)
    btn.action = tb.addWidget(btn)
    help_btn = getattr(win, "help_button", None)
    if help_btn is not None and hasattr(help_btn, "add_action"):
        try:
            btn.help_action = help_btn.add_action(S.MENU_TEXT, btn.open_window, before_reports=True)
        except (TypeError, RuntimeError):
            btn.help_action = None
    win.sop_button = btn
    btn.refresh()
    return btn


def _buttons() -> list[SopButton]:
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
    if live.SOP in areas:
        refresh_all()


def outstanding_box(btn: SopButton) -> OutstandingBox | None:
    """The box after the sign-in, when anything is still to be signed; None otherwise."""
    try:
        if not btn.win.isVisible():
            return None
        rows = S.outstanding(btn.db.conn, btn.user_fn())
    except (RuntimeError, *storage.Errors):     # the window is gone already, or the share is slow
        return None
    if not rows:
        return None
    box = OutstandingBox(rows, btn.open_window, btn.win)
    box.setAttribute(Qt.WA_DeleteOnClose)
    box.show()
    return box


def install(win, db, user=None, box: bool = True) -> SopButton | None:
    """Once, for the window the program opens (main.py): the button, the live counter and the box of procedures
    still to be signed shortly after the window shows."""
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
        QTimer.singleShot(1200, btn, lambda: outstanding_box(btn))   # DW1: never after the button is gone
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
