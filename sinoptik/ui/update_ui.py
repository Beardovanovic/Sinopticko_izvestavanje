"""Automatic update in the program (v0.54): the starter's window, the check of a running program, drafts that
survive a forced restart, and the Administrator's "Objavi verziju…". The logic is in sinoptik/update.py.

Running program: every UpdateWatcher tick (15 s) reads the manifest in the update folder and the schema of the open
database. A newer version that does not change the database is installed at the next start (a button in the
status bar restarts now). A forced one (the Administrator's choice, a version that changes the database, going
back, or a database already upgraded by another PC) restarts the program after a 60 s countdown:

  * the countdown does not run while a dictation is being recorded or transcribed;
  * a modal window that may hold typed input (anything other than a message, a file choice or the lock screen)
    stops the restart with a notice "close it to continue" – it is never closed by force;
  * the open case of every reporting window, including the technician's "Makroskopija…", is kept as a draft
    (fields and answers) in the user's data folder and opened again, unsaved, after the restart;
  * the imaging, O-RADS, Ginekologija, LI-RADS and thyroid windows save their draft quietly; one that cannot be
    saved (no patient ID yet, database busy) goes into the same drafts file and comes back at the next start (U2).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QSettings, Qt, QTimer
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout,
                               QLabel, QLineEdit, QMessageBox, QProgressDialog, QPushButton, QRadioButton,
                               QVBoxLayout, QWidget)

from .. import __version__, storage, update
from . import theme

DRAFT_FILE = "nacrt_pre_azuriranja.json"
DRAFT_DAYS = 7          # UR1b: a kept draft never expires; one older than this is offered back with a note of its age
CHECK_MS = 15_000
# SL3 (slow network share): the live refresh's general tick (15 s by default) looks for a published version at most
# this often, and reads the database's schema at most every SCHEMA_EVERY_S; a forced update still reaches every PC,
# a locked one too, within about LOOK_EVERY_S + one tick. check() itself (start, tests, "Proveri") always looks.
LOOK_EVERY_S = 30.0
SCHEMA_EVERY_S = 60.0
COUNTDOWN_S = 60
# modal windows that hold no typed input: closed before the restart (the lock screen: the case under it is drafted)
HARMLESS_MODAL = ("QMessageBox", "QProgressDialog", "QFileDialog", "LoginDialog", "ForcedUpdateNotice")


def _log(line: str) -> None:
    try:
        p = storage.machine_dir() / "sinoptik.log"
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {line}\n")
    except OSError:
        pass


def _schema() -> int:
    from ..db import SCHEMA_VERSION
    return SCHEMA_VERSION


def db_schema(db) -> int | None:
    try:
        return int(db.conn.execute("PRAGMA user_version").fetchone()[0])
    except Exception:  # noqa: BLE001 - network gone: the next tick tries again
        return None


# ---------------------------------------------------------------- background work with a progress window
def run_with_progress(parent, title: str, fn, show_at_once: bool = True, gate=None):
    """Runs fn(progress) in a thread while the window stays responsive; returns its result or raises its error.
    gate: a dict; the window is shown only once gate['show'] is True (the starter: only when installing)."""
    state = {"done": 0, "total": 0, "what": "", "result": None, "error": None, "finished": False}

    def progress(done, total, what):
        state.update(done=done, total=total, what=what)

    def work():
        try:
            state["result"] = fn(progress)
        except BaseException as e:  # noqa: BLE001 - shown to the user in the main thread
            state["error"] = e
        state["finished"] = True

    dlg = QProgressDialog(title, None, 0, 1000, parent)
    dlg.setWindowTitle("BRPIS")
    dlg.setWindowModality(Qt.ApplicationModal)
    dlg.setMinimumDuration(0)
    dlg.setCancelButton(None)
    dlg.setAutoClose(False)
    dlg.setAutoReset(False)
    from PySide6.QtCore import QEventLoop
    loop = QEventLoop()

    def tick():
        if gate is None or gate.get("show"):
            if not dlg.isVisible() and (show_at_once or gate is not None):
                dlg.show()
            t = state["total"]
            dlg.setLabelText(f"{title}\n{state['what']}" + (f" – {state['done'] * 100 // t} %" if t else ""))
            dlg.setValue(min(1000, state["done"] * 1000 // t) if t else 0)
        if state["finished"]:
            loop.quit()

    timer = QTimer(interval=100)
    timer.timeout.connect(tick)
    th = threading.Thread(target=work, daemon=True)
    th.start()
    timer.start()
    if not state["finished"]:
        loop.exec()
    timer.stop()
    dlg.close()
    th.join(timeout=1)
    if state["error"] is not None:
        raise state["error"]
    return state["result"]


# ---------------------------------------------------------------- the starter (first step of main.py)
def starter(app, ddir: Path, argv: list[str] | None = None) -> int | None:
    """Before the database is opened: installs a newer published version and starts it. Returns the exit code when
    another version was started (this one ends), None to go on with this version."""
    if update.hop_guard():
        return None
    code = update.code_dir()
    if not update.is_portable(code):
        return None
    try:
        cfg = storage.load_config(Path(ddir))
    except Exception:  # noqa: BLE001 - the database dialog explains configuration problems
        return None
    gate = {"show": False}

    def on_install(version):
        gate["show"] = True
        gate["version"] = version

    try:
        res = run_with_progress(None, "Instalira se nova verzija BRPIS-a (jednom, oko jednog minuta)…",
                                lambda progress: update.prepare(cfg, __version__, code, progress, log=_log,
                                                                on_install=on_install),
                                show_at_once=False, gate=gate)
    except Exception as e:  # noqa: BLE001 - never block the start
        _log(f"Ažuriranje: {e}")
        return None
    if res.error:
        QMessageBox.warning(None, "Nova verzija nije instalirana",
                            f"Nova verzija {res.version} nije instalirana na ovom računaru:\n{res.error}\n\n"
                            f"Pokreće se postojeća verzija {__version__}; pokušaće se ponovo pri sledećem pokretanju.")
        return None
    if res.target is None:
        return None
    try:
        update.spawn(res.target, list(sys.argv[1:] if argv is None else argv))
    except OSError as e:
        QMessageBox.warning(None, "Nova verzija", f"Verzija {res.version} nije mogla da se pokrene ({e}). "
                                                  f"Pokreće se verzija {__version__}.")
        return None
    return 0


def restart_program(args: list[str] | None = None) -> bool:
    """A new start of this program through its starter; the caller ends this one."""
    code = update.code_dir()
    cmd, env = update.restart_command(code, list(sys.argv[1:] if args is None else args))
    kw = {"cwd": str(code), "env": env}
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200
    try:
        subprocess.Popen(cmd, **kw)
        return True
    except OSError as e:
        _log(f"Ažuriranje: ponovno pokretanje nije uspelo: {e}")
        return False


def newer_schema(err, cfg) -> None:
    """open_database found a database upgraded by a newer program: say so, and update instead of failing."""
    try:
        m = update.read_manifest(update.update_folder(cfg))
    except update.UpdateError:
        m = None
    portable = update.is_portable(update.code_dir())
    if m is not None and m.version != __version__ and portable:
        text = (f"Baza je nadograđena novijom verzijom programa (šema {err.found}); ova verzija ({__version__}) "
                f"zna do šeme {err.known}.\n\nObjavljena je verzija {m.version}: program će je sada instalirati i "
                "pokrenuti.")
        r = QMessageBox.information(None, "Potrebna je nova verzija", text, QMessageBox.Ok | QMessageBox.Cancel)
        if r == QMessageBox.Ok:
            restart_program()
        return
    why = ("Folder za ažuriranje na serveru trenutno nije dostupan ili nova verzija još nije objavljena."
           if portable else "Ova kopija programa se ne ažurira sama (nije prenosiva verzija).")
    r = QMessageBox.critical(
        None, "Potrebna je nova verzija",
        f"Baza je nadograđena novijom verzijom programa (šema {err.found}); ova verzija ({__version__}) zna do šeme "
        f"{err.known} i ne sme da je menja.\n\n{why}\nAdministrator objavljuje verziju u Podešavanja → Objavi "
        "verziju…, na računaru sa novom verzijom.", QMessageBox.Retry | QMessageBox.Close)
    if r == QMessageBox.Retry:
        restart_program()


# ---------------------------------------------------------------- the queue for the database upgrade
def install_db_wait() -> None:
    """While another PC upgrades the shared database, this one shows who and since when, and waits (dblock)."""
    from .. import dblock
    state: dict = {}

    def wait(host: str, since: str, waited: float) -> bool:
        dlg = state.get("dlg")
        if dlg is None:
            dlg = QProgressDialog("", "Odustani", 0, 0)
            dlg.setWindowTitle("BRPIS – nadogradnja baze")
            dlg.setWindowModality(Qt.ApplicationModal)
            dlg.setMinimumDuration(0)
            dlg.show()
            state["dlg"] = dlg
        dlg.setLabelText(f"Baza se nadograđuje na novu verziju na računaru {host} (od {dblock._hm(since)}).\n"
                         f"Sačekajte – program se otvara čim se završi ({int(waited)} s).")
        for _ in range(5):
            QApplication.processEvents()
        return not dlg.wasCanceled()

    def done() -> None:
        dlg = state.pop("dlg", None)
        if dlg is not None:
            dlg.close()

    dblock.on_wait, dblock.on_done = wait, done


# ---------------------------------------------------------------- drafts kept across a forced restart
def _reporting_windows() -> list:
    from .main_window import MainWindow
    return [w for w in QApplication.topLevelWidgets() if isinstance(w, MainWindow)]


def window_draft(win) -> dict | None:
    """The unsaved open case of a reporting window (also the technician's Makroskopija window)."""
    if not getattr(win, "dirty", False) or getattr(win, "status", "") == "final":
        return None
    user = getattr(win, "user", None)
    return {
        "kind": "gross" if getattr(win, "grossing", False) else "report",
        "user": user.username if user is not None else None,
        "case_id": win.case_id, "rev": (win.case_row or {}).get("rev"),
        "protocol_id": win.f_protocol.currentData(Qt.UserRole),
        "case_number": win.f_case.text(), "patient_id": win.f_pid.text(), "pathologist": win.f_path.text(),
        "assigned_to": win.f_assign.currentData() if user is not None else None,
        "answers": win.answers, "saved": datetime.now().isoformat(timespec="seconds"), "version": __version__,
    }


def keep_drafts(ddir: Path, windows: list | None = None) -> int:
    """Writes the drafts of all open reporting windows; returns how many. The windows are then 'clean', so closing
    them asks nothing. A user's older reporting-window draft is replaced; drafts of the imaging, O-RADS, LI-RADS,
    Ginekologija and thyroid windows (U2) are kept."""
    windows = _reporting_windows() if windows is None else windows
    drafts = [d for d in (window_draft(w) for w in windows) if d]
    users = {x["user"] for x in drafts}
    old = [d for d in load_drafts(ddir) if d.get("kind") in RESCUE_KINDS or d.get("user") not in users]
    if drafts or old:
        p = Path(ddir) / DRAFT_FILE
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"drafts": old + drafts}, ensure_ascii=False, default=str), encoding="utf-8")
        os.replace(tmp, p)
    for w in windows:
        if window_draft(w):
            w.dirty = False
    return len(drafts)


def _read_drafts(p: Path) -> list[dict]:
    try:
        data = json.loads(Path(p).read_text(encoding="utf-8"))
        return [d for d in data.get("drafts", []) if isinstance(d, dict)]
    except (OSError, ValueError, AttributeError):
        return []


def fallback_file() -> Path:
    """The last place a draft goes at a forced restart when neither the database nor the drafts folder takes it
    (fix group 6): a file in the user's temporary folder; the next start reads it with the others and empties it."""
    import tempfile
    return Path(tempfile.gettempdir()) / "BRPIS" / DRAFT_FILE


def load_drafts(ddir: Path) -> list[dict]:
    """All kept drafts of this PC: the drafts file and the last-resort file of a forced restart. None expires
    (UR1b, fix group 6): an old one is offered back with a note of its age (draft_age_note)."""
    drafts = _read_drafts(Path(ddir) / DRAFT_FILE)
    for d in _read_drafts(fallback_file()):
        if d not in drafts:
            drafts.append(d)
    return drafts


def draft_age_note(d: dict) -> str:
    """„ Nacrt je star N dana.” for a draft kept longer than DRAFT_DAYS, else ""."""
    saved = _date(d.get("saved"))
    if saved == datetime.min:
        return ""
    days = (datetime.now() - saved).days
    if days < DRAFT_DAYS:
        return ""
    return f" Nacrt je sačuvan pre {days} dana ({saved:%d.%m.%Y.}) – proverite da li je još potreban."


def _date(s) -> datetime:
    try:
        return datetime.fromisoformat(str(s))
    except ValueError:
        return datetime.min


def _store_drafts(ddir: Path, drafts: list[dict]) -> None:
    p = Path(ddir) / DRAFT_FILE
    try:
        if drafts:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps({"drafts": drafts}, ensure_ascii=False, default=str), encoding="utf-8")
        else:
            p.unlink(missing_ok=True)
    except OSError:
        return                                           # the last-resort file stays until it can be moved
    try:
        fallback_file().unlink(missing_ok=True)          # its drafts are in the list just written (load_drafts)
    except OSError:
        pass


# ---------------------------------------------------------------- U2: drafts of the imaging and thyroid windows
# Code review of 22 Dec 2026 (U2), coordinator's design: every window that holds a draft keeps it across a forced
# update, a close from the lock screen and an account change. The window first saves it quietly to the database as
# before; when that cannot be done (no patient ID yet, the database busy or away, a conflict) the collected report is
# written here, in the same drafts file as the reporting window's, and offered back at the next start of that user.
RESCUE_KINDS = ("imaging", "orads", "gyn", "lirads", "thyroid")
RESCUE_TITLES = {"imaging": "BI-RADS", "orads": "O-RADS", "gyn": "Ginekologija", "lirads": "LI-RADS",
                 "thyroid": "nalaz štitaste žlezde"}
_DRAFT_DIR: Path | None = None


def set_draft_dir(ddir: Path | None) -> None:
    global _DRAFT_DIR
    _DRAFT_DIR = Path(ddir) if ddir else None


def _write_draft_file(p: Path, entry: dict, same) -> None:
    drafts = [d for d in _read_drafts(p) if not same(d)]
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"drafts": drafts + [entry]}, ensure_ascii=False, default=str), encoding="utf-8")
    os.replace(tmp, p)


def rescue(win, kind: str | None = None, ddir: Path | None = None, last_resort: bool = False) -> bool:
    """The window's unsaved report could not be saved quietly: it is kept in the drafts file of this PC and offered
    back after the next sign-in of the same user. True when it was written (the window may then close).
    last_resort (a forced restart, fix group 6): when the drafts folder is unknown or cannot be written, the draft
    goes to the user's temporary folder (fallback_file), which the next start reads too."""
    kind = kind or getattr(win, "RESCUE_KIND", None)
    watcher = getattr(win, "_update_watcher", None)
    ddir = ddir or _DRAFT_DIR or getattr(watcher, "ddir", None)
    if kind not in RESCUE_KINDS:
        _log(f"Nacrt ({kind}) nije sačuvan lokalno: nepoznata vrsta prozora")
        return False
    try:
        report = win.collect()
    except Exception:                                    # noqa: BLE001 - what the window holds, as it is
        report = getattr(win, "report", None)
    user = getattr(win, "user", None)
    entry = {"kind": kind, "user": user.username if user is not None else None,
             "saved": datetime.now().isoformat(timespec="seconds"), "version": __version__,
             "report": json.loads(json.dumps(dict(report or {}), ensure_ascii=False, default=str))}
    rid = entry["report"].get("id")

    def same(d):
        return (d.get("kind") == kind and d.get("user") == entry["user"] and rid is not None
                and (d.get("report") or {}).get("id") == rid)
    why = "nema foldera za nacrte"
    if ddir is not None:
        try:
            _write_draft_file(Path(ddir) / DRAFT_FILE, entry, same)
            _log(f"Nacrt ({kind}) nije mogao u bazu; sačuvan na ovom računaru do sledeće prijave")
            return True
        except OSError as e:
            why = str(e)
    if last_resort:
        try:
            _write_draft_file(fallback_file(), entry, same)
            _log(f"Nacrt ({kind}) nije mogao u bazu ni u folder nacrta ({why}); sačuvan u privremenom folderu "
                 f"{fallback_file()} do sledeće prijave")
            return True
        except OSError as e:
            why = f"{why}; privremeni folder: {e}"
    _log(f"Nacrt ({kind}) nije sačuvan lokalno: {why}")
    return False


def keep_report_draft(win, last_resort: bool = False) -> bool:
    """A reporting window (or the technician's Makroskopija) closes quietly and its open case could not be saved:
    the case goes into the drafts file as at a forced update and comes back at the next sign-in (fix group 6)."""
    d = window_draft(win)
    if d is None:
        return True
    ddir = _DRAFT_DIR or getattr(getattr(win, "_update_watcher", None), "ddir", None)
    places = ([Path(ddir) / DRAFT_FILE] if ddir is not None else []) + ([fallback_file()] if last_resort else [])
    for p in places:
        try:
            _write_draft_file(p, d, lambda x: (x.get("kind") == d["kind"] and x.get("user") == d["user"]
                                               and x.get("case_id") == d.get("case_id")))
            _log(f"Nacrt slučaja {d.get('case_number') or 'bez broja'} sačuvan na ovom računaru do sledeće prijave")
            win.dirty = False
            return True
        except OSError as e:
            _log(f"Nacrt slučaja nije sačuvan u {p}: {e}")
    return False


# UR1b: the Administrator's reporting window opens the window a kept draft belongs to (its method, the attribute)
_ADMIN_OPENS = {"imaging": ("show_imaging", "_imaging_win"), "gyn": ("show_gynecology", "_gyn_win"),
                "thyroid": ("show_nuclear", "_nuclear_win"), "orads": ("show_imaging", "_imaging_win"),
                "lirads": ("show_imaging", "_imaging_win")}


def _rescue_target(win, kind: str):
    """The window that takes back a draft of this kind: the window itself, the LI-RADS / O-RADS window it opens, or,
    for an Administrator whose program is the reporting window, the child window it opens (UR1b)."""
    if win is None:
        return None
    if getattr(win, "RESCUE_KIND", None) == kind:
        return win
    if kind == "lirads" and hasattr(win, "open_lirads"):
        return win.open_lirads()
    if kind == "orads" and hasattr(win, "show_orads"):
        win.show_orads()
        return getattr(win, "_orads_win", None)
    opens = _ADMIN_OPENS.get(kind)
    if opens is not None and hasattr(win, opens[0]) and not hasattr(win, "RESCUE_KIND"):
        getattr(win, opens[0])()                         # does nothing when the account may not open it
        child = getattr(win, opens[1], None)
        if child is None or not child.isVisible():
            return None
        return child if getattr(child, "RESCUE_KIND", None) == kind else _rescue_target(child, kind)
    return None


def restore_rescued(win, d: dict) -> str | None:
    """Opens a kept draft in its window, unsaved. None when no window of this program takes it (it stays kept)."""
    target = _rescue_target(win, d.get("kind"))
    if target is None or getattr(target, "dirty", False):
        return None
    report = dict(d.get("report") or {})
    target.load(report)
    target.dirty = True
    what = RESCUE_TITLES.get(d.get("kind"), "nalaz")
    pid = report.get("patient_id") or "bez ID pacijenta"
    return (f"Vraćen je nesačuvan {what} ({pid}) koji se pri zatvaranju nije mogao sačuvati u bazu. "
            f"Proverite ga i sačuvajte.{draft_age_note(d)}")


def restore_into(win, d: dict) -> str:
    """Opens the draft in a reporting window, unsaved (the title shows *). Returns a line for the user."""
    from ..auth import opens_case
    cid = d.get("case_id")
    note = ""
    row = win.db.get(cid) if cid else None
    if row and opens_case(win.user, row):
        win.open_case(cid)
        if d.get("rev") is not None and win.case_row.get("rev") != d.get("rev"):
            note = " Slučaj je u međuvremenu menjan na drugom računaru – proverite pre čuvanja."
    else:
        win.new_case(ask=False)
        cid = None
    idx = win.f_protocol.findData(d.get("protocol_id"), Qt.UserRole)
    if idx >= 0:
        win.f_protocol.blockSignals(True)
        win.f_protocol.setCurrentIndex(idx)
        win.f_protocol.blockSignals(False)
    for w, k in ((win.f_case, "case_number"), (win.f_pid, "patient_id"), (win.f_path, "pathologist")):
        w.blockSignals(True)
        w.setText(d.get(k) or "")
        w.blockSignals(False)
    if win.user is not None and cid is None:
        win._set_assigned(d.get("assigned_to"))
    win.answers = dict(d.get("answers") or {})
    win._set_form()
    win.dirty = True
    win._update_title()
    number = d.get("case_number") or "novi slučaj"
    return (f"Vraćen je nesačuvan rad iz pre ažuriranja ({number}). Proverite ga i sačuvajte.{note}"
            f"{draft_age_note(d)}")


def restore_drafts(win, ddir: Path) -> list[str]:
    """After the sign-in: the drafts of this user go back into the reporting window or the Makroskopija window."""
    user = getattr(win, "user", None)
    if user is None:
        return []
    drafts = load_drafts(ddir)
    mine = [d for d in drafts if d.get("user") == user.username]
    if not mine:
        return []
    from .main_window import MainWindow
    lines = []
    kept = []                                            # U2: drafts no window of this program takes stay kept
    for d in mine:
        if d.get("kind") in RESCUE_KINDS:
            try:
                line = restore_rescued(win, d)
            except Exception as e:  # noqa: BLE001 - a broken draft must not stop the program
                _log(f"Nacrt nije vraćen: {e}")
                line = None
            if line:
                lines.append(line)
            else:
                kept.append(d)
            continue
        target = None
        if isinstance(win, MainWindow):
            target = win
        elif d.get("kind") == "gross" and hasattr(win, "show_grossing"):
            win.show_grossing()
            target = getattr(win, "_gross_win", None)
        if target is None:
            continue
        try:
            lines.append(restore_into(target, d))
        except Exception as e:  # noqa: BLE001 - a broken draft must not stop the program
            _log(f"Ažuriranje: nacrt nije vraćen: {e}")
    _store_drafts(ddir, [d for d in drafts if d.get("user") != user.username] + kept)
    if lines:
        QMessageBox.information(win, "Nesačuvan rad je vraćen", "\n\n".join(lines))
    return lines


# ---------------------------------------------------------------- may the program restart now?
def busy_reason() -> str | None:
    """Work that must finish first (a dictation being recorded or transcribed); the countdown waits."""
    for w in QApplication.allWidgets():
        f = getattr(w, "update_busy", None)
        if callable(f):
            why = f()
            if why:
                return why
        if type(w).__name__ == "DictationBar" and getattr(w, "state", "idle") != "idle":
            return "diktiranje je u toku (snimanje ili prepis)"
    return None


def blocking_window() -> QWidget | None:
    """A modal window that may hold typed input: the restart waits until the user closes it."""
    d = QApplication.activeModalWidget()
    if d is None:
        return None
    names = {c.__name__ for c in type(d).__mro__}
    if names & set(HARMLESS_MODAL):
        return None
    return d


def _close_harmless_modals() -> None:
    for _ in range(10):
        d = QApplication.activeModalWidget()
        if d is None or blocking_window() is not None:
            return
        if isinstance(d, QDialog):
            d.reject()
        else:
            d.close()


class ForcedUpdateNotice(QDialog):
    """Stays on top; counts down, waits for dictation, asks to close windows with input; then restarts."""

    def __init__(self, watcher, notice: update.Notice, seconds: int = COUNTDOWN_S):
        super().__init__(None, Qt.Window | Qt.WindowStaysOnTopHint | Qt.WindowTitleHint | Qt.CustomizeWindowHint)
        self.watcher = watcher
        self.notice = notice
        self.remaining = seconds
        self.setWindowTitle("BRPIS – nova verzija")
        lay = QVBoxLayout(self)
        head = (f"Objavljena je verzija {notice.version} programa BRPIS." if notice.version
                else "Program mora ponovo da se pokrene.")
        self.head = QLabel(f"<b>{head}</b><br>{notice.reason}")
        self.head.setWordWrap(True)
        self.text = QLabel()
        self.text.setWordWrap(True)
        lay.addWidget(self.head)
        lay.addWidget(self.text)
        lay.addWidget(QLabel("Nesačuvan tekst otvorenog slučaja se čuva kao nacrt i vraća posle ponovnog pokretanja."))
        row = QHBoxLayout()
        row.addStretch(1)
        self.now = QPushButton("Ponovo pokreni sada")
        self.now.clicked.connect(self._now)
        row.addWidget(self.now)
        lay.addLayout(row)
        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        self.resize(460, 160)
        self.tick(count=False)

    def _now(self):
        self.remaining = 0
        self.tick(count=False)

    def tick(self, count: bool = True):
        busy = busy_reason()
        if busy:
            self.text.setText(f"Čeka se da se završi: {busy}. Posle toga se program ponovo pokreće za "
                              f"{self.remaining} s.")
            return
        if count and self.remaining > 0:
            self.remaining -= 1
        if self.remaining > 0:
            self.text.setText(f"Sačuvajte rad. Program će se ponovo pokrenuti za {self.remaining} s.")
            return
        block = blocking_window()
        if block is not None:
            title = block.windowTitle() or "otvoreni prozor"
            self.text.setText(f"Zatvorite prozor „{title}” (sačuvajte ili odustanite) – posle toga se program "
                              "odmah ponovo pokreće.")
            self.raise_()
            return
        self.timer.stop()
        self.text.setText("Program se ponovo pokreće…")
        self.watcher.restart()

    def closeEvent(self, e):          # noqa: N802 - forced: the notice stays until the restart
        e.ignore()

    def reject(self):
        pass


class UpdateWatcher(QObject):
    """Checks the update folder and the database schema every 15 s (part 1's live refresh can call check())."""

    def __init__(self, window, db, cfg, ddir: Path, interval_ms: int = CHECK_MS, start: bool = True):
        super().__init__(window)
        self.window = window
        self.db = db
        self.ddir = Path(ddir)
        self.cfg = cfg
        self.folder = update.update_folder(cfg) if cfg is not None else None
        self._trust: dict = {}                    # C29: (sha256, version, back) -> (problem or None, checked at)
        self.notice: update.Notice | None = None
        self.forced_dialog: ForcedUpdateNotice | None = None
        self.polite_widget: QWidget | None = None
        self._stamp = None
        self._manifest = None
        self.restarting = False
        self._ahead_tried: set[str] = set()       # finding 9: one background install per version per session
        self._ahead_stop = threading.Event()
        self._ahead_thread: threading.Thread | None = None
        self._looked_at: float | None = None     # SL3: the last look from the live refresh's tick
        self._schema_at: float | None = None      # SL3: the last read of the database's schema from that tick
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.stop_ahead)
        self.timer = QTimer(self, interval=interval_ms)
        self.timer.timeout.connect(self._tick)
        self.live = None
        if start and (self.folder is not None or db is not None):
            try:                                  # v0.52: the program's live refresh, at the general interval
                from . import live as live_ui     # (v0.59.1: never at the 2 s of the Makroskopija/Makroskop pair)
                self.live = live_ui.shared(db)
                self.live.paced.connect(self._on_paced)
            except Exception:  # noqa: BLE001 - no live refresh: an own 15 s timer
                self.live = None
                self.timer.start()

    def _on_paced(self) -> None:
        """The live refresh's general tick (SL3): a look at the published version at most every LOOK_EVERY_S, and
        the database's schema read with it at most every SCHEMA_EVERY_S, instead of both at every tick."""
        import time
        now = time.monotonic()
        if self._looked_at is not None and now - self._looked_at < LOOK_EVERY_S - 0.5:
            return
        self._looked_at = now
        schema = self._schema_at is None or now - self._schema_at >= SCHEMA_EVERY_S - 0.5
        if schema:
            self._schema_at = now
        self.check(schema=schema)

    def _tick(self) -> None:
        """The own 15 s timer (no live refresh) reads nothing while the shared database does not answer or the
        program closes or restarts (H1S, code review of v0.157.0); a locked PC still looks, so a forced update
        reaches it on the lock screen too (UR1)."""
        from . import dbguard, lockguard
        if dbguard.server_away() or lockguard.program_state() in (lockguard.QUIET_RESTART, lockguard.QUIET_CLOSE):
            return
        self.check()

    def _state(self, text: str | None) -> None:
        """What the Administrator sees for this PC (Objavi verziju…, Radna mesta)."""
        try:
            from .. import workplace
            workplace.set_state(self.db.conn, text)
        except Exception:  # noqa: BLE001 - only information
            pass

    def _read(self):
        if self.folder is None:
            return None
        p = self.folder / update.MANIFEST
        try:
            st = p.stat()
            stamp = (st.st_mtime_ns, st.st_size)
        except OSError:
            self._stamp, self._manifest = None, None
            return None
        if stamp != self._stamp:
            try:
                self._manifest = update.read_manifest(self.folder)
                self._stamp = stamp
            except update.UpdateError:
                return self._manifest            # being replaced right now: the next tick reads it
        return self._manifest

    def verify(self, m: update.Manifest) -> str | None:
        """C29: the published version is the Administrator's (its record in the database); checked again at most
        once a minute per publication, a refusal written to the log once."""
        import time
        key = (m.sha256, m.version, m.back)
        hit = self._trust.get(key)
        if hit is not None and time.monotonic() - hit[1] < 60:
            return hit[0]
        conn = getattr(self.db, "conn", None)
        if conn is not None:
            try:
                problem = update.release_problem(conn, m)
            except update.UpdateError as e:
                problem = str(e)
        else:
            problem = update.default_verifier(self.cfg)(m)
        if problem and (hit is None or hit[0] != problem):
            _log(f"Ažuriranje: {problem}")
        self._trust[key] = (problem, time.monotonic())
        return problem

    def _verify_in_thread(self):
        """The same check for the background install, through a connection of its own."""
        db, cfg = self.db, self.cfg
        if db is not None and getattr(db, "path", None) is not None:
            return lambda m: update.release_problem_at(db.path, getattr(db, "key", None), m)
        return update.default_verifier(cfg)

    def check(self, schema: bool = True) -> update.Notice | None:
        """schema=False (SL3, a paced look): the database's schema is not read this time."""
        if self.restarting:
            return None
        m = self._read()
        folder = self.folder if (m is not None or self._stamp is not None) else None   # SL3: no file, no 2nd look
        n = update.check(folder, __version__, _schema(),
                         db_schema(self.db) if (self.db is not None and schema) else None,
                         m=m, verify=self.verify)
        if n is not None and n.forced and n.version and not self._can_follow(n):
            n = update.Notice(n.version, False, "Ovaj računar novu verziju dobija noćnim zadatkom ili kada "
                                                "Administrator pokrene BRPIS.")
        if n is None:
            return None
        if not n.forced:
            self.install_ahead(n.version)
        if self.notice is not None and (self.notice.version, self.notice.forced) == (n.version, n.forced) and (
                self.forced_dialog is not None or self.polite_widget is not None):
            return n
        self.notice = n
        self._state(f"čeka prelazak na {n.version}" + (" (prinudno)" if n.forced else " (pri sledećem pokretanju)")
                    if n.version else "čeka ponovno pokretanje (baza je novija)")
        if n.forced:
            self._hide_polite()
            if self.forced_dialog is None:
                self.forced_dialog = ForcedUpdateNotice(self, n)
                self.forced_dialog.show()
        else:
            self._show_polite(n)
        return n

    def _can_follow(self, n: update.Notice) -> bool:
        """ST1: a forced restart helps only when this PC can install the version (its program folder can be written
        by this user) or already has it; otherwise the restart would only start the same version again, in a loop.
        A database already upgraded by a newer version still restarts (the old program cannot go on with it)."""
        code = update.code_dir()
        if not update.is_portable(code):
            return True
        if (self.db is not None and (db_schema(self.db) or 0) > _schema()):
            return True
        root = update.install_root(code)
        return bool(update.installed(root, n.version) or update.can_write(root))

    def install_ahead(self, version: str | None, run=update.install_ahead) -> bool:
        """A newly published version that is not forced is installed now, in the background at low priority, so
        the next start only switches (finding 9 of the speed review). It never switches or restarts this session,
        a failure is only logged (the next start installs the usual way), and it is tried once per version."""
        if (not version or self.restarting or self.folder is None or version in self._ahead_tried
                or (self.notice is not None and self.notice.forced)
                or (self._ahead_thread is not None and self._ahead_thread.is_alive())):
            return False
        self._ahead_tried.add(version)
        m = self._manifest if self._manifest is not None and self._manifest.version == version else None
        folder, stop, verify = self.folder, self._ahead_stop, self._verify_in_thread()

        def work():
            from .. import background
            try:
                with background.thread_background():
                    run(folder, __version__, _schema(), m=m, cancel=stop.is_set, log=_log, verify=verify)
            except Exception as e:  # noqa: BLE001 - never in the way of the running program
                _log(f"Ažuriranje unapred: {e!r}")

        self._ahead_thread = threading.Thread(target=work, name="BRPIS-instalacija-unapred", daemon=True)
        self._ahead_thread.start()
        return True

    def stop_ahead(self, wait_s: float = 3.0) -> None:
        """Stops a background install (restart, program end); it leaves only .part names."""
        self._ahead_stop.set()
        t = self._ahead_thread
        if t is not None and t.is_alive():
            t.join(wait_s)

    def _show_polite(self, n: update.Notice):
        self._hide_polite()
        bar = self.window.statusBar()
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(6, 0, 6, 0)
        lab = QLabel(f"Nova verzija {n.version}: instalira se pri sledećem pokretanju.")
        theme.set_tone(lab, "info")
        btn = QPushButton("Ponovo pokreni sada")
        btn.clicked.connect(self.restart_when_free)
        lay.addWidget(lab)
        lay.addWidget(btn)
        bar.addPermanentWidget(w)
        self.polite_widget = w

    def _hide_polite(self):
        if self.polite_widget is not None:
            self.window.statusBar().removeWidget(self.polite_widget)
            self.polite_widget.deleteLater()
            self.polite_widget = None

    def restart_when_free(self):
        busy = busy_reason()
        block = blocking_window()
        if busy or block is not None:
            QMessageBox.information(self.window, "Ponovno pokretanje",
                                    f"Sačekajte da se završi: {busy}." if busy else
                                    f"Prvo zatvorite prozor „{block.windowTitle()}”.")
            return
        self.restart()

    def restart(self, spawn=restart_program) -> bool:
        """Drafts, a new start through the starter, then this program ends (no window may ask questions)."""
        self.restarting = True
        from . import lockguard                   # UR1: every window of the program closes quietly from now on
        lockguard.set_program_state(lockguard.QUIET_RESTART)
        self.stop_ahead()
        self._state(f"ponovo se pokreće za verziju {self.notice.version}" if self.notice and self.notice.version
                    else "ponovo se pokreće")
        app = QApplication.instance()
        try:
            n = keep_drafts(self.ddir)
            if n:
                _log(f"Ažuriranje: sačuvano {n} nacrta pre ponovnog pokretanja")
        except OSError as e:
            self.restarting = False
            lockguard.set_program_state(None)
            QMessageBox.warning(self.window, "Ažuriranje", f"Nacrt nije sačuvan ({e}); sačuvajte slučaj ručno.")
            return False
        app.setQuitOnLastWindowClosed(False)
        if not spawn():
            self.restarting = False
            lockguard.set_program_state(None)
            app.setQuitOnLastWindowClosed(True)
            return False
        _close_harmless_modals()
        QTimer.singleShot(0, self, self._finish)
        return True

    def _finish(self):
        """UR1: the new program was started – this one ends whatever its windows say. The program's own window closes
        first (it closes the windows it owns, quietly, drafts kept), then every other window; a window that still
        refuses is hidden. The old program never stays open after the new one was started."""
        from . import lockguard
        lockguard.set_program_state(lockguard.QUIET_RESTART)
        if self.forced_dialog is not None:
            self.forced_dialog.timer.stop()
            self.forced_dialog.hide()
        for w in [self.window] + list(QApplication.topLevelWidgets()):
            try:
                if not lockguard.close_child(w, lockguard.QUIET_RESTART):
                    _log(f"Ažuriranje: prozor „{w.windowTitle()}” se nije zatvorio; program se ipak završava")
                    w.hide()
            except RuntimeError:
                pass
        QApplication.instance().quit()
        lockguard.set_program_state(None)         # every window is closed; the event loop ends at the next return


def after_start(win, db, user, cfg, ddir: Path) -> UpdateWatcher:
    """After the sign-in: drafts back, the 15 s check, and for an Administrator the offer to publish."""
    set_draft_dir(ddir)                           # U2: where a window keeps a draft it could not save
    restore_drafts(win, ddir)
    watcher = UpdateWatcher(win, db, cfg, ddir)
    watcher._state(None)                          # this PC runs the version it should
    win._update_watcher = watcher
    if user is not None and user.can("manage"):
        QTimer.singleShot(2500, win, lambda: offer_publish(win, db, cfg))
    QTimer.singleShot(1000, watcher, watcher.check)
    return watcher


# ---------------------------------------------------------------- publishing (Administrator)
def offer_publish(parent, db, cfg) -> bool:
    """An Administrator started a newer version than the published one: ask once to publish it for every PC."""
    folder = update.update_folder(cfg)
    if folder is None or not update.is_portable(update.code_dir()):
        return False
    try:
        m = update.read_manifest(folder)
    except update.UpdateError:
        return False
    if m is not None and (m.back or not update.newer(__version__, m.version)):
        return False
    settings = QSettings("IOV", "Sinoptik")
    if settings.value("update/offered") == __version__:
        return False
    settings.setValue("update/offered", __version__)
    published = f"objavljena je verzija {m.version}" if m else "nijedna verzija još nije objavljena"
    if QMessageBox.question(parent, "Objaviti novu verziju?",
                            f"Na ovom računaru je BRPIS {__version__}, a za ostale računare {published}.\n\n"
                            f"Objaviti verziju {__version__} za sve računare sada?") != QMessageBox.Yes:
        return False
    PublishDialog(db, cfg, parent, this_version=True).exec()
    return True


class PublishDialog(QDialog):
    def __init__(self, db, cfg, parent=None, this_version: bool = False):
        super().__init__(parent)
        self.db, self.cfg = db, cfg
        self.user = getattr(parent, "user", None)
        self.setWindowTitle("Objavi verziju za sve računare")
        self.resize(640, 380)
        lay = QVBoxLayout(self)
        self.folder = update.update_folder(cfg)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.info)
        self.pcs_label = QLabel()
        self.pcs_label.setWordWrap(True)
        self.pcs_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.pcs_label)
        frow = QHBoxLayout()
        self.folder_label = QLabel()
        self.folder_label.setWordWrap(True)
        change = QPushButton("Promeni folder…")
        change.clicked.connect(self.choose_folder)
        frow.addWidget(self.folder_label, 1)
        frow.addWidget(change)
        lay.addLayout(frow)
        self.portable = update.is_portable(update.code_dir())
        self.r_this = QRadioButton(f"Ova verzija ({__version__}, iz foldera programa na ovom računaru)")
        self.r_this.setEnabled(self.portable)
        self.r_zip = QRadioButton("Zip prenosive verzije:")
        zrow = QHBoxLayout()
        self.zip_path = QLineEdit()
        self.zip_path.setPlaceholderText("Sinoptik-X.Y.Z-portable-win64.zip")
        pick = QPushButton("Izaberi…")
        pick.clicked.connect(self.choose_zip)
        zrow.addWidget(self.r_zip)
        zrow.addWidget(self.zip_path, 1)
        zrow.addWidget(pick)
        lay.addWidget(self.r_this)
        lay.addLayout(zrow)
        (self.r_this if this_version and self.portable else self.r_zip).setChecked(True)
        self.forced = QCheckBox("Prinudno: otvoreni programi se ponovo pokreću posle 60 s (inače pri sledećem "
                                "pokretanju). Verzija koja menja bazu je uvek prinudna.")
        self.forced.setChecked(True)
        lay.addWidget(self.forced)
        lay.addStretch(1)
        bb = QDialogButtonBox()
        self.b_publish = bb.addButton("Objavi", QDialogButtonBox.AcceptRole)
        self.b_back = bb.addButton("Vrati prethodnu verziju", QDialogButtonBox.ActionRole)
        bb.addButton("Zatvori", QDialogButtonBox.RejectRole)
        self.b_publish.clicked.connect(self.do_publish)
        self.b_back.clicked.connect(self.do_back)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.refresh()

    def refresh(self):
        self.manifest = None
        err = ""
        try:
            self.manifest = update.read_manifest(self.folder)
        except update.UpdateError as e:
            err = str(e)
        m = self.manifest
        self.schema = db_schema(self.db) if self.db is not None else None
        lines = [f"Ovaj računar: BRPIS {__version__} (šema baze {_schema()}); baza je na šemi "
                 f"{self.schema if self.schema is not None else '?'}."]
        if m:
            when = m.date.replace("T", " ")
            lines.append(f"Objavljena verzija: {m.version} (šema {m.schema}), {when}, objavio {m.by or '?'} na "
                         f"{m.host or '?'}" + (" – povratak na stariju verziju" if m.back else "")
                         + (", prinudno" if m.forced else "") + ".")
            if m.previous:
                lines.append(f"Prethodna: {m.previous.version} (šema {m.previous.schema}).")
            problem = self._trust_problem(m)
            if problem:
                lines.append(f"PAŽNJA: {problem}")
        else:
            lines.append(err or "Nijedna verzija još nije objavljena.")
        self.info.setText("\n".join(lines))
        self.pcs_label.setText(pcs_text(self.db, m.version if m else None))
        self.folder_label.setText(f"Folder za ažuriranje: {self.folder}" if self.folder else
                                  "Folder za ažuriranje nije podešen (baza je samo na ovom računaru).")
        ok_back = update.can_go_back(m, self.schema)
        self.b_back.setEnabled(ok_back and self.folder is not None)
        self.b_back.setText(f"Vrati prethodnu verziju ({m.previous.version})" if m and m.previous
                            else "Vrati prethodnu verziju")
        if m and m.previous and not ok_back:
            self.b_back.setToolTip("Baza je već nadograđena novijom verzijom – povratak više nije moguć.")
        self.b_publish.setEnabled(self.folder is not None)

    def choose_folder(self):
        f = QFileDialog.getExistingDirectory(self, "Folder za ažuriranje (na serveru)", str(self.folder or ""))
        if not f:
            return
        try:
            storage.set_ini_value("azuriranje", "folder", f)
        except storage.StorageError as e:
            QMessageBox.warning(self, "Folder za ažuriranje", str(e))
            return
        self.folder = Path(f)
        self.refresh()

    def choose_zip(self):
        f, _ = QFileDialog.getOpenFileName(self, "Prenosiva verzija BRPIS-a", self.zip_path.text(),
                                           "Zip (*.zip)")
        if f:
            self.zip_path.setText(f)
            self.r_zip.setChecked(True)

    def _who(self) -> str:
        return self.user.display if self.user is not None else ""

    def _trust_problem(self, m) -> str | None:
        """C29: is the published version recorded in the database as published by an Administrator?"""
        conn = getattr(self.db, "conn", None)
        if conn is None:
            return None
        try:
            return update.release_problem(conn, m)
        except update.UpdateError as e:
            return str(e)

    def _record(self):
        """C29: writes the Administrator's record of a publication, through a connection of its own (publishing
        runs in a background thread); None without a database (nothing to record)."""
        db = self.db
        if db is None or getattr(db, "path", None) is None:
            return None
        who, host = self._who(), storage.hostname()
        login = getattr(self.user, "username", "") or ""
        by = f"{who} ({login})" if login and login != who else who
        return lambda r, back: update.record_release_at(db.path, getattr(db, "key", None), r, back=back, by=by,
                                                        host=host)

    def _confirm(self, purpose: str) -> bool:
        """SD1: publishing a version to every PC asks the Administrator's BRPIS password again."""
        if self.db is None:
            return True
        from .auth_dialogs import confirm_admin
        return confirm_admin(self, self.db.users, self.user, purpose)

    def do_publish(self):
        local = Path(self.ddir_for_pack())
        record = self._record()

        def work(progress):
            if self.r_this.isChecked():
                src = local / update.ZIP_NAME.format(v=__version__)
                update.pack_folder(update.code_dir(), src, progress)
            else:
                src = Path(self.zip_path.text().strip())
                if not src.is_file():
                    raise update.UpdateError("Izaberite zip prenosive verzije.")
            try:
                return update.publish(src, self.folder, by=self._who(), host=storage.hostname(),
                                      forced=self.forced.isChecked(), db_schema=self.schema,
                                      allow_older=self._older_ok, progress=progress, record=record)
            finally:
                if self.r_this.isChecked():
                    src.unlink(missing_ok=True)

        self._older_ok = False
        if self.r_zip.isChecked():
            try:
                info = update.inspect_zip(Path(self.zip_path.text().strip()))
            except update.UpdateError as e:
                QMessageBox.warning(self, "Objavi verziju", str(e))
                return
            if self.manifest is not None and update.vkey(info.version) < update.vkey(self.manifest.version):
                if QMessageBox.question(self, "Starija verzija",
                                        f"Objavljena je novija verzija {self.manifest.version}. Vratiti sve računare na "
                                        f"{info.version}?") != QMessageBox.Yes:
                    return
                self._older_ok = True
        if not self._confirm("Objavljivanje verzije programa za sve računare."):
            return
        try:
            m = run_with_progress(self, "Objavljivanje verzije…", work)
        except (update.UpdateError, OSError) as e:
            QMessageBox.warning(self, "Objavi verziju", f"Verzija nije objavljena:\n{e}")
            return
        _log(f"Ažuriranje: objavljena verzija {m.version} ({'prinudno' if m.forced else 'pri sledećem pokretanju'})")
        QMessageBox.information(self, "Objavi verziju",
                                f"Verzija {m.version} je objavljena. Otvoreni programi je vide pri sledećoj proveri "
                                "(do 15 s), ostali računari pri pokretanju.")
        self.refresh()

    def ddir_for_pack(self) -> Path:
        from PySide6.QtCore import QStandardPaths
        return Path(QStandardPaths.writableLocation(QStandardPaths.AppDataLocation)) / "azuriranje"

    def do_back(self):
        m = self.manifest
        if not m or not m.previous:
            return
        if QMessageBox.question(self, "Vrati prethodnu verziju",
                                f"Svi računari se vraćaju na verziju {m.previous.version} (prinudno, posle 60 s). "
                                "Nastaviti?") != QMessageBox.Yes:
            return
        if not self._confirm("Vraćanje svih računara na prethodnu verziju programa."):
            return
        try:
            conn = getattr(self.db, "conn", None)
            known = (lambda r: update.recorded(conn, r.sha256, r.version)) if conn is not None else None
            nm = update.go_back(self.folder, by=self._who(), host=storage.hostname(), db_schema=self.schema,
                                record=self._record(), known=known)
        except (update.UpdateError, OSError) as e:
            QMessageBox.warning(self, "Vrati prethodnu verziju", str(e))
            return
        _log(f"Ažuriranje: vraćena verzija {nm.version}")
        QMessageBox.information(self, "Vrati prethodnu verziju", f"Objavljena je verzija {nm.version}.")
        self.refresh()


def pcs_text(db, published: str | None) -> str:
    """v0.52 workplaces: which PC runs which version (the Administrator sees who has not updated yet)."""
    try:
        from .. import workplace
        rows = workplace.pcs(db.conn)
    except Exception:  # noqa: BLE001 - older database or no access: nothing to show
        return ""
    if not rows:
        return ""
    out = ["Računari:"]
    for r in rows:
        v = r.get("version") or "?"
        mark = "" if not published or v == published else "  ← nije na objavljenoj verziji"
        seen = (r.get("last_seen") or "").replace("T", " ")[:16]
        status = "uključen" if r.get("online") else f"isključen, poslednji put {seen or '?'} UTC"
        state = f", {r['state']}" if r.get("state") else ""
        out.append(f"  {r['host']} – {v} ({status}{state}){mark}")
    return "\n".join(out)


def show_publish(win) -> None:
    user = getattr(win, "user", None)
    if user is None or not user.can("manage"):
        return
    PublishDialog(win.db, getattr(win, "config", None) or getattr(win.db, "config", None), win).exec()
