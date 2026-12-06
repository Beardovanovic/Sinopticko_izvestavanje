"""Server step (coordinator design, 5 Dec 2026): „Podešavanje servera…”, „Vrati iz rezervne kopije…” and what an
Administrator's session does at start. The logic is in sinoptik/serverdb.py and backup.py; this is only the window."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QGridLayout, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QVBoxLayout)

from .. import serverdb, storage
from . import theme

ICON = {serverdb.OK: "✔", serverdb.WARN: "⚠", serverdb.TODO: "✖", serverdb.INFO: "•"}
REFRESH_MS = 5000


# ================================================================ at the start of an Administrator's session
def on_admin_start(db, user, backups=None, log=None, parent=None, ask=True) -> list[str]:
    """14 days after a move the old copy goes (G4); old pre-upgrade copies are pruned (G3); a failed copy to the
    second backup folder is shown once (G5). Never stops the program. Returns what was deleted."""
    if user is None or not user.can("manage"):
        return []
    done = []
    try:
        done = serverdb.cleanup_moved(db, user, log=log)
        serverdb.prune_pre_upgrade(db.path)
    except Exception as e:                           # noqa: BLE001 - housekeeping never blocks the start
        if log:
            log(f"Čišćenje posle premeštanja baze: {e}")
    problem = backups.mirror_problem() if backups is not None else None
    if problem and ask:
        at, _, msg = problem.partition("|")
        QMessageBox.warning(parent, "Rezervne kopije",
                            f"Poslednja kopija nije prebačena u drugi folder ({backups.mirror_folder}).\n\n"
                            f"{at[:16].replace('T', ' ')}: {msg}\n\nRad se nastavlja; proverite folder u "
                            "Podešavanja → Rezervne kopije.")
    return done


# ================================================================ G6: restore a backup with the recovery code
def _pick_zip(parent, start: str = "") -> Path | None:
    f, _ = QFileDialog.getOpenFileName(parent, "Rezervna kopija BRPIS-a", start, "Rezervna kopija (sinoptik_*.zip *.zip)")
    return Path(f) if f else None


def _open_with_code(parent, zpath: Path, key: bytes | None):
    """open_backup, asking for the recovery code until it opens (or the user cancels). (info, key) or None."""
    from ..backup import BackupError
    from .storage_dialogs import KeyEntryDialog
    message = ""
    while True:
        try:
            info, _raw, tmp = serverdb.open_backup(zpath, key)
            tmp.cleanup()
            return info, (key if info.encrypted else None)
        except storage.StorageError as e:
            message = str(e) if key is not None else ""
        except BackupError as e:
            QMessageBox.warning(parent, "Vraćanje rezervne kopije", str(e))
            return None
        d = KeyEntryDialog(zpath, parent, message)
        if not d.exec():
            return None
        key = d.key


def restore_on_fresh_pc(parent, data_dir: Path):
    """First start → „Vrati bazu iz rezervne kopije”: a backup zip becomes this PC's database, with the recovery
    code when the key is not on this PC. Returns (Config, key) for open_database, or None."""
    zpath = _pick_zip(parent)
    if zpath is None:
        return None
    try:                                              # a key of this PC (DPAPI) opens it without the code
        local = storage.read_key(storage.default_key_path(storage.Config(Path(data_dir) / "sinoptik.db")))
    except (OSError, storage.StorageError):
        local = None
    got = _open_with_code(parent, zpath, local)
    if got is None:
        return None
    info, key = got
    target = Path(data_dir) / "sinoptik.db"
    r = QMessageBox.question(
        parent, "Vraćanje rezervne kopije",
        f"Kopija {info.at or zpath.name}: {info.cases} slučajeva.\n\nGde da bude baza?\n"
        f"Da = na ovom računaru ({target})\nNe = izaberite folder (npr. D:\\Sinoptik na serveru baze)",
        QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel, QMessageBox.Yes)
    if r == QMessageBox.Cancel:
        return None
    if r == QMessageBox.No:
        folder = QFileDialog.getExistingDirectory(parent, "Folder za bazu")
        if not folder:
            return None
        target = Path(folder) / "sinoptik.db"
    server = QMessageBox.question(parent, "Rezervne kopije",
                                  "Da li ovaj računar pravi rezervne kopije te baze (server)?") == QMessageBox.Yes
    try:
        n, kept = serverdb.restore_fresh(zpath, key, target)
    except (storage.StorageError, serverdb.ServerError, OSError) as e:
        QMessageBox.critical(parent, "Vraćanje rezervne kopije", str(e))
        return None
    cfg = storage.Config(target, encrypted=key is not None, server=server)
    try:
        if key is not None:
            storage.write_key(storage.default_key_path(cfg), key)
        if target != Path(data_dir) / "sinoptik.db" or key is not None or server:
            storage.save_config(cfg)
    except (OSError, storage.StorageError) as e:
        QMessageBox.warning(parent, "Vraćanje rezervne kopije", f"Podešavanje nije sačuvano ({e}).")
    QMessageBox.information(parent, "Vraćanje rezervne kopije",
                            f"Vraćeno {n} slučajeva u {target}." + (f"\nRanija datoteka je sačuvana kao {kept.name}."
                                                                   if kept else ""))
    return cfg, key


def restore_from_file(parent, backups) -> int | None:
    """Administrator, an open database: any backup zip (also from a USB stick) replaces it; the current database is
    copied first. The recovery code is asked when the copy does not open with this PC's key. Cases, or None."""
    from ..backup import BackupError
    zpath = _pick_zip(parent, str(backups.folder or ""))
    if zpath is None:
        return None
    got = _open_with_code(parent, zpath, backups.db.key)
    if got is None:
        return None
    info, key = got
    if QMessageBox.warning(parent, "Vraćanje rezervne kopije",
                           f"Zameniti trenutnu bazu kopijom {info.at or zpath.name} ({info.cases} slučajeva)?\n"
                           "Trenutna baza se prvo čuva kao posebna kopija.",
                           QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
        return None
    try:
        n = backups.restore(zpath, key)
    except (BackupError, storage.StorageError) as e:
        QMessageBox.warning(parent, "Vraćanje rezervne kopije", str(e))
        return None
    QMessageBox.information(parent, "Vraćanje rezervne kopije", f"Vraćeno {n} slučajeva.")
    return n


# ================================================================ recovery code on paper
def print_code(parent, code: str) -> bool:
    from PySide6.QtGui import QTextDocument
    from PySide6.QtPrintSupport import QPrintDialog, QPrinter
    printer = QPrinter()
    if QPrintDialog(printer, parent).exec() != QDialog.Accepted:
        return False
    doc = QTextDocument()
    doc.setHtml("<h2>BRPIS – kod za oporavak ključa baze</h2>"
                f"<p style='font-family:Consolas,monospace; font-size:16pt'>{code}</p>"
                "<p>Čuvati zaključano, odvojeno od računara sa bazom i diska sa rezervnim kopijama. Potreban je za svaki "
                "novi računar i za vraćanje kopije na drugom računaru. Bez njega šifrovana baza i kopije ne mogu da se "
                "otvore.</p><p>Primerak: ______ &nbsp;&nbsp; Datum: ____________ &nbsp;&nbsp; Potpis: ____________</p>")
    doc.print_(printer)
    return True


# ================================================================ G8: the checklist window
class ServerSetupDialog(QDialog):
    """Podešavanja → „Podešavanje servera…”: every step of setting up the department database on the server, with
    its state now; each button opens the existing window that does that step."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.db, self.user = win.db, win.user
        self.setWindowTitle("Podešavanje servera baze")
        self.resize(860, 0)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("<b>Baza odeljenja na serveru</b> – koraci i stanje sada (osvežava se samo). "
                             "Uputstvo za IT: docs/PILOT.md."))
        self.grid = QGridLayout()
        lay.addLayout(self.grid)
        self.rows: dict[str, tuple[QLabel, QLabel, QLabel]] = {}
        actions = {"place": ("Baza podataka…", self._database), "encrypt": ("Baza podataka…", self._database),
                   "code": ("Odštampaj kod…", self._code), "backup": ("Rezervne kopije…", self._backups),
                   "task": ("Napravi zadatak…", self._task), "mirror": ("Rezervne kopije…", self._backups),
                   "check": ("Provera i dijagnostika…", self._check)}
        for i, step in enumerate(self._steps()):
            icon, title, text = QLabel(), QLabel(f"<b>{step.title}</b>"), QLabel()
            text.setWordWrap(True)
            self.grid.addWidget(icon, i, 0)
            self.grid.addWidget(title, i, 1)
            self.grid.addWidget(text, i, 2)
            if step.key in actions:
                label, slot = actions[step.key]
                b = QPushButton(label)
                b.clicked.connect(slot)
                self.grid.addWidget(b, i, 3)
            self.rows[step.key] = (icon, title, text)
        self.grid.setColumnStretch(2, 1)
        row = QHBoxLayout()
        restore = QPushButton("Vrati iz rezervne kopije…")
        restore.clicked.connect(self._restore)
        row.addWidget(restore)
        row.addStretch()
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        row.addWidget(bb)
        lay.addLayout(row)
        self.refresh()
        self.timer = QTimer(self, interval=REFRESH_MS)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()

    def _cfg(self):
        return getattr(self.win, "config", None) or storage.Config(self.db.path, encrypted=self.db.key is not None)

    def _steps(self, **kw):
        return serverdb.checklist(self.db, self._cfg(), getattr(self.win, "backups", None), **kw)

    def refresh(self, **kw) -> list:
        steps = self._steps(**kw)
        for s in steps:
            icon, _title, text = self.rows[s.key]
            icon.setText(ICON[s.level])
            text.setText(s.text)
            theme.set_tone(icon, s.level)
            theme.set_tone(text, s.level if s.level != serverdb.OK else None)
        return steps

    # ---------------------------------------------------------------- the existing steps
    def _database(self):
        self.timer.stop()
        self.win.show_database()
        if self.isVisible():
            self.timer.start()
            self.refresh()

    def _backups(self):
        self.win.show_backups()
        self.refresh()

    def _check(self):
        self.win.show_diagnostics()
        self.refresh()

    def _code(self):
        if self.db.key is None:
            QMessageBox.information(self, "Kod za oporavak", "Baza nije šifrovana – kod postoji tek posle šifrovanja.")
            return
        from .auth_dialogs import confirm_password
        if not confirm_password(self, self.db.users, self.user, "Štampa koda za oporavak ključa."):
            return
        print_code(self, storage.recovery_code(self.db.key))
        if QMessageBox.question(self, "Kod za oporavak",
                                "Da li su dva primerka koda odštampana i zaključana (jedan zapečaćen kod uprave ili "
                                "IT-a)?") == QMessageBox.Yes:
            serverdb.confirm_code_kept(self.db, self.user)
        self.refresh()

    def _task(self):
        bat = storage.app_dir() / "server_task.bat"
        if os.name != "nt" or not bat.is_file():
            QMessageBox.information(self, "Noćna kopija", f"Na serveru baze desni klik na {bat} → "
                                                          "„Run as administrator”.")
            return
        try:                                          # pragma: no cover - Windows only
            os.startfile(str(bat), "runas")
        except OSError as e:                          # pragma: no cover
            QMessageBox.warning(self, "Noćna kopija", f"{e}\n\nPokrenite {bat} kao administrator.")
        self.refresh()

    def _restore(self):
        backups = getattr(self.win, "backups", None)
        if backups is None:
            return
        if restore_from_file(self, backups) is not None and hasattr(self.win, "refresh_case_list"):
            self.win.refresh_case_list()
        self.refresh()


def show_setup(win) -> None:
    if getattr(win, "user", None) is None or not win.user.can("manage"):
        return
    ServerSetupDialog(win).exec()
