"""BRPIS – Pathology Information System for a hospital pathology department (Serbian UI).

The Python package keeps its old name `sinoptik`: the starter in the base folder of every PC never updates
and reads sinoptik/ from each new zip (see sinoptik/update.py)."""
import sys
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QStandardPaths
from PySide6.QtWidgets import QApplication, QMessageBox

from sinoptik import storage
from sinoptik.backup import BackupError, BackupManager, write_night_status
from sinoptik.db import CaseDB, NewerSchemaError
from sinoptik.engine import load_all
from sinoptik.ui.main_window import MainWindow

# v0.55: the style sheet and both palettes are in sinoptik/ui/theme.py („Izgled”: Svetla / Tamna / Kao sistem)


def resource_dir() -> Path:
    # PyInstaller unpacks bundled data to sys._MEIPASS
    return Path(getattr(sys, "_MEIPASS", Path(__file__).parent))


def data_dir() -> Path:
    return Path(QStandardPaths.writableLocation(QStandardPaths.AppDataLocation))


def _log(line: str) -> None:
    """The scheduled task has no window: every run is appended to %PROGRAMDATA%\\Sinoptik\\sinoptik.log."""
    from datetime import datetime
    try:
        p = storage.machine_dir() / "sinoptik.log"
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {line}\n")
    except OSError:
        pass
    print(line, file=sys.stderr if line.startswith("GREŠKA") else sys.stdout)


def scheduled_backup() -> int:
    """Sinoptik.exe --backup  (Windows scheduled task, e.g. daily at 02:00 on the PC that holds the database):
    makes a verified backup and the weekly readable export, without opening a window."""
    app = QCoreApplication(sys.argv)
    app.setApplicationName("Sinoptik")
    app.setOrganizationName("IOV")
    d = data_dir()
    cfg = storage.load_config(d)
    rc = _headless_update(cfg)                   # v0.54: the database PC updates itself in the nightly run
    if rc is not None:
        return rc
    if not cfg.server:
        _log("GREŠKA: ovaj računar nije označen kao server baze (server = da u sinoptik.ini) – kopija se ne pravi.")
        write_night_status(cfg.db_path, False, f"računar {storage.hostname()} nije označen kao server baze")
        return 3
    try:
        key_path = storage.default_key_path(cfg)
        key = storage.read_key(key_path) if cfg.encrypted else None
        if cfg.encrypted and key is None:        # group 7, R3: said on every PC's status line, not only in the log
            raise storage.StorageError(f"na serveru nedostaje datoteka ključa ({key_path.name}) – pokrenite BRPIS na "
                                       "serveru i upišite kod za oporavak ključa")
        db = CaseDB(cfg.db_path, load_all(resource_dir() / "protocols"), d, key=key, create=False)   # C20
    except storage.StorageError as e:
        _log(f"GREŠKA: {e}")
        write_night_status(cfg.db_path, False, str(e))
        return 2
    bm = BackupManager(db)
    try:
        rec = bm.run("scheduled")
        write_night_status(cfg.db_path, True, "ok")
        _log(f"OK {rec['file']} ({rec['cases']} slučajeva)")
        if rec.get("message") and rec["message"] != "ok":
            _log(f"UPOZORENJE: {rec['message']}")
        try:                                     # C15: the readable export never undoes a good copy
            bm.export_reports()
        except Exception as e:                   # noqa: BLE001 - logged; the next night tries again
            _log(f"UPOZORENJE: nedeljni izvoz izveštaja nije napravljen: {type(e).__name__}: {e}")
        if bm.mirror_problem():                  # server step: the second folder failed – warned, never blocks
            _log(f"UPOZORENJE: kopija nije prebačena u drugi folder {bm.mirror_folder}: "
                 f"{bm.mirror_problem().partition('|')[2]}")
        return 0
    except BackupError as e:
        _log(f"GREŠKA: {e}")
        write_night_status(cfg.db_path, False, str(e))
        return 2


def network_check() -> int:
    """Sinoptik.exe --provera [folder] [--trajanje S]  – check of the shared folder before the pilot (no window);
    the report goes to %PROGRAMDATA%\\Sinoptik\\provera_<računar>_<vreme>.txt and the log."""
    from sinoptik import netcheck
    app = QCoreApplication(sys.argv)
    app.setApplicationName("Sinoptik")
    app.setOrganizationName("IOV")
    args = sys.argv[sys.argv.index("--provera") + 1:]
    duration = 0.0
    if "--trajanje" in args:
        i = args.index("--trajanje")
        duration = float(args[i + 1]) if i + 1 < len(args) else 120.0
        del args[i:i + 2]
    cfg = storage.load_config(data_dir())
    rc = _headless_update(cfg)
    if rc is not None:
        return rc
    folder = Path(args[0]) if args and not args[0].startswith("--") else cfg.db_path.parent
    rep = netcheck.run(folder, duration=duration)
    rep.info.insert(0, ("Podešena baza", f"{cfg.db_path} ({cfg.source or 'podrazumevano'})"))
    path = netcheck.save(rep)
    _log(f"{'OK' if rep.state == netcheck.OK else 'GREŠKA' if rep.state == netcheck.FAIL else 'UPOZORENJE'} "
         f"provera foldera {folder}: {path}")
    return {netcheck.OK: 0, netcheck.WARN: 1, netcheck.FAIL: 2}[rep.state]


def _headless_update(cfg, wait: bool = True):
    """v0.54: without a window – install/switch to the published version and run it (its exit code, or 0 once
    started when not waiting), or None = go on here."""
    from sinoptik import dblock, update
    seen = set()
    dblock.on_wait = lambda host, since, waited: (host in seen or seen.add(host) or _log(
        f"Čeka se: baza se nadograđuje na računaru {host} (od {since})")) or True
    try:
        return update.headless(cfg, sys.argv[1:], log=_log, wait=wait)
    except Exception as e:  # noqa: BLE001 - the backup must run even if the update check fails
        _log(f"Ažuriranje: {e}")
        return None


def headless_indexing() -> int:
    """Sinoptik.exe --indeksiranje  (v0.53; started with Windows on the Grossing and Storage PC): indexes the
    photo and slide folders this PC holds and publishes the index for every PC, with nobody signed in."""
    from PySide6.QtCore import QSettings
    from sinoptik.indexshare import Indexer
    app = QCoreApplication(sys.argv)
    app.setApplicationName("Sinoptik")
    app.setOrganizationName("IOV")
    cfg = storage.load_config(data_dir())
    rc = _headless_update(cfg, wait=False)       # v0.54: start the published version instead of this one
    if rc is not None:
        return rc
    try:
        key = storage.read_key(storage.default_key_path(cfg)) if cfg.encrypted else None
        db = CaseDB(cfg.db_path, load_all(resource_dir() / "protocols"), data_dir(), key=key,
                    create=False)                # C20: never a new empty database without a window
    except storage.StorageError as e:
        _log(f"GREŠKA (indeksiranje): {e}")
        return 2
    from sinoptik import background            # PR B: lower CPU, disk and memory priority; never a pause
    if background.process_background():
        _log("Indeksiranje radi u pozadinskom režimu (niži prioritet procesora i diska).")
    rc = Indexer(db, QSettings(), log=_log).run()
    from sinoptik import update
    if not update.outdated(cfg):                 # stopped from Fotografije/Sken: stays stopped
        return rc
    del db
    again = _headless_update(cfg, wait=False)    # it ended because a newer version is out: start that one now
    return rc if again is None else again


def open_database(ddir: Path, protocols: dict):
    """Configuration → key → database, with dialogs for a first start and a missing key."""
    from sinoptik.ui.storage_dialogs import FirstRunDialog, obtain_key
    cfg = storage.load_config(ddir)
    key = None
    if cfg.source is None and not (ddir / "sinoptik.db").exists():
        d = FirstRunDialog(ddir)
        if not d.exec():
            return None
        cfg, key = d.config, d.key
    message = ""
    while True:  # noqa: PLR1702
        try:
            if cfg.encrypted and key is None:
                key = storage.read_key(storage.default_key_path(cfg))
                if key is None:
                    key = obtain_key(cfg, None, message)
                    if key is None:
                        return None
            # C20 (v0.153.0): a configured database (sinoptik.ini) is never made anew when its file is missing –
            # only the first start without an ini (FirstRunDialog, local database) creates one
            db = CaseDB(cfg.db_path, protocols, ddir, key=key, create=cfg.source is None)
            db.config = cfg
            return db
        except NewerSchemaError as e:                 # v0.54: upgraded by a newer program – update, do not fail
            from sinoptik.ui import update_ui
            update_ui.newer_schema(e, cfg)
            return None
        except storage.StorageError as e:
            text = str(e)
            if "ključ" in text.lower() and storage.cipher_available():
                cfg.encrypted = True                # wrong or missing key: ask for the code again
                key = obtain_key(cfg, None, text)
                if key is None:
                    return None
                continue
            r = QMessageBox.critical(
                None, "Baza slučajeva",
                f"{text}\n\nAko je baza u deljenom folderu, proverite mrežu i da li je računar sa bazom uključen.",
                QMessageBox.Retry | QMessageBox.Close)
            if r != QMessageBox.Retry:
                return None
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(None, "Greška u bazi slučajeva", str(e))
            return None


def main():
    # The modes without a window (C7, code review of v0.152.1): any unexpected error ends in sinoptik.log with its
    # traceback and a non-zero exit code, and an error in one of their threads is logged as well.
    from sinoptik import errorhook

    def windowless(mode, name: str) -> int:
        return errorhook.run_windowless(mode, name, log=_log)
    if "--backup" in sys.argv:
        return windowless(scheduled_backup, "rezervna kopija")
    if "--provera" in sys.argv:
        return windowless(network_check, "provera foldera")
    if "--obuka-diktata" in sys.argv:              # v0.51: per-user dictation models, on the strong PC (no window)
        from sinoptik import dictation_train
        return windowless(lambda: dictation_train.main(sys.argv[sys.argv.index("--obuka-diktata") + 1:]),
                          "obuka diktata")
    if "--obuka-organa" in sys.argv:               # organ check, part 3: scheduled retraining on the strong PC
        from sinoptik import organ_train
        return windowless(lambda: organ_train.main(sys.argv[sys.argv.index("--obuka-organa") + 1:]),
                          "obuka provere organa")
    if "--indeksiranje" in sys.argv:
        return windowless(headless_indexing, "indeksiranje")
    app = QApplication(sys.argv)
    app.setApplicationName("Sinoptik")
    app.setOrganizationName("IOV")
    app.setStyle("Fusion")
    from sinoptik.ui import theme
    theme.apply(theme.saved_mode())               # the sign-in window already in the look last used on this PC
    from sinoptik.ui import sr_buttons
    sr_buttons.install(app)

    from sinoptik import errorhook                   # C61/C8: logged always; a box only from the window's thread,
    errorhook.install(app, log=_log)                 # one at a time (EH1: once per kind for timers only)
    from sinoptik.ui import collector                # GC1: Python collects only on the window's thread, and a crash
    collector.crash_trace(storage.machine_dir())     # leaves its trace in pad.log beside sinoptik.log
    collector.install(app)
    from sinoptik import lockretry                   # SL2: a case lock let go again in the background is logged
    lockretry.log = _log

    ddir = data_dir()
    from sinoptik.ui import update_ui                # v0.54: the starter – a newer published version first
    rc = update_ui.starter(app, ddir)
    if rc is not None:
        return rc
    update_ui.install_db_wait()                      # another PC upgrading the database: wait in the queue
    try:
        protocols = load_all(resource_dir() / "protocols")
        user_protocols = ddir / "protocols"          # optional local additions/overrides
        if user_protocols.is_dir():
            protocols.update(load_all(user_protocols))
    except Exception as e:  # noqa: BLE001
        QMessageBox.critical(None, "Greška u protokolu", str(e))
        return 1

    db = open_database(ddir, protocols)
    if db is None:
        return 1
    cfg = db.config
    from sinoptik import cyto
    cyto.load_settings(db, protocols)              # cytology: ROM / MKB-10 shown only if the Administrator turned them on
    from PySide6.QtCore import QTimer
    from sinoptik import template_versions         # P14: new template versions into the registry, behind the sign-in
    QTimer.singleShot(0, app, lambda: template_versions.register_quietly(db, protocols))
    from sinoptik import workplace
    from sinoptik.ui.auth_dialogs import sign_in
    workplace.load(db.conn)                          # v0.52: the workplace role of this PC (shared database)
    if theme.set_look(workplace.current_role()):     # the Skener PC is pink for everyone, sign-in window too
        theme.apply()
    windows = True
    while True:
        user = sign_in(db.users, db, windows=windows)
        if user is None:
            return 0
        why = workplace.refusal(user)                # the PC offers this level nothing (e.g. a lab PC)
        if why is None:
            break
        QMessageBox.information(None, "Radno mesto računara", why)
        windows = False
    theme.apply_for(user)                            # v0.55: this user's own look on this computer
    backups = BackupManager(db, active=cfg.server)
    from sinoptik.ui import server_setup             # server step: 14-day cleanup after a move, second backup folder
    server_setup.on_admin_start(db, user, backups, log=_log)
    if workplace.opens_scanner_board(user):          # v0.62: at the Skener PC the board of its orders is the program
        from sinoptik.ui.scanner_board import ScannerBoard
        win = ScannerBoard(db, user, standalone=True)
    elif workplace.opens_external(user):             # the technician at the Spoljašnji materijal PC: its reception
        from sinoptik.ui.external import ExternalWindow
        win = ExternalWindow(db, user, standalone=True, backups=backups)
    elif workplace.opens_grossing(user):             # the technician at the Grossing PC: the Makroskopija window
        win = MainWindow(protocols, db, user, backups, config=cfg)
    elif user.role == "technician":                  # the laboratory environment: the board is the whole program
        from sinoptik.ui.lab_window import LabWindow
        win = LabWindow(db, user, standalone=True, backups=backups)
    elif workplace.opens_nuclear(user):             # NM-2: Nuklearna medicina (its doctor; a resident on its PC)
        from sinoptik.ui.thyroid_window import ThyroidWindow
        win = ThyroidWindow(db, user, standalone=True, backups=backups)
    elif workplace.opens_gynecology(user):           # v0.151.0: the Ginekologija window is the gynaecologist's program
        from sinoptik.ui.gyn_window import GynWindow
        win = GynWindow(db, user, standalone=True, backups=backups)
    elif user.role == "radiologist":                 # Centar za imidžing dijagnostiku: the BI-RADS window only
        from sinoptik.ui.imaging_window import ImagingWindow
        win = ImagingWindow(db, user, standalone=True, backups=backups)
    else:
        win = MainWindow(protocols, db, user, backups, config=cfg)
    from sinoptik.ui import bugreport as bugreport_ui
    bugreport_ui.install(win, db, user)             # „Pomoć ▾” → „Prijavi grešku…”, Ctrl+Shift+G in every window
    win.show()
    update_ui.after_start(win, db, user, cfg, ddir)   # v0.54: drafts back, the 15 s check, offer to publish
    from sinoptik.ui import board as board_ui
    board_ui.install(win, db, user)                  # „Oglasna tabla (N)”, the box of must-read notices
    from sinoptik.ui import sop as sop_ui
    sop_ui.install(win, db, user)                    # „Procedure (N)”, the box of procedures still to be signed
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
