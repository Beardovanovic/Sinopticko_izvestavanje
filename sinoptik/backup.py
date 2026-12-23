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
STEP_PAGES = 4096                        # pages per step of the copy in the worker thread (16 MB of 4 KB pages)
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


class BackupManager:
    def __init__(self, db, backup_dir: str | Path | None = None, active: bool = True):
        self.db = db
        self._dir = Path(backup_dir) if backup_dir else None
        self.active = active          # False on workstations of a shared database
        self.pages: int | None = None  # copy in steps (the worker thread); None: one step, as before PR B
        self._worker: threading.Thread | None = None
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
        p.mkdir(parents=True, exist_ok=True)
        self.db.set_setting("backup_dir", str(p))

    # ------------------------------------------------------------ status
    def last_good(self) -> datetime | None:
        r = self.db.conn.execute("SELECT MAX(at) FROM backups WHERE ok=1").fetchone()
        return datetime.fromisoformat(r[0]) if r and r[0] else None

    def needed(self, hours: int = 24) -> bool:
        last = self.last_good()
        return last is None or _now() - last > timedelta(hours=hours)

    def status(self) -> tuple[str, str]:
        """(level, text): level ok | warn (orange, > 48 h) | alarm (red, > 7 days, never, or no folder)."""
        if not self.folder:
            return "alarm", "Rezervne kopije: folder nije podešen"
        last = self.last_good()
        if last is None:
            return "alarm", "Rezervne kopije: još nijedna uspešna"
        age = _now() - last
        text = f"Poslednja rezervna kopija: {last:%d.%m.%Y. %H:%M}"
        if age > timedelta(days=ALARM_DAYS):
            return "alarm", text
        if age > timedelta(hours=WARN_HOURS):
            return "warn", text
        return "ok", text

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

    def start_background(self, kind: str = "auto", on_done=None) -> bool:
        """Starts run(kind) and the weekly export in a worker thread with its own connection. on_done(result) is
        called from that thread with the backup record (dict) or the exception. False when one is running already.
        The thread is not a daemon: a program closed during the copy finishes it before it exits."""
        if self.busy:
            return False
        folder, path, key, active = self.folder, self.db.path, self.db.key, self.active

        def work():
            result: dict | Exception
            wdb = None
            try:
                wdb = _WorkerDB(path, key)
                bm = BackupManager(wdb, folder, active=active)
                bm.pages = STEP_PAGES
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

    # ------------------------------------------------------------ backup
    def run(self, kind: str = "auto", holder: str | None = None) -> dict:
        if self.busy:                           # PR B: the start-of-day copy is still running in its thread
            self.wait()
            if kind == "auto" and isinstance(self.last_result, dict) and not self.needed():
                return self.last_result
        folder = self.folder
        if not folder:
            raise BackupError("Folder za rezervne kopije nije podešen (Podešavanja → Rezervne kopije).")
        folder.mkdir(parents=True, exist_ok=True)
        holder = holder or f"{os.environ.get('COMPUTERNAME', 'pc')}:{os.getpid()}"
        if not self._acquire(holder):
            raise BackupError("Rezervnu kopiju upravo pravi drugi računar.")
        try:
            rec = self._run(folder, kind)
        finally:
            self._release()
        self.mirror(Path(rec["file"]))
        return rec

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
        live_cases = self.db.count()
        ok, msg, size = False, "", 0
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / f"{name}.db"
            try:
                storage.copy_database(self.db.conn, raw, self.db.key, pages=self.pages)
            except (storage.StorageError, *storage.Errors) as e:
                raise BackupError(f"Kopiranje baze nije uspelo: {e}") from e
            ok, msg, copied = verify_file(raw, live_cases, self.db.key)
            reports = None
            if ok:
                try:                                     # C15: best effort – a failed export never stops the copy
                    reports = self._encrypted_reports()
                except Exception as e:                   # noqa: BLE001 - memory, a bad row, …: next night again
                    msg = f"ok; nedeljni izvoz izveštaja nije napravljen ({type(e).__name__}: {e})"
            if ok:
                try:                                     # complete under the .part name, then the real one
                    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
                        z.write(raw, "sinoptik.db")
                        if reports is not None:
                            z.writestr(REPORTS_MEMBER, reports)
                    os.replace(part, zpath)
                except OSError:
                    try:
                        part.unlink()
                    except OSError:
                        pass
                    raise
                if reports is not None:
                    try:                                 # read back from the disk before it counts as this week's
                        read_report_export(zpath, self.db.key)
                        self.db.set_setting("last_report_export", _now().isoformat())
                    except BackupError as e:
                        msg = f"ok; nedeljni izvoz izveštaja nije prošao proveru ({e})"
                size = zpath.stat().st_size
        rec = dict(at=at.isoformat(), file=str(zpath) if ok else "", size=size, cases=live_cases, ok=int(ok),
                   kind=kind, message=msg)
        with self.db.conn:
            self.db.conn.execute("INSERT INTO backups (at, file, size, cases, ok, kind, message)"
                                 " VALUES (:at, :file, :size, :cases, :ok, :kind, :message)", rec)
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


def verify_file(path: Path, expected_cases: int | None, key: bytes | None = None) -> tuple[bool, str, int]:
    try:
        c = storage.connect(path, key, readonly=True)
        try:
            res = c.execute("PRAGMA integrity_check").fetchone()[0]
            n = c.execute("SELECT COUNT(*) FROM cases").fetchone()[0]
        finally:
            c.close()
    except (storage.StorageError, *storage.Errors) as e:
        return False, f"ne može da se otvori ({e})", 0
    if res != "ok":
        return False, f"integrity_check: {res}", n
    if expected_cases is not None and n != expected_cases:
        return False, f"broj slučajeva {n} umesto {expected_cases}", n
    return True, "ok", n
