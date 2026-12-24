"""The department database on the server (coordinator design, 5 Dec 2026, option A: SQLite + SQLCipher on the share).

No Qt here. What the server step adds to the storage of v0.19-v0.26:

move / encrypt   ``relocate()`` moves the database (and/or encrypts it) together with what lives beside it: the
                 dictation audio (``diktati\\``, re-encrypted under the new key and checked BEFORE the database is
                 moved; a failure leaves the database and the audio as they were), the organ classifier
                 (``modeli\\organi\\``) and the dictation models (``diktat_modeli\\``), copied and checked.
                 ``indeksi\\`` and ``azuriranje\\`` are not carried: they are rebuilt and republished. A folder set
                 explicitly in the settings is left alone. The old audio key stays in the settings (read only), so a
                 clip still waiting on another PC opens and is stored under the new key when it is uploaded.
moved copy       the plain ``*_premestena_*.db`` and the carried folders stay 14 days, then an Administrator's
                 session on the same PC deletes them at start (``cleanup_moved``), with a log line.
pre-upgrade      ``sinoptik_pre-vNN_*.db`` beside the database: the newest 3 are kept, none younger than 14 days is
                 deleted (``prune_pre_upgrade``).
restore          ``open_backup`` / ``restore_fresh``: a backup zip on a PC without a database (or with a key it does
                 not have), with the recovery code; an existing database file is copied before it is replaced.
checklist        ``checklist()``: the state of every step of setting up the server, for „Podešavanje servera…”.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from . import storage

MOVED_KEY = "server_moved_from"          # settings: JSON {host, db, folders, at, until} of the last move
MOVED_KEEP_DAYS = 14
PRE_KEEP, PRE_MIN_DAYS = 3, 14
CODE_KEY = "server_code_kept"            # settings: 'time|username' – the recovery code is printed and kept locked
CARRY = (("diktati",), ("modeli", "organi"), ("diktat_modeli",))
TASK_NAME = r"Sinoptik\Rezervna kopija"   # tools/server_task.bat
PRE_RE = re.compile(r"_pre-v\d+_(\d{4}-\d{2}-\d{2})_(\d{6})\.db$")
CHUNK = 1 << 20


class ServerError(Exception):
    pass


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while b := fh.read(CHUNK):
            h.update(b)
    return h.hexdigest()


def _setting(conn, key: str) -> str | None:
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r[0] if r and r[0] is not None else None


def _set(conn, key: str, value: str | None) -> None:
    with conn:
        if value is None:
            conn.execute("DELETE FROM settings WHERE key=?", (key,))
        else:
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, value))


# ================================================================ G3: pre-upgrade copies beside the database
def prune_pre_upgrade(db_path: Path, today: datetime | None = None, keep: int = PRE_KEEP,
                      min_days: int = PRE_MIN_DAYS) -> list[Path]:
    """Deletes the pre-upgrade copies (``<stem>_pre-vNN_<date>_<time>.db``) beside the database except the newest
    ``keep``; a copy younger than ``min_days`` days is never deleted. Returns the deleted files."""
    db_path = Path(db_path)
    today = today or _now()
    found = []
    try:
        names = list(db_path.parent.glob(f"{db_path.stem}_pre-v*.db"))
    except OSError:
        return []
    for p in names:
        m = PRE_RE.search(p.name)
        if not m:
            continue
        found.append((datetime.strptime(m[1] + m[2], "%Y-%m-%d%H%M%S"), p))
    found.sort(reverse=True)
    deleted = []
    for at, p in found[keep:]:
        if today - at < timedelta(days=min_days):
            continue
        try:
            p.unlink()
            deleted.append(p)
        except OSError:
            pass
    return deleted


# ================================================================ G1: move / encrypt with what lives beside the DB
@dataclass
class MoveResult:
    cases: int
    db_path: Path
    old_copy: Path | None                 # the plain *_premestena_*.db (None when nothing was left behind)
    until: datetime                       # when the old copy and the carried folders are deleted
    clips: int = 0                        # dictation clips re-encrypted or copied
    folders: list[str] = field(default_factory=list)   # carried folders (their old paths)


def _clip_rows(conn) -> list[str]:
    try:
        return [r[0] for r in conn.execute("SELECT token FROM dictation_clips WHERE audio='ok'")]
    except storage.Errors:
        return []


def _explicit(conn, key: str) -> bool:
    try:
        return bool((_setting(conn, key) or "").strip())
    except storage.Errors:
        return False


def _target_audio_key(conn, src_key: bytes | None, dst_key: bytes | None) -> tuple[bytes | None, str | None]:
    """(the audio key of the database after the step, a plain key to store in its settings or None)."""
    from . import dictation_learn as dl
    if dst_key is not None:
        return dl.key_for(dst_key), None
    plain = _setting(conn, dl.S_PLAIN_KEY)
    if plain:
        return bytes.fromhex(plain), None
    if src_key is not None:                         # encrypted -> plain: the audio keeps its key, now in settings
        k = dl.key_for(src_key)
        return k, k.hex()
    return None, None


def _copy_checked(src: Path, dst: Path, created: list[Path]) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".kopija")
    shutil.copyfile(src, tmp)
    created.append(tmp)
    if tmp.stat().st_size != src.stat().st_size or _sha(tmp) != _sha(src):
        raise ServerError(f"Kopija datoteke {src.name} nije ispravna.")
    os.replace(tmp, dst)
    created.remove(tmp)
    created.append(dst)


def _carry_tree(src: Path, dst: Path, created: list[Path], progress=None) -> int:
    """Copies the folder file by file (checked by sha256); a file already there with the same content is skipped."""
    n = 0
    for f in sorted(src.rglob("*")):
        if not f.is_file():
            continue
        t = dst / f.relative_to(src)
        if t.is_file() and t.stat().st_size == f.stat().st_size and _sha(t) == _sha(f):
            continue
        _copy_checked(f, t, created)
        n += 1
        if progress:
            progress(f"Kopira se {f.relative_to(src)}")
    return n


def _stage_audio(conn, src_dir: Path, dst_dir: Path, keys: list[bytes], new_key: bytes,
                 created: list[Path]) -> list[tuple[Path, Path]]:
    """Every clip on the share under the new key, written beside its final place as *.novo and checked by opening
    it again. Returns (staged, final) pairs; nothing final is touched yet."""
    from . import dictation_learn as dl
    pairs = []
    for token in _clip_rows(conn):
        src = dl.clip_path(src_dir, token)
        if not src.is_file():
            continue                                   # deleted after training, or still waiting on another PC
        blob = src.read_bytes()
        try:
            plain, used = dl.decrypt_any(keys, blob, token)
        except ValueError:
            raise ServerError(f"Snimak diktata {token[:8]}… nije moguće otvoriti – baza nije menjana.") from None
        out = blob if used == new_key else dl.encrypt(new_key, plain, token)
        final = dl.clip_path(dst_dir, token)
        staged = final.with_name(final.name + ".novo")
        staged.parent.mkdir(parents=True, exist_ok=True)
        staged.write_bytes(out)
        created.append(staged)
        if dl.decrypt(new_key, staged.read_bytes(), token) != plain:     # read back from the disk, new key only
            raise ServerError(f"Provera snimka {token[:8]}… pod novim ključem nije prošla – baza nije menjana.")
        pairs.append((staged, final))
    return pairs


def relocate(db, dst: Path, dst_key: bytes | None, progress=None) -> MoveResult:
    """Moves and/or encrypts the open database ``db`` (CaseDB) to ``dst`` (the same path = encrypt in place), with
    its dictation audio and models. The connection of ``db`` is closed. On any failure before the database is moved
    everything created is removed and the original database is left as it was (StorageError / ServerError)."""
    from . import dictation_learn as dl
    src, src_key = Path(db.path).resolve(), db.key
    dst = Path(os.path.abspath(dst))
    in_place = dst.exists() and dst.resolve() == src
    if not in_place and dst.exists():
        raise storage.StorageError(f"Na odredištu već postoji baza: {dst}")
    conn = db.conn
    old_keys = dl.audio_keys(db) if _clip_rows(conn) else []
    new_audio, store_plain = _target_audio_key(conn, src_key, dst_key)
    src_folder = src.parent
    dst_folder = dst.parent.resolve() if dst.parent.exists() else dst.parent
    same_folder = in_place or dst_folder == src_folder
    audio_set = _explicit(conn, dl.S_AUDIO_DIR)
    src_audio = dl.audio_dir(db)
    dst_audio = src_audio if audio_set or same_folder else dst_folder / dl.AUDIO_DIR
    carry = []                                         # folders beside the database that move with it
    if not same_folder:
        for parts in CARRY:
            if parts == (dl.MODEL_DIR,) and _explicit(conn, dl.S_MODEL_DIR):
                continue
            if parts == (dl.AUDIO_DIR,):
                continue                               # the audio is re-encrypted clip by clip below
            s = src_folder.joinpath(*parts)
            if s.is_dir():
                carry.append((s, dst_folder.joinpath(*parts)))
    created: list[Path] = []
    pairs: list[tuple[Path, Path]] = []
    tmp = dst.with_name(dst.stem + "_sifrovana.db") if in_place else None
    try:
        if old_keys and new_audio is not None and src_audio.is_dir():
            if progress:
                progress("Snimci diktata se šifruju novim ključem i proveravaju…")
            pairs = _stage_audio(conn, src_audio, dst_audio, old_keys, new_audio, created)
        for s, d in carry:
            if progress:
                progress(f"Kopira se {s.name}…")
            _carry_tree(s, d, created, progress)
        conn.close()
        left_before = set(src.parent.glob(f"{src.stem}_premestena_*.db"))
        if progress:
            progress("Baza se kopira i proverava…")
        if in_place:
            if tmp.exists():
                tmp.unlink()
            n = storage.move_database(src, src_key, tmp, dst_key)      # original renamed to *_premestena_*
            os.replace(tmp, dst)
        else:
            n = storage.move_database(src, src_key, dst, dst_key)
    except BaseException:
        for p in reversed(created):
            try:
                p.unlink()
            except OSError:
                pass
        for t in (tmp, dst.with_name(dst.name + ".tmp")):
            if t is not None and t.exists() and src.exists():        # never the only good copy
                try:
                    t.unlink()
                except OSError:
                    pass
        raise
    # the database is in its new place: the staged audio takes the final names (old keys stay readable meanwhile)
    for staged, final in pairs:
        os.replace(staged, final)
    new_left = set(src.parent.glob(f"{src.stem}_premestena_*.db")) - left_before
    old_copy = max(new_left, key=lambda p: p.stat().st_mtime_ns, default=None)    # the one this move left
    until = _now() + timedelta(days=MOVED_KEEP_DAYS)
    folders = [str(s) for s, _ in carry]
    if not same_folder and not audio_set and src_audio.is_dir():
        folders.append(str(src_audio))
    nc = storage.connect(dst, dst_key)
    try:
        if store_plain:
            _set(nc, dl.S_PLAIN_KEY, store_plain)
        if src_key is not None and dst_key is not None and src_key != dst_key:
            prev = json.loads(_setting(nc, dl.S_PREV_KEYS) or "[]")
            _set(nc, dl.S_PREV_KEYS, json.dumps(prev + [dl.key_for(src_key).hex()]))
        _set(nc, MOVED_KEY, json.dumps({"host": storage.hostname(), "db": str(old_copy) if old_copy else "",
                                        "folders": folders, "at": _now().isoformat(),
                                        "until": until.isoformat()}, ensure_ascii=False))
    finally:
        nc.close()
    return MoveResult(n, dst, old_copy, until, len(pairs), folders)


# ================================================================ G4: the old copy after a move
def moved_info(conn) -> dict | None:
    try:
        return json.loads(_setting(conn, MOVED_KEY) or "null")
    except (ValueError, *storage.Errors):
        return None


def cleanup_moved(db, user=None, today: datetime | None = None, log=None) -> list[str]:
    """At the start of an Administrator's session: 14 days after a move, deletes the plain old copy of the database
    and the folders that were carried, on the PC the move was made on. Returns what was deleted (also logged)."""
    if user is not None and not user.can("manage"):
        return []
    info = moved_info(db.conn)
    if not info:
        return []
    today = today or _now()
    try:
        until = datetime.fromisoformat(info.get("until", ""))
    except ValueError:
        until = today
    if today < until or info.get("host", "").lower() != storage.hostname().lower():
        return []
    done = []
    old = info.get("db") or ""
    if old and Path(old).name.count("_premestena_") and Path(old).is_file():
        try:
            Path(old).unlink()
            done.append(old)
        except OSError:
            return done                                # in use or not allowed: try again at the next start
    for f in info.get("folders") or []:
        p = Path(f)
        if p.is_dir() and p.resolve() != Path(db.path).resolve().parent:
            shutil.rmtree(p, ignore_errors=True)
            if not p.exists():
                done.append(f)
    _set(db.conn, MOVED_KEY, None)
    for d in done:
        if log:
            log(f"Obrisano posle premeštanja baze ({MOVED_KEEP_DAYS} dana): {d}")
    return done


# ================================================================ G6: restore a backup with the recovery code
DAMAGED = ("Kopija je oštećena (datoteka nije cela ili je promenjena) – kod za oporavak nije problem. Izaberite "
           "drugu kopiju: od prethodnog dana ili iz drugog foldera za kopije.")
FOLDER_KEYS = ("backup_dir", "backup_mirror_dir")


@dataclass
class BackupInfo:
    zip_path: Path
    encrypted: bool
    cases: int | None = None              # known once the key is right
    at: str = ""


def open_backup(zip_path: Path, key: bytes | None) -> tuple[BackupInfo, Path, tempfile.TemporaryDirectory]:
    """Extracts sinoptik.db of a backup zip to a temporary folder and checks it with ``key`` (None for a plain copy).
    Returns (info, extracted file, the temporary folder – keep it alive, then cleanup()). StorageError when the key
    is wrong or missing (``info.encrypted`` tells which is needed), BackupError when the copy is damaged."""
    from .backup import BackupError, verify_file
    zip_path = Path(zip_path)
    tmp = tempfile.TemporaryDirectory(prefix="brpis_vracanje_")
    try:
        try:
            with zipfile.ZipFile(zip_path) as z:
                z.extract("sinoptik.db", tmp.name)
        except (OSError, KeyError, zipfile.BadZipFile) as e:
            raise BackupError(f"Datoteka nije rezervna kopija BRPIS-a ({e}).") from None
        raw = Path(tmp.name) / "sinoptik.db"
        enc = not storage.is_plain_sqlite(raw)
        info = BackupInfo(zip_path, enc)
        if enc and key is None:
            raise storage.StorageError("Kopija je šifrovana – potreban je kod za oporavak ključa.")
        ok, msg, n = verify_file(raw, None, key if enc else None)
        if not ok:
            if enc and "ne može da se otvori" in msg:
                # R2: SQLCipher's page check tells a wrong code (no page passes) from a damaged file (most pass);
                # a damaged copy is never "a wrong code": the code is not asked again
                if storage.cipher_diagnosis(raw, key) != "damaged":
                    raise storage.StorageError("Kod za oporavak ne odgovara ovoj kopiji (pogrešan ključ).")
                raise BackupError(DAMAGED)
            raise BackupError(f"{DAMAGED} ({msg})")
        info.cases = n
        m = re.search(r"(\d{4}-\d{2}-\d{2})_(\d{4})", zip_path.name)
        info.at = f"{m[1]} {m[2][:2]}:{m[2][2:]}" if m else ""
        return info, raw, tmp
    except BaseException:
        tmp.cleanup()
        raise


def restore_fresh(zip_path: Path, key: bytes | None, target: Path,
                  folders: dict | None = None) -> tuple[int, Path | None]:
    """A backup becomes the database ``target`` (a PC without its database: a new or replaced computer). An
    existing file at ``target`` is first renamed to ``<stem>_pre-restore_<time>.db``. Returns (cases, that copy).
    Group 7: the restored database keeps no backup folders of the computer the copy came from (R5) and no backup
    lock (R7); `folders`, when given, gets the copy's {backup_dir, backup_mirror_dir} so the window can ask whether
    they are still right here (set_backup_folders)."""
    info, raw, tmp = open_backup(zip_path, key)
    try:
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        kept = None
        if target.exists():
            kept = target.with_name(f"{target.stem}_pre-restore_{_now():%Y-%m-%d_%H%M%S}.db")
            os.replace(target, kept)
        part = target.with_name(target.name + ".vracanje")
        try:
            shutil.copyfile(raw, part)
            if _sha(part) != _sha(raw):
                raise ServerError("Kopiranje vraćene baze nije uspelo.")
            old = _reset_restored(part, key)
            os.replace(part, target)
            if folders is not None:
                folders.update(old)
        except BaseException:
            if part.exists():
                part.unlink()
            if kept is not None and not target.exists():
                os.replace(kept, target)               # the earlier file goes back where it was
            raise
        return info.cases or 0, kept
    finally:
        tmp.cleanup()


def _reset_restored(target: Path, key: bytes | None) -> dict:
    """R5/R7: takes the backup folders, the second folder's last error and the backup lock out of a restored file;
    returns the folders it had."""
    c = storage.connect(target, key)
    try:
        old = {k: _setting(c, k) for k in FOLDER_KEYS}
        for k in (*FOLDER_KEYS, "backup_mirror_error", "backup_lock"):
            _set(c, k, None)
        return old
    finally:
        c.close()


def set_backup_folders(target: Path, key: bytes | None, backup_dir: str | None, mirror: str | None = None) -> None:
    """R5: the backup folders the Administrator confirmed or chose after a restore, written into the database."""
    c = storage.connect(target, key)
    try:
        _set(c, "backup_dir", backup_dir or None)
        _set(c, "backup_mirror_dir", mirror or None)
    finally:
        c.close()


# ================================================================ G8: checklist of the server setup
OK, WARN, TODO, INFO = "ok", "warn", "alarm", "info"


@dataclass
class Step:
    key: str
    title: str
    level: str
    text: str


def task_present() -> bool | None:
    """Whether the nightly backup task of server_task.bat exists (None: cannot tell, e.g. not Windows)."""
    if os.name != "nt":
        return None
    try:                                            # pragma: no cover - Windows only
        r = subprocess.run(["schtasks", "/Query", "/TN", TASK_NAME], capture_output=True, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return None


def last_check_report(folder: Path | None = None) -> tuple[str, str] | None:
    """(state, file name) of this PC's newest network check report (netcheck.save), or None."""
    from . import netcheck
    d = folder or storage.machine_dir()
    try:
        files = sorted(d.glob(f"provera_{storage.hostname()}_*.txt"), key=lambda p: p.stat().st_mtime)
    except OSError:
        return None
    if not files:
        return None
    text = files[-1].read_text(encoding="utf-8", errors="replace")
    state = netcheck.OK if "sve provere su prošle" in text else netcheck.FAIL if "NIJE bezbedna" in text \
        else netcheck.WARN
    return state, files[-1].name


def checklist(db, cfg, backups=None, task=None, report=None) -> list[Step]:
    """The steps of setting up the server, each with its state now (task/report: for tests)."""
    from . import dblock, netcheck
    steps = []
    shared = cfg.shared if cfg is not None else False
    server = bool(cfg and cfg.server)
    where = str(db.path)
    if shared or (server and cfg is not None and cfg.source is not None):
        steps.append(Step("place", "Baza na serveru (deljeni folder)", OK,
                          f"{where} – " + ("ovaj računar je server baze" if server else "radna stanica")))
    else:
        steps.append(Step("place", "Baza na serveru (deljeni folder)", TODO,
                          f"baza je samo na ovom računaru ({where}) – Baza podataka → Premesti bazu u deljeni folder"))
    if db.key is not None:
        steps.append(Step("encrypt", "Šifrovanje baze (SQLCipher)", OK, "baza je šifrovana"))
    else:
        steps.append(Step("encrypt", "Šifrovanje baze (SQLCipher)", TODO,
                          "baza nije šifrovana – Baza podataka → Šifruj bazu" if storage.cipher_available()
                          else "paket za šifrovanje nije instaliran"))
    kept = _setting(db.conn, CODE_KEY)
    if db.key is None:
        steps.append(Step("code", "Kod za oporavak ključa odštampan i zaključan", INFO, "posle šifrovanja"))
    elif kept:
        at, _, who = kept.partition("|")
        steps.append(Step("code", "Kod za oporavak ključa odštampan i zaključan", OK,
                          f"potvrdio {who or '?'} {at[:10]}"))
    else:
        steps.append(Step("code", "Kod za oporavak ključa odštampan i zaključan", TODO,
                          "odštampajte kod (dva primerka, jedan zapečaćen kod uprave ili IT-a) i potvrdite"))
    folder = backups.folder if backups is not None else None
    if not server:
        steps.append(Step("backup", "Rezervne kopije na drugom disku", INFO,
                          "pravi ih server baze" + (f" – {backups.status()[1]}" if backups is not None else "")))
    elif not folder:
        steps.append(Step("backup", "Rezervne kopije na drugom disku", TODO, "folder nije podešen"))
    else:
        level, text = backups.status()
        steps.append(Step("backup", "Rezervne kopije na drugom disku", {"ok": OK, "warn": WARN}.get(level, TODO),
                          f"{folder} – {text}"))
    task = task_present() if task is None and server else task
    if not server:
        steps.append(Step("task", "Noćna kopija (Windows zadatak u 02:00)", INFO, "samo na serveru baze"))
    elif task is True:
        steps.append(Step("task", "Noćna kopija (Windows zadatak u 02:00)", OK, "zadatak postoji"))
    elif task is False:
        steps.append(Step("task", "Noćna kopija (Windows zadatak u 02:00)", TODO,
                          "pokrenuti server_task.bat kao administrator"))
    else:
        steps.append(Step("task", "Noćna kopija (Windows zadatak u 02:00)", INFO, "nije moguće proveriti ovde"))
    mirror = _setting(db.conn, "backup_mirror_dir") or ""
    err = _setting(db.conn, "backup_mirror_error") or ""
    if not mirror:
        steps.append(Step("mirror", "Drugi folder za kopije (van ovog računara)", WARN,
                          "nije podešen – preporuka: deljeni folder na drugom računaru"))
    elif err:
        steps.append(Step("mirror", "Drugi folder za kopije (van ovog računara)", TODO,
                          f"{mirror} – poslednje kopiranje nije uspelo: {err.partition('|')[2]}"))
    else:
        steps.append(Step("mirror", "Drugi folder za kopije (van ovog računara)", OK, mirror))
    report = last_check_report() if report is None else report
    if not report:
        steps.append(Step("check", "Provera mreže (provera_mreze.bat)", TODO,
                          "još nije rađena na ovom računaru – Provera i dijagnostika…"))
    else:
        st, name = report
        steps.append(Step("check", "Provera mreže (provera_mreze.bat)",
                          {netcheck.OK: OK, netcheck.WARN: WARN}.get(st, TODO), name))
    h = dblock.holder(db.path)
    if h:
        steps.append(Step("upgrade", "Nadogradnja baze (jedan računar u isto vreme)", WARN,
                          f"u toku na računaru {h['host']} od {h['since'][11:16]}"))
    else:
        steps.append(Step("upgrade", "Nadogradnja baze (jedan računar u isto vreme)", OK,
                          "nijedna nadogradnja nije u toku"))
    return steps


def confirm_code_kept(db, user) -> None:
    _set(db.conn, CODE_KEY, f"{_now().isoformat()}|{getattr(user, 'username', '')}")
