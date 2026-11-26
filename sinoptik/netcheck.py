"""Pre-pilot check of the shared database folder and a diagnostics report (v0.26).

`Sinoptik.exe --provera [folder] [--trajanje S]` or Podešavanja → Provera i dijagnostika.
Checks, without touching the case database:
  path (network/local, no OneDrive-type sync folder) · folder writable, temporary files can be deleted ·
  clock of this PC vs the folder's server (case locks expire by time) · free space ·
  SQLite test file `sinoptik_proba.db` in the folder: timed write transactions with the same settings as the
  case database (rollback journal, busy timeout), integrity check, no lost writes, journal file removed.
Run on several PCs at the same time (same --trajanje) to test simultaneous writing: each PC then also reports
how many writes of the other PCs it saw, and checks that none of its own were lost.
The report holds no patient data, so it can be sent with a problem report.
"""
from __future__ import annotations

import os
import platform
import random
import statistics
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import __version__, storage

PROBE_DB = "sinoptik_proba.db"
SYNC_MARKERS = ("onedrive", "dropbox", "google drive", "googledrive", "icloud", "box sync", "mega")
OK, WARN, FAIL = "ok", "upozorenje", "greška"
ICON = {OK: "✔", WARN: "⚠", FAIL: "✖"}


@dataclass
class Check:
    name: str
    state: str
    detail: str


@dataclass
class Report:
    folder: Path
    host: str
    started: datetime = field(default_factory=datetime.now)
    checks: list[Check] = field(default_factory=list)
    info: list[tuple[str, str]] = field(default_factory=list)

    def add(self, name, state, detail):
        self.checks.append(Check(name, state, detail))

    @property
    def state(self) -> str:
        s = {c.state for c in self.checks}
        return FAIL if FAIL in s else WARN if WARN in s else OK

    def text(self) -> str:
        lines = [f"Sinoptik {__version__} – provera zajedničke baze i dijagnostika",
                 f"Računar: {self.host}   Vreme: {self.started:%d.%m.%Y. %H:%M:%S}",
                 f"Folder: {self.folder}", "",
                 {OK: "REZULTAT: sve provere su prošle.",
                  WARN: "REZULTAT: rad je moguć, ali pogledajte upozorenja.",
                  FAIL: "REZULTAT: zajednička baza u ovom folderu NIJE bezbedna – rešiti greške pre pilota."}[self.state],
                 ""]
        lines += [f"{ICON[c.state]} {c.name}: {c.detail}" for c in self.checks]
        if self.info:
            lines += ["", "Dijagnostika:"] + [f"  {k}: {v}" for k, v in self.info]
        return "\n".join(lines) + "\n"


def _ms(t0: float) -> float:
    return (time.perf_counter() - t0) * 1000


def _path_checks(r: Report) -> None:
    p = str(r.folder)
    low = p.lower()
    sync = next((m for m in SYNC_MARKERS if m in low), None)
    if sync:
        r.add("Putanja", FAIL, f"folder je u sinhronizovanom folderu ({sync}) – to oštećuje bazu; izabrati drugi")
    elif p.startswith(("\\\\", "//")):
        r.add("Putanja", OK, "mrežni folder (UNC)")
    elif len(p) > 1 and p[1] == ":" and os.name == "nt":
        import ctypes  # pragma: no cover - Windows only
        kind = ctypes.windll.kernel32.GetDriveTypeW(p[:2] + "\\")
        if kind == 4:
            r.add("Putanja", WARN, f"mapirani mrežni disk {p[:2]} – bolje je upisati punu putanju \\\\SERVER\\…, "
                                   "jer slovo diska može biti drugačije na drugim računarima")
        else:
            r.add("Putanja", OK, "lokalni disk (računar sa bazom)")
    else:
        r.add("Putanja", OK, "lokalni folder")


def _file_checks(r: Report) -> bool:
    tmp = r.folder / f"sinoptik_proba_{r.host}.tmp"
    try:
        r.folder.mkdir(parents=True, exist_ok=True)
        before = time.time()
        tmp.write_text("proba", encoding="utf-8")
        mtime = tmp.stat().st_mtime
        after = time.time()
        tmp.unlink()
    except OSError as e:
        r.add("Pisanje u folder", FAIL, f"nije moguće pisati i brisati datoteke ({e}); potrebna dozvola Modify")
        return False
    r.add("Pisanje u folder", OK, "datoteke se mogu praviti i brisati")
    skew = round(mtime - (before + after) / 2) + 0
    if abs(skew) <= 10:
        r.add("Sat računara", OK, f"razlika prema serveru foldera {skew:+.0f} s")
    elif abs(skew) <= 60:
        r.add("Sat računara", WARN, f"razlika prema serveru foldera {skew:+.0f} s – uključiti sinhronizaciju vremena")
    else:
        r.add("Sat računara", FAIL, f"razlika prema serveru foldera {skew:+.0f} s – zaključavanje slučajeva neće "
                                    "raditi ispravno (ističe posle 3 min); sinhronizovati sat sa domenom")
    free = storage.disk_free_mb(r.folder / "x")
    if free < 0:
        r.add("Slobodan prostor", WARN, "nije moguće očitati")
    elif free < 1024:
        r.add("Slobodan prostor", WARN, f"samo {free} MB")
    else:
        r.add("Slobodan prostor", OK, f"{free / 1024:.1f} GB")
    return True


def _sqlite_checks(r: Report, rounds: int, duration: float, progress) -> None:
    db = r.folder / PROBE_DB
    try:
        conn = storage.connect(db)
        conn.execute("CREATE TABLE IF NOT EXISTS proba (host TEXT, n INTEGER, at TEXT, payload TEXT)")
        conn.commit()
    except (storage.StorageError, *storage.Errors) as e:
        r.add("SQLite u folderu", FAIL, f"probna baza ne može da se otvori: {e}")
        return
    mode = conn.execute("PRAGMA journal_mode").fetchone()[0].lower()
    run = datetime.now().strftime("%Y%m%d%H%M%S")
    tag = f"{r.host}@{run}"
    writes, reads, busy, n = [], [], 0, 0
    seen: dict[str, int] = {}                               # other PCs' writes seen during this run
    end = time.monotonic() + duration if duration else None
    payload = "x" * 2000                                    # about the size of one case's answers
    while (n < rounds) if end is None else (time.monotonic() < end):
        t0 = time.perf_counter()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("INSERT INTO proba VALUES (?,?,?,?)", (tag, n, datetime.now().isoformat(), payload))
            conn.commit()
            writes.append(_ms(t0))
            n += 1
        except storage.OperationalErrors:
            busy += 1
            try:
                conn.rollback()
            except storage.Errors:
                pass
        t0 = time.perf_counter()
        for h, c in conn.execute("SELECT host, count(*) FROM proba WHERE at>=? GROUP BY host",
                                 (r.started.isoformat(),)).fetchall():
            if h != tag:
                seen[h] = max(seen.get(h, 0), c)
        reads.append(_ms(t0))
        if progress:
            progress(n, rounds if end is None else None)
        if end is not None:
            time.sleep(random.uniform(0.05, 0.3))           # several PCs: interleave like real users
    mine = conn.execute("SELECT count(*) FROM proba WHERE host=?", (tag,)).fetchone()[0]
    others = (sum(seen.values()), len({h.split("@")[0] for h in seen}))
    integrity = conn.execute("PRAGMA quick_check").fetchone()[0]
    conn.execute("DELETE FROM proba WHERE host=? OR at < ?",
                 (tag, datetime.fromtimestamp(time.time() - 86400).isoformat()))
    conn.commit()
    left = conn.execute("SELECT count(*) FROM proba").fetchone()[0]
    conn.close()
    if not left:                                            # last PC out removes the test file
        try:
            db.unlink()
        except OSError:
            pass

    if mode != "delete":
        r.add("Režim dnevnika", FAIL, f"{mode} – očekivano DELETE (WAL ne radi na mreži)")
    if not writes:
        r.add("Upis u probnu bazu", FAIL, f"nijedan upis nije uspeo ({busy} puta zauzeto)")
        return
    med, worst = statistics.median(writes), max(writes)
    state = OK if med <= 200 and worst <= 2000 else WARN if med <= 1000 and worst <= 10000 else FAIL
    r.add("Brzina upisa", state, f"{len(writes)} upisa: medijana {med:.0f} ms, najsporiji {worst:.0f} ms"
                                 + ("" if state == OK else " (cilj: medijana ≤ 200 ms, najsporiji ≤ 2 s)"))
    r.add("Brzina čitanja", OK if statistics.median(reads) <= 200 else WARN,
          f"medijana {statistics.median(reads):.0f} ms")
    r.add("Izgubljeni upisi", OK if mine == len(writes) else FAIL,
          "nema" if mine == len(writes) else f"upisano {len(writes)}, u bazi {mine} – mreža ili folder gube podatke")
    if busy:
        r.add("Istovremeni rad", WARN if busy <= len(writes) // 10 else FAIL,
              f"{busy} puta baza zauzeta duže od 15 s")
    if others[0]:
        r.add("Istovremeni rad", OK, f"u isto vreme pisalo još {others[1]} računar(a), {others[0]} upisa – bez gubitaka")
    r.add("Integritet probne baze", OK if integrity == "ok" else FAIL, integrity)
    journal = db.with_name(db.name + "-journal")
    if journal.exists() and not others[0]:
        r.add("Privremena datoteka", WARN, f"{journal.name} je ostala – proveriti dozvolu brisanja i antivirus")


def run(folder: str | Path, rounds: int = 50, duration: float = 0, progress=None, db=None, backups=None,
        log_path: Path | None = None) -> Report:
    r = Report(Path(folder), storage.hostname())
    _path_checks(r)
    if _file_checks(r):
        _sqlite_checks(r, rounds, duration, progress)
    r.info += [("Verzija programa", __version__), ("Windows", platform.platform()),
               ("Šifrovanje (sqlcipher3)", "dostupno" if storage.cipher_available() else "NIJE dostupno")]
    if db is not None:
        cfg = getattr(db, "config", None)
        r.info += [("Baza", str(db.path)), ("Šifrovana", "da" if db.key is not None else "ne"),
                   ("Podešavanje", str(cfg.source) if cfg and cfg.source else "podrazumevano"),
                   ("Server za kopije", "da" if cfg and cfg.server else "ne")]
        try:
            t0 = time.perf_counter()
            n = db.count()
            r.info += [("Slučajeva", str(n)), ("Šema", str(db.conn.execute("PRAGMA user_version").fetchone()[0])),
                       ("Čitanje liste slučajeva", f"{_ms(t0):.0f} ms"), ("Zaključani slučajevi", str(len(db.locks())))]
        except storage.Errors as e:
            r.add("Baza slučajeva", FAIL, f"nije dostupna: {e}")
    try:
        from . import ocr
        r.info.append(("Čitanje nalepnica preparata", ocr.status()))
    except Exception as e:                              # never let the report fail over OCR
        r.info.append(("Čitanje nalepnica preparata", f"greška: {e}"))
    if backups is not None:
        r.info.append(("Rezervne kopije", backups.status()[1].removeprefix("Rezervne kopije: ")))
    lp = log_path or storage.machine_dir() / "sinoptik.log"
    try:
        tail = lp.read_text(encoding="utf-8", errors="replace").splitlines()[-15:]
        r.info += [("Dnevnik", str(lp))] + [("  ", t) for t in tail]
    except OSError:
        pass
    return r


def save(report: Report, folder: Path | None = None) -> Path:
    d = folder or storage.machine_dir()
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"provera_{report.host}_{report.started:%Y-%m-%d_%H%M%S}.txt"
    p.write_text(report.text(), encoding="utf-8")
    return p
