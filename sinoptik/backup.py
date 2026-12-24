"""Daily verified backups of the case database (no Qt here).

- Copy: SQLite online backup API (safe while people work), then PRAGMA integrity_check and a case count
  compared with the live database; the copy is zipped as sinoptik_YYYY-MM-DD_HHMM.zip and every attempt
  is recorded in the `backups` table.
- When: first start of the day and at closing if the last good backup is older than 24 h, plus
  `Sinoptik.exe --backup` for a Windows scheduled task; a lock in the settings table stops two PCs
  backing up at the same time.
- Where: a folder on a different disk than the database (setting "backup_dir").
- Kept: newest copy of each day for 14 days, of each week for 8 weeks, of each month for 12 months,
  and of each year indefinitely.
- Readable safety net: once a week every finalized report is exported as plain text and JSON.
- Encrypted database (v0.19): copies are encrypted with the same key; restoring needs that key.
- Shared database (v0.19): only the PC marked as server (`active=True`) makes backups; the others only
  show the status, which they read from the shared `backups` table.
- Server step (coordinator design 5 Dec 2026): an encrypted database never writes the readable export as plain
  text – once a week it goes into that day's backup zip as `izvestaji.sifrovano` (AES-GCM, a key derived from the
  database key, checked after writing); a plain export is only the Administrator's own action
  (`export_reports_plain`). An optional second folder (setting "backup_mirror_dir", e.g. a share on another PC) gets
  a checked copy of every good backup; a failure is kept in "backup_mirror_error" for the Administrator's next start
  and never stops the backup itself.
- Worker thread (PR B, speed review 6 Dec 2026): the start-of-day copy runs in a thread of its own with its own
  database connection (start_background), so the window stays usable; it copies in steps (STEP_PAGES pages,
  storage.backup_into) so other computers can save between the steps. The zip is written under a ".part" name
  and renamed only when it is complete, so a copy cut short (program closed, PC switched off) never looks like a
  backup. The copy on closing and the scheduled one stay as they were; a run() while the worker is busy waits for
  it first.
- Group 7 (24 Dec 2026, pre-pilot restore drill R1-R9 and ten-PC stress test F1-F3; coordinator's design): the 02:00
  copy (kind "scheduled", nobody works) is the copy of record and stays one step. Every daytime copy – start of day,
  closing, "Napravi kopiju sada", before a restore or an import – is best effort: STEP_PAGES pages per step with a
  short pause after each, so no save on another PC waits behind it; NO fall-back to one step: a copy that keeps
  starting over (colleagues save) gives up after a time limit and is recorded as "rad u toku", which is not an error
  while the last good copy is younger than 24 h. The copy is checked against itself (integrity_check, SQLCipher's
  check of every page, its own case count), never against a count taken before it (R1/F1: a copy made while a
  colleague saves is good). An automatic daytime copy that does not succeed is tried once more RETRY_MINUTES later,
  at most AUTO_TRIES times a day; then the status line and the Administrator say why (attention()). The night task
  writes a small status file beside the database (NIGHT_FILE, no patient data), so a night that could not even open
  the database (key file lost, R3) shows on every PC. A copy never carries the backup lock (R7); an unreachable
  folder is a BackupError that is recorded (R6); a restore keeps this computer's backup folders (R5).
"""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

from . import storage

KEEP_DAYS, KEEP_WEEKS, KEEP_MONTHS = 14, 8, 12
WARN_HOURS, ALARM_DAYS = 48, 7
LOCK_MINUTES = 30
NAME = re.compile(r"^sinoptik_(\d{4}-\d{2}-\d{2})_(\d{4})(?:_[\w-]+)?\.zip$")
MIRROR_KEY, MIRROR_ERROR_KEY = "backup_mirror_dir", "backup_mirror_error"
REPORTS_MEMBER = "izvestaji.sifrovano"   # the weekly readable export of an encrypted database, inside the zip
REPORTS_MAGIC = b"BRIZ1"
EXPORT_DAYS = 7
STEP_PAGES = 64                          # group 7 (F2/F3): pages per step of every daytime copy (256 KB of 4 KB pages)
DAY_GIVE_UP_S = 10 * 60                  # a daytime copy that kept starting over gives up after this (no one step)
CLOSE_GIVE_UP_S = 2 * 60                 # … and when the program closes (the window waits for it)
RETRY_MINUTES = 60                       # an automatic daytime copy that did not succeed: one more try this much later
AUTO_TRIES = 2                           # … at most this many automatic daytime tries a day
DAY_HOURS = 24                           # "rad u toku" is not an error while the last good copy is younger than this
BUSY = "rad u toku"                      # the message of a copy that gave up because colleagues kept saving
NIGHT_FILE = "_nocna_kopija.json"        # R3: <stem of the database> + this, beside the database
WARNED_KEY = "backup_warned"             # settings: the problem the Administrator was last warned about
PART = ".part"                           # a zip still being written


class _WorkerDB:
    """What a BackupManager needs of CaseDB, on a connection of the worker thread's own (an sqlite connection
    may only be used by the thread that opened it)."""

    def __init__(self, path: Path, key: bytes | None):
        self.path, self.key = Path(path), key
        self.conn = storage.connect(self.path, key)

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0]

    def setting(self, key: str, default: str | None = None) -> str | None:
        r = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return r[0] if r and r[0] is not None else default

    def set_setting(self, key: str, value: str | None) -> None:
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, value))

    def addenda(self, case_id: int) -> list[dict]:
        from .db import CaseDB
        return CaseDB.addenda(self, case_id)

    def full_report(self, case_id: int) -> str:
        from .db import CaseDB
        return CaseDB.full_report(self, case_id)

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:                       # noqa: BLE001
            pass


class BackupError(Exception):
    pass


class BackupBusy(BackupError):
    """Group 7: a daytime copy gave up because colleagues kept saving (not a fault; repeat it when fewer work)."""


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _drop_old_parts(folder: Path, hours: float = 2) -> None:
    """Zips left half-written by a copy that was cut short (older than `hours`: never a copy still running)."""
    limit = datetime.now().timestamp() - hours * 3600
    for f in folder.glob(f"sinoptik_*.zip{PART}"):
        try:
            if f.stat().st_mtime < limit:
                f.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------- R3: the night task's own status file
def night_file(db_path: str | Path) -> Path:
    p = Path(db_path)
    return p.with_name(p.stem + NIGHT_FILE)


def write_night_status(db_path: str | Path, ok: bool, message: str) -> None:
    """The 02:00 task notes its outcome beside the database: time, ok, computer, message – never patient data. Every
    PC reads it (status), also when the task could not open the database at all (a lost key file, R3)."""
    try:
        night_file(db_path).write_text(json.dumps(dict(at=_now().isoformat(), ok=bool(ok), host=storage.hostname(),
                                                       message=message), ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def read_night_status(db_path: str | Path) -> dict | None:
    try:
        d = json.loads(night_file(db_path).read_text(encoding="utf-8"))
        d["at"] = datetime.fromisoformat(d["at"])
        return d
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _when(at: datetime) -> str:
    return f"{at:%d.%m.%Y. %H:%M}"


class BackupManager:
    def __init__(self, db, backup_dir: str | Path | None = None, active: bool = True):
        self.db = db
        self._dir = Path(backup_dir) if backup_dir else None
        self.active = active          # False on workstations of a shared database
        self.pages: int | None = STEP_PAGES   # group 7: every daytime copy in steps; the 02:00 one in one step
        self.give_up_s: float = DAY_GIVE_UP_S
        self.on_progress = None       # (text, done, total), from the thread that copies (group 7: the progress bar)
        self._worker: threading.Thread | None = None
        self._deadline: float | None = None    # time.monotonic() by which a running copy gives up (closing)
        self.last_result: dict | Exception | None = None    # what the last background run ended with

    # ------------------------------------------------------------ settings
    @property
    def folder(self) -> Path | None:
        if self._dir:
            return self._dir
        d = self.db.setting("backup_dir")
        return Path(d) if d else None

    def set_folder(self, path: str | Path) -> None:
        p = Path(path).resolve()
        if p == self.db.path.parent.resolve():
            raise BackupError("Rezervne kopije ne smeju biti u istom folderu kao baza – izaberite drugi disk.")
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError as e:                     # R6
            raise BackupError(f"Folder za rezervne kopije nije dostupan: {p} ({e}).") from None
        self.db.set_setting("backup_dir", str(p))

    # ------------------------------------------------------------ status
    def last_good(self) -> datetime | None:
        r = self.db.conn.execute("SELECT MAX(at) FROM backups WHERE ok=1").fetchone()
        return datetime.fromisoformat(r[0]) if r and r[0] else None

    def needed(self, hours: int = 24) -> bool:
        last = self.last_good()
        return last is None or _now() - last > timedelta(hours=hours)

    def last_failure(self) -> dict | None:
        """The newest attempt that did not succeed after the last good copy: {at, kind, message, busy}, or None."""
        r = self.db.conn.execute(
            "SELECT at, kind, message FROM backups WHERE ok=0 AND at > COALESCE((SELECT MAX(at) FROM backups"
            " WHERE ok=1), '') ORDER BY at DESC, id DESC LIMIT 1").fetchone()
        if not r:
            return None
        msg = r[2] or ""
        return dict(at=datetime.fromisoformat(r[0]), kind=r[1], message=msg, busy=msg.startswith(BUSY))

    def night_problem(self) -> dict | None:
        """The 02:00 task's status file when its last run failed after the last good copy (R3), else None."""
        d = read_night_status(self.db.path)
        if not d or d.get("ok"):
            return None
        last = self.last_good()
        return d if last is None or d["at"] > last else None

    def _assess(self) -> tuple[str, str, bool]:
        """(level, text, attention): attention = the Administrator must be told (a real fault, or no good copy for
        more than DAY_HOURS after a daytime copy could not be made)."""
        if not self.folder:
            return "alarm", "Rezervne kopije: folder nije podešen", False      # red since v0.19; no new box
        last = self.last_good()
        tail = f" – poslednja uspešna: {_when(last)}" if last else " – još nijedna uspešna"
        night = self.night_problem()
        if night:
            return ("alarm", f"Noćna kopija nije uspela ({_when(night['at'])}): {night.get('message') or '?'}{tail}",
                    True)
        fail = self.last_failure()
        old = last is None or _now() - last > timedelta(hours=DAY_HOURS)
        if fail and fail["busy"]:
            text = f"Dnevna kopija nije napravljena ({fail['at']:%H:%M}) jer se radilo u bazi{tail}"
            return ("alarm", text, True) if old else ("ok", text, False)
        if fail:
            msg = fail["message"].removeprefix("ne može da se otvori ")
            return "alarm", f"Rezervna kopija nije uspela ({_when(fail['at'])}): {msg}{tail}", True
        if last is None:
            return "alarm", "Rezervne kopije: još nijedna uspešna", False
        age = _now() - last
        text = f"Poslednja rezervna kopija: {_when(last)}"
        if age > timedelta(days=ALARM_DAYS):
            return "alarm", text, False
        if age > timedelta(hours=WARN_HOURS):
            return "warn", text, False
        return "ok", text, False

    def status(self) -> tuple[str, str]:
        """(level, text): level ok | warn (orange, > 48 h) | alarm (red: > 7 days, never, no folder, a failed copy,
        a failed night, or a daytime copy that could not be made while the last good one is older than 24 h)."""
        level, text, _ = self._assess()
        return level, text

    def attention(self) -> str | None:
        """What the Administrator must be told about the backups now (group 7), or None."""
        level, text, need = self._assess()
        return text if need else None

    def warn_once(self) -> str | None:
        """attention() the first time this problem is seen (one warning per problem, kept in the shared settings);
        None when there is nothing new to tell."""
        text = self.attention()
        if not text:
            return None
        mark = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
        if self.db.setting(WARNED_KEY) == mark:
            return None
        self.db.set_setting(WARNED_KEY, mark)
        return text

    def auto_tries_today(self) -> int:
        """Automatic daytime tries since midnight that did not succeed (after the last good copy)."""
        midnight = _now().replace(hour=0, minute=0, second=0).isoformat()
        return self.db.conn.execute(
            "SELECT COUNT(*) FROM backups WHERE ok=0 AND kind='auto' AND at >= ? AND at > COALESCE((SELECT MAX(at)"
            " FROM backups WHERE ok=1), '')", (midnight,)).fetchone()[0]

    def auto_allowed(self) -> bool:
        """An automatic daytime copy is due: none good for 24 h, and fewer than AUTO_TRIES tries today (group 7:
        never tried again and again in a loop)."""
        return self.needed() and self.auto_tries_today() < AUTO_TRIES

    # ------------------------------------------------------------ lock
    def _acquire(self, holder: str) -> bool:
        conn = self.db.conn
        with conn:
            r = conn.execute("SELECT value FROM settings WHERE key='backup_lock'").fetchone()
            if r and r[0]:
                who, until = r[0].split("|", 1)
                if datetime.fromisoformat(until) > _now() and who != holder:
                    return False
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('backup_lock', ?)",
                         (f"{holder}|{(_now() + timedelta(minutes=LOCK_MINUTES)).isoformat()}",))
        return True

    def _release(self) -> None:
        self.db.set_setting("backup_lock", None)

    # ------------------------------------------------------------ backup in a worker thread (PR B)
    @property
    def busy(self) -> bool:
        return self._worker is not None and self._worker.is_alive()

    def start_background(self, kind: str = "auto", on_done=None, on_progress=None) -> bool:
        """Starts run(kind) and the weekly export in a worker thread with its own connection. on_done(result) is
        called from that thread with the backup record (dict) or the exception; on_progress(text, done, total) during
        the copy (group 7: "Napravi kopiju sada" shows it). False when one is running already.
        The thread is not a daemon: a program closed during the copy waits for it – at most CLOSE_GIVE_UP_S, see
        run()."""
        if self.busy:
            return False
        folder, path, key, active = self.folder, self.db.path, self.db.key, self.active
        pages, give_up = self.pages, self.give_up_s
        self._deadline = None

        def work():
            result: dict | Exception
            wdb = None
            try:
                wdb = _WorkerDB(path, key)
                bm = BackupManager(wdb, folder, active=active)
                bm.pages, bm.give_up_s, bm.on_progress = pages, give_up, on_progress
                bm._deadline_of = lambda: self._deadline       # closing the program shortens the copy (run())
                result = bm.run(kind)
                try:                            # C15: the readable export is best effort, never a failed backup
                    bm.export_reports()
                except Exception as e:          # noqa: BLE001 - noted with the good copy; tried again next time
                    result = dict(result, message=f"ok; nedeljni izvoz izveštaja nije napravljen ({e})")
            except Exception as e:              # noqa: BLE001 - reported to the window like a failed run()
                result = e if isinstance(e, BackupError) else BackupError(f"Rezervna kopija nije uspela: {e}")
            finally:
                if wdb is not None:
                    wdb.close()
            self.last_result = result
            if on_done is not None:
                try:
                    on_done(result)
                except Exception:               # noqa: BLE001 - the window is gone
                    pass

        self.last_result = None
        self._worker = threading.Thread(target=work, name="rezervna-kopija", daemon=False)
        self._worker.start()
        return True

    def wait(self, timeout: float | None = None) -> bool:
        """Waits for the worker thread; True when none is running (any more)."""
        w = self._worker
        if w is not None and w.is_alive() and w is not threading.current_thread():
            w.join(timeout)
        return not self.busy

    def stop_soon(self, seconds: float | None = None) -> None:
        """The worker's copy gives up within `seconds` (default CLOSE_GIVE_UP_S) if it has not finished by then (the
        program closes)."""
        end = time.monotonic() + (CLOSE_GIVE_UP_S if seconds is None else seconds)
        self._deadline = end if self._deadline is None else min(self._deadline, end)

    _deadline_of = None                         # the worker's copy: where to read the deadline set by stop_soon

    def _deadline_now(self) -> float | None:
        f = self._deadline_of
        own = self._deadline
        other = f() if f is not None else None
        if own is None:
            return other
        return own if other is None else min(own, other)

    def _progress(self, text: str, done: int = 0, total: int = 0) -> None:
        if self.on_progress is not None:
            try:
                self.on_progress(text, done, total)
            except Exception:                   # noqa: BLE001 - a closed window never stops the copy
                pass

    # ------------------------------------------------------------ backup
    def run(self, kind: str = "auto", holder: str | None = None) -> dict:
        """One backup now. kind: auto (start of day, closing), manual, scheduled (02:00: one step), pre-restore,
        pre-import. A run() while the worker copies waits for it (an "auto" one gives it CLOSE_GIVE_UP_S more and
        then returns or raises its result instead of copying again)."""
        if self.busy:                           # PR B: the start-of-day copy is still running in its thread
            if kind == "auto":
                self.stop_soon()
            self.wait()
            if kind == "auto":
                if isinstance(self.last_result, dict) and not self.needed():
                    return self.last_result
                if isinstance(self.last_result, BackupError):
                    raise self.last_result
        if kind == "auto" and not self.auto_allowed():
            raise BackupError("Automatska dnevna kopija danas se više ne pokušava – "
                              + (self.attention() or "poslednja kopija je dovoljno nova."))
        folder = self.folder
        if not folder:
            raise BackupError("Folder za rezervne kopije nije podešen (Podešavanja → Rezervne kopije).")
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:                    # R6: a message and a record, never a raw OSError
            msg = f"Folder za rezervne kopije nije dostupan: {folder} ({e})"
            self._record(dict(at=_now().isoformat(), file="", size=0, cases=0, ok=0, kind=kind, message=msg))
            raise BackupError(msg + ".") from None
        holder = holder or f"{os.environ.get('COMPUTERNAME', 'pc')}:{os.getpid()}"
        if not self._acquire(holder):
            raise BackupError("Rezervnu kopiju upravo pravi drugi računar.")
        try:
            rec = self._run(folder, kind)
        finally:
            self._release()
        self._progress("Kopija se prenosi u drugi folder…")
        self.mirror(Path(rec["file"]))
        return rec

    def _record(self, rec: dict) -> None:
        with self.db.conn:
            self.db.conn.execute("INSERT INTO backups (at, file, size, cases, ok, kind, message)"
                                 " VALUES (:at, :file, :size, :cases, :ok, :kind, :message)", rec)

    def _copy(self, raw: Path, kind: str) -> None:
        """The database into the file `raw`: one step at 02:00 (nobody works), in steps during the day."""
        if kind == "scheduled":
            self._progress("Kopiranje baze…")
            storage.copy_database(self.db.conn, raw, self.db.key)
            return

        def progress(done, total, restarts):
            again = f" (počinje iznova: {restarts}× – drugi računari čuvaju promene)" if restarts else ""
            self._progress(f"Kopiranje baze…{again}", done, total)
        closing = kind == "auto" and self._deadline_of is None    # "auto" outside the worker: the program closes
        give_up = min(self.give_up_s, CLOSE_GIVE_UP_S) if closing else self.give_up_s   # noqa: E501
        storage.copy_database(self.db.conn, raw, self.db.key, pages=self.pages or STEP_PAGES, give_up_s=give_up,
                              progress=progress, deadline=self._deadline_now)

    def _run(self, folder: Path, kind: str) -> dict:
        at = _now()
        suffix = "" if kind in ("auto", "scheduled", "manual") else f"_{kind}"
        name = f"sinoptik_{at:%Y-%m-%d_%H%M}{suffix}"
        zpath = folder / f"{name}.zip"
        n = 1
        while zpath.exists():
            zpath = folder / f"{name}-{n}.zip"
            n += 1
        _drop_old_parts(folder)
        part = zpath.with_name(zpath.name + PART)
        rec = dict(at=at.isoformat(), file="", size=0, cases=0, ok=0, kind=kind, message="")
        ok, msg, size, copied = False, "", 0, 0
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / f"{name}.db"
            try:
                self._copy(raw, kind)
            except storage.CopyGaveUp as e:
                if e.stopped:                           # the program closed: not an attempt that failed
                    raise BackupError("Rezervna kopija je prekinuta pri zatvaranju programa.") from None
                self._record(dict(rec, message=f"{BUSY}: {e}"))
                raise BackupBusy(f"Rezervna kopija nije napravljena jer se upravo radi u bazi: {e} Ponovite je kada "
                                 "manje ljudi radi (npr. posle radnog vremena).") from None
            except (storage.StorageError, *storage.Errors) as e:
                self._record(dict(rec, message=f"kopiranje nije uspelo: {e}"))
                raise BackupError(f"Kopiranje baze nije uspelo: {e}") from e
            self._progress("Provera kopije…")
            _clear_lock(raw, self.db.key)               # R7: a copy never carries the backup lock
            ok, msg, copied = verify_file(raw, None, self.db.key)     # R1/F1: the copy against itself
            reports = None
            if ok:
                try:                                     # C15: best effort – a failed export never stops the copy
                    reports = self._encrypted_reports()
                except Exception as e:                   # noqa: BLE001 - memory, a bad row, …: next night again
                    msg = f"ok; nedeljni izvoz izveštaja nije napravljen ({type(e).__name__}: {e})"
            if ok:
                self._progress("Pakovanje kopije…")
                try:                                     # complete under the .part name, then the real one
                    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
                        z.write(raw, "sinoptik.db")
                        if reports is not None:
                            z.writestr(REPORTS_MEMBER, reports)
                    os.replace(part, zpath)
                except OSError as e:
                    try:
                        part.unlink()
                    except OSError:
                        pass
                    self._record(dict(rec, cases=copied, message=f"upis u folder nije uspeo: {e}"))
                    raise BackupError(f"Kopija nije upisana u folder {folder}: {e}") from None
                if reports is not None:
                    try:                                 # read back from the disk before it counts as this week's
                        read_report_export(zpath, self.db.key)
                        self.db.set_setting("last_report_export", _now().isoformat())
                    except BackupError as e:
                        msg = f"ok; nedeljni izvoz izveštaja nije prošao proveru ({e})"
                size = zpath.stat().st_size
        rec = dict(rec, file=str(zpath) if ok else "", size=size, cases=copied, ok=int(ok), message=msg)
        self._record(rec)
        if not ok:
            raise BackupError(f"Rezervna kopija nije ispravna: {msg}")
        self.prune()
        return rec

    def list(self, folder: Path | None = None) -> list[dict]:
        folder = folder or self.folder
        if not folder or not folder.is_dir():
            return []
        out = []
        for f in sorted(folder.glob("sinoptik_*.zip"), reverse=True):
            m = NAME.match(f.name)
            if not m:
                continue
            r = self.db.conn.execute("SELECT cases, ok FROM backups WHERE file=?", (str(f),)).fetchone()
            out.append(dict(file=f, at=datetime.strptime(f"{m[1]} {m[2]}", "%Y-%m-%d %H%M"), size=f.stat().st_size,
                            cases=r[0] if r else None))
        return out

    # ------------------------------------------------------------ retention
    def prune(self, today: datetime | None = None, folder: Path | None = None) -> list[Path]:
        """Keep the newest copy of each day (14 days), week (8 weeks), month (12 months) and year (always);
        copies made before a restore or upgrade are kept as well. Returns the deleted files."""
        today = today or _now()
        items = [(b["at"], b["file"]) for b in self.list(folder)]
        keep: set[Path] = {f for _, f in items if "_pre-" in f.name}
        for span, key in ((timedelta(days=KEEP_DAYS), lambda d: d.date()),
                          (timedelta(weeks=KEEP_WEEKS), lambda d: d.isocalendar()[:2]),
                          (timedelta(days=31 * KEEP_MONTHS), lambda d: (d.year, d.month)),
                          (None, lambda d: d.year)):
            newest = {}
            for at, f in items:
                if span is not None and today - at > span:
                    continue
                k = key(at)
                if k not in newest or at > newest[k][0]:
                    newest[k] = (at, f)
            keep |= {f for _, f in newest.values()}
        deleted = []
        for _, f in items:
            if f not in keep:
                try:
                    f.unlink()
                    deleted.append(f)
                except OSError:
                    pass
        return deleted

    # ------------------------------------------------------------ restore
    def restore(self, zpath: str | Path, key: bytes | None = None) -> int:
        """Replace the live database with a backup (administrator only, checked by the caller).
        The current database is backed up first (into the backup folder, or beside the database when no folder is
        set). key: the key of an encrypted copy typed as the recovery code (default: the open database's key).
        Returns the number of cases restored."""
        zpath = Path(zpath)
        keep = {k: self.db.setting(k) for k in ("backup_dir", MIRROR_KEY)}   # R5: this computer's folders stay
        if key is not None and self.db.key is not None and key != self.db.key:
            raise BackupError("Kopija je šifrovana drugim ključem nego trenutna baza – vratite je na računaru bez "
                              "baze (prvo pokretanje → „Vrati bazu iz rezervne kopije”).")
        with tempfile.TemporaryDirectory() as tmp:
            try:
                with zipfile.ZipFile(zpath) as z:
                    z.extract("sinoptik.db", tmp)
            except (OSError, KeyError, zipfile.BadZipFile) as e:
                raise BackupError(f"Datoteka nije rezervna kopija BRPIS-a ({e}).") from None
            src_path = Path(tmp) / "sinoptik.db"
            plain = storage.is_plain_sqlite(src_path)
            src_key = None if plain else (key or self.db.key)
            if not plain and src_key is None:
                raise BackupError("Kopija je šifrovana – potreban je kod za oporavak ključa.")
            ok, msg, n = verify_file(src_path, None, src_key)
            if not ok:
                if src_key is not None and storage.cipher_diagnosis(src_path, src_key) == "wrong":
                    raise BackupError("Kopija je šifrovana drugim ključem – vratite je pomoću „Vrati iz datoteke…” i "
                                      "koda za oporavak te kopije.")
                raise BackupError(f"Izabrana kopija nije ispravna: {msg}")
            if self.folder:
                self.run(kind="pre-restore")
            else:
                self.db.backup("pre-restore")
            src = storage.connect(src_path, src_key)
            if (src_key is None) != (self.db.key is None):      # plain copy into encrypted DB or vice versa
                conv = Path(tmp) / "konvertovana.db"
                storage.copy_database(src, conv, self.db.key)
                src.close()
                src = storage.connect(conv, self.db.key)
            with src:
                src.backup(storage.raw(self.db.conn))   # RCN1: the real connection behind the stand-in
            src.close()
        for k, v in keep.items():      # R5: the copy's folders may be another computer's; R7: no lock from the copy
            self.db.set_setting(k, v)
        self.db.set_setting("backup_lock", None)
        self.db.set_setting(MIRROR_ERROR_KEY, None)
        self.db.upgrade()              # a copy made by an older version: bring it to this version's layout
        return n

    # ------------------------------------------------------------ readable export
    def _report_rows(self):
        """Every finalized case, one at a time (C15: never all reports in memory at once): (file name, report
        text, row for the JSON file). A row whose answers do not parse keeps them as text."""
        ids = [r[0] for r in self.db.conn.execute("SELECT id FROM cases WHERE status='final' ORDER BY id")]
        for cid in ids:
            got = self.db.conn.execute(
                "SELECT id, case_number, patient_id, pathologist, protocol_id, protocol_version, finalized_at,"
                " finalized_by, report_text, answers FROM cases WHERE id=?", (cid,)).fetchone()
            if got is None:
                continue
            r = dict(zip(("id", "case_number", "patient_id", "pathologist", "protocol_id", "protocol_version",
                          "finalized_at", "finalized_by", "report_text", "answers"), tuple(got)))
            safe = re.sub(r"[^\w.-]+", "-", r["case_number"] or str(r["id"]))
            r["report_text"] = self.db.full_report(r["id"])          # with signed addenda (v0.20)
            try:
                r["answers"] = json.loads(r["answers"]) if r["answers"] else {}
            except (TypeError, ValueError):
                pass                                                 # kept as stored
            yield f"{safe}_{r['id']}.txt", (r["report_text"] or "").encode("utf-8"), r

    JSON_NAME = "svi_finalizovani.json"

    def _report_files(self):
        """(name, bytes) of every report file and, last, of the JSON file with all of them (as before C15; the
        JSON file is put together from the rows as they come)."""
        parts = []
        for name, data, row in self._report_rows():
            yield name, data
            parts.append(json.dumps(row, ensure_ascii=False, indent=1))
        yield self.JSON_NAME, ("[\n" + ",\n".join(parts) + "\n]").encode("utf-8")

    def _export_due(self) -> bool:
        last = self.db.setting("last_report_export")
        return not last or _now() - datetime.fromisoformat(last) >= timedelta(days=EXPORT_DAYS)

    def _encrypted_reports(self) -> bytes | None:
        """An encrypted database, once a week: the readable export as one encrypted blob for the backup zip."""
        if self.db.key is None or not self._export_due():
            return None
        buf = io.BytesIO()
        y, w, _ = _now().isocalendar()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in self._report_files():
                z.writestr(f"{y}-W{w:02d}/{name}", data)
        nonce = secrets.token_bytes(12)
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        return REPORTS_MAGIC + nonce + AESGCM(_reports_key(self.db.key)).encrypt(nonce, buf.getvalue(), REPORTS_MAGIC)

    def export_reports(self, force: bool = False) -> Path | None:
        """Once a week: every finalized report as .txt plus one JSON file, readable without Sinoptik. An encrypted
        database writes nothing here (its export goes into the backup zip, see _run); see export_reports_plain."""
        folder = self.folder
        if not folder or self.db.key is not None:
            return None
        if not force and not self._export_due():
            return None
        y, w, _ = _now().isocalendar()
        out = folder / "izvestaji" / f"{y}-W{w:02d}"
        self._write_reports(out)
        self.db.set_setting("last_report_export", _now().isoformat())
        return out

    def export_reports_plain(self, target: str | Path) -> Path:
        """The Administrator's own action (with a warning in the window): the readable export as plain text into a
        folder of his choice, also for an encrypted database. Does not count as the weekly export."""
        out = Path(target) / f"izvestaji_{_now():%Y-%m-%d_%H%M}"
        self._write_reports(out)
        return out

    def _write_reports(self, out: Path) -> None:
        out.mkdir(parents=True, exist_ok=True)
        for name, data in self._report_files():
            (out / name).write_bytes(data)

    # ------------------------------------------------------------ second folder (server step)
    @property
    def mirror_folder(self) -> Path | None:
        d = self.db.setting(MIRROR_KEY)
        return Path(d) if d else None

    def set_mirror(self, path: str | Path | None) -> None:
        if not path:
            self.db.set_setting(MIRROR_KEY, None)
            self.db.set_setting(MIRROR_ERROR_KEY, None)
            return
        p = Path(path)
        for other in (self.folder, self.db.path.parent):
            if other is not None and _same(p, other):
                raise BackupError("Drugi folder mora biti drugačiji od foldera kopija i foldera baze "
                                  "(najbolje deljeni folder na drugom računaru).")
        self.db.set_setting(MIRROR_KEY, str(p))
        self.db.set_setting(MIRROR_ERROR_KEY, None)

    def mirror_problem(self) -> str | None:
        """'time|message' of the last failed copy to the second folder, None when the last one was good."""
        return self.db.setting(MIRROR_ERROR_KEY) if self.mirror_folder else None

    def mirror(self, zpath: Path) -> bool | None:
        """Copies a verified backup to the second folder and checks the copy (sha256 and an intact zip). Never
        raises: a failure is noted for the Administrator. None when no second folder is set."""
        target = self.mirror_folder
        if not target:
            return None
        try:
            target.mkdir(parents=True, exist_ok=True)
            dst = target / zpath.name
            part = dst.with_name(dst.name + ".kopira")
            shutil.copyfile(zpath, part)
            if _sha(part) != _sha(zpath):
                raise OSError("kopija se razlikuje od originala")
            with zipfile.ZipFile(part) as z:
                bad = z.testzip()
            if bad is not None:
                raise OSError(f"oštećen deo {bad}")
            os.replace(part, dst)
            self.prune(folder=target)
        except (OSError, zipfile.BadZipFile) as e:
            try:
                part.unlink()
            except (OSError, UnboundLocalError):
                pass
            self.db.set_setting(MIRROR_ERROR_KEY, f"{_now().isoformat()}|{e}")
            return False
        self.db.set_setting(MIRROR_ERROR_KEY, None)
        return True


NOT_IN_BACKUP = ("U kopiji je cela baza: svi slučajevi i potpisani izveštaji. Snimci diktata, modeli diktata i "
                 "model provere organa NISU u kopiji (zbog veličine) – kopirajte ručno, jednom mesečno, ove foldere "
                 "na disk za kopije: {folders}. Fotografije i skenirani preparati se čuvaju posebno (IT).")


def not_in_backup(db) -> str:
    """R4 (group 7): the sentence the backup window and PILOT.md say – what is NOT in a backup, and where it is."""
    from . import dictation_learn as dl
    try:
        folders = [dl.audio_dir(db), dl.model_dir(db)]
    except Exception:                           # noqa: BLE001 - a stand-in without settings: the default places
        folders = [db.path.parent / dl.AUDIO_DIR, db.path.parent / dl.MODEL_DIR]
    folders.append(Path(db.path).parent / "modeli" / "organi")
    return NOT_IN_BACKUP.format(folders=", ".join(str(f) for f in folders))


def _same(a: Path, b: Path) -> bool:
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return str(a).rstrip("\\/").lower() == str(b).rstrip("\\/").lower()


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _reports_key(db_key: bytes) -> bytes:
    return hmac.new(db_key, b"sinoptik-izvestaji-v1", hashlib.sha256).digest()


def read_report_export(zpath: str | Path, db_key: bytes) -> bytes:
    """The weekly readable export inside a backup zip of an encrypted database, decrypted: a zip of .txt and .json.
    Needs the database key (the recovery code). BackupError when it is missing or does not open."""
    try:
        with zipfile.ZipFile(zpath) as z:
            blob = z.read(REPORTS_MEMBER)
    except (OSError, KeyError, zipfile.BadZipFile) as e:
        raise BackupError(f"u kopiji nema izvoza izveštaja ({e})") from None
    if not blob.startswith(REPORTS_MAGIC):
        raise BackupError("izvoz izveštaja nije ispravan")
    n = len(REPORTS_MAGIC)
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    try:
        data = AESGCM(_reports_key(db_key)).decrypt(blob[n:n + 12], blob[n + 12:], REPORTS_MAGIC)
    except InvalidTag:
        raise BackupError("izvoz izveštaja ne može da se otvori ovim ključem") from None
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if z.testzip() is not None:
            raise BackupError("izvoz izveštaja je oštećen")
    return data


def _clear_lock(path: Path, key: bytes | None) -> None:
    """R7: the copy is made while this computer holds the backup lock; the copy must not carry it (a restored
    database would refuse backups for 30 minutes). A copy that does not open is left to verify_file."""
    try:
        c = storage.connect(path, key)
    except (storage.StorageError, *storage.Errors):
        return
    try:
        with c:
            c.execute("DELETE FROM settings WHERE key='backup_lock'")
    except storage.Errors:
        pass
    finally:
        c.close()


def verify_file(path: Path, expected_cases: int | None, key: bytes | None = None) -> tuple[bool, str, int]:
    """(ok, message, cases) of a database file: integrity_check, SQLCipher's check of every page of an encrypted
    file (group 7) and its own case count. expected_cases: only for a caller that knows the exact number (None: the
    copy is checked against itself – R1/F1, a copy made while colleagues save has more cases than before it)."""
    try:
        c = storage.connect(path, key, readonly=True)
        try:
            res = c.execute("PRAGMA integrity_check").fetchone()[0]
            n = c.execute("SELECT COUNT(*) FROM cases").fetchone()[0]
            bad = storage.cipher_problems(c) if key is not None else []
        finally:
            c.close()
    except (storage.StorageError, *storage.Errors) as e:
        return False, f"ne može da se otvori ({e})", 0
    except MemoryError:                         # SQLCipher answers a page that fails its check with "out of memory"
        return False, "oštećena stranica (provera šifrovane stranice nije prošla)", 0
    if res != "ok":
        return False, f"integrity_check: {res}", n
    if bad:
        return False, f"cipher_integrity_check: {len(bad)} grešaka ({bad[0]})", n
    if expected_cases is not None and n != expected_cases:
        return False, f"broj slučajeva {n} umesto {expected_cases}", n
    return True, "ok", n
