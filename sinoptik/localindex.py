"""Index files of photos and scanned slides on this computer's own disk (v0.41).

Each computer keeps its own copy: %LOCALAPPDATA%\\Sinoptik\\indeks\\fotografije.db and preparati.db. Paths
inside are relative to the chosen photo or scanner folder, and the folder itself is set per computer, so the
fullest index can be copied to another computer as it is ("Uvezi kopiju indeksa…" in Fotografije/Sken). An
imported copy is merged with what is there (what this computer already has wins) and then checked by the
normal pass: a file whose size or time differs on the disk is read again, nothing is trusted blindly.
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

ENV = "SINOPTIK_INDEX_DIR"          # another folder for the index files (tests, special setups)
PHOTOS, SLIDES = "fotografije.db", "preparati.db"


def index_dir() -> Path:
    if os.environ.get(ENV):
        d = Path(os.environ[ENV])
    elif os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        d = Path(os.environ["LOCALAPPDATA"]) / "Sinoptik" / "indeks"
    else:
        d = Path.home() / ".sinoptik" / "indeks"
    d.mkdir(parents=True, exist_ok=True)
    return d


def index_path(name: str) -> Path:
    return index_dir() / name


def file_name(kind: str, src: int | None) -> str:
    """v0.66: the index file of one source folder (sources.py): fotografije-3.db, preparati-4.db. Without a
    folder (tests, the program before v0.66) the one file of old: fotografije.db, preparati.db."""
    base = PHOTOS if kind == "photos" else SLIDES
    return base if src is None else f"{base[:-3]}-{int(src)}.db"


def adopt_legacy(kind: str, src: int, root: str | None = None) -> bool:
    """v0.66, once per computer: the index file of v0.65 (one folder) becomes the file of the folder the schema 20
    migration made from it, so nothing is read again. A photo index made for another folder (its 'root' differs
    from `root`) is left alone. True when a file was taken over."""
    old, new = index_path(file_name(kind, None)), index_path(file_name(kind, src))
    if new.exists() or not old.exists():
        return False
    if kind == "photos" and root:
        try:
            con = sqlite3.connect(str(old), timeout=30)
            try:
                row = con.execute("SELECT value FROM photo_meta WHERE key = 'root'").fetchone()
            finally:
                con.close()
        except sqlite3.Error:
            row = None
        norm = lambda p: os.path.normcase(os.path.normpath(p)).rstrip("\\/")    # noqa: E731
        if not row or not row[0] or norm(row[0]) != norm(root):
            return False                                   # not the index of this folder (or not built yet)
    try:
        os.replace(old, new)
    except OSError:
        return False
    for suffix in (".json.preuzeto",):                     # the stamp of a published copy goes along
        stamp = index_dir() / f"{'fotografije' if kind == 'photos' else 'preparati'}{suffix}"
        if stamp.exists():
            try:
                os.replace(stamp, index_dir() / f"{file_name(kind, src)[:-3]}{suffix}")
            except OSError:
                pass
    return True


def connect(name: str) -> sqlite3.Connection:
    """A connection to one index file (created on first use)."""
    # the ordinary journal, not WAL: the .db file alone is always complete, so it can simply be copied
    return sqlite3.connect(str(index_path(name)), timeout=30)


def import_copy(source: str | Path, name: str, tables: tuple[str, ...]) -> int:
    """Merges a copied index file into this computer's one: rows this computer does not have are added, its own
    rows stay as they are. Returns how many rows were added. The caller then runs the normal pass."""
    source = Path(source)
    if not source.is_file():
        raise FileNotFoundError(f"Fajl {source} ne postoji.")
    if source.resolve() == index_path(name).resolve():
        return 0
    conn = connect(name)
    added = 0
    try:
        conn.execute("ATTACH DATABASE ? AS kopija", (str(source),))
        for table in tables:
            theirs = [r[1] for r in conn.execute(f"PRAGMA kopija.table_info({table})")]
            ours = [r[1] for r in conn.execute(f"PRAGMA main.table_info({table})")]
            if theirs and not ours:                   # nothing here yet: the table as the copy has it
                for (sql,) in conn.execute("SELECT sql FROM kopija.sqlite_master WHERE tbl_name = ? AND sql IS NOT "
                                           "NULL ORDER BY type DESC", (table,)).fetchall():
                    conn.execute(sql)
                ours = theirs
            cols = [c for c in ours if c in theirs]
            if not cols:
                continue
            names = ", ".join(cols)
            before = conn.total_changes
            with conn:
                conn.execute(f"INSERT OR IGNORE INTO main.{table} ({names}) SELECT {names} FROM kopija.{table}")
            added += conn.total_changes - before
        _carry_rules(conn)
        conn.execute("DETACH DATABASE kopija")
    except sqlite3.DatabaseError as e:
        raise ValueError(f"Fajl {source.name} nije kopija indeksa Sinoptika ({e}).") from e
    finally:
        conn.close()
    return added


def _meta(conn: sqlite3.Connection, db: str, table: str, key: str) -> str | None:
    try:
        row = conn.execute(f"SELECT value FROM {db}.{table} WHERE key = ?", (key,)).fetchone()
    except sqlite3.DatabaseError:
        return None
    return row[0] if row else None


def _carry_rules(conn: sqlite3.Connection) -> None:
    """The version of the reading rules goes with the copy (v0.42.2): a fresh index takes the copy's version
    of the photo name rules (an older copy is then worked out again), and slides of a copy read under older
    label rules without a case number are read again here."""
    theirs = _meta(conn, "kopija", "photo_meta", "rules")
    if theirs is not None and _meta(conn, "main", "photo_meta", "rules") is None:
        with conn:
            conn.execute("CREATE TABLE IF NOT EXISTS main.photo_meta (key TEXT PRIMARY KEY, value TEXT)")
            conn.execute("INSERT OR IGNORE INTO main.photo_meta VALUES ('rules', ?)", (theirs,))
    ours = _meta(conn, "main", "slide_meta", "label_rules")
    if ours is not None and _meta(conn, "kopija", "slide_meta", "label_rules") != ours:
        with conn:
            conn.execute("UPDATE main.slide_index SET state = 'reread' WHERE source != 'manual' AND case_number IS "
                         "NULL AND state = 'ok' AND folder IN (SELECT folder FROM kopija.slide_index)")


def open_folder() -> None:
    """Opens the folder of the index files (Windows Explorer)."""
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(index_dir())))
