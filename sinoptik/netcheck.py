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

Program folder permissions (ST1, v0.155): the nightly tasks run as SYSTEM from the program folder, so only
Administrators and SYSTEM may change it. `python\\python.exe -m sinoptik.netcheck --dozvole <folder>` (called by
server_task.bat and the two "Zakazi obuku" scripts before they make a task) reads the folder's Windows permissions
and exits 0 (in order), 1 (warning) or 2 (ordinary users can change it: the script refuses). The same check is
a line of --provera (an error on the database PC, a warning elsewhere).
"""
from __future__ import annotations

import os
import platform
import random
import re
import statistics
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import __version__, storage

PROBE_DB = "sinoptik_proba.db"
SYNC_MARKERS = ("onedrive", "dropbox", "google drive", "googledrive", "icloud", "iclouddrive", "icloud drive",
                "box sync", "mega", "megasync")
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
        lines = [f"BRPIS {__version__} – provera zajedničke baze i dijagnostika",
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


def sync_marker(path: str | Path) -> str | None:
    """The sync service a folder lies in, by whole path components (C31): "OneDrive - IOV", "Dropbox (Lična)",
    "Google Drive" or "MEGA" count, a server or folder named "OMEGA" or "Megaline" does not."""
    for part in re.split(r"[\\/]+", str(path).lower()):
        part = part.strip()
        for m in SYNC_MARKERS:
            if part == m or (part.startswith(m) and not part[len(m)].isalnum()):
                return m
    return None


def _path_checks(r: Report) -> None:
    p = str(r.folder)
    sync = sync_marker(p)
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


# --- program folder permissions (ST1) ------------------------------------------------------------------------
# The nightly tasks (backup 02:00, dictation 22:00, organ check 23:30) run as SYSTEM from the program folder: who can
# change a file there runs code with full rights over the PC. Only Administrators and SYSTEM may write it.

ALLOWED_ACE, DENIED_ACE = 0, 1
INHERIT_ONLY = 0x08
GENERIC_ALL, GENERIC_WRITE = 0x10000000, 0x40000000
# write data / add file, append / add subfolder, delete child, DELETE, WRITE_DAC, WRITE_OWNER, generic all/write
WRITE_BITS = 0x2 | 0x4 | 0x40 | 0x10000 | 0x40000 | 0x80000 | GENERIC_ALL | GENERIC_WRITE
DELETE_CHILD_BITS = 0x40 | GENERIC_ALL | GENERIC_WRITE      # on the parent: the program folder can be replaced
EVERY_USER = {"S-1-1-0": "Everyone (Svi)", "S-1-5-11": "Authenticated Users (Prijavljeni korisnici)",
              "S-1-5-32-545": "Users (Korisnici)", "S-1-5-4": "INTERACTIVE"}
OTHER_BROAD = {"S-1-5-32-546": "Guests (Gosti)", "S-1-5-7": "ANONYMOUS LOGON", "S-1-5-2": "NETWORK",
               "S-1-5-32-547": "Power Users", "S-1-5-32-555": "Remote Desktop Users", "S-1-5-14": "REMOTE INTERACTIVE"}
TRUSTED = {"S-1-5-18": "SYSTEM", "S-1-5-32-544": "Administrators (Administratori)", "S-1-3-0": "CREATOR OWNER",
           "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464": "TrustedInstaller"}
DOMAIN_BROAD = {513: "Domain Users", 514: "Domain Guests", 515: "Domain Computers"}
DOMAIN_TRUSTED = {500: "Administrator", 512: "Domain Admins", 518: "Schema Admins", 519: "Enterprise Admins"}
PROGRAM_PARTS = ("main.py", "python", "python/python.exe", "python/pythonw.exe", "sinoptik", "verzije")


def _domain_rid(sid: str) -> int | None:
    m = re.fullmatch(r"S-1-5-21-\d+-\d+-\d+-(\d+)", sid or "")
    return int(m.group(1)) if m else None


def sid_kind(sid: str | None) -> str:
    """trusted (Administrators, SYSTEM…), broad (every user or a group of all users) or other (one account or a
    group this check does not know)."""
    if not sid or sid in TRUSTED:
        return "trusted"
    if sid in EVERY_USER or sid in OTHER_BROAD:
        return "broad"
    rid = _domain_rid(sid)
    if rid in DOMAIN_BROAD:
        return "broad"
    if rid in DOMAIN_TRUSTED:
        return "trusted"
    return "other"


def sid_name(sid: str, lookup=None) -> str:
    rid = _domain_rid(sid)
    known = (EVERY_USER.get(sid) or OTHER_BROAD.get(sid) or TRUSTED.get(sid) or DOMAIN_BROAD.get(rid)
             or DOMAIN_TRUSTED.get(rid))
    if known:
        return known
    try:
        name = lookup(sid) if lookup else None
    except OSError:
        name = None
    return f"{name} ({sid})" if name else sid


def judge(owner: str | None, aces: list[tuple[int, int, int, str]] | None, bits: int = WRITE_BITS,
          owner_counts: bool = True) -> tuple[list[str], list[str]]:
    """Who other than Administrators and SYSTEM may change one file or folder: (broad SIDs, other SIDs).
    aces = (type, flags, mask, sid) in the order of the list; None = no list at all (NULL DACL: everyone may do
    everything). Inherit-only entries do not apply to the object itself; a deny for every user takes its rights away
    from all ordinary users, a deny for one SID from that SID. The owner may always change the permissions."""
    if aces is None:
        return ["S-1-1-0"], []
    allowed: dict[str, int] = {}
    denied: dict[str, int] = {}
    denied_all = 0
    for typ, flags, mask, sid in aces:
        if flags & INHERIT_ONLY or not mask & bits:
            continue
        if typ == ALLOWED_ACE:
            allowed[sid] = allowed.get(sid, 0) | (mask & bits)
        elif typ == DENIED_ACE:
            denied[sid] = denied.get(sid, 0) | (mask & bits)
            if sid in EVERY_USER or _domain_rid(sid) == 513:
                denied_all |= mask & bits
    broad, other = [], []
    for sid, m in allowed.items():
        if not m & ~(denied_all | denied.get(sid, 0)):
            continue
        kind = sid_kind(sid)
        (broad if kind == "broad" else other if kind == "other" else []).append(sid)
    if owner_counts and owner:
        kind = sid_kind(owner)
        target = broad if kind == "broad" else other if kind == "other" else None
        if target is not None and owner not in target:
            target.append(owner)
    return broad, other


def _in_profile(path: Path) -> bool:
    users = Path((os.environ.get("SystemDrive") or "C:") + "\\Users")
    p = str(path).lower().replace("/", "\\")
    return p.startswith(str(users).lower() + "\\")


def program_folder_access(root: str | Path, reader=None, lookup=None) -> tuple[str, list[str]]:
    """(state, lines) for the program folder of the nightly tasks: FAIL when ordinary users can change it (or it
    lies in a user profile or on the network), WARN when one named account other than an administrator can,
    OK otherwise. reader(path) -> (owner SID, ACEs) is the Windows reader by default."""
    root = Path(root)
    s = str(root)
    fails, warns = [], []
    if s.startswith(("\\\\", "//")):
        fails.append(f"program je u mrežnom folderu ({s}); noćni zadaci moraju da rade iz lokalnog foldera")
    elif _in_profile(root):
        fails.append(f"program je u korisničkom profilu ({s}: Radna površina, Preuzimanja…), koji menja taj "
                     "korisnik; premestiti ga npr. u C:\\Program Files\\BRPIS")
    if reader is None:
        if os.name != "nt":
            return (FAIL if fails else OK), fails + ["dozvole foldera se proveravaju samo na Windows-u"]
        reader = _read_windows_acl
        lookup = lookup or _lookup_windows_sid
    seen_broad: dict[str, set[str]] = {}
    seen_other: dict[str, set[str]] = {}
    targets = [(root, WRITE_BITS, True, "folder programa")]
    targets += [(root / part, WRITE_BITS, True, part.replace("/", "\\")) for part in PROGRAM_PARTS
                if (root / part).exists()]
    if root.parent != root:
        targets.append((root.parent, DELETE_CHILD_BITS, False, f"nadređeni folder {root.parent}"))
    for path, bits, owner_counts, label in targets:
        try:
            owner, aces = reader(path)
        except OSError as e:
            warns.append(f"dozvole za {label} nisu pročitane ({e})")
            continue
        broad, other = judge(owner, aces, bits, owner_counts)
        for sid in broad:
            seen_broad.setdefault(sid, set()).add(label)
        for sid in other:
            seen_other.setdefault(sid, set()).add(label)
    for sid, labels in seen_broad.items():
        fails.append(f"{sid_name(sid, lookup)} može da menja: {', '.join(sorted(labels))}")
    for sid, labels in seen_other.items():
        warns.append(f"nalog {sid_name(sid, lookup)} (nije administrator) može da menja: {', '.join(sorted(labels))}")
    if fails:
        return FAIL, fails + warns
    return (WARN if warns else OK), warns


def access_text(root: str | Path, state: str, lines: list[str]) -> str:
    head = {OK: f"Folder programa {root} menjaju samo administratori i SYSTEM – u redu za noćne zadatke.",
            WARN: f"Folder programa {root}: zadatak sme da se napravi, ali proverite:",
            FAIL: f"GREŠKA: folder programa {root} mogu da menjaju obični korisnici. Noćni zadatak radi sa punim "
                  "pravima nad računarom (SYSTEM), pa bi svako ko izmeni datoteku u ovom folderu mogao da preuzme "
                  "računar. Zadatak NIJE napravljen."}[state]
    tail = [] if state != FAIL else [
        "", "Šta uraditi: raspakujte BRPIS u folder koji menjaju samo administratori, npr. C:\\Program Files\\BRPIS",
        "(ili u postojećem folderu uklonite pravo Izmena/Pisanje za Users i Authenticated Users),",
        "pa ponovo pokrenite ovu skriptu kao administrator. Uputstvo: docs\\PILOT.md, odeljak 3."]
    return "\n".join([head] + [f"  - {t}" for t in lines] + tail) + "\n"


def _read_windows_acl(path: Path):  # pragma: no cover - Windows only
    """(owner SID, [(type, flags, mask, SID)]) of a file or folder, or (owner, None) for a NULL DACL."""
    import ctypes
    from ctypes import wintypes
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    PV = ctypes.c_void_p
    advapi.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, ctypes.POINTER(PV),
                                             ctypes.POINTER(PV), ctypes.POINTER(PV), ctypes.POINTER(PV),
                                             ctypes.POINTER(PV)]
    advapi.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi.GetAclInformation.argtypes = [PV, PV, wintypes.DWORD, ctypes.c_int]
    advapi.GetAce.argtypes = [PV, wintypes.DWORD, ctypes.POINTER(PV)]
    kernel32.LocalFree.argtypes = [PV]

    class SizeInfo(ctypes.Structure):
        _fields_ = [("AceCount", wintypes.DWORD), ("AclBytesInUse", wintypes.DWORD),
                    ("AclBytesFree", wintypes.DWORD)]

    owner, dacl, sd = PV(), PV(), PV()
    rc = advapi.GetNamedSecurityInfoW(str(path), 1, 0x1 | 0x4, ctypes.byref(owner), None, ctypes.byref(dacl),
                                      None, ctypes.byref(sd))
    if rc:
        raise OSError(rc, ctypes.FormatError(rc))
    try:
        owner_sid = _sid_string(owner) if owner.value else None
        if not dacl.value:
            return owner_sid, None
        info = SizeInfo()
        if not advapi.GetAclInformation(dacl, ctypes.byref(info), ctypes.sizeof(info), 2):
            raise ctypes.WinError(ctypes.get_last_error())
        aces = []
        for i in range(info.AceCount):
            ace = PV()
            if not advapi.GetAce(dacl, i, ctypes.byref(ace)):
                continue
            head = ctypes.cast(ace, ctypes.POINTER(ctypes.c_ubyte))
            typ, flags = head[0], head[1]
            if typ not in (ALLOWED_ACE, DENIED_ACE):
                continue
            mask = ctypes.cast(PV(ace.value + 4), ctypes.POINTER(wintypes.DWORD))[0]
            aces.append((typ, flags, mask, _sid_string(PV(ace.value + 8))))
        return owner_sid, aces
    finally:
        kernel32.LocalFree(sd)


def _sid_string(psid) -> str:  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    out = wintypes.LPWSTR()
    if not advapi.ConvertSidToStringSidW(psid, ctypes.byref(out)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return out.value
    finally:
        ctypes.WinDLL("kernel32").LocalFree(ctypes.cast(out, ctypes.c_void_p))


def _lookup_windows_sid(sid: str) -> str | None:  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    psid = ctypes.c_void_p()
    if not advapi.ConvertStringSidToSidW(wintypes.LPCWSTR(sid), ctypes.byref(psid)):
        return None
    try:
        name, dom = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
        n, d, use = wintypes.DWORD(256), wintypes.DWORD(256), wintypes.DWORD()
        if not advapi.LookupAccountSidW(None, psid, name, ctypes.byref(n), dom, ctypes.byref(d), ctypes.byref(use)):
            return None
        return f"{dom.value}\\{name.value}" if dom.value else name.value
    finally:
        ctypes.WinDLL("kernel32").LocalFree(psid)


def _program_check(r: Report, server: bool, root: Path | None = None, reader=None) -> None:
    """--provera line for the program folder: an error on the database PC (nightly backup as SYSTEM), else a
    warning; not shown outside Windows unless a reader is given (tests)."""
    if reader is None and os.name != "nt":
        return
    from . import update
    root = root or update.install_root(update.code_dir())
    state, lines = program_folder_access(root, reader=reader)
    if state == FAIL and not server:
        state = WARN
    detail = "menjaju ga samo administratori i SYSTEM" if state == OK else "; ".join(lines)
    r.add("Dozvole foldera programa", state, f"{root}: {detail}")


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
            _program_check(r, bool(cfg and cfg.server))
        except Exception as e:                          # never let the report fail over the permission reader
            r.add("Dozvole foldera programa", WARN, f"nisu pročitane ({e})")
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


def main(argv: list[str] | None = None) -> int:
    """`python -m sinoptik.netcheck --dozvole <folder>`: 0 in order, 1 warning, 2 ordinary users can change it."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2 or args[0] != "--dozvole":
        print("Upotreba: python -m sinoptik.netcheck --dozvole <folder programa>")
        return 2
    root = Path(args[1]).resolve()
    try:
        state, lines = program_folder_access(root)
    except Exception as e:                              # the set-up script must not go on after a crash
        print(f"GREŠKA: provera dozvola foldera {root} nije uspela ({e}). Zadatak NIJE napravljen.")
        return 3
    print(access_text(root, state, lines), end="")
    return {OK: 0, WARN: 1, FAIL: 2}[state]


if __name__ == "__main__":
    sys.exit(main())
