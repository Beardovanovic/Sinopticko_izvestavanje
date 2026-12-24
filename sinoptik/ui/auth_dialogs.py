"""Sign-in, password, lock, user management and backup dialogs."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMessageBox,
                               QProgressBar, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from ..auth import LAB_ROLE, MIN_PASSWORD, ROLES, USER_LABS, AuthError, User, Users, windows_account
from . import theme


def _pw() -> QLineEdit:
    e = QLineEdit()
    e.setEchoMode(QLineEdit.Password)
    return e


def _error(label: QLabel, text: str) -> None:
    label.setText(text)
    theme.set_tone(label, "alarm")
    label.show()


class FirstAdminDialog(QDialog):
    """First start: there are no users yet, so the first account is an administrator."""
    def __init__(self, users: Users, parent=None):
        super().__init__(parent)
        self.users, self.user = users, None
        self.setWindowTitle("BRPIS – prvi administrator")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Nema korisnika. Napravite nalog administratora (može da dodaje korisnike, "
                             "vraća rezervne kopije i briše slučajeve)."))
        f = QFormLayout()
        self.username, self.full, self.title = QLineEdit(), QLineEdit(), QLineEdit("dr")
        self.win = QLineEdit(windows_account())
        self.p1, self.p2 = _pw(), _pw()
        f.addRow("Korisničko ime:", self.username)
        f.addRow("Ime i prezime:", self.full)
        f.addRow("Titula:", self.title)
        f.addRow("Windows nalog:", self.win)
        f.addRow(f"Lozinka (min. {MIN_PASSWORD}):", self.p1)
        f.addRow("Ponovite lozinku:", self.p2)
        lay.addLayout(f)
        self.err = QLabel()
        self.err.hide()
        lay.addWidget(self.err)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _ok(self):
        if self.p1.text() != self.p2.text():
            return _error(self.err, "Lozinke se ne poklapaju.")
        try:
            self.user = self.users.create(self.username.text(), self.full.text(), "admin", self.p1.text(),
                                          title=self.title.text(), windows_account=self.win.text(), must_change=False)
        except AuthError as e:
            return _error(self.err, str(e))
        self.accept()


LOCK_CLOSE_REFUSED = ("Program nije zatvoren: otvoren nalaz ima izmene koje nisu mogle da se sačuvaju. "
                      "Izmene su sačuvane na ekranu; program se otključava lozinkom korisnika.")


class LoginDialog(QDialog):
    def __init__(self, users: Users, parent=None, title="Prijava", locked_user: User | None = None, note: str = ""):
        super().__init__(parent)
        self.users, self.user = users, None
        self.setWindowTitle(f"BRPIS – {title}")
        lay = QVBoxLayout(self)
        if locked_user:
            lay.addWidget(QLabel(f"Program je zaključan posle neaktivnosti.\nKorisnik: <b>{locked_user.display}</b>"))
        if note:                                    # LOCK1: why the lock screen came back after „Zatvori program”
            n = QLabel(note)
            n.setWordWrap(True)
            theme.set_tone(n, "warn")
            lay.addWidget(n)
        f = QFormLayout()
        self.username = QLineEdit(locked_user.username if locked_user else "")
        self.username.setReadOnly(locked_user is not None)
        self.password = _pw()
        f.addRow("Korisničko ime:", self.username)
        f.addRow("Lozinka:", self.password)
        lay.addLayout(f)
        self.err = QLabel()
        self.err.hide()
        lay.addWidget(self.err)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Prijavi se" if not locked_user else "Otključaj")
        bb.button(QDialogButtonBox.Cancel).setText("Zatvori program" if locked_user else "Odustani")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        (self.password if locked_user else self.username).setFocus()

    def _ok(self):
        try:
            self.user = self.users.authenticate(self.username.text(), self.password.text())
        except AuthError as e:
            self.password.clear()
            return _error(self.err, str(e))
        self.accept()


class ChangePasswordDialog(QDialog):
    def __init__(self, users: Users, user: User, parent=None, forced=False):
        super().__init__(parent)
        self.users, self.user = users, user
        self.setWindowTitle("Promena lozinke")
        lay = QVBoxLayout(self)
        if forced:
            lay.addWidget(QLabel("Pri prvoj prijavi (ili posle resetovanja) potrebno je da postavite svoju lozinku."))
        f = QFormLayout()
        self.old, self.p1, self.p2 = _pw(), _pw(), _pw()
        f.addRow("Trenutna lozinka:", self.old)
        f.addRow(f"Nova lozinka (min. {MIN_PASSWORD}):", self.p1)
        f.addRow("Ponovite novu lozinku:", self.p2)
        lay.addLayout(f)
        self.err = QLabel()
        self.err.hide()
        lay.addWidget(self.err)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _ok(self):
        try:
            self.users.authenticate(self.user.username, self.old.text())
        except AuthError as e:
            return _error(self.err, str(e))
        if self.p1.text() != self.p2.text():
            return _error(self.err, "Nove lozinke se ne poklapaju.")
        if self.p1.text() == self.old.text():
            return _error(self.err, "Nova lozinka mora biti različita od trenutne.")
        try:
            self.users.set_password(self.user.id, self.p1.text())
        except AuthError as e:
            return _error(self.err, str(e))
        self.accept()


SIGN_TITLE = "Elektronski potpis"
ADMIN_CONFIRM_TITLE = "Potvrda lozinke"


def ask_password(parent, users: Users, user: User, purpose: str, title: str = ADMIN_CONFIRM_TITLE) -> bool:
    """The one way BRPIS asks a signed-in user's password again (PW1, fix group 6): the purpose and the user are
    shown, the password is checked, a wrong one is said and asked again, and once the account is locked the asking
    stops (False). An empty password is not tried at all (it is never a failed attempt): the box only asks again."""
    while True:
        pw, ok = QInputDialog.getText(parent, title,
                                      f"{purpose}\n\nKorisnik: {user.display}\nUnesite svoju BRPIS lozinku:",
                                      QLineEdit.Password)
        if not ok:
            return False
        if not pw:
            QMessageBox.information(parent, title, "Unesite lozinku.")
            continue
        try:
            users.authenticate(user.username, pw)
            return True
        except AuthError as e:
            QMessageBox.warning(parent, title, str(e))
            if "zaključan" in str(e):
                return False


def confirm_password(parent, users: Users, user: User, purpose: str) -> bool:
    """Signing: the BRPIS password is always asked, also after Windows sign-in (the box is titled for a signature)."""
    return ask_password(parent, users, user, purpose, SIGN_TITLE)


def confirm_admin(parent, users: Users, user: User | None, purpose: str) -> bool:
    """A sensitive action of the Administrator asks the BRPIS password again (code review of v0.152.1, SD1, C23;
    PW1 and SD2 of fix group 6): restoring a backup, importing a local database, user management (a new user, a
    password reset, a change of level or of the linked Windows account), publishing a program version to all PCs,
    connecting to another database, moving or encrypting the database, showing the key and printing its recovery
    code. Whoever sits at a PC signed in by Windows, or left open by the Administrator, cannot do these without the
    password. One title for all of them. user None (tests, single-user use without sign-in): allowed, as every
    other action."""
    if user is None:
        return True
    return ask_password(parent, users, user, purpose, ADMIN_CONFIRM_TITLE)


def sign_in(users: Users, db, parent=None, windows: bool = True) -> User | None:
    """Start-up: first administrator, then Windows sign-in (if allowed), else the sign-in dialog;
    a password that must be changed is changed before the program opens. windows=False: the sign-in dialog
    (v0.52: after the workplace of the PC refused the Windows account's level)."""
    if users.count() == 0:
        d = FirstAdminDialog(users, parent)
        return d.user if d.exec() else None
    if windows and db.setting("windows_signin", "1") == "1":
        u = users.windows_signin()
        if u:
            return u
    d = LoginDialog(users, parent)
    if not d.exec():
        return None
    user = d.user
    if user.must_change:
        c = ChangePasswordDialog(users, user, parent, forced=True)
        if not c.exec():
            return None
        user = users.by_id(user.id)
    return user


class UserEditDialog(QDialog):
    def __init__(self, users: Users, user: User | None = None, parent=None, actor: User | None = None):
        super().__init__(parent)
        self.users, self.user = users, user
        self.actor = actor                    # the Administrator who edits: his password for a sensitive change
        self.setWindowTitle("Novi korisnik" if user is None else f"Korisnik: {user.username}")
        lay = QVBoxLayout(self)
        f = QFormLayout()
        self.username = QLineEdit(user.username if user else "")
        self.username.setReadOnly(user is not None)
        self.full = QLineEdit(user.full_name if user else "")
        self.title = QLineEdit(user.title if user else "dr")
        self.role = QComboBox()
        for k, v in ROLES.items():
            self.role.addItem(v, k)
        if user is not None and user.role not in ROLES:      # a level that is no longer offered stays until changed
            self.role.addItem(user.role_label, user.role)
        self.role.setCurrentIndex(self.role.findData(user.role if user else "pathologist"))
        self.lab = QComboBox()                               # the laboratory of a laboratory technician
        for k, v in USER_LABS.items():
            self.lab.addItem(v, k)
        self.lab.setCurrentIndex(max(0, self.lab.findData(user.lab if user else "")))
        self.lab_label = QLabel("Laboratorija:")
        self.lab_hint = QLabel("Tehničar posle prijave dobija tablu svoje laboratorije umesto prozora sa nalazima.")
        self.lab_hint.setObjectName("hint")
        self.lab_hint.setWordWrap(True)
        self.win = QLineEdit(user.windows_account if user else "")
        self.active = QCheckBox("Aktivan")
        self.active.setChecked(user.active if user else True)
        f.addRow("Korisničko ime:", self.username)
        f.addRow("Ime i prezime:", self.full)
        f.addRow("Titula:", self.title)
        f.addRow("Nivo naloga:", self.role)
        f.addRow(self.lab_label, self.lab)
        f.addRow("", self.lab_hint)
        f.addRow("Windows nalog:", self.win)
        f.addRow("", self.active)
        if user is None:
            self.p1 = _pw()
            f.addRow(f"Početna lozinka (min. {MIN_PASSWORD}):", self.p1)
        lay.addLayout(f)
        if user is None:
            lay.addWidget(QLabel("Korisnik mora da promeni početnu lozinku pri prvoj prijavi."))
        self.err = QLabel()
        self.err.hide()
        lay.addWidget(self.err)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.role.currentIndexChanged.connect(self._role_changed)
        self._role_changed(initial=True)

    def _role_changed(self, *_, initial: bool = False):
        """The laboratory is asked only for a laboratory technician – who is not „dr” by default either."""
        tech = self.role.currentData() == LAB_ROLE
        for w in (self.lab_label, self.lab, self.lab_hint):
            w.setVisible(tech)
        if not initial and self.title.text().strip() in ("", "dr"):
            self.title.setText("" if tech else "dr")
        self.adjustSize()

    def _sensitive(self) -> str | None:
        """What of this change asks the Administrator's password again (SD1): a new account, a change of level or
        laboratory, or of the Windows account that signs in without a password."""
        if self.user is None:
            return "Novi korisnički nalog."
        lab = self.lab.currentData() if self.role.currentData() == LAB_ROLE else ""
        if self.role.currentData() != self.user.role or (lab or "") != (self.user.lab or ""):
            return f"Promena nivoa naloga korisnika {self.user.display}."
        if (self.win.text().strip() or "").casefold() != (self.user.windows_account or "").casefold():
            return f"Promena Windows naloga korisnika {self.user.display} (prijava bez lozinke)."
        return None

    def _ok(self):
        lab = self.lab.currentData() if self.role.currentData() == LAB_ROLE else None
        why = self._sensitive()
        if why and not confirm_admin(self, self.users, self.actor, why):
            return
        try:
            if self.user is None:
                self.users.create(self.username.text(), self.full.text(), self.role.currentData(), self.p1.text(),
                                  title=self.title.text(), windows_account=self.win.text(), must_change=True, lab=lab)
            else:
                self.users.update(self.user.id, full_name=self.full.text().strip(), title=self.title.text().strip(),
                                  role=self.role.currentData(), windows_account=self.win.text().strip() or None,
                                  active=int(self.active.isChecked()), lab=lab)
        except AuthError as e:
            return _error(self.err, str(e))
        self.accept()


class UsersDialog(QDialog):
    def __init__(self, users: Users, db, parent=None, actor: User | None = None):
        super().__init__(parent)
        self.users, self.db = users, db
        self.actor = actor                    # the Administrator: his password for new users, resets, levels
        self.setWindowTitle("Korisnici")
        self.resize(820, 420)
        lay = QVBoxLayout(self)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Korisničko ime", "Ime i prezime", "Nivo naloga", "Windows nalog", "Aktivan",
                                              "Mora da promeni lozinku"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.doubleClicked.connect(self.edit)
        lay.addWidget(self.table)
        self.win_signin = QCheckBox("Dozvoli prijavu Windows nalogom (lozinka se i dalje traži za potpis)")
        self.win_signin.setChecked(db.setting("windows_signin", "1") == "1")
        self.win_signin.toggled.connect(self._win_signin)
        lay.addWidget(self.win_signin)
        row = QHBoxLayout()
        for text, slot in (("Novi korisnik", self.add), ("Izmeni", self.edit), ("Resetuj lozinku", self.reset)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch()
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self.refresh()

    def _win_signin(self, on: bool):
        """Turning on the sign-in without a password asks the Administrator's password (SD1); off never does."""
        if on and not confirm_admin(self, self.users, self.actor, "Uključivanje prijave Windows nalogom (bez lozinke)."):
            self.win_signin.blockSignals(True)
            self.win_signin.setChecked(False)
            self.win_signin.blockSignals(False)
            return
        self.db.set_setting("windows_signin", "1" if on else "0")

    def refresh(self):
        self._rows = self.users.all()
        self.table.setRowCount(len(self._rows))
        for i, u in enumerate(self._rows):
            for j, v in enumerate((u.username, u.display, u.level_label, u.windows_account,
                                   "da" if u.active else "ne", "da" if u.must_change else "ne")):
                self.table.setItem(i, j, QTableWidgetItem(v))

    def _selected(self) -> User | None:
        r = self.table.currentRow()
        return self._rows[r] if 0 <= r < len(self._rows) else None

    def add(self):
        if UserEditDialog(self.users, None, self, actor=self.actor).exec():
            self.refresh()

    def edit(self, *_):
        u = self._selected()
        if u and UserEditDialog(self.users, u, self, actor=self.actor).exec():
            self.refresh()

    def reset(self):
        u = self._selected()
        if not u:
            return
        pw, ok = QInputDialog.getText(self, "Resetovanje lozinke",
                                      f"Nova privremena lozinka za {u.display} (min. {MIN_PASSWORD} znakova).\n"
                                      "Korisnik će morati da je promeni pri sledećoj prijavi:", QLineEdit.Password)
        if not ok:
            return
        if not confirm_admin(self, self.users, self.actor, f"Resetovanje lozinke korisnika {u.display}."):
            return
        try:
            self.users.set_password(u.id, pw, must_change=True)
        except AuthError as e:
            QMessageBox.warning(self, "Resetovanje lozinke", str(e))
            return
        self.refresh()


class BackupDialog(QDialog):
    def __init__(self, manager, user: User, parent=None):
        super().__init__(parent)
        self.bm, self.user = manager, user
        self.restored = False
        self.setWindowTitle("Rezervne kopije")
        self.resize(720, 420)
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        self.folder = QLabel()
        row.addWidget(self.folder, 1)
        if user.can("manage"):
            b = QPushButton("Promeni folder…")
            b.clicked.connect(self.choose)
            row.addWidget(b)
        lay.addLayout(row)
        row = QHBoxLayout()                              # server step G5: the second folder (another PC)
        self.mirror = QLabel()
        self.mirror.setWordWrap(True)
        row.addWidget(self.mirror, 1)
        if user.can("manage"):
            b = QPushButton("Drugi folder…")
            b.clicked.connect(self.choose_mirror)
            row.addWidget(b)
        lay.addLayout(row)
        self.state = QLabel()
        self.state.setWordWrap(True)
        lay.addWidget(self.state)
        from ..backup import not_in_backup
        self.not_in = QLabel(not_in_backup(manager.db))              # group 7, R4: said plainly, with the folders
        self.not_in.setWordWrap(True)
        self.not_in.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.not_in)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Datum i vreme", "Broj slučajeva", "Veličina"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        lay.addWidget(self.table, 1)
        prog = QHBoxLayout()                             # group 7: "Napravi kopiju sada" in the background
        self.progress_text = QLabel()
        self.progress_text.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        prog.addWidget(self.progress_text, 1)
        prog.addWidget(self.progress)
        self.progress_text.hide()
        self.progress.hide()
        lay.addLayout(prog)
        row = QHBoxLayout()
        self.now = now = QPushButton("Napravi kopiju sada")
        now.clicked.connect(self.backup_now)
        row.addWidget(now)
        self._busy_buttons = [now]
        if user.can("manage"):
            r = QPushButton("Vrati izabranu kopiju…")
            r.clicked.connect(self.restore)
            row.addWidget(r)
            self._busy_buttons.append(r)
            r = QPushButton("Vrati iz datoteke…")                  # server step G6: any zip, recovery code
            r.clicked.connect(self.restore_file)
            row.addWidget(r)
            self._busy_buttons.append(r)
            r = QPushButton("Izvezi čitljive izveštaje…")           # G2: plain text only as the Admin's own act
            r.clicked.connect(self.export_plain)
            row.addWidget(r)
        row.addStretch()
        close = QPushButton("Zatvori")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self.refresh()

    def refresh(self):
        f = self.bm.folder
        self.folder.setText(f"Folder: {f}" if f else "Folder: <i>nije podešen</i>")
        m, problem = self.bm.mirror_folder, self.bm.mirror_problem()
        self.mirror.setText(f"Drugi folder: {m}" + (f" – poslednje kopiranje nije uspelo: {problem.partition('|')[2]}"
                                                     if problem else "") if m else
                            "Drugi folder: <i>nije podešen</i> (preporuka: deljeni folder na drugom računaru)")
        theme.set_tone(self.mirror, "alarm" if problem else None)
        level, text = self.bm.status()
        self.state.setText(text)
        theme.set_tone(self.state, level)
        self._items = self.bm.list()
        self.table.setRowCount(len(self._items))
        for i, b in enumerate(self._items):
            for j, v in enumerate((f"{b['at']:%d.%m.%Y. %H:%M}", "" if b["cases"] is None else str(b["cases"]),
                                   f"{b['size'] / 1024:.0f} KB")):
                self.table.setItem(i, j, QTableWidgetItem(v))

    def choose(self):
        from ..backup import BackupError
        path = QFileDialog.getExistingDirectory(self, "Folder za rezervne kopije (drugi disk)",
                                                str(self.bm.folder or ""))
        if not path:
            return
        try:
            self.bm.set_folder(path)
        except BackupError as e:
            QMessageBox.warning(self, "Rezervne kopije", str(e))
        self.refresh()

    def choose_mirror(self):
        from ..backup import BackupError
        path = QFileDialog.getExistingDirectory(self, "Drugi folder za kopije (npr. deljeni folder na drugom "
                                                      "računaru); Otkaži = bez drugog foldera",
                                                str(self.bm.mirror_folder or ""))
        if not path and self.bm.mirror_folder and QMessageBox.question(
                self, "Rezervne kopije", "Ukloniti drugi folder za kopije?") == QMessageBox.Yes:
            self.bm.set_mirror(None)
        elif path:
            try:
                self.bm.set_mirror(path)
            except BackupError as e:
                QMessageBox.warning(self, "Rezervne kopije", str(e))
        self.refresh()

    def restore_file(self):
        from .server_setup import restore_from_file
        if restore_from_file(self, self.bm, self.user) is not None:
            self.restored = True
        self.refresh()

    def export_plain(self):
        if QMessageBox.warning(
                self, "Čitljivi izveštaji",
                "Svi potpisani izveštaji, sa šiframa pacijenata, biće upisani kao NEŠIFROVAN tekst u folder koji "
                "izaberete. Taj folder čuvajte kao i bazu (pristup samo ovlašćenima) i obrišite ga kada više nije "
                "potreban.\n\nNastaviti?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        path = QFileDialog.getExistingDirectory(self, "Folder za čitljive izveštaje")
        if not path:
            return
        try:
            out = self.bm.export_reports_plain(path)
        except OSError as e:
            QMessageBox.warning(self, "Čitljivi izveštaji", str(e))
            return
        QMessageBox.information(self, "Čitljivi izveštaji", f"Izveštaji su upisani u {out}.")

    def backup_now(self):
        """Group 7 (F2): the stepped copy in the worker thread with a progress display – never a one-step copy that
        holds the database while colleagues work. If it gives up (colleagues kept saving) it says so plainly."""
        from .backup_worker import run_manual
        if not run_manual(self, BackupDialog._manual_done, BackupDialog._manual_step):
            QMessageBox.information(self, "Rezervne kopije", "Kopija se već pravi u pozadini – sačekajte da se završi.")
            return
        self._set_busy(True)
        self._manual_step("Kopiranje baze…", 0, 0)

    def _set_busy(self, busy: bool) -> None:
        for b in self._busy_buttons:
            b.setEnabled(not busy)
        self.progress.setVisible(busy)
        self.progress_text.setVisible(busy)

    def _manual_step(self, text: str, done: int, total: int) -> None:
        self.progress_text.setText(text)
        if total > 0:
            self.progress.setRange(0, 100)
            self.progress.setValue(int(100 * done / total))
        else:
            self.progress.setRange(0, 0)                 # checking, packing: no measure, a moving bar

    def _manual_done(self, result) -> None:
        from ..backup import BackupBusy
        self._set_busy(False)
        self.refresh()
        win = self.parent()
        if win is not None and hasattr(win, "_update_backup_label"):
            win._update_backup_label()
        if isinstance(result, BackupBusy):
            QMessageBox.information(
                self, "Rezervne kopije",
                "Kopija sada nije napravljena: drugi računari su stalno čuvali promene, pa kopiranje nije moglo da se "
                "završi bez ometanja njihovog rada.\n\nPonovite „Napravi kopiju sada” kada manje ljudi radi (npr. "
                "posle radnog vremena). Noćna kopija u 02:00 se pravi kao i obično.")
        elif isinstance(result, Exception):
            QMessageBox.warning(self, "Rezervne kopije", str(result))
        else:
            QMessageBox.information(self, "Rezervne kopije",
                                    f"Kopija je napravljena i proverena ({result['cases']} slučajeva).")

    def reject(self):                                   # Esc / the window's X: the copy goes on in the background
        self._leave()
        super().reject()

    def accept(self):
        self._leave()
        super().accept()

    def _leave(self) -> None:
        if self.bm.busy and self.progress.isVisible():
            win = self.parent()
            if win is not None and hasattr(win, "statusBar"):
                win.statusBar().showMessage("Rezervna kopija se i dalje pravi u pozadini…", 8000)

    def restore(self):
        from ..backup import BackupError
        r = self.table.currentRow()
        if not (0 <= r < len(self._items)):
            return
        b = self._items[r]
        if QMessageBox.warning(self, "Vraćanje rezervne kopije",
                               f"Zameniti trenutnu bazu kopijom od {b['at']:%d.%m.%Y. %H:%M}?\n"
                               "Trenutna baza se prvo čuva kao posebna kopija.",
                               QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        if not confirm_admin(self, self.bm.db.users, self.user, "Vraćanje rezervne kopije menja celu bazu."):
            return
        try:
            n = self.bm.restore(b["file"])
        except BackupError as e:
            QMessageBox.warning(self, "Vraćanje rezervne kopije", str(e))
            return
        self.restored = True
        QMessageBox.information(self, "Vraćanje rezervne kopije", f"Vraćeno {n} slučajeva.")
        self.refresh()
