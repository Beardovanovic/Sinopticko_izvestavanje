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
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

from . import storage

KEEP_DAYS, KEEP_WEEKS, KEEP_MONTHS = 14, 8, 12
WARN_HOURS, ALARM_DAYS = 48, 7
LOCK_MINUTES = 30
NAME = re.compile(r"^sinoptik_(\d{4}-\d{2}-\d{2})_(\d{4})(?:_[\w-]+)?\.zip$")


class BackupError(Exception):
    pass


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


class BackupManager:
    def __init__(self, db, backup_dir: str | Path | None = None, active: bool = True):
        self.db = db
        self._dir = Path(backup_dir) if backup_dir else None
        self.active = active          # False on workstations of a shared database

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

    # ------------------------------------------------------------ backup
    def run(self, kind: str = "auto", holder: str | None = None) -> dict:
        folder = self.folder
        if not folder:
            raise BackupError("Folder za rezervne kopije nije podešen (Podešavanja → Rezervne kopije).")
        folder.mkdir(parents=True, exist_ok=True)
        holder = holder or f"{os.environ.get('COMPUTERNAME', 'pc')}:{os.getpid()}"
        if not self._acquire(holder):
            raise BackupError("Rezervnu kopiju upravo pravi drugi računar.")
        try:
            return self._run(folder, kind)
        finally:
            self._release()

    def _run(self, folder: Path, kind: str) -> dict:
        at = _now()
        suffix = "" if kind in ("auto", "scheduled", "manual") else f"_{kind}"
        name = f"sinoptik_{at:%Y-%m-%d_%H%M}{suffix}"
        zpath = folder / f"{name}.zip"
        n = 1
        while zpath.exists():
            zpath = folder / f"{name}-{n}.zip"
            n += 1
        live_cases = self.db.count()
        ok, msg, size = False, "", 0
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / f"{name}.db"
            try:
                storage.copy_database(self.db.conn, raw, self.db.key)
            except (storage.StorageError, *storage.Errors) as e:
                raise BackupError(f"Kopiranje baze nije uspelo: {e}") from e
            ok, msg, copied = verify_file(raw, live_cases, self.db.key)
            if ok:
                with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
                    z.write(raw, "sinoptik.db")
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

    def list(self) -> list[dict]:
        folder = self.folder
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
    def prune(self, today: datetime | None = None) -> list[Path]:
        """Keep the newest copy of each day (14 days), week (8 weeks), month (12 months) and year (always);
        copies made before a restore or upgrade are kept as well. Returns the deleted files."""
        today = today or _now()
        items = [(b["at"], b["file"]) for b in self.list()]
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
    def restore(self, zpath: str | Path) -> int:
        """Replace the live database with a backup (administrator only, checked by the caller).
        The current database is backed up first. Returns the number of cases restored."""
        zpath = Path(zpath)
        with tempfile.TemporaryDirectory() as tmp:
            with zipfile.ZipFile(zpath) as z:
                z.extract("sinoptik.db", tmp)
            src_path = Path(tmp) / "sinoptik.db"
            src_key = None if storage.is_plain_sqlite(src_path) else self.db.key
            ok, msg, n = verify_file(src_path, None, src_key)
            if not ok:
                raise BackupError(f"Izabrana kopija nije ispravna: {msg}")
            self.run(kind="pre-restore")
            src = storage.connect(src_path, src_key)
            if (src_key is None) != (self.db.key is None):      # plain copy into encrypted DB or vice versa
                conv = Path(tmp) / "konvertovana.db"
                storage.copy_database(src, conv, self.db.key)
                src.close()
                src = storage.connect(conv, self.db.key)
            with src:
                src.backup(self.db.conn)
            src.close()
        self.db.upgrade()              # a copy made by an older version: bring it to this version's layout
        return n

    # ------------------------------------------------------------ readable export
    def export_reports(self, force: bool = False) -> Path | None:
        """Once a week: every finalized report as .txt plus one JSON file, readable without Sinoptik."""
        folder = self.folder
        if not folder:
            return None
        last = self.db.setting("last_report_export")
        if not force and last and _now() - datetime.fromisoformat(last) < timedelta(days=7):
            return None
        y, w, _ = _now().isocalendar()
        out = folder / "izvestaji" / f"{y}-W{w:02d}"
        out.mkdir(parents=True, exist_ok=True)
        rows = [dict(r) for r in self.db.conn.execute(
            "SELECT id, case_number, patient_id, pathologist, protocol_id, protocol_version, finalized_at,"
            " finalized_by, report_text, answers FROM cases WHERE status='final' ORDER BY id")]
        for r in rows:
            safe = re.sub(r"[^\w.-]+", "-", r["case_number"] or str(r["id"]))
            r["report_text"] = self.db.full_report(r["id"])          # with signed addenda (v0.20)
            (out / f"{safe}_{r['id']}.txt").write_text(r["report_text"] or "", encoding="utf-8")
            r["answers"] = json.loads(r["answers"])
        (out / "svi_finalizovani.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
        self.db.set_setting("last_report_export", _now().isoformat())
        return out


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
