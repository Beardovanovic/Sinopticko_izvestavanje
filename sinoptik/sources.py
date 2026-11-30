"""Several source folders for grossing photos and for scanned slides (v0.66, schema 20).

Until v0.65 there was one photo folder (setting photo_root) and one slide scanner folder (slide_root). Now the
Administrator keeps two lists, „Folderi fotografija” and „Folderi preparata”: each folder has a name, a path
(UNC allowed: \\\\SERVER\\Makroskopija) and ONE computer that indexes it (and publishes its index for every other
computer, indexshare.py). Exactly one photo folder is the main one: the grossing station saves new photos there.

* Folders that overlap are refused when they are added: one inside another, or the same share under two paths
  (case, a trailing slash, a mapped drive and its UNC path, this computer's own share and its local folder).
* Every index record carries its folder: each folder has an index file of its own on every computer
  (localindex.file_name), and the department database names a photo or a slide as "<folder id>:<path under
  the folder>" (gkey) in photo_assign, photo_pending, slide_index, scanner_orders and ocr3_queue.
* A folder that cannot be reached (its computer is off) is skipped and shown as „nedostupan”; nothing is
  removed from the index. Removing a folder only hides it (removed_at): added again with the same path, it comes
  back with its index and every decision made about its files.

The schema 20 migration (migrate) makes the first folder of each kind out of the single setting of v0.65 and
moves every record of the department database onto it. Each computer then renames its old index file to the
first folder's file the first time it opens it (localindex.adopt_legacy).

The list lives in the department database; the program keeps a copy in memory (load()), so background threads
never touch the database to find where a file is.
"""
from __future__ import annotations

import ntpath
import os
import posixpath
import re
import threading
from dataclasses import dataclass, replace
from datetime import datetime

PHOTOS, SLIDES = "photos", "slides"
KINDS = (PHOTOS, SLIDES)
TITLE = {PHOTOS: "Folderi fotografija", SLIDES: "Folderi preparata"}
LEGACY_KEY = {PHOTOS: "photo_root", SLIDES: "slide_root"}   # the one folder of v0.30 – v0.65 (setting / QSettings)
MIGRATED_KEY = "source_folders_migrated"                   # shared setting: what the schema 20 migration did
LATE_DAYS = 7                                              # not indexed for this long: „indeksiranje kasni”
UNREACHABLE = "nedostupan"

SCHEMA = """
CREATE TABLE IF NOT EXISTS source_folders (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,             -- photos | slides
    name        TEXT NOT NULL,
    path        TEXT NOT NULL,             -- as the Administrator typed it (UNC allowed)
    indexer     TEXT,                      -- the one computer that indexes it and publishes its index
    main        INTEGER NOT NULL DEFAULT 0,-- photos: the folder the grossing station saves new photos to
    position    INTEGER NOT NULL DEFAULT 0,-- order in the list (a duplicate file is shown from the first folder)
    migrated    INTEGER NOT NULL DEFAULT 0,-- 1 = made by the schema 20 migration from the single folder of v0.65
    created_at  TEXT,
    created_by  TEXT,
    removed_at  TEXT                       -- NULL = in use; set = hidden (added again: back with its index)
);
CREATE INDEX IF NOT EXISTS idx_source_folders_kind ON source_folders(kind);
"""


class FolderError(ValueError):
    """A folder that cannot be added or changed (message in Serbian)."""


@dataclass(frozen=True)
class Folder:
    id: int
    kind: str
    name: str
    path: str
    indexer: str | None = None
    main: bool = False
    position: int = 0
    migrated: bool = False
    removed_at: str | None = None
    local: str | None = None          # the path as this computer reaches it (load(): its own share from its disk)

    @property
    def where(self) -> str:
        """The folder as this computer reads it."""
        return self.local or self.path

    def gkey(self, rel: str) -> str:
        return gkey(self.id, rel)

    def file(self, rel: str) -> str:
        """Full path of a file under the folder, from its path with '/'."""
        return os.path.join(self.where, *[p for p in rel.split("/") if p])


def create(conn) -> None:
    conn.executescript(SCHEMA)


# ---------------------------------------------------------------- keys of the department database
_GKEY = re.compile(r"^(\d+):(.*)$", re.S)


def gkey(src: int | None, rel: str) -> str:
    """'3:2026/1234-26/1234-26_1_01.jpg' – the folder id and the path under the folder; without a folder (tests,
    an index made before v0.66) the path as it is."""
    return f"{int(src)}:{rel}" if src is not None else rel


def split(key: str) -> tuple[int | None, str]:
    """(folder id, path under the folder) of a gkey; (None, key) for a key without a folder."""
    m = _GKEY.match(key or "")
    return (int(m.group(1)), m.group(2)) if m else (None, key)


# ---------------------------------------------------------------- the same place under two names
def _drive_unc(drive: str) -> str | None:   # pragma: no cover - Windows only
    """\\\\SERVER\\share behind a mapped drive letter ('Z:'), None when it is not a network drive."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        buf = ctypes.create_unicode_buffer(1024)
        n = wintypes.DWORD(len(buf))
        rc = ctypes.windll.mpr.WNetGetConnectionW(drive, buf, ctypes.byref(n))
        return buf.value if rc == 0 and buf.value else None
    except Exception:
        return None


def _windowsish(p: str) -> bool:
    return "\\" in p or bool(re.match(r"^[A-Za-z]:", p)) or p.startswith("//")


def canonical(path: str, host: str | None = None, drives=None, shares=None) -> str:
    r"""One spelling for one place, for comparing folders: lower case, '\', no trailing '\', '.' and '..' worked
    out; a mapped drive turned into its UNC path (`drives(letter) -> UNC | None`); \\SERVER.domain\x as
    \\server\x; the share of this very computer (\\THIS-PC\Makroskopija, \\localhost\...) as its local folder
    (`shares(share name) -> local path | None`, the registry by default)."""
    text = (path or "").strip().strip('"')
    if not text:
        return ""
    if not _windowsish(text):                     # a POSIX path (tests, a Linux build)
        return posixpath.normpath(text).rstrip("/") or "/"
    text = text.replace("/", "\\")
    m = re.match(r"^([A-Za-z]:)(.*)$", text)
    if m:
        unc = (drives or _drive_unc)(m.group(1).upper())
        if unc:
            text = unc.rstrip("\\") + "\\" + m.group(2).lstrip("\\")
    m = re.match(r"^\\\\([^\\]+)\\+([^\\]+)(.*)$", text)
    if m:
        server, share, rest = m.groups()
        server = server.split(".")[0] if not re.fullmatch(r"[\d.]+", server) else server
        from .indexshare import hostname, same_host
        me = host or hostname()
        if same_host(server, me) or server.lower() in ("localhost", "127.0.0.1"):
            if shares is None:
                from .indexshare import _registry_share as shares_lookup
            else:
                shares_lookup = shares
            base = shares_lookup(share)
            if base:
                text = base.rstrip("\\") + "\\" + rest.lstrip("\\")
            else:
                text = f"\\\\{me.split('.')[0]}\\{share}{rest}"
        else:
            text = f"\\\\{server}\\{share}{rest}"
    out = ntpath.normpath(text).lower().rstrip("\\")
    return out + "\\" if re.fullmatch(r"[a-z]:", out) else out


def _inside(a: str, b: str) -> bool:
    """a is b or a folder below b (canonical spellings)."""
    if not a or not b:
        return False
    if a == b:
        return True
    sep = "/" if b.startswith("/") else "\\"
    return a.startswith(b.rstrip(sep) + sep)


def overlap(new: str, old: str, **kw) -> str | None:
    """Why two folders may not both be in the lists, or None when they are apart."""
    a, b = canonical(new, **kw), canonical(old, **kw)
    if not a or not b:
        return None
    if a == b:
        return "isti folder" if (new or "").strip() == (old or "").strip() else "isti folder pod drugim imenom"
    if _inside(a, b):
        return "nalazi se unutar njega"
    if _inside(b, a):
        return "on se nalazi unutar ovog"
    return None


# ---------------------------------------------------------------- reading the list
_COLS = "id, kind, name, path, indexer, main, position, migrated, removed_at"


def _row(r) -> Folder:
    return Folder(int(r[0]), r[1], r[2], r[3], r[4] or None, bool(r[5]), int(r[6] or 0), bool(r[7]), r[8])


def folders(conn, kind: str | None = None, removed: bool = False) -> list[Folder]:
    """The folders of `kind` (both kinds with None) in the Administrator's order; removed ones only with
    `removed`. [] for a database without the table (older than schema 20)."""
    where, args = [], []
    if kind:
        where.append("kind = ?")
        args.append(kind)
    if not removed:
        where.append("removed_at IS NULL")
    sql = f"SELECT {_COLS} FROM source_folders" + (" WHERE " + " AND ".join(where) if where else "") + \
        " ORDER BY kind, position, id"
    try:
        return [_row(r) for r in conn.execute(sql, args).fetchall()]
    except Exception:
        return []


def get(conn, fid: int) -> Folder | None:
    try:
        r = conn.execute(f"SELECT {_COLS} FROM source_folders WHERE id = ?", (int(fid),)).fetchone()
    except Exception:
        return None
    return _row(r) if r else None


def main_folder(conn_or_list, kind: str = PHOTOS) -> Folder | None:
    """The main photo folder (the first one when none is marked)."""
    items = conn_or_list if isinstance(conn_or_list, list) else folders(conn_or_list, kind)
    items = [f for f in items if f.kind == kind]
    return next((f for f in items if f.main), items[0] if items else None)


# ---------------------------------------------------------------- changing the list (Administrator)
def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _bump(conn, kind: str) -> None:
    try:
        from . import live
        live.bump(conn, kind)
    except Exception:
        pass


def check_new(conn, kind: str, path: str, skip: int | None = None, **kw) -> None:
    """Raises FolderError when `path` overlaps a folder in either list (photos and slides never share one)."""
    if not (path or "").strip():
        raise FolderError("Upišite putanju foldera.")
    for f in folders(conn):
        if f.id == skip:
            continue
        why = overlap(path, f.path, **kw)
        if why:
            what = "fotografija" if f.kind == PHOTOS else "preparata"
            raise FolderError(f"Folder {path} se preklapa sa folderom {what} „{f.name}” ({f.path}): {why}. "
                              "Svaki fajl sme da bude samo u jednom folderu.")


def add(conn, kind: str, name: str, path: str, indexer: str, user: str | None = None, **kw) -> Folder:
    """A new folder (or a removed one with the same place, back with its index). The indexing computer is
    required: without it nobody would index the folder."""
    if kind not in KINDS:
        raise FolderError(f"Nepoznata vrsta foldera: {kind}")
    name, path, indexer = (name or "").strip(), (path or "").strip().strip('"'), (indexer or "").strip()
    if not name:
        raise FolderError("Upišite naziv foldera.")
    if not indexer:
        raise FolderError("Izaberite računar koji indeksira ovaj folder.")
    if any(f.name.lower() == name.lower() for f in folders(conn, kind)):
        raise FolderError(f"Folder sa nazivom „{name}” već postoji.")
    check_new(conn, kind, path, **kw)
    first = not folders(conn, kind)
    back = next((f for f in folders(conn, kind, removed=True)
                 if f.removed_at and canonical(f.path, **kw) == canonical(path, **kw)), None)
    pos = 1 + max([f.position for f in folders(conn, kind)] or [0])
    with conn:
        if back is not None:
            conn.execute("UPDATE source_folders SET name = ?, path = ?, indexer = ?, removed_at = NULL, position = ?, "
                         "main = ? WHERE id = ?", (name, path, indexer, pos, int(first and kind == PHOTOS), back.id))
            fid = back.id
        else:
            fid = conn.execute(
                "INSERT INTO source_folders (kind, name, path, indexer, main, position, created_at, created_by) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (kind, name, path, indexer, int(first and kind == PHOTOS), pos, _now(), user)).lastrowid
    _bump(conn, kind)
    return get(conn, fid)


def remove(conn, fid: int) -> None:
    """Hides the folder: its files stop showing and its computer stops indexing it. The main photo folder
    passes to the next one."""
    f = get(conn, fid)
    if f is None or f.removed_at:
        return
    with conn:
        conn.execute("UPDATE source_folders SET removed_at = ?, main = 0 WHERE id = ?", (_now(), fid))
        if f.main:
            nxt = next(iter(folders(conn, f.kind)), None)
            if nxt is not None:
                conn.execute("UPDATE source_folders SET main = 1 WHERE id = ?", (nxt.id,))
    _bump(conn, f.kind)


def rename(conn, fid: int, name: str) -> None:
    f = get(conn, fid)
    name = (name or "").strip()
    if f is None:
        return
    if not name:
        raise FolderError("Upišite naziv foldera.")
    if any(o.name.lower() == name.lower() and o.id != fid for o in folders(conn, f.kind)):
        raise FolderError(f"Folder sa nazivom „{name}” već postoji.")
    with conn:
        conn.execute("UPDATE source_folders SET name = ? WHERE id = ?", (name, fid))
    _bump(conn, f.kind)


def set_indexer(conn, fid: int, host: str) -> None:
    f = get(conn, fid)
    host = (host or "").strip()
    if f is None:
        return
    if not host:
        raise FolderError("Izaberite računar koji indeksira ovaj folder.")
    with conn:
        conn.execute("UPDATE source_folders SET indexer = ? WHERE id = ?", (host, fid))
    _bump(conn, f.kind)


def set_main(conn, fid: int) -> None:
    """Exactly one main photo folder."""
    f = get(conn, fid)
    if f is None or f.kind != PHOTOS or f.removed_at:
        return
    with conn:
        conn.execute("UPDATE source_folders SET main = (id = ?) WHERE kind = ? AND removed_at IS NULL",
                     (fid, PHOTOS))
    _bump(conn, PHOTOS)


def move(conn, fid: int, step: int) -> None:
    """Up (-1) or down (+1) in the list: the first folder wins when the same file is in two."""
    f = get(conn, fid)
    if f is None:
        return
    items = folders(conn, f.kind)
    i = next((n for n, x in enumerate(items) if x.id == fid), None)
    j = (i or 0) + step
    if i is None or not 0 <= j < len(items):
        return
    items[i], items[j] = items[j], items[i]
    with conn:
        conn.executemany("UPDATE source_folders SET position = ? WHERE id = ?",
                         [(n + 1, x.id) for n, x in enumerate(items)])
    _bump(conn, f.kind)


# ---------------------------------------------------------------- schema 20: the single folder of v0.65
# tables of the department database that name a photo or a slide by its path under the folder
_KEYED = ((PHOTOS, "photo_assign", "rel", None), (PHOTOS, "photo_pending", "rel", None),
          (SLIDES, "slide_index", "folder", None), (SLIDES, "scanner_orders", "folder", None),
          (SLIDES, "ocr3_queue", "item", "kind = 'slide'"), (PHOTOS, "ocr3_queue", "item", "kind = 'photo_tile'"))


def _seed_indexer(conn, kind: str) -> str | None:
    """Who indexed the folder in v0.65: an Administrator's takeover, else the workplace role, else the computer
    that last published its index."""
    from . import indexshare as X
    k = X.PHOTOS if kind == PHOTOS else X.SLIDES
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (X.TAKEOVER_KEY.format(kind),)).fetchone()
    if row and row[0] and "|" in row[0]:
        host = row[0].split("|", 1)[0].strip()
        if host:
            return host
    try:
        from . import workplace
        host = (workplace.photo_indexer if kind == PHOTOS else workplace.slide_indexer)(conn)
        if host:
            return host
    except Exception:
        pass
    try:
        db_path = conn.execute("PRAGMA database_list").fetchone()[2]
    except Exception:
        db_path = ""
    if db_path:
        from pathlib import Path
        stamp = X.read_stamp(Path(db_path).parent / X.PUBLISH_FOLDER, k)
        if stamp and stamp.get("host"):
            return stamp["host"]
    return None


def _this_host() -> str:
    """Last resort for the migrated folder's computer: the one that upgrades the database first (the Administrator
    sees it in the list and can choose another)."""
    from . import indexshare
    return indexshare.hostname()


def migrate(conn) -> dict:
    """Schema 20, once: the first folder of each kind from the setting of v0.65, and every key of the department
    database moved onto it. Returns {kind: folder id} of what was made."""
    create(conn)
    made = {}
    for kind in KINDS:
        if folders(conn, kind, removed=True):
            continue
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (LEGACY_KEY[kind],)).fetchone()
        path = (row[0] or "").strip() if row else ""
        if not path:
            continue
        name = "Fotografije" if kind == PHOTOS else "Skener"
        fid = conn.execute(
            "INSERT INTO source_folders (kind, name, path, indexer, main, position, migrated, created_at, created_by) "
            "VALUES (?,?,?,?,?,1,1,?,'migracija')",
            (kind, name, path, _seed_indexer(conn, kind) or _this_host(), int(kind == PHOTOS), _now())).lastrowid
        made[kind] = fid
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    for kind, table, col, where in _KEYED:
        fid = made.get(kind)
        if fid is None or table not in tables:
            continue
        cond = f"{col} NOT GLOB '[0-9]*:*'" + (f" AND {where}" if where else "")
        conn.execute(f"UPDATE {table} SET {col} = ? || ':' || {col} WHERE {cond}", (str(fid),))
    if made:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                     (MIGRATED_KEY, ";".join(f"{k}={v}" for k, v in made.items())))
    return made


# ---------------------------------------------------------------- the copy in memory
_lock = threading.Lock()
_current: dict[str, list[Folder]] = {PHOTOS: [], SLIDES: []}
_loaded = [False]


def load(conn, settings=None) -> dict[str, list[Folder]]:
    """Reads the lists from the department database into memory, each folder with its path as this computer
    reaches it. A per-computer folder of v0.65 (QSettings photo_root / slide_root) still applies to the folder the
    migration made, so a computer set that way keeps working."""
    from .indexshare import local_path
    got = {PHOTOS: [], SLIDES: []}
    for f in folders(conn):
        own = ""
        if f.migrated and settings is not None:
            try:
                own = settings.value(LEGACY_KEY[f.kind], "") or ""
            except Exception:
                own = ""
        got.setdefault(f.kind, []).append(replace(f, local=local_path(own.strip() or f.path)))
    with _lock:
        _current.clear()
        _current.update(got)
        _loaded[0] = True
    return got


def ensure(conn, settings=None) -> None:
    """Loads the lists once in a process that has not (a board opened on its own, the program without a window)."""
    if not _loaded[0] and conn is not None:
        try:
            load(conn, settings)
        except Exception:
            pass


def use(items: list[Folder]) -> None:
    """Puts folders in memory directly (tests, the program without a database)."""
    got = {PHOTOS: [], SLIDES: []}
    for f in items:
        got.setdefault(f.kind, []).append(f if f.local else replace(f, local=f.path))
    with _lock:
        _current.clear()
        _current.update(got)
        _loaded[0] = True


def reset() -> None:
    """Nothing in memory, as at the start of the program (tests)."""
    with _lock:
        _current.clear()
        _current.update({PHOTOS: [], SLIDES: []})
        _loaded[0] = False
    _reach.clear()


def current(kind: str) -> list[Folder]:
    with _lock:
        return list(_current.get(kind, []))


def by_id(fid: int | None) -> Folder | None:
    if fid is None:
        return None
    with _lock:
        for items in _current.values():
            for f in items:
                if f.id == fid:
                    return f
    return None


def hidden(key: str) -> bool:
    """A key of a folder that is not in the lists (removed): its photo or slide is not shown. Keys without a
    folder, and every key before the lists were loaded, are shown."""
    src, _ = split(key)
    if src is None or not _loaded[0]:
        return False
    return by_id(src) is None


def path_of(key: str, kind: str | None = None) -> str | None:
    """Full path of a photo or slide from its gkey, as this computer reaches it; None when its folder is not in
    the lists (removed). A key without a folder is taken from the first folder of `kind`."""
    src, rel = split(key)
    f = by_id(src) if src is not None else (current(kind)[0] if kind and current(kind) else None)
    return f.file(rel) if f is not None else None


# ---------------------------------------------------------------- can it be reached now
_reach: dict[int, tuple[float, bool]] = {}
REACH_SECONDS = 30.0


def reachable(f: Folder, timeout: float = 3.0, now: float | None = None) -> bool:
    """Can this computer read the folder? Checked in a thread of its own so a computer that is off does not hold
    anything up for long (Windows waits ~20 s for an absent server); the answer is kept REACH_SECONDS."""
    import time
    now = time.time() if now is None else now
    old = _reach.get(f.id)
    if old is not None and now - old[0] < REACH_SECONDS:
        return old[1]
    box = [False]

    def look():
        try:
            with os.scandir(f.where) as it:
                next(it, None)
            box[0] = True
        except OSError:
            box[0] = False
    t = threading.Thread(target=look, daemon=True)
    t.start()
    t.join(timeout)
    ok = bool(box[0]) and not t.is_alive()
    _reach[f.id] = (now, ok)
    return ok


def forget_reach() -> None:
    _reach.clear()


def note_reach(fid: int, ok: bool) -> None:
    """A pass found out itself whether the folder could be read."""
    import time
    _reach[fid] = (time.time(), ok)


# ---------------------------------------------------------------- the same file seen twice
def photo_twin(name: str, size, mtime) -> tuple:
    """Photos are the same file when name, size and time (to the second) match."""
    return (str(name).lower(), int(size or 0), int(float(mtime or 0)))


def slide_twin(folder_name: str, scanned=None, mtime=None) -> tuple:
    """A slide is a folder with no one size: the same slide when its name and scan time (from the name, else the
    folder's time) match."""
    when = scanned.isoformat() if hasattr(scanned, "isoformat") else (scanned or int(float(mtime or 0)))
    return (posixpath.basename(str(folder_name).rstrip("/")).lower(), str(when))
