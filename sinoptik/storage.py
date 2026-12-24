"""Where the case database lives and how it is opened (v0.19).

Configuration (``sinoptik.ini``), looked up in this order – the first file found wins:
  1. ``--config <file>`` on the command line
  2. ``sinoptik.ini`` next to Sinoptik.exe
  3. ``%PROGRAMDATA%\\Sinoptik\\sinoptik.ini``  (machine-wide; also used by the scheduled backup task)
  4. ``sinoptik.ini`` in the user's data folder
Without a file: local single-user database in the user's data folder.

    [baza]
    putanja = \\\\SERVER\\Sinoptik\\sinoptik.db
    sifrovana = da          ; SQLCipher (AES-256); the key is in the key file below
    server = ne             ; da = this PC holds the database and makes the nightly backups
    kljuc =                 ; optional key-file path (default: %PROGRAMDATA%\\Sinoptik\\kljuc.bin)

Encryption key: 32 random bytes. On Windows the key file is protected with DPAPI (machine scope: readable only
on this computer). For safekeeping the key is shown once as a recovery code ``XXXX-XXXX-…`` that the
administrator prints and keeps locked away – without it, backups cannot be opened on another computer.

Network folder: SQLite in rollback-journal mode (never WAL on a share), busy timeout 15 s, short transactions.
"""
from __future__ import annotations

import base64
import configparser
import hashlib
import os
import secrets
import shutil
import socket
import sqlite3
import sys
import tempfile
import time
import urllib.parse
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

try:
    import sqlcipher3.dbapi2 as _cipher        # pip: sqlcipher3-wheels
except ImportError:                            # pragma: no cover - plain mode still works
    _cipher = None

BUSY_MS = 15_000
INI = "sinoptik.ini"
KEY_FILE = "kljuc.bin"
_HEADER = b"SQLite format 3\x00"

# C33 (v0.153.0): THE definition of "a database error" for the whole program. The encrypted database is opened with
# the SQLCipher driver, whose exceptions are NOT subclasses of sqlite3's: `except sqlite3.Error` catches nothing on
# the server set-up. Outside this file every handler names these tuples (tests/test_storage_paths.py checks it).
Errors: tuple = (sqlite3.Error,) + ((_cipher.Error,) if _cipher else ())
OperationalErrors: tuple = (sqlite3.OperationalError,) + ((_cipher.OperationalError,) if _cipher else ())
IntegrityErrors: tuple = (sqlite3.IntegrityError,) + ((_cipher.IntegrityError,) if _cipher else ())


class StorageError(Exception):
    pass


class MissingDatabase(StorageError):
    """C20: the configured database file is not there (moved, renamed, wrong path in sinoptik.ini). A new, empty
    database is made only by the explicit set-up (first start, "Premesti bazu…"), never by a wrong path."""

    def __init__(self, path):
        self.path = Path(path)
        super().__init__(f"Baza slučajeva nije pronađena: {self.path}\n\nDatoteka ne postoji ili je prazna – "
                         "možda je premeštena ili preimenovana, ili je putanja u sinoptik.ini pogrešna. Nova prazna "
                         "baza se NE pravi; proverite putanju (administrator) i pokrenite program ponovo.")


def cipher_available() -> bool:
    return _cipher is not None


def hostname() -> str:
    return os.environ.get("COMPUTERNAME") or socket.gethostname()


# ---------------------------------------------------------------- configuration
@dataclass
class Config:
    db_path: Path
    encrypted: bool = False
    server: bool = True            # local database: this PC makes its own backups
    key_path: Path | None = None
    source: Path | None = None     # ini file the settings came from (None = defaults)

    @property
    def shared(self) -> bool:
        p = str(self.db_path)
        return p.startswith("\\\\") or p.startswith("//") or not self.server


def machine_dir() -> Path:
    base = os.environ.get("PROGRAMDATA")
    return Path(base) / "Sinoptik" if base else Path.home() / ".sinoptik"


def app_dir() -> Path:
    """The program folder the user has (sinoptik.ini, modeli\\ and other local files beside the program). A version
    installed by the automatic update runs from <folder>\\verzije\\<v>\\ and still uses that folder (v0.54)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    code = Path(__file__).resolve().parent.parent
    return code.parent.parent if code.parent.name.lower() == "verzije" else code


def config_candidates(data_dir: Path, argv: list[str] | None = None) -> list[Path]:
    argv = sys.argv if argv is None else argv
    out = []
    if "--config" in argv and argv.index("--config") + 1 < len(argv):
        out.append(Path(argv[argv.index("--config") + 1]))
    return out + [app_dir() / INI, machine_dir() / INI, Path(data_dir) / INI]


def load_config(data_dir: Path, argv: list[str] | None = None) -> Config:
    cands = config_candidates(data_dir, argv)
    explicit = len(cands) > 3                                  # --config: taj fajl važi i bez [baza]
    for i, f in enumerate(cands):
        if f.is_file():
            cp = configparser.ConfigParser(inline_comment_prefixes=(";", "#"))
            cp.read(f, encoding="utf-8")
            if not cp.has_section("baza") and not (explicit and i == 0):
                continue                                       # npr. samo [diktiranje] pored programa
            s = cp["baza"] if cp.has_section("baza") else {}
            yes = lambda k, d: str(s.get(k, d)).strip().lower() in ("da", "yes", "1", "true")  # noqa: E731
            path = Path(os.path.expandvars(s.get("putanja", "").strip() or str(Path(data_dir) / "sinoptik.db")))
            key = s.get("kljuc", "").strip()
            return Config(path, yes("sifrovana", "ne"), yes("server", "ne"), Path(key) if key else None, f)
    return Config(Path(data_dir) / "sinoptik.db", source=None)


def save_config(cfg: Config, target: Path | None = None) -> Path:
    """Writes the ini; by default machine-wide, falling back to the user's data folder if not allowed."""
    targets = [target] if target else [cfg.source or machine_dir() / INI]
    for t in targets:
        cp = _read_ini(t)                                      # ostali odeljci (npr. [diktiranje]) ostaju
        cp["baza"] = {"putanja": str(cfg.db_path), "sifrovana": "da" if cfg.encrypted else "ne",
                      "server": "da" if cfg.server else "ne", "kljuc": str(cfg.key_path or "")}
        try:
            t.parent.mkdir(parents=True, exist_ok=True)
            with open(t, "w", encoding="utf-8") as fh:
                fh.write("; BRPIS – podešavanje baze (v0.19)\n")
                cp.write(fh)
            cfg.source = t
            return t
        except OSError as e:
            err = e
    raise StorageError(f"Podešavanje nije moguće sačuvati: {err}")


def _read_ini(path: Path) -> configparser.ConfigParser:
    cp = configparser.ConfigParser(inline_comment_prefixes=(";", "#"))
    if path.is_file():
        try:
            cp.read(path, encoding="utf-8")
        except (OSError, configparser.Error):
            pass
    return cp


def _settings_files() -> list[Path]:
    return [app_dir() / INI, machine_dir() / INI]


def ini_value(section: str, key: str) -> str | None:
    """Podešavanje ovog računara (npr. [diktiranje] model) iz sinoptik.ini pored programa ili u %PROGRAMDATA%."""
    for f in _settings_files():
        cp = _read_ini(f)
        if cp.has_option(section, key):
            return cp.get(section, key)
    return None


def set_ini_value(section: str, key: str, value: str) -> Path:
    """Upisuje vrednost u postojeći sinoptik.ini (pored programa ili u %PROGRAMDATA%) menjajući samo taj red, pa
    ostali odeljci i komentari ostaju; ako fajla nema, pravi ga pored programa. Vraća fajl u koji je upisano."""
    files = _settings_files()
    targets = [f for f in files if f.is_file()] + [f for f in files if not f.is_file()]
    err: OSError | None = None
    for t in targets:
        try:
            lines = t.read_text(encoding="utf-8").splitlines() if t.is_file() else ["; BRPIS – podešavanja"]
            out, in_sec, done, seen = [], False, False, False
            for line in lines:
                st = line.strip()
                if st.startswith("[") and st.endswith("]"):
                    if in_sec and not done:
                        out.append(f"{key} = {value}")
                        done = True
                    in_sec = st[1:-1].strip().lower() == section.lower()
                    seen = seen or in_sec
                elif in_sec and not done and "=" in st and not st.startswith((";", "#")) \
                        and st.split("=", 1)[0].strip().lower() == key.lower():
                    out.append(f"{key} = {value}")
                    done = True
                    continue
                out.append(line)
            if not done:
                if not seen:
                    out += ["", f"[{section}]"]
                out.append(f"{key} = {value}")
            t.parent.mkdir(parents=True, exist_ok=True)
            t.write_text("\n".join(out) + "\n", encoding="utf-8")
            return t
        except OSError as e:
            err = e
    raise StorageError(f"Podešavanje nije moguće sačuvati: {err}")


# ---------------------------------------------------------------- key
def new_key() -> bytes:
    return secrets.token_bytes(32)


def recovery_code(key: bytes) -> str:
    body = base64.b32encode(key).decode().rstrip("=")                      # 52 characters
    check = base64.b32encode(hashlib.sha256(key).digest()).decode()[:4]
    s = body + check
    return "-".join(s[i:i + 4] for i in range(0, len(s), 4))


def parse_recovery_code(code: str) -> bytes:
    s = "".join(ch for ch in code.upper() if ch.isalnum()).replace("0", "O").replace("1", "I").replace("8", "B")
    if len(s) != 56:
        raise StorageError("Kod za oporavak ključa ima 56 znakova (14 grupa po 4).")
    try:
        key = base64.b32decode(s[:52] + "====")
    except ValueError:
        raise StorageError("Kod za oporavak sadrži nedozvoljene znakove.") from None
    if base64.b32encode(hashlib.sha256(key).digest()).decode()[:4] != s[52:]:
        raise StorageError("Kod za oporavak nije ispravan – proverite da li je neka grupa pogrešno prepisana.")
    return key


def default_key_path(cfg: Config) -> Path:
    return cfg.key_path or machine_dir() / KEY_FILE


def _dpapi(data: bytes, protect: bool) -> bytes:   # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    src, dst = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), BLOB()
    crypt = ctypes.windll.crypt32
    flags = 0x1 | 0x4                     # CRYPTPROTECT_UI_FORBIDDEN | CRYPTPROTECT_LOCAL_MACHINE
    ok = (crypt.CryptProtectData(ctypes.byref(src), "Sinoptik", None, None, None, flags, ctypes.byref(dst))
          if protect else
          crypt.CryptUnprotectData(ctypes.byref(src), None, None, None, None, flags, ctypes.byref(dst)))
    if not ok:
        raise StorageError("Windows nije mogao da " + ("zaštiti" if protect else "otvori") + " ključ (DPAPI).")
    try:
        return ctypes.string_at(dst.pbData, dst.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(dst.pbData)


def write_key(path: Path, key: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    blob = b"DPAPI1" + _dpapi(key, True) if os.name == "nt" else b"PLAIN1" + key
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(blob)
    os.replace(tmp, path)


def read_key(path: Path) -> bytes | None:
    if not path.is_file():
        return None
    blob = path.read_bytes()
    if blob.startswith(b"DPAPI1"):
        return _dpapi(blob[6:], False)
    if blob.startswith(b"PLAIN1"):
        return blob[6:]
    raise StorageError(f"Datoteka ključa {path} nije ispravna.")


# ---------------------------------------------------------------- connection
_ON_WINDOWS = os.name == "nt"


def sqlite_uri(path: str | Path, mode: str = "ro") -> str:
    """C1 (v0.153.0): the SQLite URI of a file, for every read-only opening in the program. Plain "file:" + path
    breaks on a network path: \\\\SERVER\\Folder\\x.db became file://SERVER/Folder/x.db and SQLite took SERVER for the
    URI authority ("invalid uri authority"); a #, ? or % in a folder name opened another file. Here the path is
    percent-encoded and a network path gets four slashes (file:////SERVER/Folder/x.db: empty authority, path
    //SERVER/Folder/x.db, which SQLite on Windows opens as \\\\SERVER\\Folder\\x.db). A mapped drive letter
    (S:\\Folder\\x.db -> file:S:/Folder/x.db) and a local path work as before."""
    p = str(path)
    if _ON_WINDOWS or p.startswith("\\\\"):
        p = p.replace("\\", "/")
    if p.startswith("//"):
        p = "//" + p                                   # network path: empty authority, the path keeps //SERVER
    return f"file:{urllib.parse.quote(p, safe='/:')}?mode={mode}"


def add_column(conn, table: str, column: str, definition: str) -> bool:
    """C3 (v0.153.0): ALTER TABLE … ADD COLUMN that another PC may do at the same second (all PCs restart together
    after a forced update): \"duplicate column name\" then means the column is there, not an error. True when this
    call added the column."""
    def have() -> bool:
        return column in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    if have():
        return False
    try:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    except Errors as e:
        if "duplicate column" in str(e).lower() or have():
            return False
        raise
    return True


def seed_once(conn, exists_sql: str, seed) -> bool:
    """C3 (v0.153.0): a starter list is written once. The "is it empty?" check is repeated under the write lock
    (BEGIN IMMEDIATE), so two PCs starting at the same second cannot both seed. seed(conn) writes the rows; True
    when this call seeded."""
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute(exists_sql).fetchone():
            conn.rollback()
            return False
        seed(conn)
        conn.commit()
        return True
    except BaseException:
        conn.rollback()
        raise


def database_missing(path: str | Path) -> bool:
    """C20: no database at path (no file, or an empty one SQLite would silently turn into a new database)."""
    try:
        return Path(path).stat().st_size == 0
    except OSError:
        return True


def is_plain_sqlite(path: Path) -> bool:
    try:
        with open(path, "rb") as fh:
            return fh.read(16) == _HEADER
    except OSError:
        return False


def connect(path: str | Path, key: bytes | None = None, readonly: bool = False):
    """Opens a database (encrypted when a key is given) with settings that are safe on a network folder."""
    path = Path(path)
    if key is not None and _cipher is None:
        raise StorageError("Šifrovana baza zahteva paket sqlcipher3 (sqlcipher3-wheels).")
    drv = _cipher if key is not None else sqlite3
    target = sqlite_uri(path) if readonly else str(path)
    try:
        conn = drv.connect(target, timeout=BUSY_MS / 1000, uri=readonly)
    except Errors as e:
        raise StorageError(f"Baza {path} nije dostupna: {e}") from e
    conn.row_factory = drv.Row
    try:
        if key is not None:
            conn.execute(f"PRAGMA key = \"x'{key.hex()}'\"")
        conn.execute(f"PRAGMA busy_timeout = {BUSY_MS}")
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        if not readonly and conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal":
            conn.execute("PRAGMA journal_mode = DELETE")      # WAL does not work on network shares
    except Errors as e:
        conn.close()
        if key is not None and is_plain_sqlite(path):
            raise StorageError("Baza nije šifrovana, a podešavanje traži šifrovanu bazu.") from e
        if key is None and path.exists() and path.stat().st_size and not is_plain_sqlite(path):
            raise StorageError("Baza je šifrovana – na ovom računaru nedostaje ključ.") from e
        if key is not None:
            raise StorageError("Ključ ne odgovara bazi (pogrešan ključ ili oštećena datoteka).") from e
        raise StorageError(f"Baza {path} nije dostupna: {e}") from e
    return conn


STEP_PAUSE = 0.02          # s after every step of a stepped copy (group 7, F2): a waiting save gets in here
STEP_BUSY_SLEEP = 0.05     # s to wait when a step finds the database locked by a save in progress
STEP_GIVE_UP_S = 10 * 60   # group 7 (F2/R9): a stepped copy not finished in this time gives up – never one step


class _StartedOver(Exception):
    pass


class CopyGaveUp(StorageError):
    """Group 7 (F2, R9): a copy in steps kept starting over (other computers saved) and did not finish in time, or
    it was stopped. There is no fall-back to one step: one step holds the read lock for the whole copy, and every
    other computer's save waits behind it (and fails after 15 s on a slow share)."""

    def __init__(self, message: str, restarts: int = 0, stopped: bool = False):
        super().__init__(message)
        self.restarts, self.stopped = restarts, stopped


def raw(conn):
    """The driver's own connection behind the program's stand-in (db.SharedConnection, RCN1): SQLite's backup API
    and type checks need it. A bare connection is returned as it is."""
    return getattr(conn, "raw", conn)


def backup_into(src_conn, out, pages: int | None = None, pause: float = STEP_PAUSE,
                give_up_s: float | None = STEP_GIVE_UP_S, progress=None, deadline=None) -> int:
    """SQLite's online backup of src_conn into out. Returns how many times a stepped copy started over.

    pages=None: one step (a local file, a database nobody else uses, the 02:00 copy): holds the read lock for the
    whole copy. With `pages` (group 7, F2/F3/R9) it copies that many pages per step and pauses `pause` s after each
    step, so another computer's save waits at most one small step. SQLite starts a stepped copy over whenever
    another connection writes; the copy goes on until it gets through once, but at most `give_up_s` seconds
    (or until `deadline()` – a time.monotonic() value, None for none – has passed): then CopyGaveUp. There is NO
    fall-back to one step. Either way a finished copy is complete and consistent.
    progress(copied, total, restarts): after every step (from the thread that copies)."""
    src_conn, out = raw(src_conn), raw(out)
    if not pages:
        src_conn.backup(out)
        return 0
    seen = {"left": None, "over": 0}
    start = time.monotonic()
    limit = start + give_up_s if give_up_s is not None else None

    def step(status, remaining, total):
        if seen["left"] is not None and status == 0 and remaining >= seen["left"]:
            seen["over"] += 1                           # a copied step that brought nothing: it started over
        seen["left"] = remaining
        if progress is not None:
            progress(total - remaining, total, seen["over"])
        if remaining <= 0:
            return
        now = time.monotonic()
        end = deadline() if deadline is not None else None
        if (limit is not None and now > limit) or (end is not None and now > end):
            raise _StartedOver()
        if pause > 0 and status == 0:                   # 0 = SQLITE_OK: a step was copied; let a save in
            time.sleep(pause)

    try:
        src_conn.backup(out, pages=pages, progress=step, sleep=STEP_BUSY_SLEEP)
    except _StartedOver:
        stopped = deadline is not None and deadline() is not None and time.monotonic() > deadline() and not (
            limit is not None and time.monotonic() > limit)
        raise CopyGaveUp(
            ("Kopiranje je prekinuto." if stopped else
             f"Baza je bila stalno zauzeta: kopiranje je počinjalo iznova {seen['over']} puta (drugi računari su "
             f"čuvali promene) i nije završeno za {round(time.monotonic() - start)} s."),
            seen["over"], stopped) from None
    return seen["over"]


def copy_database(src_conn, dst: Path, key: bytes | None = None, pages: int | None = None, **step) -> None:
    """Consistent copy of an open database to dst, encrypted with key (or plain when key is None).
    Works across plain/encrypted (sqlcipher_export) – the online backup API needs the same page format.
    pages: copy in steps of that many pages (backup_into); step: its pause, give_up_s, progress and deadline.
    C6 (v0.153.0): a plain snapshot made on the way to an encrypted copy lives in this PC's temporary folder, never
    beside dst (the share), and is deleted on every path; a dst left half-written by a failure is deleted too."""
    dst = Path(dst)
    if dst.exists():
        dst.unlink()
    try:
        _copy_database(src_conn, dst, key, pages, step)
    except BaseException:
        _unlink_quietly(dst)
        raise


def _copy_database(src_conn, dst: Path, key: bytes | None, pages: int | None, step: dict) -> None:
    src_conn = raw(src_conn)                           # RCN1: the real connection behind the stand-in
    plain_src = isinstance(src_conn, sqlite3.Connection)
    if (key is None) == plain_src:                     # same format: online backup API
        out = connect(dst, key)
        try:
            with out:
                backup_into(src_conn, out, pages, **step)
        finally:
            out.close()
        return
    if _cipher is None:
        raise StorageError("Šifrovanje zahteva paket sqlcipher3 (sqlcipher3-wheels).")
    if plain_src:                                      # plain -> encrypted: plain snapshot (local), then export
        work = Path(tempfile.mkdtemp(prefix=TMP_PREFIX))
        try:
            tmp = work / "snimak.db"
            snap = sqlite3.connect(str(tmp))
            try:
                with snap:
                    backup_into(src_conn, snap, pages, **step)
            finally:
                snap.close()
            c = _cipher.connect(str(tmp))
            try:
                ver = c.execute("PRAGMA user_version").fetchone()[0]
                c.execute(f"ATTACH DATABASE ? AS enc KEY \"x'{key.hex()}'\"", (str(dst),))
                c.execute("SELECT sqlcipher_export('enc')")
                c.execute(f"PRAGMA enc.user_version = {ver}")
                c.execute("DETACH DATABASE enc")
            finally:
                c.close()
        finally:
            shutil.rmtree(work, ignore_errors=True)
    else:                                              # encrypted -> plain
        ver = src_conn.execute("PRAGMA user_version").fetchone()[0]
        src_conn.execute("ATTACH DATABASE ? AS plaintext KEY ''", (str(dst),))
        try:
            src_conn.execute("SELECT sqlcipher_export('plaintext')")
            src_conn.execute(f"PRAGMA plaintext.user_version = {ver}")
        except BaseException:
            try:
                src_conn.execute("DETACH DATABASE plaintext")
            except Errors:
                pass
            raise
        src_conn.execute("DETACH DATABASE plaintext")


def _unlink_quietly(path: Path) -> None:
    try:
        Path(path).unlink()
    except OSError:
        pass


TMP_PREFIX = "brpis_kopija_"           # C6: this PC's temporary folders of a database copy
LEFTOVER_HOURS = 24                    # C6: a copy's temporary file older than this is a leftover of a failure
_LEFTOVER_SUFFIXES = (".db.tmp", ".db.plain.tmp")


def sweep_leftovers(folder: str | Path | None = None, now: float | None = None) -> list[Path]:
    """C6 (v0.153.0): deletes temporary database copies older than LEFTOVER_HOURS that a failed move or encryption
    (or a power cut) left behind – in `folder` (the database's folder: <name>.db.tmp, <name>.db.plain.tmp of
    older versions) and this PC's temporary folders of copy_database. Such a file can hold every case in
    readable form. A fresh one may belong to a copy that is running right now and stays. Returns what was deleted."""
    now = time.time() if now is None else now
    limit = now - LEFTOVER_HOURS * 3600
    gone: list[Path] = []
    if folder is not None:
        try:
            for e in os.scandir(folder):
                if e.is_file() and e.name.lower().endswith(_LEFTOVER_SUFFIXES) and e.stat().st_mtime < limit:
                    try:
                        os.unlink(e.path)
                        gone.append(Path(e.path))
                    except OSError:
                        pass
        except OSError:
            pass
    try:
        for e in os.scandir(tempfile.gettempdir()):
            if e.name.startswith(TMP_PREFIX) and e.is_dir() and e.stat().st_mtime < limit:
                shutil.rmtree(e.path, ignore_errors=True)
                gone.append(Path(e.path))
    except OSError:
        pass
    return gone


def cipher_diagnosis(path: Path, key: bytes) -> str | None:
    """Group 7 (R2): why an encrypted file does not open with `key`. SQLCipher checks every page with its HMAC: with
    a wrong key NO page passes, while in a damaged (or cut short) file most pages pass. 'wrong', 'damaged' or None
    (cannot tell: no SQLCipher, an empty file, the file cannot be read)."""
    if _cipher is None:
        return None
    try:
        pages = Path(path).stat().st_size // 4096
    except OSError:
        return None
    if pages <= 0:
        return None
    try:
        c = _cipher.connect(str(path))
        try:
            c.execute(f"PRAGMA key = \"x'{key.hex()}'\"")
            failed = len(c.execute("PRAGMA cipher_integrity_check").fetchall())
        finally:
            c.close()
    except (*Errors, MemoryError):
        return None
    return "wrong" if failed >= pages else "damaged"


def cipher_problems(conn) -> list[str]:
    """Group 7 (R1): SQLCipher's check of every page of an open encrypted database (empty list: all pages good).
    A plain sqlite3 connection has nothing to check."""
    if _cipher is None or isinstance(raw(conn), sqlite3.Connection):
        return []
    return [str(r[0]) for r in conn.execute("PRAGMA cipher_integrity_check").fetchall()]


def verify(path: Path, key: bytes | None) -> int:
    """integrity_check + case count; returns the number of cases or raises StorageError."""
    c = connect(path, key, readonly=True)
    try:
        res = c.execute("PRAGMA integrity_check").fetchone()[0]
        if res != "ok":
            raise StorageError(f"Provera integriteta nije prošla: {res}")
        return c.execute("SELECT count(*) FROM cases").fetchone()[0]
    except Errors as e:
        raise StorageError(f"Kopija nije ispravna: {e}") from e
    finally:
        c.close()


def move_database(src: Path, src_key: bytes | None, dst: Path, dst_key: bytes | None) -> int:
    """Copies the database to its new place (e.g. the shared folder), encrypting it if dst_key is given,
    verifies the copy and renames the original to *_premestena_<date>.db. Returns the number of cases.
    C6 (v0.153.0): when anything fails before the copy is in place, its temporary file (<dst>.tmp) is deleted."""
    dst = Path(dst)
    if dst.exists():
        raise StorageError(f"Na odredištu već postoji baza: {dst}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp")
    try:
        s = connect(src, src_key)
        try:
            copy_database(s, tmp, dst_key)
            n = verify(tmp, dst_key)
            if n != s.execute("SELECT count(*) FROM cases").fetchone()[0]:
                raise StorageError("Broj slučajeva u kopiji ne odgovara originalu.")
        finally:
            s.close()
        os.replace(tmp, dst)
    except BaseException:
        _unlink_quietly(tmp)
        raise
    old = Path(src)
    old.rename(moved_name(old))
    return n


def moved_name(old: Path) -> Path:
    """Free name for the original left behind by a move: *_premestena_<date>_<time>.db, with _2, _3, …
    when an earlier move from the same folder in the same minute already took it (Windows refuses to
    rename onto an existing file, and elsewhere it would silently replace that earlier copy)."""
    old = Path(old)
    base = f"{old.stem}_premestena_{datetime.now():%Y-%m-%d_%H%M}"
    cand, i = old.with_name(base + ".db"), 1
    while cand.exists():
        i += 1
        cand = old.with_name(f"{base}_{i}.db")
    return cand


def disk_free_mb(path: Path) -> int:
    try:
        return shutil.disk_usage(Path(path).parent).free // 2**20
    except OSError:
        return -1
