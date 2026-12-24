"""Server step (coordinator design, 5 Dec 2026): „Podešavanje servera…”, „Vrati iz rezervne kopije…”, „Uvezi lokalnu
bazu…” (G7, 6 Dec 2026) and what an Administrator's session does at start. The logic is in sinoptik/serverdb.py,
backup.py and dbmerge.py; this is only the window."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from .. import dbmerge, serverdb, storage
from . import dbguard, theme

ICON = {serverdb.OK: "✔", serverdb.WARN: "⚠", serverdb.TODO: "✖", serverdb.INFO: "•"}
REFRESH_MS = 15_000     # SL3: the steps' state on a timer (was 5 s); every button refreshes at once


# ================================================================ at the start of an Administrator's session
def on_admin_start(db, user, backups=None, log=None, parent=None, ask=True) -> list[str]:
    """14 days after a move the old copy goes (G4); old pre-upgrade copies are pruned (G3); a failed copy to the
    second backup folder is shown once (G5); group 7 (R3): a backup problem the Administrator must act on – the night
    task could not run (e.g. the key file is missing on the server), a failed copy, no good copy for 24 h – is
    shown once per problem. Never stops the program. Returns what was deleted."""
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
    if backups is not None and ask:
        try:
            text = backups.warn_once()
        except Exception as e:                       # noqa: BLE001 - the warning never blocks the start
            text = None
            if log:
                log(f"Stanje rezervnih kopija: {e}")
        if text:
            QMessageBox.warning(parent, "Rezervne kopije",
                                f"{text}\n\nRad se nastavlja. Proverite Podešavanja → Rezervne kopije.")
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
    folders: dict = {}
    try:
        n, kept = serverdb.restore_fresh(zpath, key, target, folders)
    except (storage.StorageError, serverdb.ServerError, OSError) as e:
        QMessageBox.critical(parent, "Vraćanje rezervne kopije", str(e))
        return None
    if server:
        _confirm_backup_folders(parent, target, key, folders)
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


def _reachable(path: str | None) -> bool:
    try:
        return bool(path) and Path(path).is_dir()
    except OSError:
        return False


def _confirm_backup_folders(parent, target: Path, key, folders: dict) -> None:
    """R5 (group 7): the restored database has no backup folders; the ones of the computer the copy came from are
    used here only when the Administrator confirms them (and they are reachable), or he chooses others."""
    old, mirror = folders.get("backup_dir"), folders.get("backup_mirror_dir")
    chosen, chosen_mirror = None, None
    if old:
        text = (f"Kopija je pravila rezervne kopije u folderu:\n{old}" + (f"\ni u drugom folderu:\n{mirror}" if mirror
                                                                        else "") +
                "\n\nDa li su to ispravni folderi i na ovom računaru?\nDa = koristi iste; Ne = izaberite folder")
        if QMessageBox.question(parent, "Rezervne kopije", text, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) == QMessageBox.Yes:
            chosen, chosen_mirror = old, mirror
            missing = [p for p in (old, mirror) if p and not _reachable(p)]
            if missing:
                QMessageBox.warning(parent, "Rezervne kopije",
                                    "Ovi folderi sada nisu dostupni: " + ", ".join(missing) + ". Folder za kopije "
                                    "izaberite u Podešavanja → Rezervne kopije.")
                chosen = None if old in missing else old
                chosen_mirror = None if mirror in missing else mirror
    if chosen is None:
        f = QFileDialog.getExistingDirectory(parent, "Folder za rezervne kopije (drugi disk)")
        if f and Path(f).resolve() != Path(target).parent.resolve():
            chosen = f
    try:
        serverdb.set_backup_folders(target, key, chosen, chosen_mirror)
    except (OSError, storage.StorageError) as e:
        QMessageBox.warning(parent, "Rezervne kopije", f"Folder za kopije nije sačuvan ({e}).")
        return
    if chosen is None:
        QMessageBox.information(parent, "Rezervne kopije", "Folder za rezervne kopije nije podešen – podesite ga u "
                                "Podešavanja → Rezervne kopije (dok nije podešen, status kopija je crven).")


def restore_from_file(parent, backups, user=None) -> int | None:
    """Administrator, an open database: any backup zip (also from a USB stick) replaces it; the current database is
    copied first. The recovery code is asked when the copy does not open with this PC's key. Cases, or None.
    user: who restores – the BRPIS password is asked again before the database is replaced (SD1)."""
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
    from .auth_dialogs import confirm_admin
    if not confirm_admin(parent, backups.db.users, user, "Vraćanje rezervne kopije menja celu bazu."):
        return None
    try:
        n = backups.restore(zpath, key)
    except (BackupError, storage.StorageError) as e:
        QMessageBox.warning(parent, "Vraćanje rezervne kopije", str(e))
        return None
    QMessageBox.information(parent, "Vraćanje rezervne kopije", f"Vraćeno {n} slučajeva.")
    return n


# ================================================================ G7: cases from an old local database
def _open_source(parent, db, path: Path):
    """dbmerge.Source of the old database: its own key is tried (the department's key, a key file beside it),
    then the recovery code is asked until it opens. None when the Administrator gives up."""
    from .storage_dialogs import KeyEntryDialog
    keys = dbmerge.candidate_keys(db, path) if dbmerge.needs_key(path) else [None]
    for key in keys:
        try:
            return dbmerge.Source(path, key, db.protocols, target=db)
        except storage.StorageError:
            continue
        except dbmerge.MergeError as e:
            QMessageBox.warning(parent, "Uvoz lokalne baze", str(e))
            return None
    message = "Stara lokalna baza je šifrovana drugim ključem – kod služi samo za ovaj uvoz."
    while True:
        d = KeyEntryDialog(path, parent, message)
        if not d.exec():
            return None
        try:
            return dbmerge.Source(path, d.key, db.protocols, target=db)
        except storage.StorageError as e:
            message = str(e)
        except dbmerge.MergeError as e:
            QMessageBox.warning(parent, "Uvoz lokalne baze", str(e))
            return None


def save_conflicts(parent, plan) -> Path | None:
    f, _ = QFileDialog.getSaveFileName(parent, "Spisak slučajeva u sukobu", "slucajevi_u_sukobu.txt",
                                       "Tekst (*.txt)")
    if not f:
        return None
    Path(f).write_text(dbmerge.conflicts_text(plan), encoding="utf-8")
    return Path(f)


class ImportDialog(QDialog):
    """The dry run of an import: what would come in, what is skipped, what is in conflict. Nothing is written
    until „Uvezi” is pressed."""

    def __init__(self, parent, db, user, src, backups=None):
        super().__init__(parent)
        self.db, self.user, self.src, self.backups = db, user, src, backups
        self.result = None
        self.setWindowTitle("Uvoz lokalne baze – provera")
        self.resize(720, 420)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("<b>Provera pre uvoza</b> – ništa još nije upisano. Uvoze se samo novi slučajevi; "
                             "slučajevi u sukobu se ne menjaju i rešavaju se ručno."))
        self.text = QPlainTextEdit(readOnly=True)
        lay.addWidget(self.text)
        self.status = QLabel()
        lay.addWidget(self.status)
        row = QHBoxLayout()
        self.b_conflicts = QPushButton("Sačuvaj spisak sukoba…")
        self.b_conflicts.clicked.connect(lambda: save_conflicts(self, self.plan))
        row.addWidget(self.b_conflicts)
        row.addStretch()
        self.b_import = QPushButton()
        self.b_import.clicked.connect(self._import)
        row.addWidget(self.b_import)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.reject)
        row.addWidget(close)
        lay.addLayout(row)
        self._show(dbmerge.make_plan(db, src))

    def _show(self, plan) -> None:
        self.plan = plan
        self.text.setPlainText(plan.summary() + ("\n\nU sukobu:\n" + "\n".join(f"  {c.number} – {c.reason}"
                                                                              for c in plan.conflicts)
                                                 if plan.conflicts else ""))
        self.b_conflicts.setEnabled(bool(plan.conflicts))
        self.b_import.setText(f"Uvezi {len(plan.new)} novih slučajeva")
        self.b_import.setEnabled(bool(plan.new))

    def _progress(self, text: str) -> None:
        self.status.setText(text)
        QApplication.processEvents()

    def _import(self) -> None:
        if QMessageBox.question(self, "Uvoz lokalne baze",
                                f"Uvesti {len(self.plan.new)} novih slučajeva u bazu odeljenja?\n"
                                "Baza odeljenja se prvo čuva kao rezervna kopija.") != QMessageBox.Yes:
            return
        from .auth_dialogs import confirm_admin       # SD2 (fix group 6): it writes into the shared database
        if not confirm_admin(self, self.db.users, self.user,
                             f"Uvoz {len(self.plan.new)} slučajeva iz lokalne baze u bazu odeljenja."):
            return
        self.b_import.setEnabled(False)
        try:
            res = dbmerge.run(self.db, self.src, self.user, self.backups, progress=self._progress)
        except Exception as e:                       # noqa: BLE001 - shown to the Administrator, nothing half-done
            self.status.setText("")
            QMessageBox.warning(self, "Uvoz lokalne baze", f"Uvoz nije završen: {e}\n\nSlučajevi uvezeni pre "
                                "greške ostaju; ponovni uvoz nastavlja od preostalih.")
            self._show(dbmerge.make_plan(self.db, self.src))
            return
        self.result = res
        msg = f"Uvezeno slučajeva: {res.imported}. Preskočeno (već u bazi): {res.skipped}."
        if res.users_created:
            msg += f"\nIsključeni nalozi za autore: {', '.join(res.users_created)}."
        if res.backup:
            msg += f"\nKopija pre uvoza: {res.backup.name}."
        if res.conflicts:
            msg += f"\n\nU sukobu (nisu uvezeni): {len(res.conflicts)} – sačuvajte spisak i rešite ih ručno."
        if res.failed:                               # C26: the others came in; a new import tries these again
            shown = "\n".join(f"• {r.number}: {r.reason}" for r in res.failed[:10])
            more = f"\n… i još {len(res.failed) - 10}" if len(res.failed) > 10 else ""
            msg += (f"\n\nNisu uvezeni zbog greške: {len(res.failed)} (ponovni uvoz ih pokušava opet):\n"
                    f"{shown}{more}")
        self.status.setText("")
        QMessageBox.information(self, "Uvoz lokalne baze", msg)
        self._show(dbmerge.make_plan(self.db, self.src))


def import_local(parent, db, user, backups=None):
    """„Uvezi lokalnu bazu…”: pick the old database, dry run, then import on confirmation. The Result or None."""
    if user is None or not user.can("manage"):
        return None
    f, _ = QFileDialog.getOpenFileName(parent, "Stara lokalna baza BRPIS-a", "", "Baza (*.db);;Sve datoteke (*)")
    if not f:
        return None
    src = _open_source(parent, db, Path(f))
    if src is None:
        return None
    try:
        d = ImportDialog(parent, db, user, src, backups)
        d.exec()
        return d.result
    finally:
        src.close()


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
        self._slow = self._read_slow()    # SL3: the Windows task query and this PC's check report
        for i, step in enumerate(self._steps(**self._slow)):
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
        merge = QPushButton("Uvezi lokalnu bazu…")
        merge.setToolTip("Slučajevi iz stare lokalne baze jednog računara – prvo provera, zatim uvoz samo novih.")
        merge.clicked.connect(self._import_local)
        row.addWidget(merge)
        row.addStretch()
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        row.addWidget(bb)
        lay.addLayout(row)
        self.refresh(**self._slow)
        self.timer = QTimer(self, interval=REFRESH_MS)
        self.timer.timeout.connect(dbguard.unless_away(self._tick))
        self.timer.start()

    def _tick(self) -> None:
        """SL3: the timer's refresh reuses the Windows task query (schtasks, up to 10 s) and this PC's check report
        from the last full refresh – only this window's own buttons change them – and reads the rest; a database
        that does not answer is told on its line, never in a box."""
        try:
            self.refresh(task=self._slow.get("task"), report=self._slow.get("report"))
        except dbguard.errors() as e:
            dbguard.note(e, "podešavanje servera")

    def _read_slow(self) -> dict:
        return {"task": serverdb.task_present() if getattr(self._cfg(), "server", False) else None,
                "report": serverdb.last_check_report()}

    def _cfg(self):
        return getattr(self.win, "config", None) or storage.Config(self.db.path, encrypted=self.db.key is not None)

    def _steps(self, **kw):
        return serverdb.checklist(self.db, self._cfg(), getattr(self.win, "backups", None), **kw)

    def refresh(self, **kw) -> list:
        if "task" not in kw and "report" not in kw:   # a full refresh: the slow parts are read now and kept
            self._slow = self._read_slow()
            kw = {**kw, **self._slow}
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
        from .auth_dialogs import confirm_admin       # PW1: the Administrator's form, as every database action
        if not confirm_admin(self, self.db.users, self.user, "Štampa koda za oporavak ključa."):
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
        if restore_from_file(self, backups, getattr(self.win, "user", None)) is not None and \
                hasattr(self.win, "refresh_case_list"):
            self.win.refresh_case_list()
        self.refresh()


    def _import_local(self):
        self.timer.stop()
        res = import_local(self, self.db, self.user, getattr(self.win, "backups", None))
        if res is not None and res.imported and hasattr(self.win, "refresh_case_list"):
            self.win.refresh_case_list()
        self.timer.start()
        self.refresh()


def show_setup(win) -> None:
    if getattr(win, "user", None) is None or not win.user.can("manage"):
        return
    ServerSetupDialog(win).exec()
