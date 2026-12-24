"""Database location, encryption key and first-run dialogs (v0.19)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QRadioButton, QVBoxLayout)

from .. import storage
from . import theme


def _mono(widget, size=13):
    f = QFont("Consolas")
    f.setStyleHint(QFont.Monospace)
    f.setPointSize(size)
    widget.setFont(f)


class RecoveryCodeDialog(QDialog):
    """Shows the key once as a recovery code; the administrator confirms by retyping the last group."""

    def __init__(self, code: str, parent=None, confirm: bool = True):
        super().__init__(parent)
        self.setWindowTitle("Kod za oporavak ključa")
        self.code = code
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(
            "<b>Ovo je ključ kojim je baza šifrovana.</b><br>Odštampajte ga ili prepišite i čuvajte zaključano "
            "(npr. u sefu, odvojeno od računara i diska sa rezervnim kopijama).<br>"
            "Potreban je za svaki novi računar koji se povezuje na bazu i za vraćanje rezervne kopije na drugom "
            f"računaru.<br><span style='color:{theme.hex('alarm')}'><b>Bez ovog koda šifrovana baza i njene kopije "
            "ne mogu da se otvore – niko ne može da ih povrati.</b></span>"))
        lbl = QLabel(code)
        lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lbl.setAlignment(Qt.AlignCenter)
        lbl.setWordWrap(True)
        _mono(lbl, 15)
        lbl.setObjectName("codeBox")                    # v0.55: theme.py, a box in the colours of the look
        lay.addWidget(lbl)
        row = QHBoxLayout()
        cp = QPushButton("Kopiraj")
        cp.clicked.connect(lambda: QGuiApplication.clipboard().setText(code))
        row.addWidget(cp)
        row.addStretch()
        lay.addLayout(row)
        self.confirm = None
        if confirm:
            self.confirm = QLineEdit(placeholderText="poslednja grupa od 4 znaka")
            _mono(self.confirm)
            form = QFormLayout()
            form.addRow("Potvrdite da ste kod zapisali – upišite poslednju grupu:", self.confirm)
            lay.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | (QDialogButtonBox.Cancel if confirm else QDialogButtonBox.NoButton))
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _ok(self):
        if self.confirm is not None and self.confirm.text().strip().upper() != self.code.split("-")[-1]:
            QMessageBox.warning(self, "Kod za oporavak", "Poslednja grupa ne odgovara – proverite zapisani kod.")
            return
        self.accept()

    def done(self, result):                         # noqa: D401 - Qt's name
        """SD1: the key never stays on the clipboard after the dialog, however it closes (OK, Cancel, ×)."""
        cb = QGuiApplication.clipboard()
        if cb.text() == self.code:
            cb.clear()
        super().done(result)


class KeyEntryDialog(QDialog):
    """Enter the recovery code on a PC that does not have the key yet."""

    def __init__(self, db_path: Path, parent=None, message: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Ključ baze")
        self.key: bytes | None = None
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel((f"<b>{message}</b><br>" if message else "")
                             + f"Baza <i>{db_path}</i> je šifrovana.<br>Upišite kod za oporavak ključa "
                             "(14 grupa po 4 znaka) – dobija ga administrator. Ključ se zatim čuva zaštićen "
                             "na ovom računaru i kod se više ne traži."))
        self.edit = QLineEdit(placeholderText="XXXX-XXXX-XXXX-…")
        _mono(self.edit)
        lay.addWidget(self.edit)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(560, 0)

    def _ok(self):
        try:
            self.key = storage.parse_recovery_code(self.edit.text())
        except storage.StorageError as e:
            QMessageBox.warning(self, "Ključ baze", str(e))
            return
        self.accept()


def obtain_key(cfg: storage.Config, parent=None, message: str = "") -> bytes | None:
    """Asks for the recovery code, checks it against the database and stores it protected on this PC."""
    while True:
        d = KeyEntryDialog(cfg.db_path, parent, message)
        if not d.exec():
            return None
        try:
            storage.connect(cfg.db_path, d.key, readonly=True).close()
        except storage.StorageError as e:
            message = str(e)
            continue
        kp = storage.default_key_path(cfg)
        try:
            storage.write_key(kp, d.key)
        except (OSError, storage.StorageError) as e:
            QMessageBox.warning(parent, "Ključ baze", f"Ključ nije sačuvan na ovom računaru ({e}); "
                                                     "kod će biti potrebno upisati pri sledećem pokretanju.")
        return d.key


class FirstRunDialog(QDialog):
    """First start on a PC: new local database, or connect to the shared one."""

    def __init__(self, data_dir: Path, parent=None):
        super().__init__(parent)
        self.data_dir = Path(data_dir)
        self.setWindowTitle("BRPIS – prvo pokretanje")
        self.config: storage.Config | None = None
        self.key: bytes | None = None
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("<b>Gde se čuvaju slučajevi?</b>"))
        self.local = QRadioButton("Nova baza samo na ovom računaru (rad jednog korisnika, probni rad)")
        self.shared = QRadioButton("Zajednička baza odeljenja u deljenom folderu (podesio administrator)")
        self.restore = QRadioButton("Vrati bazu iz rezervne kopije (novi ili zamenjen računar; kod za oporavak)")
        self.local.setChecked(True)
        lay.addWidget(self.local)
        lay.addWidget(self.shared)
        row = QHBoxLayout()
        self.path = QLineEdit(placeholderText=r"\\SERVER\Sinoptik\sinoptik.db")
        browse = QPushButton("Izaberi…")
        browse.clicked.connect(self._browse)
        row.addWidget(self.path, 1)
        row.addWidget(browse)
        lay.addLayout(row)
        for w in (self.path, browse):
            w.setEnabled(False)
            self.shared.toggled.connect(w.setEnabled)
        lay.addWidget(self.restore)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(620, 0)

    def _browse(self):
        f, _ = QFileDialog.getOpenFileName(self, "Zajednička baza", self.path.text() or "", "BRPIS baza (*.db)")
        if f:
            self.path.setText(str(Path(f)))

    def _ok(self):
        if self.local.isChecked():
            self.config = storage.Config(self.data_dir / "sinoptik.db")
            self.accept()
            return
        if self.restore.isChecked():                   # server step G6
            from .server_setup import restore_on_fresh_pc
            got = restore_on_fresh_pc(self, self.data_dir)
            if got is not None:
                self.config, self.key = got
                self.accept()
            return
        p = Path(self.path.text().strip())
        if not p.is_file():
            QMessageBox.warning(self, "Zajednička baza", f"Datoteka {p} nije dostupna. Proverite putanju i da li "
                                                         "je vaš Windows nalog dobio pristup folderu.")
            return
        cfg = storage.Config(p, encrypted=not storage.is_plain_sqlite(p), server=False)
        if cfg.encrypted:
            self.key = obtain_key(cfg, self)
            if self.key is None:
                return
        try:
            storage.save_config(cfg)
        except storage.StorageError as e:
            QMessageBox.warning(self, "Podešavanje", str(e))
            return
        self.config = cfg
        self.accept()


class DatabaseDialog(QDialog):
    """Administrator: where the database is, encryption, moving it to the shared folder."""

    def __init__(self, db, config: storage.Config, user, parent=None):
        super().__init__(parent)
        self.db, self.cfg, self.user = db, config, user
        self.restart_needed = False
        self.setWindowTitle("Baza podataka")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        form.addRow("Baza:", QLabel(str(config.db_path)))
        form.addRow("Vrsta:", QLabel("zajednička (deljeni folder)" if config.shared else "lokalna, na ovom računaru"))
        form.addRow("Šifrovanje:", QLabel("da (SQLCipher, AES-256)" if db.key else "ne"))
        form.addRow("Rezervne kopije:", QLabel("pravi ovaj računar" if config.server
                                              else "pravi računar sa bazom (server)"))
        form.addRow("Podešavanje:", QLabel(str(config.source or "podrazumevano (nema sinoptik.ini)")))
        form.addRow("Ovaj računar:", QLabel(f"{db.host} · slobodno {storage.disk_free_mb(config.db_path)} MB"))
        lay.addLayout(form)
        for text, slot, show in (
                ("Premesti bazu u deljeni folder…", self.move_to_share, True),
                ("Šifruj bazu na istom mestu…", self.encrypt_here, db.key is None),
                ("Prikaži kod za oporavak ključa…", self.show_code, db.key is not None),
                ("Poveži ovaj računar sa drugom bazom…", self.connect_other, True)):
            if show:
                b = QPushButton(text)
                b.clicked.connect(slot)
                lay.addWidget(b)
        if not storage.cipher_available():
            lay.addWidget(QLabel("<i>Paket za šifrovanje (sqlcipher3) nije instaliran – šifrovanje nije dostupno.</i>"))
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    # ---------------------------------------------------------------- helpers
    def _password(self, why: str) -> bool:
        from .auth_dialogs import confirm_admin       # PW1: one helper, one title for the Administrator's actions
        return confirm_admin(self, self.db.users, self.user, why)

    def _new_key(self) -> bytes | None:
        key = storage.new_key()
        return key if RecoveryCodeDialog(storage.recovery_code(key), self).exec() else None

    def _finish(self, cfg: storage.Config, key: bytes | None, msg: str):
        if key is not None:
            storage.write_key(storage.default_key_path(cfg), key)
        storage.save_config(cfg)
        self.restart_needed = True
        QMessageBox.information(self, "Baza podataka", msg + "\n\nBRPIS će se sada zatvoriti – pokrenite ga ponovo.")
        self.accept()

    # ---------------------------------------------------------------- actions
    def move_to_share(self):
        folder = QFileDialog.getExistingDirectory(self, "Deljeni folder za bazu (npr. \\\\SERVER\\Sinoptik)")
        if not folder:
            return
        enc = QMessageBox.question(self, "Šifrovanje", "Šifrovati bazu (preporučeno)?") == QMessageBox.Yes
        server = QMessageBox.question(
            self, "Rezervne kopije",
            "Da li je OVO računar na kome je baza i koji pravi noćne rezervne kopije (server)?") == QMessageBox.Yes
        if enc and not storage.cipher_available():
            QMessageBox.warning(self, "Šifrovanje", "Paket za šifrovanje nije instaliran.")
            return
        if not self._password("Premeštanje baze menja mesto podataka za sve korisnike."):
            return
        key = self.db.key if (enc and self.db.key) else (self._new_key() if enc else None)
        if enc and key is None:
            return
        dst = Path(folder) / "sinoptik.db"
        try:
            res = self._relocate(dst, key)
        except Exception as e:                       # noqa: BLE001 - nothing was changed
            QMessageBox.critical(self, "Premeštanje", f"{e}\n\nBaza je ostala na starom mestu.")
            self.restart_needed = True
            self.accept()
            return
        cfg = storage.Config(dst, encrypted=key is not None, server=server, key_path=self.cfg.key_path,
                             source=self.cfg.source)
        self._finish(cfg, key, f"Baza je premeštena ({res.cases} slučajeva): {dst}" + self._moved_note(res))

    def encrypt_here(self):
        if not storage.cipher_available():
            return
        if not self._password("Šifrovanje baze."):
            return
        key = self._new_key()
        if key is None:
            return
        path = self.db.path
        try:
            res = self._relocate(path, key)
        except Exception as e:                       # noqa: BLE001 - nothing was changed
            QMessageBox.critical(self, "Šifrovanje", f"{e}\n\nBaza je ostala kakva je bila.")
            self.restart_needed = True
            self.accept()
            return
        cfg = storage.Config(path, encrypted=True, server=self.cfg.server, key_path=self.cfg.key_path,
                             source=self.cfg.source)
        self._finish(cfg, key, f"Baza je šifrovana ({res.cases} slučajeva)." + self._moved_note(res)
                     + "\nPostojeće rezervne kopije ostaju nešifrovane; obrišite ih kada nastanu nove.")

    def _relocate(self, dst: Path, key: bytes | None):
        """Server step G1: the database with its dictation audio (re-encrypted, checked) and models (serverdb.py)."""
        from PySide6.QtWidgets import QApplication
        from .. import serverdb
        status = QLabel(self)
        self.layout().addWidget(status)

        def progress(text):
            status.setText(text)
            QApplication.processEvents()
        return serverdb.relocate(self.db, dst, key, progress=progress)

    @staticmethod
    def _moved_note(res) -> str:
        parts = []
        if res.clips:
            parts.append(f"Snimci diktata: {res.clips} (provereni pod novim ključem).")
        if res.old_copy is not None:
            parts.append(f"Stara datoteka je preimenovana u {res.old_copy.name}; BRPIS je briše sam "
                         f"{res.until:%d.%m.%Y.} (pri prvom pokretanju administratora na ovom računaru).")
        if res.folders:
            parts.append("Prekopirani folderi ostaju na starom mestu do istog datuma.")
        return ("\n" + "\n".join(parts)) if parts else ""

    def show_code(self):
        if self._password("Prikaz ključa baze."):
            RecoveryCodeDialog(storage.recovery_code(self.db.key), self, confirm=False).exec()

    def connect_other(self):
        if not self._password("Povezivanje ovog računara sa drugom bazom."):     # SD1: the password again
            return
        f, _ = QFileDialog.getOpenFileName(self, "Baza", str(self.cfg.db_path.parent), "BRPIS baza (*.db)")
        if not f:
            return
        p = Path(f)
        server = QMessageBox.question(self, "Rezervne kopije",
                                      "Da li ovaj računar pravi rezervne kopije te baze (server)?") == QMessageBox.Yes
        cfg = storage.Config(p, encrypted=not storage.is_plain_sqlite(p), server=server,
                             key_path=self.cfg.key_path, source=self.cfg.source)
        key = None
        if cfg.encrypted:
            key = obtain_key(cfg, self)
            if key is None:
                return
        self._finish(cfg, None, f"Ovaj računar sada koristi bazu {p}.")
