"""Indexing once, where the files are (v0.53).

Until v0.52 every computer walked the whole photo folder and the whole slide scanner folder over the network
and read the slide labels itself. Since v0.53 one computer builds each index and every other computer only
copies it:

* photos: the computer that holds the shared photo folder (the Grossing PC) indexes it from its own disk;
* slides: the computer that holds the shared slide folder (the Storage PC) indexes the scans and reads labels.

After each pass the indexing computer publishes its index file to the server's shared folder, next to the
database (``<folder of the database>\\indeksi``):

    fotografije.db  + fotografije.json      preparati.db + preparati.json

The .json "stamp" says who published it, from which version, under which rules, when, and the checksum of the
.db file. Writing is atomic: the file is written under a temporary name and then renamed, the stamp last. Other
computers look at the stamp's size and time (one cheap call, fits the 15 second refresh), and only when its
checksum differs from the copy they have, copy the .db, check the checksum and put it in place of their own
index file. If publishing stops, they simply carry on with the last copy, which is the same kind of file their
own pass would have made, so nothing breaks.

Manual slide assignments stay in the shared database as before; the indexing computer takes them in at every
pass, and every computer takes them in after a new copy.

Which computer indexes: the workplace role (v0.52, sinoptik.workplace) when it is there, otherwise a tick on
this computer (Fotografije/Sken, Administrator). An Administrator can let another computer take over for a few
days when the indexing computer is off (shared setting index_takeover_<kind>). A computer that does not index
and finds no published index of its own folder behaves exactly like v0.52.

Nothing is ever written to the photo or scanner folders.

Less traffic (v0.122.4): a pass that changed nothing in the index file makes no copy of it and no checksum, only
the stamp; while a batch of slides is being scanned the slide index is published at most every 10 minutes, and
at once by the first pass that finds nothing new (the batch is over); the published copy is not read back over
the network – every computer checks the checksum of what it copies and never puts a broken copy in place, and a
computer that finds the published file broken twice asks the indexing computer to publish it again.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import time
import weakref
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from . import storage
from . import localindex

PUBLISH_FOLDER = "indeksi"            # under the folder of the database file (the server's shared folder)
FORMAT = 1                            # stamp format
TAKEOVER_DAYS = 7
PASS_SECONDS = 120                    # an indexing computer goes through its folder every 2 minutes
QUIET_SECONDS = 30 * 60               # an indexing computer not heard of for this long is shown in red
OTHER_ACTIVE = 15 * 60                # another computer that published within this time is still indexing
BATCH_SECONDS = 10 * 60               # v0.122.4: while a scan batch comes in, a new slide index at most this often

PUBLISH, FOLLOW, OWN = "publish", "follow", "own"


@dataclass(frozen=True)
class Kind:
    key: str            # photos | slides
    file: str           # index file name (same on every computer and in the published folder)
    stamp: str          # fotografije.json
    root_key: str       # setting with the folder (shared database; QSettings key of the same name overrides)
    local_key: str      # QSettings: this computer indexes it (until workplace roles, v0.52)
    label: str          # for messages: 'fotografije' / 'preparate'
    tables: tuple[str, ...]
    src: int | None = None   # v0.66: the source folder (sources.py); None = the one folder of v0.53 – v0.65
    name: str = ""           # v0.66: the folder's name, for messages

    @property
    def photos(self) -> bool:
        return self.key == "photos"

    @property
    def slot(self) -> str:
        """'photos' / 'slides', or 'photos-3' for one source folder: names its lock and its requests."""
        return self.key if self.src is None else f"{self.key}-{self.src}"


PHOTOS = Kind("photos", localindex.PHOTOS, "fotografije.json", "photo_root", "indeksiranje/fotografije",
              "fotografije", ("photo_file", "photo_folder"))
SLIDES = Kind("slides", localindex.SLIDES, "preparati.json", "slide_root", "indeksiranje/preparati",
              "preparate", ("slide_index",))
KINDS = {k.key: k for k in (PHOTOS, SLIDES)}


def for_folder(folder) -> Kind:
    """v0.66: the index of one source folder (sources.Folder): its own file and stamp, published the same way."""
    from dataclasses import replace
    base = KINDS[folder.kind]
    stem = localindex.file_name(folder.kind, folder.id)[:-3]
    return replace(base, file=f"{stem}.db", stamp=f"{stem}.json", src=folder.id, name=folder.name,
                   label=f"{base.label} ({folder.name})")

TAKEOVER_KEY = "index_takeover_{}"    # shared setting: 'HOST|2026-12-04T10:00:00'
REQUEST_KEY = "index_request_{}"      # shared setting: a pass asked for from another computer (time)
REREAD_KEY = "index_reread_slides"    # shared setting: read all labels again, asked from another computer
REPUBLISH_KEY = "index_republish_{}"  # v0.122.4 shared setting: a computer found the published file broken (time)
HANDLED_KEY = "indeksiranje/obradjeno_{}"   # QSettings on the indexing computer: last request carried out


def hostname() -> str:
    from .storage import hostname as h
    return h()


def _app_version() -> str:
    from . import __version__
    return __version__


def _rules(kind: Kind) -> str:
    if kind.photos:
        from .photos import NAME_RULES
        return NAME_RULES
    from .slides import LABEL_RULES
    return LABEL_RULES


def _truthy(v) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true", "da", "yes")


def same_host(a: str | None, b: str | None) -> bool:
    return bool(a) and bool(b) and a.strip().split(".")[0].lower() == b.strip().split(".")[0].lower()


def norm_root(root: str | None) -> str:
    return os.path.normcase(os.path.normpath(str(root))).rstrip("\\/") if root else ""


# ---------------------------------------------------------------- where the folder really is
_UNC = re.compile(r"^[\\/]{2}([^\\/]+)[\\/]+([^\\/]+)(.*)$")


def _registry_share(share: str) -> str | None:   # pragma: no cover - Windows only
    """Local path of a folder this computer shares (HKLM\\...\\LanmanServer\\Shares, readable by every user)."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Services\LanmanServer\Shares") as k:
            value, _ = winreg.QueryValueEx(k, share)
    except OSError:
        return None
    return share_path_from_value(value)


def share_path_from_value(value) -> str | None:
    """'Path=D:\\Makroskopija' out of the registry value of a share (a list of 'Name=value' strings)."""
    for item in value if isinstance(value, (list, tuple)) else str(value).split("\0"):
        if str(item).lower().startswith("path="):
            return str(item)[5:] or None
    return None


def local_path(root: str | None, system: str | None = None, lookup=None, host: str | None = None) -> str | None:
    r"""\\THIS-PC\Makroskopija\2026 -> D:\Makroskopija\2026 when the share is a folder of this very computer, so
    its index is made from its own disk and not over the network. Anything else comes back as it is."""
    if not root or (system or os.name) != "nt":
        return root
    m = _UNC.match(str(root))
    if not m:
        return root
    server, share, rest = m.groups()
    if not (same_host(server, host or hostname()) or server.lower() in ("localhost", "127.0.0.1")):
        return root
    base = (lookup or _registry_share)(share)
    if not base or not os.path.isdir(base):
        return root
    rest = rest.strip("\\/")
    return os.path.join(base, *re.split(r"[\\/]+", rest)) if rest else base


# ---------------------------------------------------------------- who indexes
def _workplace():
    try:
        from . import workplace           # v0.52 (built side by side); absent before it is merged
    except ImportError:
        return None
    return workplace


def named_indexer(db, kind: Kind) -> str | None:
    """The computer the workplace roles (v0.52) name as the one indexing `kind`, or None (no roles yet, or
    no computer has that role). A computer without a role is never the indexer."""
    wp = _workplace()
    fn = getattr(wp, "photo_indexer" if kind.photos else "slide_indexer", None) if wp else None
    if fn is None or db is None or getattr(db, "conn", None) is None:
        return None
    try:
        return fn(db.conn) or None
    except Exception:
        return None


def this_pc_indexes(kind: Kind, settings=None, db=None, host: str | None = None) -> bool:
    """Does this computer index photos / slides for every computer? When the workplace roles name a computer,
    only that one; otherwise the Administrator's tick on this computer. So two computers never both do."""
    named = named_indexer(db, kind)
    if named:
        return same_host(named, host or hostname())
    return settings is not None and _truthy(settings.value(kind.local_key, False))


def set_this_pc_indexes(kind: Kind, settings, on: bool) -> None:
    if on:
        settings.setValue(kind.local_key, True)
    else:
        settings.remove(kind.local_key)


def takeover(db, kind: Kind, now: datetime | None = None) -> tuple[str, datetime] | None:
    """(computer, until) while an Administrator has let another computer index temporarily, else None."""
    text = db.setting(TAKEOVER_KEY.format(kind.key)) if db is not None else None
    if not text or "|" not in text:
        return None
    host, until = text.split("|", 1)
    try:
        t = datetime.fromisoformat(until)
    except ValueError:
        return None
    if t <= (now or datetime.now()) or not host.strip():
        return None
    return host.strip(), t


def set_takeover(db, kind: Kind, host: str | None, days: int = TAKEOVER_DAYS) -> None:
    """Another computer (normally this one) indexes `kind` for `days`; host None ends the takeover."""
    if host:
        until = (datetime.now() + timedelta(days=days)).isoformat(timespec="seconds")
        db.set_setting(TAKEOVER_KEY.format(kind.key), f"{host}|{until}")
    else:
        db.set_setting(TAKEOVER_KEY.format(kind.key), None)


def folder_indexer(db, kind: Kind) -> str | None:
    """v0.66: the computer the Administrator chose for the folder (sources.py)."""
    from . import sources
    f = sources.by_id(kind.src)
    if f is None and db is not None and getattr(db, "conn", None) is not None:
        f = sources.get(db.conn, kind.src)
    return f.indexer if f is not None else None


def should_publish(db, kind: Kind, settings=None, host: str | None = None) -> bool:
    if kind.src is not None:                      # v0.66: only the folder's own computer, nothing else decides
        return same_host(folder_indexer(db, kind), host or hostname())
    t = takeover(db, kind)
    if t is not None:
        return same_host(t[0], host or hostname())
    return this_pc_indexes(kind, settings, db, host)


def publish_dir(db) -> Path | None:
    """<folder of the database file>\\indeksi (the server's shared folder); None without a database file."""
    path = getattr(db, "path", None)
    return Path(path).parent / PUBLISH_FOLDER if path else None


def shared_root(db, kind: Kind) -> str | None:
    return db.setting(kind.root_key) if db is not None else None


def mode(db, kind: Kind, settings, root: str | None, host: str | None = None) -> str:
    """PUBLISH: this computer indexes and publishes; FOLLOW: it uses what the indexing computer publishes for
    its folder and never walks the folder (also while the named indexing computer has not published yet: it
    keeps the index it has); OWN: as before v0.53 (no indexing computer at all, or this computer looks at
    another folder than the shared one)."""
    if not root:
        return OWN
    if should_publish(db, kind, settings, host):
        return PUBLISH
    if kind.src is not None:                      # v0.66: every folder has its computer; the others follow it
        return FOLLOW
    stamp = read_stamp(publish_dir(db), kind)
    if stamp:
        same = norm_root(stamp.get("share_root")) in (norm_root(root), norm_root(local_path(root)))
        return FOLLOW if same else OWN
    someone = takeover(db, kind) is not None or named_indexer(db, kind) is not None
    if someone and norm_root(shared_root(db, kind)) in (norm_root(root), norm_root(local_path(root))):
        return FOLLOW
    return OWN


# ---------------------------------------------------------------- the stamp
def read_stamp(folder: Path | None, kind: Kind) -> dict | None:
    if folder is None:
        return None
    try:
        with open(Path(folder) / kind.stamp, encoding="utf-8") as fh:
            st = json.load(fh)
    except (OSError, ValueError):
        return None
    return st if isinstance(st, dict) and st.get("kind") == kind.key and st.get("sha256") else None


def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_name(f"{path.name}.{hostname()}.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    _replace(tmp, path)


def _replace(src: Path, dst: Path, tries: int = 10) -> None:
    """os.replace with a few retries: on Windows a file another computer is copying right now cannot be
    replaced for that moment."""
    for i in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.2 * (i + 1))


def file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


_CONTENT = {
    "photo_file": "SELECT * FROM photo_file ORDER BY rel",        # v0.63: what photo_assign made of each photo too
    "photo_folder": "SELECT rel, keys FROM photo_folder ORDER BY rel",
    "slide_index": "SELECT folder, scanned, case_number, code, rotated, source, ocr_text, case_a, code_a, "
                   "case_b, code_b, ocr_text_b, code_unsure, mtime, state, reason FROM slide_index ORDER BY folder",
}


def content_hash(conn: sqlite3.Connection, kind: Kind) -> tuple[str, int]:
    """(hash, rows) of what the index says, leaving out when the pass ran: two passes that found the same
    give the same hash, so nothing is published again."""
    h = hashlib.sha256(_rules(kind).encode())
    rows = 0
    for table in kind.tables:
        h.update(f"\x1e{table}".encode())
        try:
            cur = conn.execute(_CONTENT[table])
        except storage.Errors:
            continue
        for row in cur:
            rows += table != "photo_folder"
            h.update(repr(row).encode("utf-8", "surrogatepass"))
    return h.hexdigest(), rows


def fingerprint(path: Path) -> tuple | None:
    """(size, time, change counter) of a local index file, or None while a write is under way. SQLite raises the
    change counter in the file's header with every write that changes it (the ordinary journal, localindex.
    connect), so an unchanged fingerprint means not one byte of the index changed since it was taken."""
    try:
        if Path(f"{path}-journal").exists() or Path(f"{path}-wal").exists():
            return None
        st = os.stat(path)
        with open(path, "rb") as fh:
            fh.seek(24)
            counter = fh.read(4)
    except OSError:
        return None
    return (st.st_size, st.st_mtime_ns, counter) if len(counter) == 4 else None


_SNAPPED: dict[tuple[str, str], tuple] = {}   # (index file, published file) -> what the last snapshot of it found


def snapshot(kind: Kind, dst: Path, share_root: str | None, src: Path | None = None) -> tuple[str, int]:
    """A complete copy of this computer's index file (SQLite backup: consistent even while a pass writes),
    with the folder set to the shared one, as other computers see it. Returns content_hash()."""
    src = src or localindex.index_path(kind.file)
    if dst.exists():
        dst.unlink()
    source = sqlite3.connect(str(src), timeout=30)
    target = sqlite3.connect(str(dst))
    try:
        source.backup(target)
        if kind.photos:
            from .photos import PHOTO_SCHEMA
            target.executescript(PHOTO_SCHEMA)
            if share_root:
                target.execute("INSERT OR REPLACE INTO photo_meta VALUES ('root', ?)", (share_root,))
        target.execute("PRAGMA journal_mode = DELETE")
        target.commit()
        return content_hash(target, kind)
    finally:
        target.close()
        source.close()


def _recent(when: str | None, now: datetime, seconds: float) -> bool:
    try:
        age = (now - datetime.fromisoformat(when or "")).total_seconds()
    except (TypeError, ValueError):
        return False
    return 0 <= age < seconds


def publish(db, kind: Kind, share_root: str | None, info: dict | None = None, folder: Path | None = None,
            src: Path | None = None, force: bool = False, bump: bool = True, hold: bool = False) -> dict:
    """Publishes this computer's index of `kind` to the shared folder. The .db is written only when what it
    says changed; the stamp is written every time (its 'checked_at' shows the indexing computer is working).
    v0.122.4: no copy and no checksum when the index file has not changed since the last copy; `hold` (a pass
    that read new slides: a scan batch is coming in) keeps a new index back while this computer published one
    less than BATCH_SECONDS ago; `force` publishes in any case. Returns the stamp with 'changed' added ('held'
    when it was kept back)."""
    folder = folder or publish_dir(db)
    if folder is None:
        raise OSError("Baza nije u fajlu: nema gde da se objavi indeks.")
    folder.mkdir(parents=True, exist_ok=True)
    me = hostname()
    when = datetime.now()
    now = when.isoformat(timespec="seconds")
    src = src or localindex.index_path(kind.file)
    old = read_stamp(folder, kind)
    target = folder / kind.file
    base = {"format": FORMAT, "kind": kind.key, "app": _app_version(), "rules": _rules(kind), "host": me,
            "share_root": share_root, "checked_at": now, "info": info or {}}
    ours = bool(old and same_host(old.get("host"), me) and target.is_file()
                and target.stat().st_size == old.get("size"))

    def stamp_only(**extra) -> dict:
        stamp = dict(old, **base)
        _write_json(folder / kind.stamp, stamp)
        return dict(stamp, changed=False, **extra)

    key = (str(src), str(target))
    if ours and not force:
        if hold and _recent(old.get("published_at"), when, BATCH_SECONDS):
            return stamp_only(held=True)              # the batch goes on: the next pass or the next 10 minutes
        fp = fingerprint(src)
        if fp is not None and _SNAPPED.get(key) == (fp, share_root, base["rules"], old.get("content")):
            return stamp_only()                       # not one byte changed since the last copy
    snap = localindex.index_dir() / f"{kind.file}.objava"
    try:
        fp = fingerprint(src)                         # before the copy: a write during it only means one more copy
        content, rows = snapshot(kind, snap, share_root, src)
        if fp is not None:
            _SNAPPED[key] = (fp, share_root, base["rules"], content)
        if ours and not force and old.get("content") == content:
            return stamp_only()
        sha = file_sha(snap)
        size = snap.stat().st_size
        tmp = folder / f"{kind.file}.{me}.tmp"
        shutil.copyfile(snap, tmp)
        if tmp.stat().st_size != size:                # cut short; not read back: every computer checks the sha
            tmp.unlink(missing_ok=True)
            raise OSError(f"Kopija indeksa u {folder} nije ista kao original (mreža?).")
        _replace(tmp, target)
        stamp = dict(base, sha256=sha, size=size, content=content, rows=rows, published_at=now)
        _write_json(folder / kind.stamp, stamp)
        if bump:                                          # the open program calls it in its main thread
            _bump(db, kind)
        return dict(stamp, changed=True)
    finally:
        snap.unlink(missing_ok=True)


def bump(db, kind: Kind) -> None:
    _bump(db, kind)


def _bump(db, kind: Kind) -> None:
    """Tells the live refresh of v0.52 (when it is there) that a new index was published."""
    try:
        from . import live
    except ImportError:
        return
    try:
        live.bump(db.conn, kind.key)
    except Exception:
        pass


def late(db, folder, now: datetime | None = None, days: int | None = None) -> str | None:
    """v0.66, for the Administrator: 'indeksiranje kasni (PC …)' when the folder's computer has not indexed it
    (its published stamp was not checked) for LATE_DAYS days; None while it is on time."""
    from . import sources
    days = sources.LATE_DAYS if days is None else days
    now = now or datetime.now()
    st = read_stamp(publish_dir(db), for_folder(folder))
    when = None
    if st:
        try:
            when = datetime.fromisoformat(st.get("checked_at") or st.get("published_at") or "")
        except ValueError:
            when = None
    if when is None and db is not None:
        try:
            row = db.conn.execute("SELECT created_at FROM source_folders WHERE id = ?", (folder.id,)).fetchone()
            when = datetime.fromisoformat(row[0]) if row and row[0] else None
        except Exception:
            when = None
    if when is None or now - when >= timedelta(days=days):
        return f"indeksiranje kasni (PC {folder.indexer or '?'})"
    return None


def another_publisher(folder: Path | None, kind: Kind, host: str | None = None) -> str | None:
    """Name of another computer that published `kind` recently: two computers must not both publish."""
    st = read_stamp(folder, kind)
    if not st or same_host(st.get("host"), host or hostname()):
        return None
    try:
        age = (datetime.now() - datetime.fromisoformat(st.get("checked_at", ""))).total_seconds()
    except ValueError:
        return None
    return st.get("host") if age < OTHER_ACTIVE else None


# ---------------------------------------------------------------- taking a published copy
class Follower:
    """Keeps this computer's index file of `kind` the same as the published one. check() is cheap (one stat of
    the stamp) and runs in the main thread; fetch() copies and runs in a worker; install() swaps the file."""

    def __init__(self, kind: Kind, folder: Path | None):
        self.kind, self.folder = kind, folder
        self._stat: tuple | None = None
        self.stamp: dict | None = None        # the stamp now in the shared folder (last read)
        self.have: dict | None = self._mine()  # the stamp of the copy this computer has
        self.bad: tuple[str, int] | None = None   # v0.122.4: (sha, times) of a published file that failed the check

    def _mine_path(self) -> Path:
        return localindex.index_dir() / f"{self.kind.stamp}.preuzeto"

    def _mine(self) -> dict | None:
        try:
            with open(self._mine_path(), encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return None

    def check(self) -> dict | None:
        """The published stamp when it points to a file this computer does not have yet, else None."""
        if self.folder is None:
            return None
        try:
            st = os.stat(Path(self.folder) / self.kind.stamp)
        except OSError:
            self._stat, self.stamp = None, None
            return None
        key = (st.st_mtime_ns, st.st_size)
        if key != self._stat:
            self._stat, self.stamp = key, read_stamp(self.folder, self.kind)
            if self.stamp is None:
                self._stat = None                  # half written: look again next time
        if self.stamp and (not self.have or self.have.get("sha256") != self.stamp.get("sha256")):
            return self.stamp
        return None

    def fetch(self, stamp: dict) -> Path:
        """Copies the published file next to this computer's index file and checks it (worker thread)."""
        dst = localindex.index_dir() / f"{self.kind.file}.novi"
        sha = stamp.get("sha256")
        try:
            shutil.copyfile(Path(self.folder) / self.kind.file, dst)
            ok = file_sha(dst) == sha
        except OSError:
            dst.unlink(missing_ok=True)
            raise
        if not ok:                                # never put in place; this computer keeps the index it has
            dst.unlink(missing_ok=True)
            self.bad = (sha, self.bad[1] + 1 if self.bad and self.bad[0] == sha else 1)
            raise OSError("indeks je upravo objavljen ponovo, preuzima se sledeći put")
        self.bad = None
        return dst

    def broken(self) -> bool:
        """v0.122.4: the same published stamp failed the check twice, so it is not a copy caught while it was
        being replaced: the published file itself does not match its stamp (ask_republish)."""
        return bool(self.bad) and self.bad[1] >= 2

    def ask_republish(self, db) -> None:
        """Asks the indexing computer to publish the index again (it does at its next look)."""
        request(db, REPUBLISH_KEY.format(self.kind.slot))
        self.bad = None

    def install(self, new: Path, stamp: dict, root: str | None = None) -> None:
        """Puts the checked copy in place of this computer's index file (nobody may hold it open). `root` = the
        photo folder as this computer reaches it, written into the copy (a computer that holds the folder
        itself reaches it by its own path)."""
        if root and self.kind.photos:
            con = sqlite3.connect(str(new))
            try:
                with con:
                    con.execute("CREATE TABLE IF NOT EXISTS photo_meta (key TEXT PRIMARY KEY, value TEXT)")
                    con.execute("INSERT OR REPLACE INTO photo_meta VALUES ('root', ?)", (root,))
            finally:
                con.close()
        _replace(new, localindex.index_path(self.kind.file), tries=3)
        self.have = dict(stamp, taken_at=datetime.now().isoformat(timespec="seconds"))
        try:
            _write_json(self._mine_path(), self.have)
        except OSError:
            pass


# ---------------------------------------------------------------- one indexing loop per computer
class IndexLock:
    """Only one program on this computer indexes `kind` at a time: the open program or the one without a
    window (--indeksiranje), whichever came first. Held until release() or the program ends."""

    def __init__(self, kind: Kind, who: str = "program"):
        self.kind, self.who = kind, who
        self.path = localindex.index_dir() / f"{getattr(kind, 'slot', kind.key)}.lock"
        self._fh = None

    @property
    def held(self) -> bool:
        return self._fh is not None

    def acquire(self) -> bool:
        if self._fh is not None:
            return True
        try:
            fh = open(self.path, "a+b")
        except OSError:
            return False
        try:
            if os.name == "nt":  # pragma: no cover - Windows
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        self._fh = fh
        try:
            with open(self.path.with_suffix(".info"), "w", encoding="utf-8") as info:
                info.write(f"{self.who}|{os.getpid()}|{datetime.now().isoformat(timespec='seconds')}")
        except OSError:
            pass
        return True

    def release(self) -> None:
        if self._fh is None:
            return
        try:
            if os.name == "nt":  # pragma: no cover - Windows
                import msvcrt
                self._fh.seek(0)
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        self._fh.close()
        self._fh = None

    def holder(self) -> str | None:
        """'bez prozora' / 'program' when another program on this computer holds it, else None."""
        if self._fh is not None:
            return None
        probe = IndexLock(self.kind)
        if probe.acquire():
            probe.release()
            return None
        try:
            return self.path.with_suffix(".info").read_text(encoding="utf-8").split("|")[0]
        except OSError:
            return "program"


# ---------------------------------------------------------------- requests from other computers
def request(db, key: str) -> None:
    db.set_setting(key, datetime.now().isoformat(timespec="seconds"))


def take_request(db, settings, key: str) -> bool:
    """True once for every new request in the shared setting `key` (the indexing computer carries it out)."""
    value = db.setting(key)
    if not value:
        return False
    done_key = HANDLED_KEY.format(key)
    if settings is not None and settings.value(done_key, "") == value:
        return False
    if settings is not None:
        settings.setValue(done_key, value)
    return True


def stop_file() -> Path:
    """Present = the program without a window ends at its next pass (written from Fotografije/Sken)."""
    return localindex.index_dir() / "indeksiranje.stop"


def _outdated() -> bool:
    """v0.54 (forced update): a newer version is published, so this old program ends and its next start
    from Windows is the new version. Before v0.54 there is no such module."""
    try:
        from . import update
    except ImportError:
        return False
    try:
        return bool(update.outdated())
    except Exception:
        return False


# ---------------------------------------------------------------- the program without a window
def headless_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--indeksiranje"]
    return [sys.executable, str(Path(__file__).resolve().parent.parent / "main.py"), "--indeksiranje"]


def startup_file() -> Path:
    """The Windows Startup folder entry that starts the program without a window when Windows starts."""
    base = Path(os.environ.get("APPDATA", str(Path.home()))) / "Microsoft" / "Windows" / "Start Menu" / \
        "Programs" / "Startup"
    return base / "Sinoptik indeksiranje.cmd"


def install_startup() -> Path:
    cmd = headless_command()
    line = "start \"\" " + " ".join(f'"{c}"' if not c.startswith("--") else c for c in cmd)
    path = startup_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"@echo off\r\nrem BRPIS: indeksiranje fotografija i preparata za sve racunare\r\n{line}\r\n",
                    encoding="ascii", errors="replace")
    return path


def remove_startup() -> None:
    startup_file().unlink(missing_ok=True)


def start_headless() -> None:
    import subprocess
    stop_file().unlink(missing_ok=True)
    flags = 0
    if os.name == "nt":  # pragma: no cover - Windows
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(headless_command(), creationflags=flags, close_fds=True)


class ThirdReader:
    """v0.60: the third reading of slide labels (GLM-OCR, ocr3.py) on this computer. tick() starts the reader in
    the background when this computer is switched on for it (Administrator; by default the Storage PC and the
    strong PC) and the model is in modeli\\ocr, and stops it otherwise; one program per computer reads (the open
    one or the one without a window, whichever came first). `root()` -> the slide folder as seen from here."""

    LOCK = type("_Ocr3Kind", (), {"key": "ocr3"})()

    def __init__(self, db, who: str = "program", log=print, root=None):
        self.db, self.log, self.root = db, log, root
        self.lock = IndexLock(self.LOCK, who)
        self.worker = None
        self.slide_root = None
        self.state = ""                  # for the indexing window: what this computer does about it

    def _connect(self):
        from .storage import connect
        return connect(self.db.path, getattr(self.db, "key", None))

    def tick(self) -> str:
        from . import ocr3
        try:
            on = ocr3.enabled_here(self.db.conn)
        except Exception:
            on = False
        ok, why = ocr3.installed()
        if not on or not ok:
            self.stop()
            self.state = ("" if not on else f"Ovaj računar treba da čita nalepnice modelom {ocr3.ENGINE_NAME}, "
                          f"ali model nije instaliran: {why} (Preuzmi model za nalepnice.bat)")
            return self.state
        if not self.lock.acquire():
            self.state = f"{ocr3.ENGINE_NAME}: čita ga drugi BRPIS na ovom računaru ({self.lock.holder()})."
            return self.state
        try:                                             # worked out here: the reader's thread has its own DB
            self.slide_root = self.root() if self.root else None
        except Exception:
            pass
        if self.worker is None or not self.worker.running:
            self.worker = ocr3.Worker(self._connect, roots=lambda kind: self.slide_root if kind == ocr3.SLIDE
                                      else None, log=self.log).start()
            self.log(f"Treće čitanje nalepnica ({ocr3.ENGINE_NAME}, {ocr3.device()}) pokrenuto na {hostname()}.")
        err = self.worker.last_error
        self.state = f"Ovaj računar čita nalepnice modelom {ocr3.ENGINE_NAME} ({ocr3.device()}), " \
                     f"pročitao: {self.worker.done}" + (f" – {err}" if err else "")
        return self.state

    def stop(self) -> None:
        if self.worker is not None:
            self.worker.stop()
            self.worker = None
        self.lock.release()


class Indexer:
    """The indexing loop of one computer, shared by the program without a window and by tests: a pass over
    every source folder this computer indexes (sources.py, v0.66: the Administrator chose it for the folder)
    every PASS_SECONDS, each followed by publishing that folder's index. A folder that cannot be reached is
    skipped („nedostupan”) and its index stays as it is. The open program does the same with its own background
    threads (ui/indexing.py)."""

    def __init__(self, db, settings=None, log=print, ocr_engine=None, second=None, who: str = "bez prozora"):
        self.db, self.settings, self.log = db, settings, log
        self.who = who
        self.locks: dict[str, IndexLock] = {}
        self.last: dict[str, float] = {}                # slot -> time of the last pass (none = due at once)
        self.said: dict[str, str] = {}
        self._engine, self._second, self._engines_ready = ocr_engine, second, ocr_engine is not None
        self._slides: dict = {}                          # folder id (None: the old single folder) -> SlideIndex
        me = weakref.ref(self)                           # no cycle: a dropped Indexer frees its locks at once
        self.third = ThirdReader(db, who, log, root=lambda: me().root(SLIDES) if me() else None)   # v0.60
        from . import fragments                          # I2: pieces of tissue on the slides this computer indexes
        self.fragments = fragments.Counter(self.third._connect, hostname(), log)
        if getattr(db, "path", None) is not None:        # v0.63: open photos and the clock go to the department DB
            from . import photos as _photos
            _photos.use_shared_db(db)
        wp = _workplace()
        if wp is not None and hasattr(wp, "load"):       # workplace roles (v0.52) read from the shared database
            try:
                wp.load(db.conn)
            except Exception:
                pass

    def _say(self, key: str, text: str) -> None:
        if self.said.get(key) != text:
            self.said[key] = text
            self.log(text)

    def root(self, kind: Kind) -> str | None:
        """The folder of `kind` as this computer reads it (the first source folder of that kind for the old
        single-folder kinds; the folder itself for a folder's kind)."""
        from . import sources
        if kind.src is not None:
            f = sources.by_id(kind.src)
            return f.where if f is not None else None
        got = sources.current(kind.key)
        if got:
            return got[0].where
        own = self.settings.value(kind.root_key, "") if self.settings is not None else ""
        return local_path(own or shared_root(self.db, kind))

    def kinds(self) -> list[Kind]:
        """One kind per source folder in the lists; reads the lists from the department database again."""
        from . import sources
        try:
            with self.db.conn:                           # a folder still set the v0.65 way becomes the first one
                sources.migrate(self.db.conn)
        except Exception:
            pass
        try:
            sources.load(self.db.conn, self.settings)
        except Exception:
            pass
        return [for_folder(f) for k in sources.KINDS for f in sources.current(k)]

    def _lock(self, kind: Kind) -> IndexLock:
        if kind.slot not in self.locks:
            self.locks[kind.slot] = IndexLock(kind, self.who)
        return self.locks[kind.slot]

    def tick(self, now: float | None = None) -> dict:
        """One look: runs the passes that are due. Returns {slot: stamp or message} of what it did."""
        from . import sources
        now = time.time() if now is None else now
        done = {}
        kinds = self.kinds()
        slots = {k.slot for k in kinds}
        counted = []                                     # I2: (folder id, root) of the slide folders indexed here
        for slot, lock in list(self.locks.items()):     # a folder taken out of the lists, or given to another PC
            if slot not in slots:
                lock.release()
        if not kinds:
            self._say("folders", "Nijedan folder fotografija ni preparata nije podešen (Administrator).")
        for kind in kinds:
            if not should_publish(self.db, kind, self.settings):
                self._lock(kind).release()
                self._say(kind.slot, f"Ovaj računar ne indeksira {kind.label}: indeksira ih "
                                     f"{folder_indexer(self.db, kind) or '?'}.")
                continue
            root = self.root(kind)
            if not root:
                continue
            if not self._lock(kind).acquire():
                self._say(kind.slot, f"{kind.label}: indeksira ih program koji je već otvoren na ovom računaru.")
                continue
            if not kind.photos:
                counted.append((kind.src, root))
            asked = take_request(self.db, self.settings, REQUEST_KEY.format(kind.slot))
            again = take_request(self.db, self.settings, REPUBLISH_KEY.format(kind.slot))   # v0.122.4
            asked = asked or again
            if kind.key == "slides" and take_request(self.db, self.settings, f"{REREAD_KEY}_{kind.src}"):
                n = self._slide_index(kind).forget_ocr()
                self.log(f"{kind.label}: {n} nalepnica se čita ponovo (zatraženo sa drugog računara).")
                asked = True
            if not asked and now - self.last.get(kind.slot, float("-inf")) < PASS_SECONDS:
                continue
            self.last[kind.slot] = now
            f = sources.by_id(kind.src)
            if f is not None and not sources.reachable(f):
                self._say(kind.slot + "!", f"{kind.label}: folder {root} je {sources.UNREACHABLE}; "
                                            "indeks ostaje kakav je.")
                done[kind.slot] = sources.UNREACHABLE
                continue
            try:
                info = self.photo_pass(root, kind=kind) if kind.photos else self.slide_pass(root, kind=kind)
                if info.get("unreachable"):
                    self._say(kind.slot + "!", f"{kind.label}: folder {root} je {sources.UNREACHABLE}; "
                                                "indeks ostaje kakav je.")
                hold = not kind.photos and not asked and bool(info.get("read"))    # a scan batch is coming in
                stamp = publish(self.db, kind, f.path if f is not None else shared_root(self.db, kind), info,
                                force=again, hold=hold)
                done[kind.slot] = stamp
                if stamp.get("changed"):
                    self.log(f"Objavljen indeks za {kind.label}: {stamp.get('rows')} redova, "
                             f"{info.get('seconds', 0):.1f} s.")
            except Exception as e:                       # a share that went away: try again next time
                done[kind.slot] = f"{type(e).__name__}: {e}"
                self._say(kind.slot + "!", f"GREŠKA ({kind.label}): {e}")
        try:                                             # C53: one failing step never stops the others
            state = self.third.tick()
        except Exception as e:                           # noqa: BLE001
            self._step_error("ocr3!", "Treće čitanje nalepnica", e)
            state = ""
        if state:
            self._say("ocr3", state.split(", pročitao")[0])
        try:
            self.fragments.tick(counted)
        except Exception as e:                           # never in the way of indexing
            self._say("fragments!", f"Brojanje fragmenata: {e}")
        return done

    def _step_error(self, slot: str, what: str, e: BaseException) -> None:
        """An error of one step of a pass: the traceback in the log once per kind of error (errorhook), a short
        line through _say, and the next step goes on."""
        from . import errorhook
        errorhook.log_exception(e, f"indeksiranje: {what}")
        self._say(slot, f"GREŠKA ({what}): {type(e).__name__}: {e}")

    def photo_pass(self, root: str, stop=None, kind: Kind | None = None) -> dict:
        from . import sources
        from .photos import FolderIndex
        f = sources.by_id(kind.src) if kind is not None and kind.src is not None else None
        idx = FolderIndex.for_folder(f) if f is not None else FolderIndex.for_root(root)
        idx.passive = True
        idx.build(stop=stop)
        st = idx.stats()
        return {"seconds": round(st["seconds"], 2), "folders": st["dirs"], "photos": st["found"],
                "cases": st["cases"], "pending": st["pending"], "unreadable": len(st["unreadable"]),
                "unreachable": bool(st.get("unreachable"))}

    def _slide_index(self, kind: Kind | None = None):
        src = kind.src if kind is not None else None
        if src not in self._slides:
            from .slides import SlideIndex
            if src is not None:
                from . import sources
                f = sources.by_id(src)
                if f is not None and f.migrated:
                    localindex.adopt_legacy("slides", src)
            self._slides[src] = SlideIndex(localindex.connect(localindex.file_name("slides", src)),
                                           shared=self.db.conn, src=src)
        return self._slides[src]

    def slide_pass(self, root: str, stop=None, limit: int = 200, kind: Kind | None = None) -> dict:
        from . import slides as S
        if not self._engines_ready:
            from . import ocr
            self._engine = ocr.read_label_lines if ocr.available() else None
            self._second = ocr.second_engine()
            self._engines_ready = True
        start = time.time()
        index = self._slide_index(kind)
        slot = (kind or SLIDES).slot
        # C53 (code review of v0.152.1): each step on its own – an error in one (a broken slide file, the
        # database busy) is logged and the others, and the publishing after this pass, still happen
        try:
            index.sync_manual()
        except Exception as e:                           # noqa: BLE001
            self._step_error(slot + "!m", "ručne dodele preparata", e)
        times: list[float] = []
        n = 0
        try:
            n = S.index_new(index, root, self._engine, limit=limit, stop=stop, second=self._second, times=times)
        except Exception as e:                           # noqa: BLE001
            self._step_error(slot + "!i", "čitanje nalepnica", e)
        if times:                                        # PR B: how long a slide takes, seen in sinoptik.log
            from .background import slide_times_line
            self.log(slide_times_line(self.who, len(times), sum(times), max(times)))
        third, orders = {}, {}
        try:
            third = index.sync_third() or {}             # v0.60: GLM-OCR's readings in, new labels out
        except Exception as e:                           # noqa: BLE001
            self._step_error(slot + "!t", "treće čitanje u indeks", e)
        try:
            orders = index.sync_orders(root) or {}       # v0.62: orders for the Skener workplace
        except Exception as e:                           # noqa: BLE001
            self._step_error(slot + "!o", "narudžbenice za Skener", e)
        if n >= limit:
            self.last[(kind or SLIDES).slot] = float("-inf")    # more to read: the next pass follows at once
        c = index.counts()
        t = index.third_counts()
        return {"seconds": round(time.time() - start, 2), "read": n, "slides": c["indexed"], "ocr": c["ocr"],
                "manual": c["manual"], "unread": c["unread"], "third_waiting": t["waiting"],
                "third_taken": third.get("taken", 0), "za_proveru": t["check"],
                "orders_new": orders.get("created", 0)}

    def run(self, stop=None, interval: float = 15.0) -> int:
        """The loop of Sinoptik.exe --indeksiranje: until the stop file appears or a newer version is out."""
        stop_file().unlink(missing_ok=True)
        self.log(f"Indeksiranje bez prozora pokrenuto na {hostname()} (BRPIS {_app_version()}).")
        try:
            while True:
                if stop is not None and stop():
                    return 0
                if stop_file().exists():
                    stop_file().unlink(missing_ok=True)
                    self.log("Indeksiranje bez prozora zaustavljeno (Fotografije/Sken).")
                    return 0
                if _outdated():
                    self.log("Objavljena je novija verzija: indeksiranje se završava i kreće nova verzija.")
                    return 0
                try:
                    self.tick()
                except Exception as e:                   # noqa: BLE001 - C7: logged, the loop goes on
                    from . import errorhook
                    errorhook.log_exception(e, "indeksiranje bez prozora")
                time.sleep(interval)
        finally:
            self.third.stop()
            self.fragments.stop()
            for lock in self.locks.values():
                lock.release()
