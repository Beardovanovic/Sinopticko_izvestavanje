"""Spoljašnji materijal: the reception of FFPE material from other institutions (sinoptik/external.py).

One screen, one case at a time, top to bottom: the protocol number (typed by hand), then the kind of request, then
the slide and cassette numbers as the sending laboratory marked them (on this workplace typing one fills the other,
while „Isto za pločicu i kalup” is ticked) with how many slides and blocks came, the sender, and „Predato
Histolabu”. Each step opens only when the one before it is filled in. After the hand-over the screen clears for the
next case; below it is the list of what was received today.

On the Spoljašnji materijal PC (workplace.EXTERNAL) this window is the whole program of the technician (standalone):
it locks after AUTO_LOCK_MINUTES without activity like the laboratory board, and „Prijava” hands it to the next
technician under his own name. Elsewhere it opens from the laboratory board („Spoljašnji materijal…”).
"""
from __future__ import annotations

from datetime import datetime
from html import escape as esc

from PySide6.QtCore import QEvent, QObject, QStringListModel, Qt, QTimer
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QCompleter,
                               QDialog, QDialogButtonBox, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPushButton,
                               QRadioButton, QSizePolicy, QSpinBox, QTableWidget, QTableWidgetItem, QToolBar,
                               QToolButton, QVBoxLayout, QWidget)

from .. import __version__
from .. import external as X
from .. import storage
from ..auth import AUTO_LOCK_MINUTES, AuthError, User, ui_visible
from . import hitno as hitno_ui
from . import appfilter
from . import theme
from .auth_dialogs import ChangePasswordDialog, LoginDialog
from . import dbguard

LOCKED = "Prijem je zaključan posle neaktivnosti. Za rad se prijavite."
DB_AWAY = "Baza trenutno nije dostupna, pa ništa nije sačuvano. Pokušajte ponovo za nekoliko trenutaka."
TODAY_COLUMNS = ("Vreme", "Broj", "Vrsta", "Ustanova", "Primljeno", "Oznake", "Predao", "Hitno")
HITNO_COLUMN = 7      # Hitno part B: shown first; the mark of the Histolab card (external.of_day)


class _Activity(QObject):
    """Time of the last key or mouse press anywhere in the program (for the lock)."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.KeyPress, QEvent.MouseButtonPress, QEvent.Wheel):
            self.window.last_activity = datetime.now()
        return False


class ExternalWindow(QMainWindow):
    def __init__(self, db, user: User | None, standalone: bool = True, parent=None, backups=None):
        super().__init__(parent)
        self.db, self.user, self.standalone, self.backups = db, user, standalone, backups
        self.locked = False
        self.last_activity = datetime.now()
        self._mirroring = False
        self._number_ok = False
        self._warning = ""
        self._senders: list[dict] = []
        self.resize(1180, 820)
        self._build()
        self._check_timer = QTimer(self, singleShot=True, interval=300)
        self._check_timer.timeout.connect(self._check_number)
        self._set_user(user)
        if standalone:                       # this PC counts as running (workplace.seen) and follows the board
            from . import live as live_ui
            self._live = live_ui.shared(db)
            self._live.set_user(user)
            self._live.changed.connect(self._live_changed)
        if standalone and user is not None:
            self._activity = _Activity(self)
            appfilter.install(self._activity, appfilter.ACTIVITY)   # one filter for the program (finding 5)
            self._idle = QTimer(self, interval=30_000)
            self._idle.timeout.connect(self._check_idle)
            self._idle.start()

    # ------------------------------------------------------------------ UI
    def _build(self):
        self.setWindowTitle("BRPIS – Spoljašnji materijal")
        tb = QToolBar("Spoljašnji materijal")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.addToolBar(tb)
        title = QLabel("<b>Spoljašnji materijal</b> – prijem iz drugih ustanova")
        title.setContentsMargins(6, 0, 12, 0)
        tb.addWidget(title)
        self.a_senders = tb.addAction("Ustanove…", self.show_senders)
        self.a_senders.setToolTip("Spisak laboratorija, bolnica i klinika koje šalju materijal (administrator)")
        self.a_refresh = tb.addAction("Osveži", self.reload_today)
        from . import nonconformance as nc_ui         # L5: „Neusaglašenost…” for the material being received
        nc_ui.install_external(self, tb)
        self.a_refresh.setShortcut(QKeySequence("F5"))
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)
        self.user_btn = QToolButton()
        self.user_btn.setPopupMode(QToolButton.InstantPopup)
        umenu = QMenu(self)
        umenu.addAction("Promeni korisnika…", self.sign_in)
        umenu.addAction("Promeni lozinku…", self.change_password)
        umenu.addAction("Zaključaj (Ctrl+L)", self.lock, QKeySequence("Ctrl+L"))
        theme.add_menu(umenu, lambda: self.user)
        umenu.addSeparator()
        umenu.addAction(f"BRPIS {__version__} – Patološki informacioni sistem").setEnabled(False)
        self.user_btn.setMenu(umenu)
        self.a_user = tb.addWidget(self.user_btn)

        central = QWidget()
        outer = QVBoxLayout(central)
        outer.setContentsMargins(8, 6, 8, 6)
        self.banner = QLabel(LOCKED)
        self.banner.setObjectName("banner")
        self.banner.setProperty("warn", True)
        self.banner.setWordWrap(True)
        self.signin_btn = QPushButton("Prijava")
        self.signin_btn.clicked.connect(self.sign_in)
        brow = QHBoxLayout()
        brow.setContentsMargins(0, 0, 0, 0)
        brow.addWidget(self.banner, 1)
        brow.addWidget(self.signin_btn)
        self.banner_box = QWidget()
        self.banner_box.setLayout(brow)
        self.banner_box.hide()
        outer.addWidget(self.banner_box)

        self.form = QWidget()
        grid = QGridLayout(self.form)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)

        # 1. the protocol number
        g1 = QGroupBox("1. Broj protokola")
        f1 = QFormLayout(g1)
        self.number = QLineEdit(placeholderText="npr. 1234/26 ili 110-114/26")
        self.number.setObjectName("labNumber")
        self.number.setToolTip("Broj protokola koji dajete ovom materijalu (ručno). " + X.casenum.FORMAT_HINT)
        self.number.textChanged.connect(lambda _t: self._check_timer.start())
        f1.addRow("Broj protokola:", self.number)
        self.number_note = QLabel()
        self.number_note.setWordWrap(True)
        f1.addRow("", self.number_note)
        self.number_confirm = QCheckBox("Broj je dobar, nastavi")
        self.number_confirm.toggled.connect(self._update_steps)
        self.number_confirm.hide()
        f1.addRow("", self.number_confirm)
        grid.addWidget(g1, 0, 0)

        # 2. the kind of request
        self.g2 = QGroupBox("2. Vrsta")
        k = QHBoxLayout(self.g2)
        self.kind_group = QButtonGroup(self)
        self.kind_buttons: dict[str, QRadioButton] = {}
        for key, label in X.KINDS.items():
            b = QRadioButton(label)
            self.kind_group.addButton(b)
            self.kind_buttons[key] = b
            k.addWidget(b)
            b.toggled.connect(self._update_steps)
        k.addStretch(1)
        grid.addWidget(self.g2, 1, 0)

        # 3. slides and blocks
        self.g3 = QGroupBox("3. Pločice i kalupi (oznake ustanove koja šalje)")
        f3 = QFormLayout(self.g3)
        self.slide_marks = QLineEdit(placeholderText="broj pločice kako je označena")
        self.block_marks = QLineEdit(placeholderText="broj kalupa (kasetice) kako je označen")
        self.same = QCheckBox("Isto za pločicu i kalup (upis u jedno polje popunjava drugo)")
        self.same.setChecked(True)                  # the default of this workplace
        self.slide_marks.textEdited.connect(lambda t: self._mirror(self.block_marks, t))
        self.block_marks.textEdited.connect(lambda t: self._mirror(self.slide_marks, t))
        for w in (self.slide_marks, self.block_marks):
            w.textChanged.connect(self._update_steps)
        f3.addRow("Broj pločice:", self.slide_marks)
        f3.addRow("Broj kalupa:", self.block_marks)
        f3.addRow("", self.same)
        counts = QHBoxLayout()
        self.slides = QSpinBox(minimum=0, maximum=X.MAX_COUNT)
        self.blocks = QSpinBox(minimum=0, maximum=X.MAX_COUNT)
        for s in (self.slides, self.blocks):
            s.valueChanged.connect(self._update_steps)
        counts.addWidget(QLabel("pločica:"))
        counts.addWidget(self.slides)
        counts.addSpacing(16)
        counts.addWidget(QLabel("kalupa:"))
        counts.addWidget(self.blocks)
        counts.addStretch(1)
        f3.addRow("Primljeno:", counts)
        self.patient = QLineEdit(placeholderText="samo ako pacijent ima ID u našoj bolnici – bez imena")
        self.patient.setMaxLength(X.MAX_PATIENT_ID)
        f3.addRow("ID pacijenta:", self.patient)
        grid.addWidget(self.g3, 2, 0)

        # 4. the sender
        self.g4 = QGroupBox("4. Ustanova koja šalje")
        f4 = QVBoxLayout(self.g4)
        self.sender = QComboBox()
        self.sender.setEditable(True)
        self.sender.setInsertPolicy(QComboBox.NoInsert)
        self.sender.lineEdit().setPlaceholderText("počnite da kucate naziv ili mesto…")
        self._sender_model = QStringListModel(self)
        completer = QCompleter(self._sender_model, self)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        completer.setCompletionMode(QCompleter.PopupCompletion)
        self.sender.setCompleter(completer)
        self.sender.editTextChanged.connect(self._update_steps)
        f4.addWidget(self.sender)
        self.sender_note = QLabel("Ustanova koje nema na spisku se upiše – ostaje na spisku za sledeći put.")
        self.sender_note.setObjectName("hint")
        self.sender_note.setWordWrap(True)
        f4.addWidget(self.sender_note)
        grid.addWidget(self.g4, 3, 0)

        actions = QHBoxLayout()
        self.error = QLabel()
        self.error.setWordWrap(True)
        theme.set_tone(self.error, "alarm")
        actions.addWidget(self.error, 1)
        self.clear_btn = QPushButton("Očisti")
        self.clear_btn.clicked.connect(self.clear)
        actions.addWidget(self.clear_btn)
        self.hand_btn = QPushButton("Predato Histolabu")
        self.hand_btn.setObjectName("labSend")
        self.hand_btn.setToolTip("Upisuje prijem sa vašim imenom i vremenom; Histolab dobija karticu na tabli")
        self.hand_btn.clicked.connect(self.hand_over)
        actions.addWidget(self.hand_btn)
        grid.addLayout(actions, 4, 0)
        outer.addWidget(self.form)

        self.done_note = QLabel()
        self.done_note.setObjectName("banner")
        self.done_note.setWordWrap(True)
        self.done_note.hide()
        outer.addWidget(self.done_note)

        head = QLabel("Danas primljeno")
        head.setObjectName("subHeader")
        outer.addWidget(head)
        self.today = QTableWidget(0, len(TODAY_COLUMNS))
        self.today.setHorizontalHeaderLabels(TODAY_COLUMNS)
        self.today.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.today.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.today.verticalHeader().hide()
        hh = self.today.horizontalHeader()
        for i in range(len(TODAY_COLUMNS)):
            hh.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.Stretch)
        hh.moveSection(HITNO_COLUMN, 0)
        outer.addWidget(self.today, 1)
        self.today_empty = QLabel("Danas još nije primljen spoljašnji materijal.")
        self.today_empty.setObjectName("hint")
        outer.addWidget(self.today_empty)
        self.setCentralWidget(central)
        self._update_steps()

    # ------------------------------------------------------------------ user and lock
    @property
    def can_act(self) -> bool:
        from . import lockguard                      # LK2: held in place while the board's owner is locked
        return not self.locked and not lockguard.suspended(self)

    def _set_user(self, user: User | None):
        self.user = user
        if self.standalone and user is not None and theme.started():
            theme.apply_for(user)
        if user is not None:
            self.user_btn.setText(f"{user.display} · {user.level_label} ▾")
        self.a_user.setVisible(self.standalone and user is not None)
        self.a_senders.setVisible(ui_visible(user, "external_senders"))
        self.locked = False
        self.banner_box.hide()
        self.last_activity = datetime.now()
        self.reload_senders()
        self.reload_today()
        self._update_steps()

    def _check_idle(self):
        if not self.locked and (datetime.now() - self.last_activity).total_seconds() > AUTO_LOCK_MINUTES * 60:
            self.lock()

    def lock(self, reason: str = ""):
        """What was typed stays on the screen, but nothing can be handed over until someone signs in."""
        if self.locked or not self.standalone or self.user is None:
            return
        self.locked = True
        self.banner.setText(reason or LOCKED)
        self.banner_box.show()
        self._update_steps()

    def sign_in(self):
        d = LoginDialog(self.db.users, self, "Spoljašnji materijal – prijava")
        if not d.exec():
            return
        user = d.user
        if user.must_change:
            if not ChangePasswordDialog(self.db.users, user, self, forced=True).exec():
                return
            user = self.db.users.by_id(user.id)
        from .. import workplace
        why = workplace.refusal(user)
        if why:
            QMessageBox.information(self, "Spoljašnji materijal", why)
            return
        if not user.can("external"):
            QMessageBox.information(self, "Spoljašnji materijal",
                                    "Prijem spoljašnjeg materijala radi laboratorijski tehničar (ili administrator).")
            return
        if self.user is not None and user.id != self.user.id:
            self.clear()                            # the next technician starts from an empty screen
        self._set_user(user)
        if self.standalone and getattr(self, "_live", None) is not None:
            self._live.set_user(user)

    def change_password(self):
        if self.user is not None and self.can_act and ChangePasswordDialog(self.db.users, self.user, self).exec():
            self.statusBar().showMessage("Lozinka je promenjena.", 4000)

    def _live_changed(self, areas):
        from .. import live
        if live.LAB in areas:
            self.reload_today()

    # ------------------------------------------------------------------ the steps
    def _mirror(self, other: QLineEdit, text: str):
        """While „Isto za pločicu i kalup” is ticked, the other field follows what is typed (still editable)."""
        if self.same.isChecked() and not self._mirroring:
            self._mirroring = True
            other.setText(text)
            self._mirroring = False

    def _check_number(self):
        text = self.number.text()
        self._warning = ""
        if not text.strip():
            self._number_ok = False
            self.number_note.setText("Upišite broj protokola – ostala polja se otvaraju posle njega.")
            theme.set_tone(self.number_note, "muted")
        else:
            try:
                k, error, warning = X.check_number(self.db.conn, text)
            except storage.Errors:
                k, error, warning = None, DB_AWAY, ""
            self._number_ok = k is not None
            self._warning = warning
            if k is None:
                self.number_note.setText(error)
                theme.set_tone(self.number_note, "alarm")
            elif warning:
                self.number_note.setText(warning)
                theme.set_tone(self.number_note, "warn")
            else:
                self.number_note.setText(f"Broj {k.text()} je slobodan.")
                theme.set_tone(self.number_note, "ok")
        self.number_confirm.setVisible(bool(self._warning))
        if not self._warning:
            self.number_confirm.blockSignals(True)
            self.number_confirm.setChecked(False)
            self.number_confirm.blockSignals(False)
        self._update_steps()

    def kind(self) -> str:
        for key, b in self.kind_buttons.items():
            if b.isChecked():
                return key
        return ""

    def _number_passed(self) -> bool:
        return self._number_ok and (not self._warning or self.number_confirm.isChecked())

    def _update_steps(self, *_):
        """Each step opens only when the one before it is filled in; the button only when everything is."""
        act = self.can_act
        self.number.setEnabled(act)
        self.number_confirm.setEnabled(act)
        step2 = act and self._number_passed()
        self.g2.setEnabled(step2)
        step3 = step2 and bool(self.kind())
        self.g3.setEnabled(step3)
        self.g4.setEnabled(step3)
        ready = (step3 and (self.slides.value() or self.blocks.value())
                 and bool(self.slide_marks.text().strip() or self.block_marks.text().strip())
                 and bool(self.sender.currentText().strip()))
        self.hand_btn.setEnabled(bool(ready))
        self.clear_btn.setEnabled(act)
        if step3:
            missing = []
            if not (self.slide_marks.text().strip() or self.block_marks.text().strip()):
                missing.append("broj pločice ili kalupa")
            if not (self.slides.value() or self.blocks.value()):
                missing.append("koliko je primljeno")
            if not self.sender.currentText().strip():
                missing.append("ustanovu")
            self.hand_btn.setToolTip("Još nedostaje: " + ", ".join(missing) if missing else
                                     "Upisuje prijem sa vašim imenom i vremenom; Histolab dobija karticu na tabli")

    # ------------------------------------------------------------------ data
    def reload_senders(self):
        try:
            self._senders = X.senders(self.db.conn)
        except storage.Errors:
            return
        keep = self.sender.currentText()
        labels = [X.sender_label(s) for s in self._senders]
        self.sender.blockSignals(True)
        self.sender.clear()
        self.sender.addItems(labels)
        self.sender.setCurrentIndex(-1)
        self.sender.setEditText(keep)
        self.sender.blockSignals(False)
        self._sender_model.setStringList(labels)

    def _sender_name(self) -> str:
        """The sender's official name for the label the drop-down showed (a typed name as it is)."""
        text = " ".join(self.sender.currentText().split())
        for s in self._senders:
            if X.sender_label(s).casefold() == text.casefold():
                return s["name"]
        return text

    def reload_today(self):
        try:
            rows = X.of_day(self.db.conn)
        except dbguard.errors():                 # EXT1: said, not hidden – the list stays as it was
            self.statusBar().showMessage(dbguard.AWAY_LINE, 15_000)
            return
        self.today.setRowCount(len(rows))
        for i, r in enumerate(rows):
            cells = ((r.get("handed_at") or "")[11:16], r["case_number"], X.KINDS.get(r["kind"], r["kind"]),
                     r["sender"], X.received_text(r), X.marks_text(r), r.get("handed_name") or r.get("handed_by") or "")
            for c, v in enumerate(cells):
                self.today.setItem(i, c, QTableWidgetItem(v))
            mark = QTableWidgetItem()
            hitno_ui.mark_item(mark, r.get(X.URGENT))
            self.today.setItem(i, HITNO_COLUMN, mark)
        self.today.setVisible(bool(rows))
        self.today_empty.setVisible(not rows)

    def clear(self):
        """An empty screen for the next case."""
        for w in (self.number, self.slide_marks, self.block_marks, self.patient):
            w.clear()
        self.kind_group.setExclusive(False)
        for b in self.kind_buttons.values():
            b.setChecked(False)
        self.kind_group.setExclusive(True)
        self.slides.setValue(0)
        self.blocks.setValue(0)
        self.same.setChecked(True)
        self.sender.setCurrentIndex(-1)
        self.sender.setEditText("")
        self.error.clear()
        self._check_number()
        self.number.setFocus()

    def hand_over(self):
        if not self.can_act or not self.hand_btn.isEnabled():
            return
        self.error.clear()
        try:
            r = X.hand_over(self.db.conn, self.user, number=self.number.text(), kind=self.kind(),
                            sender=self._sender_name(), slide_marks=self.slide_marks.text(),
                            block_marks=self.block_marks.text(), slides=self.slides.value(),
                            blocks=self.blocks.value(), patient_id=self.patient.text(),
                            existing_case_ok=self.number_confirm.isChecked())
        except (X.ExternalError, AuthError) as e:
            self.error.setText(str(e))
            return
        except storage.Errors:
            self.error.setText(DB_AWAY)
            return
        self.done_note.setText(f"Predato Histolabu: <b>{esc(r['case_number'])}</b> · "
                               f"{esc(X.KINDS[r['kind']])} · {esc(r['sender'])} · {esc(X.received_text(r))}. "
                               "Može sledeći slučaj.")
        self.done_note.show()
        self.reload_senders()                      # a typed sender is on the list now
        self.reload_today()
        self.clear()

    # ------------------------------------------------------------------ the Administrator's list
    def show_senders(self):
        if not self.can_act or not ui_visible(self.user, "external_senders"):
            return
        SendersDialog(self.db, self.user, self).exec()
        self.reload_senders()

    def closeEvent(self, e):
        if getattr(self, "_activity", None) is not None:
            QApplication.instance().removeEventFilter(self._activity)
        b = self.backups                             # the whole program here: the copy on exit, as the board does
        if self.standalone and b is not None and b.active and b.folder and b.needed():
            try:
                b.run("auto")
            except Exception:  # noqa: BLE001 - the copy is retried at the next exit; closing must not fail
                pass
        e.accept()


class SendersDialog(QDialog):
    """Administrator: the list of senders – add, correct, take off the list (nothing is deleted)."""

    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db, self.user = db, user
        self.setWindowTitle("Ustanove koje šalju materijal")
        self.resize(960, 620)
        lay = QVBoxLayout(self)
        src = X.sources()
        info = QLabel("Početni spisak je preuzet iz zvaničnih registara zdravstvenih ustanova AP Vojvodine"
                      + (": " + "; ".join(f"{esc(s.get('naziv', ''))} ({esc(s.get('datum', ''))})" for s in src)
                         if src else "") + ". Ustanove upisane na prijemu se dodaju same.")
        info.setWordWrap(True)
        info.setObjectName("hint")
        lay.addWidget(info)
        self.show_off = QCheckBox("Prikaži i isključene")
        self.show_off.toggled.connect(self.refresh)
        lay.addWidget(self.show_off)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(("Naziv", "Kratko", "Mesto", "Izvor", "Na spisku"))
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().hide()
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        for i in range(1, 5):
            hh.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._selection)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.b_add = QPushButton("Dodaj…")
        self.b_add.clicked.connect(self.add)
        self.b_edit = QPushButton("Izmeni…")
        self.b_edit.clicked.connect(self.edit)
        self.b_toggle = QPushButton("Isključi")
        self.b_toggle.clicked.connect(self.toggle)
        self.b_seed = QPushButton("Dopuni sa početnog spiska")
        self.b_seed.setToolTip("Dodaje ustanove sa početnog spiska kojih nema; isključene ostaju isključene")
        self.b_seed.clicked.connect(self.seed)
        for b in (self.b_add, self.b_edit, self.b_toggle, self.b_seed):
            row.addWidget(b)
        row.addStretch(1)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.reject)
        row.addWidget(close)
        lay.addLayout(row)
        self.rows: list[dict] = []
        self.refresh()

    @dbguard.guard()
    def refresh(self, *_):
        self.rows = [s for s in X.senders(self.db.conn, active_only=False) if self.show_off.isChecked() or s["active"]]
        self.table.setRowCount(len(self.rows))
        for i, s in enumerate(self.rows):
            src = {X.TYPED_SOURCE: "upisano na prijemu", X.ADDED_SOURCE: "administrator"}.get(s.get("source") or "",
                                                                                              s.get("source") or "")
            for c, v in enumerate((s["name"], s.get("short") or "", s.get("place") or "", src,
                                   "da" if s["active"] else "isključena")):
                item = QTableWidgetItem(v)
                if not s["active"]:
                    theme.set_item_tone(item, "inactive")
                self.table.setItem(i, c, item)
        self._selection()

    def _selected(self) -> dict | None:
        i = self.table.currentRow()
        return self.rows[i] if 0 <= i < len(self.rows) and self.table.selectedItems() else None

    def _selection(self):
        s = self._selected()
        self.b_edit.setEnabled(s is not None)
        self.b_toggle.setEnabled(s is not None)
        self.b_toggle.setText("Vrati na spisak" if s is not None and not s["active"] else "Isključi")

    def _form(self, s: dict | None) -> dict | None:
        d = QDialog(self)
        d.setWindowTitle("Izmena ustanove" if s else "Nova ustanova")
        f = QFormLayout(d)
        name = QLineEdit(s["name"] if s else "")
        name.setMinimumWidth(480)
        short = QLineEdit((s or {}).get("short") or "")
        place = QLineEdit((s or {}).get("place") or "")
        f.addRow("Naziv:", name)
        f.addRow("Kratko:", short)
        f.addRow("Mesto:", place)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Sačuvaj")
        bb.button(QDialogButtonBox.Cancel).setText("Otkaži")
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        f.addRow(bb)
        if not d.exec():
            return None
        return {"name": name.text(), "short": short.text(), "place": place.text()}

    def _do(self, fn, *args, **kw) -> bool:
        try:
            fn(*args, **kw)
        except (X.ExternalError, AuthError) as e:
            QMessageBox.warning(self, "Ustanove", str(e))
            return False
        except storage.Errors:
            QMessageBox.warning(self, "Ustanove", DB_AWAY)
            return False
        self.refresh()
        return True

    def add(self):
        v = self._form(None)
        if v:
            if self.user is not None and not self.user.can("manage"):
                return
            self._do(X.add_sender, self.db.conn, v["name"], self.user, place=v["place"], short=v["short"])

    def edit(self):
        s = self._selected()
        v = self._form(s) if s else None
        if v:
            self._do(X.edit_sender, self.db.conn, s["id"], self.user, **v)

    def toggle(self):
        s = self._selected()
        if s:
            self._do(X.set_sender_active, self.db.conn, s["id"], not s["active"], self.user)

    def seed(self):
        try:
            n = X.seed_senders(self.db.conn, force=True)
        except storage.Errors:
            QMessageBox.warning(self, "Ustanove", DB_AWAY)
            return
        self.refresh()
        QMessageBox.information(self, "Ustanove", f"Dodato sa početnog spiska: {n}.")
