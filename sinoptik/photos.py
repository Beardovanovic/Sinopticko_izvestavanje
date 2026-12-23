"""Grossing (makroskopija) photos on the department share (v0.30).

The grossing station saves photos to a shared folder, one folder per case, grouped by year:

    \\\\SERVER\\Makroskopija\\2026\\1234-26\\1234-26_1_01.jpg
                                       1234-26_1_02_presek.jpg
                                       1234-26_2_01.jpg

* folder = case number with "/" replaced by "-" (1234/26 -> 1234-26); year folder from the /26 suffix.
  A letter prefix typed in Sinoptik (C-1234/26) is ignored: folders carry only number and year (v0.30)
* file   = <case>_<part>_<nn>[_word].jpg; the part (1, 2, …) may be left out: <case>_<nn>.jpg
* only the case number is used – no patient ID in folder or file names

Sinoptik only reads: it never creates, copies, renames or deletes anything on the share. Files that do not
follow the naming rule are still shown (without a part), so a photo saved under the camera's own name is not lost.
"""
from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import casenum
from .casenum import tidy

SETTING_KEY = "photo_root"            # shared database (all computers); QSettings key of the same name overrides
IMAGE_EXT = {".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".tif", ".tiff", ".bmp", ".webp", ".heic", ".heif", ".gif"}
VIDEO_EXT = {".mp4", ".avi", ".mov", ".mkv", ".wmv", ".m4v", ".3gp"}
MAX_FILES = 300                       # a case folder with more is shown truncated (protects a slow share)

_CASE_RE = re.compile(r"^\s*([A-Za-z]{1,3})?\s*[-_ ]?\s*0*(\d{1,6})\s*[/\-_. ]\s*(\d{4}|\d{2})\s*$")


@dataclass(frozen=True)
class CaseKey:
    number: int
    year: int          # four digits

    @property
    def yy(self) -> str:
        return f"{self.year % 100:02d}"

    def name(self) -> str:
        return f"{self.number}-{self.yy}"


def parse_case_number(text: str) -> CaseKey | None:
    """'1234/26', '01234/26', '1234/2026', 'C-1234/26' (prefix ignored) -> CaseKey; anything else -> None. An order
    number ('IMG-0042/26', casenum.order_number) is never a case (RO5a); the letters allowed before a PH number are
    casenum.PH_LETTER_PREFIXES."""
    m = _CASE_RE.match(tidy(text))
    if not m or not casenum.ph_letters_ok(m.group(1)) or (m.group(1) and casenum.order_number(text)):
        return None
    num, year = int(m.group(2)), m.group(3)
    y = int(year)
    if len(year) == 2:
        y += 2000
    return CaseKey(num, y)


def folder_name(case_number: str) -> str | None:
    """Folder name for a case number as the grossing station should save it (1234/26 -> 1234-26)."""
    k = parse_case_number(case_number)
    return k.name() if k else None


def candidate_folders(root: str | Path, case_number: str) -> list[Path]:
    """Folders checked for a case, in order. Only exact paths are tried – the year folder (≈12 000 cases)
    is never listed, so opening a case stays fast over the network. 0123-26 is accepted beside 123-26."""
    k = parse_case_number(case_number)
    if k is None:
        return []
    names = [k.name()]
    if f"{k.number:04d}-{k.yy}" not in names:
        names.append(f"{k.number:04d}-{k.yy}")
    root = Path(root)
    out = []
    for parent in (root / str(k.year), root):
        out += [parent / n for n in names]
    return out


# Folder names as people and grossing stations actually type them: 1234-26, 01234-26, 1234_26, 1234 26,
# 1234.26, 1234-2026, C-1234-26, C1234-26, "1234-26 dojka", "1234-26 (2)", "1234-26_deo 2" …
_FOLDER_RE = re.compile(r"^\s*[A-Za-z]{0,3}\s*[-_ ]?\s*[0Oo]*(\d{1,6})\s*[-_. /]\s*(20\d{2}|\d{2})(?!\d)")
CASE_MIN, CASE_MAX = 1, 15000         # every case number is in this range (Bojan, 26 Nov 2026)
# two numbers and a year: 10926-10928-26 = materials of one patient, cases 10926/26 to 10928/26 (on paper
# 10926-10928/26); the second number is always higher than the first
_RANGE_RE = re.compile(r"^\s*[A-Za-z]{0,3}\s*[-_ ]?\s*[0Oo]*(\d{1,6})\s*-\s*([0Oo]*\d{1,6})\s*[-_. /]\s*"
                       r"(20\d{2}|\d{2})(?!\d)")
# only a number, no year (v0.39.2): '10926', '10926_1_02', '10926 dojka'; the year comes from the photo's date
_NUMBER_RE = re.compile(r"^\s*[0Oo]*(\d{3,5})(?![\d/])(?=$|[-_ .(])")
# v0.42.3 (Bojan 27 Nov 2026: "don't expect all to be nnnn-yy"): a case number anywhere in the name, after
# words or other text: 'dojka 812-25', 'Pacijent 10926-26 deo 2', 'EXT 333-26'. Only with '-' or '/' and a
# two-digit year, and never a piece of a date or time ('25-11-26', '2026-11-25', '14-30-05').
_ANYWHERE_RE = re.compile(r"(?<![\d])[0Oo]*(\d{1,5})\s*[-/]\s*(\d{2})(?![\d])")
_DATE_BEFORE = re.compile(r"\d\s*[-./:]\s*$")
_DATE_AFTER = re.compile(r"^\s*[-./:]\s*\d")
INDEX_MAX_AGE = 600                   # seconds; a case with no folder at all re-reads sooner (new folders)
INDEX_MISS_AGE = 60
MAX_WALK_DEPTH = 64                   # all subfolders are walked; this only stops a folder loop


def parse_range_name(name: str) -> tuple[int, int, int] | None:
    """'1234-0001-26' -> (1234, 1, 2026): case 1234/26 and the second number; None for anything else."""
    m = _RANGE_RE.match(tidy(name))
    if not m:
        return None
    lo, hi, year = int(m.group(1)), int(m.group(2).upper().replace("O", "0")), m.group(3)
    y = int(year) + (2000 if len(year) == 2 else 0)
    if 1990 <= lo <= 2100 and hi <= 12:
        return None                                    # a date (2026-11-25), not a range of cases
    if not CASE_MIN <= lo <= CASE_MAX or y > datetime.now().year + 1:
        return None
    return lo, hi, y


def parse_folder_name(name: str) -> CaseKey | None:
    """Case number from a folder name in any of its usual spellings; None for anything else (years, parts…)."""
    m = _FOLDER_RE.match(tidy(name))
    if not m:
        return None
    num, year = int(m.group(1)), m.group(2)
    if not CASE_MIN <= num <= CASE_MAX:
        return None
    if 1990 <= num <= 2100 and len(year) == 2 and int(year) <= 12:
        return None                                    # a date folder (2026-11, 2026_11_25), not a case
    y = int(year) + (2000 if len(year) == 2 else 0)
    if y > datetime.now().year + 1:
        return None
    return CaseKey(num, y)


RANGE_MAX = 50                        # a longer range is taken for a typing slip (only the first number counts)


def name_info(name: str) -> tuple[list[CaseKey], str]:
    """(cases, note) a file or folder name stands for, with its year written in it: 1234-26 -> [1234/26];
    10926-10928-26 (materials of one patient, Bojan 26 Nov 2026) -> every number of the range, first to last:
    [10926/26, 10927/26, 10928/26], note 'iz opsega 10926-10928/26'. A second number not higher than the first,
    or a range longer than RANGE_MAX -> the first number only, note 'nejasan opseg …'."""
    r = parse_range_name(name)
    if r is not None:
        lo, hi, y = r
        label = f"{lo}-{hi}/{y % 100:02d}"
        if range_is_clear(lo, hi):
            return [CaseKey(n, y) for n in range(lo, hi + 1)], f"iz opsega {label}"
        return [CaseKey(lo, y)], f"nejasan opseg {label}"
    k = parse_folder_name(name)
    if k is None:
        k = _case_anywhere(name)
    return ([k] if k is not None else []), ""


def _case_anywhere(name: str) -> CaseKey | None:
    t = tidy(name)
    for m in _ANYWHERE_RE.finditer(t):
        if _DATE_BEFORE.search(t[:m.start()]) or _DATE_AFTER.match(t[m.end():]):
            continue                                   # part of a date or a time
        num, y = int(m.group(1)), 2000 + int(m.group(2))
        if CASE_MIN <= num <= CASE_MAX and y <= datetime.now().year + 1:
            return CaseKey(num, y)
    return None


def name_keys(name: str) -> list[CaseKey]:
    return name_info(name)[0]


def range_is_clear(first: int, last: int) -> bool:
    """first-last-yy: a range of cases when the last is higher than the first, at most RANGE_MAX apart."""
    return first < last <= CASE_MAX and last - first <= RANGE_MAX


def name_number(name: str, folder: bool = False) -> int | None:
    """A case number written without its year ('10926_1_02', '10926 dojka'), 3 to 5 digits at the very start
    of the name: camera names (IMG_1234, DSC01234) are not cases. A folder named like a year (2026) is not."""
    m = _NUMBER_RE.match(tidy(name))
    if not m:
        return None
    num = int(m.group(1))
    if not CASE_MIN <= num <= CASE_MAX or (folder and 1990 <= num <= 2100):
        return None
    return num


_EXIF_DATE = re.compile(rb"((?:19|20)\d\d):[01]\d:[0-3]\d [0-2]\d:[0-5]\d:[0-5]\d")


def photo_year(path: str | Path, mtime: float | None = None) -> int:
    """Year the photo was made: EXIF date taken (the earliest date in the file's header), else the file's
    creation date, else its modified date. Reads only the first 128 KB of the file."""
    try:
        with open(path, "rb") as f:
            head = f.read(131072)
        years = [int(m.group(1)) for m in _EXIF_DATE.finditer(head)]
        if years:
            return min(years)
    except OSError:
        pass
    try:
        st = os.stat(path)
        born = getattr(st, "st_birthtime", None) or (st.st_ctime if os.name == "nt" else None)
        return datetime.fromtimestamp(born or st.st_mtime).year
    except (OSError, ValueError, OverflowError):
        return datetime.fromtimestamp(mtime).year if mtime else datetime.now().year


PHOTO_SCHEMA = """
CREATE TABLE IF NOT EXISTS photo_file (
    rel      TEXT PRIMARY KEY,          -- path under the photo folder, '/' separated
    size     INTEGER,
    mtime    REAL,
    taken    REAL,                      -- creation (Windows) or modified time: newest are worked out first
    keys     TEXT,                      -- '10926/2026,10927/2026'; empty = no case
    note     TEXT,                      -- 'iz opsega …', 'nejasan opseg …'
    guess    INTEGER NOT NULL DEFAULT 0,-- the year came from the photo's date
    state    TEXT NOT NULL,             -- ok (has a case) | none (no case) | missing (gone from the folder)
    seen_at  REAL
);
CREATE TABLE IF NOT EXISTS photo_meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS photo_folder (    -- v0.53: folders named for a case, so a copy of the index needs no walk
    rel      TEXT PRIMARY KEY,
    keys     TEXT
);
"""
# v0.63: when the photo was taken, the printed codes read in it and what photo_assign made of all the evidence
# (filed = the cases the photo is shown under; NULL = only its name counts, as before v0.63)
V59_COLUMNS = (("capture", "REAL"), ("capture_src", "TEXT"), ("codes", "TEXT"), ("status", "TEXT"),
               ("source", "TEXT"), ("filed", "TEXT"), ("suggest", "TEXT"), ("reason", "TEXT"),
               ("conflict", "TEXT"), ("burst", "INTEGER"),
               ("ocr", "TEXT"), ("ocr_tiles", "TEXT"),      # text on the photo (photo_ocr): agreed case, tiles
               ("organ_warn", "INTEGER"), ("organ_reason", "TEXT"))   # organ check (organ_check.check_index)
ASSIGN_DAYS = 45                      # photos taken this recently are worked out again after every pass
CODE_BUDGET = 60.0                    # s per pass for reading printed codes (newest photos first)
LOOKUP_CODE_BUDGET = 3.0              # … in a pass a photo panel waits for
TEXT_BUDGET = 60.0                    # s per pass for reading text on photos without a name or a code (photo_ocr)
NAME_RULES = "3"                      # v0.42.3: number anywhere in the name; a change re-works every photo's name
BATCH = 500                           # rows written at a time: an interrupted pass keeps what it has done


def _keys_text(keys: list[CaseKey]) -> str:
    return ",".join(f"{k.number}/{k.year}" for k in keys)


def _keys_parse(text: str | None) -> list[CaseKey]:
    out = []
    for part in (text or "").split(","):
        if "/" in part:
            n, y = part.split("/")
            out.append(CaseKey(int(n), int(y)))
    return out


def keys_for(rel: str, path: str | Path, mtime: float | None = None) -> tuple[list[CaseKey], str, bool]:
    """(cases, note, year from date) of one photo from its path under the folder: its own name with a year,
    else the nearest folder above it with a year, else a bare number in its name or in the nearest folder
    with one (the year is then the photo's own)."""
    parts = rel.split("/")
    stem = os.path.splitext(parts[-1])[0]
    own, note = name_info(stem)
    if own:
        return own, note, False
    for folder in reversed(parts[:-1]):
        keys, note = name_info(folder)
        if keys:
            return keys, note, False
    num = name_number(stem)
    if num is None:
        for folder in reversed(parts[:-1]):
            num = name_number(folder, folder=True)
            if num is not None:
                break
    if num is None:
        return [], "", False
    return [CaseKey(num, photo_year(path, mtime))], "", True


def _first_visit(path: str, visited: set[str]) -> bool:
    """A linked folder is walked unless it leads to a folder already walked (a loop or a second way in)."""
    try:
        real = os.path.normcase(os.path.normpath(os.path.realpath(path)))
    except OSError:
        return False
    if real in visited:
        return False
    visited.add(real)
    return True


def add_v59_columns(conn) -> None:
    """v0.63: the new columns of photo_file in an index file made by an older version (kept as it is)."""
    from . import storage
    have = {r[1] for r in conn.execute("PRAGMA table_info(photo_file)")}
    missing = [(n, t) for n, t in V59_COLUMNS if n not in have]
    if missing:
        with conn:
            for name, typ in missing:
                storage.add_column(conn, "photo_file", name, typ)       # C3: two programs on one PC


def _capture(path: str, born: float | None) -> tuple[float, str]:
    from .photo_assign import capture_time
    return capture_time(path, born)


def ocr_ready() -> bool:
    """RapidOCR (and OpenCV) on this computer: text on photos can be read here."""
    try:
        import cv2  # noqa: F401
        from . import ocr
        return ocr.available()
    except Exception:
        return False


def localindex_file(src: int | None) -> str:
    from . import localindex
    return localindex.file_name("photos", src)


_SHARED_DB: tuple | None = None          # (path, key) of the department database, see use_shared_db()


def use_shared_db(db) -> None:
    """v0.63: the department database (a CaseDB) the photo index reads the activity at the Grossing PC and the
    decisions of people from. Each use opens a short connection of its own, so any thread may use it."""
    global _SHARED_DB
    _SHARED_DB = (db.path, db.key) if db is not None else None


def _shared_conn():
    if _SHARED_DB is None:
        return None
    from . import storage
    try:
        return storage.connect(*_SHARED_DB)
    except Exception:
        return None


def known_codes(rows) -> set[tuple[int, int]] | None:
    """C57 (v0.154.0): of every case read from a code in these photo rows (rel, capture, keys, codes, …), the
    (number, year) pairs that a case in the department database holds. None when that could not be checked (no
    department database, the network): a code then files nothing in this pass, and is not called unknown."""
    from . import photo_assign as PA
    wanted = {(k.number, k.year) for r in rows for c in (r[3] or "").split(";") if c for k in PA.keys_parse(c)}
    if not wanted:
        return set()
    conn = _shared_conn()
    if conn is None:
        return None
    try:
        from . import case_lookup
        return case_lookup.existing(conn, wanted)
    except Exception:                                    # the network, an older database: decide on the next pass
        return None
    finally:
        conn.close()


def _all_known(keys, known: set) -> bool:
    return bool(keys) and all((k.number, k.year) in known for k in keys)


def shared_evidence(since: float, now: float) -> tuple[list, list, dict]:
    """(intervals at the Grossing PC, ex tempore cases, decisions) from the department database; all empty
    without one. Activity counts only where the workplace roles name a Grossing PC (v0.52)."""
    conn = _shared_conn()
    if conn is None:
        return [], [], {}
    from . import photo_store
    try:
        decided = photo_store.decisions(conn)
        et = photo_store.ex_tempore_cases(conn, since)
        try:
            intervals = photo_store.intervals(conn, since, now)
        except Exception:
            intervals = []
        return intervals, et, decided
    except Exception:
        return [], [], {}
    finally:
        conn.close()


def decisions(src: int | None = None) -> dict:
    """{path under the folder: (action, keys)} of what people decided about the photos of folder `src`
    (v0.66: the department database names them '<folder id>:<path>'; without a folder, the keys as they are)."""
    conn = _shared_conn()
    if conn is None:
        return {}
    from . import photo_store
    try:
        return _own(photo_store.decisions(conn), src)
    except Exception:
        return {}
    finally:
        conn.close()


def _own(keyed: dict, src: int | None) -> dict:
    """The entries of folder `src` with their folder taken off the key (src None: entries without a folder)."""
    from .sources import split
    out = {}
    for key, value in keyed.items():
        s, rel = split(key)
        if s == src:
            out[rel] = value
    return out


class FolderIndex:
    """Case number -> every photo under the photo root (all subfolders, any depth) and every folder named for a
    case. Since v0.41 kept in an index file on this computer (localindex.PHOTOS) with each photo's size and
    time: a pass lists every folder, but works out only photos that are new or changed, newest first, and marks
    photos that vanished as missing. An interrupted pass leaves the rest for the next one. Reads only."""

    _lock = threading.Lock()
    _by_root: dict[str, "FolderIndex"] = {}

    def __init__(self, root: str | Path, src: int | None = None, main: bool = True, migrated: bool = False,
                 name: str = ""):
        self.root = str(root)
        # v0.66: the source folder (sources.py) – its own index file, its id in front of every key of the
        # department database; None = the one folder of v0.65 (tests). Only the main folder is where the grossing
        # station saves: the active case, bursts and the camera clock count only there.
        self.src, self.main, self.name = src, main, name
        self.file = localindex_file(src)
        if src is not None and migrated:
            from . import localindex
            localindex.adopt_legacy("photos", src, self.root)
        self.unreachable = False                 # the last pass could not read the folder itself (nedostupan)
        self.folders: dict[CaseKey, list[Path]] = {}
        self.files: dict[CaseKey, list[Path]] = {}
        self.year_guess: set[str] = set()        # normcase paths whose year came from the photo's date
        self.notes: dict[str, str] = {}          # normcase path -> 'iz opsega 1234-1237/26', 'nejasan opseg …'
        self.organ: dict[str, str] = {}          # normcase path -> „Ne liči na fotografiju dojke, proveriti …”
        self.organ_info = None                   # organ_check.CheckResult of the last check here
        self.built = 0.0
        self.seconds = 0.0                       # how long the last pass took
        self.dirs = 0                            # folders gone through in the last pass
        self.relisted = 0                        # … of them listed again (changed or new)
        self.unmatched: dict[str, int] = {}      # folder -> photos in it that belong to no case
        self.counts = {"indexed": 0, "pending": 0, "missing": 0, "worked": 0}
        self._build_lock = threading.Lock()
        self._data_lock = threading.Lock()       # not the class lock: for_root holds that while making one
        # v0.53: True when another computer (or this computer's indexing loop) keeps the index file up to date;
        # looking up a case then never starts a pass of its own
        self.passive = False
        self.passive_reader = False              # True: never works out assignments (tests of older behaviour)
        self.assign_info: dict = {}
        self._loaded = self._load()

    @classmethod
    def for_root(cls, root: str | Path) -> "FolderIndex":
        with cls._lock:
            idx = cls._by_root.get(str(root))
            if idx is None:
                idx = cls._by_root[str(root)] = cls(root)
            return idx

    @classmethod
    def for_folder(cls, folder) -> "FolderIndex":
        """v0.66: the index of one source folder (sources.Folder); made again when its path here changed."""
        key = f"#{folder.id}"
        with cls._lock:
            idx = cls._by_root.get(key)
            if idx is None or os.path.normcase(idx.root) != os.path.normcase(folder.where):
                passive = idx.passive if idx is not None else False
                idx = cls._by_root[key] = cls(folder.where, folder.id, folder.main, folder.migrated, folder.name)
                idx.passive = passive
            else:
                idx.main, idx.name = folder.main, folder.name
            return idx

    def gkey(self, rel: str) -> str:
        from .sources import gkey
        return gkey(self.src, rel)

    # ------------------------------------------------------------ the index file
    def _connect(self):
        from . import localindex
        conn = localindex.connect(self.file)
        conn.executescript(PHOTO_SCHEMA)
        add_v59_columns(conn)
        return conn

    def _load(self) -> bool:
        """Fills the lookups from the index file (what earlier passes found). True when it held photos."""
        try:
            conn = self._connect()
            meta = conn.execute("SELECT value FROM photo_meta WHERE key = 'root'").fetchone()
            if meta and os.path.normcase(os.path.normpath(meta[0])) != os.path.normcase(os.path.normpath(self.root)):
                conn.close()
                return False                     # made for another folder: the first pass here sorts it out
            rows = conn.execute("SELECT rel, COALESCE(filed, keys), note, guess, state, organ_reason FROM photo_file "
                                "WHERE state != 'missing'").fetchall()
            missing = conn.execute("SELECT COUNT(*) FROM photo_file WHERE state = 'missing'").fetchone()[0]
            dirs = conn.execute("SELECT rel, keys FROM photo_folder").fetchall()
            last = conn.execute("SELECT value FROM photo_meta WHERE key = 'last_pass'").fetchone()
            conn.close()
        except Exception:
            return False
        folders: dict[CaseKey, list[Path]] = {}
        for rel, keys in dirs:
            for k in _keys_parse(keys):
                folders.setdefault(k, []).append(Path(os.path.join(self.root, *rel.split("/"))))
        try:
            self.last_pass = float(last[0]) if last else 0.0
        except ValueError:
            self.last_pass = 0.0
        files: dict[CaseKey, list[Path]] = {}
        guess, notes, unmatched, organ = set(), {}, {}, {}
        decided = decisions(self.src)            # v0.63: a person's decision shows at once, on every computer
        for rel, keys, note, g, state, organ_reason in rows:
            path = os.path.join(self.root, *rel.split("/"))
            if rel in decided:
                action, dkeys = decided[rel]
                keys = "" if action == "rejected" else _keys_text(list(dkeys))
            elif organ_reason:                   # organ check: a person's decision ends the warning
                organ[os.path.normcase(path)] = organ_reason
            if keys:
                for k in _keys_parse(keys):
                    files.setdefault(k, []).append(Path(path))
                if g:
                    guess.add(os.path.normcase(path))
                if note:
                    notes[os.path.normcase(path)] = note
            else:
                d = os.path.dirname(path)
                unmatched[d] = unmatched.get(d, 0) + 1
        with self._data_lock:
            self.files, self.year_guess, self.notes, self.unmatched = files, guess, notes, unmatched
            self.organ = organ
            self.counts["indexed"], self.counts["missing"] = len(rows), missing
            if folders or not self.built:
                self.folders = folders
        return bool(rows)

    def reload(self) -> bool:
        """Takes what the index file holds now (a copy published by the indexing computer was put in its
        place, or this computer's indexing loop wrote it). Never walks the folder."""
        with self._build_lock:
            self._loaded = self._load()
            self.built = time.time()
        return self._loaded

    # ------------------------------------------------------------ listing the folders
    def _list(self, d: str, cache: dict) -> list[tuple] | None:
        """(name, path, is folder, mtime, size, created) of a folder. Always listed afresh: a photo changed in
        place does not change its folder's time (on Windows the listing brings sizes and times along)."""
        try:
            with os.scandir(d) as it:
                raw = list(it)
        except OSError:
            return None
        out = []
        for e in raw:
            try:
                link = e.is_symlink() or (hasattr(e, "is_junction") and e.is_junction())
                if e.is_dir():                   # links and junctions too (v0.42.3: a share may be made of them)
                    out.append((e.name, e.path, True, 0.0, 0, 1.0 if link else 0.0))
                    continue
                if link and not e.is_file():
                    continue
                if os.path.splitext(e.name)[1].lower() not in IMAGE_EXT | VIDEO_EXT:
                    continue
                st = e.stat()
                born = getattr(st, "st_birthtime", None) or (st.st_ctime if os.name == "nt" else None)
                out.append((e.name, e.path, False, st.st_mtime, st.st_size, born or st.st_mtime))
            except OSError:
                continue
        out.sort(key=lambda t: t[0].lower())
        self.relisted += 1
        return out

    def build(self, progress=None, stop=None, code_budget: float = None) -> None:
        """One pass. Lists every folder (names, sizes, dates), then works out the photos that are new or changed,
        newest first, writing them to the index file as it goes; `stop()` true ends the pass early (the rest stays
        for the next pass). `progress(folders listed)` is called now and then."""
        with self._build_lock:
            self._build(progress, stop, CODE_BUDGET if code_budget is None else code_budget)

    def _build(self, progress, stop, code_budget: float = CODE_BUDGET) -> None:
        start = time.time()
        found: dict[CaseKey, list[Path]] = {}
        found_rel: list[tuple[str, str]] = []     # (rel, keys) of folders named for a case (v0.53)
        seen: dict[str, tuple] = {}               # rel -> (path, mtime, size, created)
        failed: list[str] = []                    # rel of folders that could not be listed
        listing: dict = {}                       # kept for the call below (the listing is never cached)
        listed = [0]
        self.relisted = 0
        visited = {os.path.normcase(os.path.normpath(self.root))}

        def walk(d: str, rel: str, depth: int):
            entries = self._list(d, listing)
            if entries is None:
                failed.append(rel)
                return                                         # unreadable: skipped, the rest goes on
            listed[0] += 1
            if progress is not None and listed[0] % 50 == 0:
                progress(listed[0])
            for name, path, is_dir, mtime, size, born in entries:
                r = f"{rel}/{name}" if rel else name
                if is_dir:
                    if born and not _first_visit(path, visited):
                        continue                               # a link back to a folder already walked
                    visited.add(os.path.normcase(os.path.normpath(path)))
                    keys = name_keys(name)
                    for k in keys:
                        found.setdefault(k, []).append(Path(path))
                    if keys:
                        found_rel.append((r, _keys_text(keys)))
                    if depth < MAX_WALK_DEPTH:
                        walk(path, r, depth + 1)
                else:
                    seen[r] = (path, mtime, size, born)

        walk(self.root, "", 1)
        self.unreadable = [f for f in failed if f]
        if progress is not None:
            progress(listed[0])
        self.unreachable = "" in failed
        if self.src is not None:
            from . import sources
            sources.note_reach(self.src, not self.unreachable)
        if self.unreachable:                      # v0.66: the folder itself cannot be read (its PC is off):
            with self._data_lock:                 # „nedostupan” – the index stays as it is, nothing is removed
                self.built, self.seconds = time.time(), time.time() - start
            return
        conn = self._connect()
        try:
            rules = conn.execute("SELECT value FROM photo_meta WHERE key = 'rules'").fetchone()
            if (rules[0] if rules else None) != NAME_RULES:   # names read by older rules: every photo again
                with conn:
                    conn.execute("UPDATE photo_file SET mtime = -1")
                    conn.execute("INSERT OR REPLACE INTO photo_meta VALUES ('rules', ?)", (NAME_RULES,))
            known = {r[0]: r[1:] for r in conn.execute("SELECT rel, size, mtime, state, keys FROM photo_file")}
            todo, restore = [], []
            for rel, (path, mtime, size, born) in seen.items():
                old = known.get(rel)
                if old is None or old[0] != size or old[1] != mtime:
                    todo.append(rel)
                elif old[2] == "missing":
                    restore.append(("ok" if old[3] else "none", rel))
            todo.sort(key=lambda r: -seen[r][3])                # newest first: recent cases usable first
            worked = 0
            batch = []
            for rel in todo:
                if stop is not None and stop():
                    break
                path, mtime, size, born = seen[rel]
                keys, note, guess = keys_for(rel, path, mtime)
                capture, capture_src = _capture(path, born)
                batch.append((rel, size, mtime, born, _keys_text(keys), note, int(guess),
                              "ok" if keys else "none", start, capture, capture_src))
                worked += 1
                if len(batch) >= BATCH:
                    self._write(conn, batch)
                    batch = []
            self._write(conn, batch)
            gone = [rel for rel, old in known.items() if rel not in seen and old[2] != "missing"
                    and not any(rel.startswith(f + "/") for f in failed)]
            with conn:
                conn.executemany("UPDATE photo_file SET state = ? WHERE rel = ?", restore)
                conn.executemany("UPDATE photo_file SET state = 'missing' WHERE rel = ?", [(r,) for r in gone])
                if not failed:                           # a folder that could not be listed keeps what was known
                    conn.execute("DELETE FROM photo_folder")
                conn.executemany("INSERT OR REPLACE INTO photo_folder VALUES (?, ?)", found_rel)
                conn.execute("INSERT OR REPLACE INTO photo_meta VALUES ('root', ?)", (self.root,))
                conn.execute("INSERT OR REPLACE INTO photo_meta VALUES ('last_pass', ?)", (str(time.time()),))
            if not self.passive_reader:
                self.assign(conn, stop, code_budget=code_budget)   # v0.63: active case, codes, bursts, sequence
                if code_budget >= CODE_BUDGET:           # a full pass, never while a photo panel waits
                    self.check_organs(conn, stop)
        finally:
            conn.close()
        self._load()
        with self._data_lock:
            if not failed:
                self.folders = found
            self.built = time.time()
            self.seconds, self.dirs = time.time() - start, listed[0]
            self.counts["pending"], self.counts["worked"] = len(todo) - worked, worked

    @staticmethod
    def _write(conn, batch) -> None:
        if batch:
            with conn:
                conn.executemany("INSERT OR REPLACE INTO photo_file (rel, size, mtime, taken, keys, note, guess, "
                                 "state, seen_at, capture, capture_src) VALUES (?,?,?,?,?,?,?,?,?,?,?)", batch)

    def build_in_background(self) -> None:
        """A pass in a thread of its own unless one is running (the photo panel keeps using what is known)."""
        if self._build_lock.locked():
            return
        threading.Thread(target=self.build, daemon=True).start()

    # ------------------------------------------------------------ v0.63: more than the name
    def assign(self, conn=None, stop=None, now: float | None = None, code_budget: float = CODE_BUDGET) -> dict:
        """Reads printed codes in photos not read yet (newest first, CODE_BUDGET s at most), then works out every
        photo taken in the last ASSIGN_DAYS with photo_assign: what it is filed under, what it is offered, why.
        Uses the activity at the Grossing PC and the decisions of people from the department database when
        use_shared_db() was called. Returns {'offset', 'stable', 'anchors', 'codes_read', 'photos'}."""
        from . import photo_assign as PA
        own = conn is None
        conn = conn or self._connect()
        now = time.time() if now is None else now
        try:
            since = now - ASSIGN_DAYS * 86400
            read = self._read_codes(conn, stop, since, code_budget)
            # text on the photo only in a full pass, never while a photo panel waits
            texts = self._read_text(conn, stop, since, TEXT_BUDGET if code_budget >= CODE_BUDGET else 0.0)
            self._sync_third(conn)
            intervals, et_cases, decided = shared_evidence(since - 86400, now)
            decided = _own(decided, self.src)        # v0.66: the decisions about this folder's photos
            rows = conn.execute("SELECT rel, COALESCE(capture, taken), keys, codes, ocr FROM photo_file "
                                "WHERE state != 'missing' AND COALESCE(capture, taken) >= ?", (since,)).fetchall()
            known = known_codes(rows)                    # C57: a code files a photo only when its case exists
            items = []
            for rel, cap, keys, codes, ocr in rows:
                read_ = [PA.keys_parse(c) for c in (codes or "").split(";") if c]
                items.append(PA.Item(rel, cap or 0.0, name=PA.keys_parse(keys),
                                     codes=[k for k in read_ if known is not None and _all_known(k, known)],
                                     unknown=[k for k in read_ if known is not None and not _all_known(k, known)],
                                     ocr=PA.keys_parse(ocr), person=decided.get(rel)))
            rows = [r[:4] for r in rows]
            res, info = PA.assign(items, intervals, et_cases, now, timed=self.main)
            out = []
            for rel, r in res.items():
                filed = PA.keys_text(r.keys) if r.status in (PA.FILED, PA.CONFLICT) else ""
                conflict = ";".join(f"{src}={PA.keys_text(k)}" for src, k in r.conflict)
                out.append((r.status, r.source, filed, PA.keys_text(r.suggest), r.reason, conflict, r.burst, rel))
            inside = {r[0] for r in rows}
            for rel, (action, keys) in decided.items():      # older photos a person decided about
                if rel not in inside:
                    out.append((PA.REJECTED if action == "rejected" else PA.FILED, PA.SRC_PERSON,
                                "" if action == "rejected" else PA.keys_text(keys), "", "", "", 0, rel))
            with conn:
                conn.executemany("UPDATE photo_file SET status = ?, source = ?, filed = ?, suggest = ?, reason = ?, "
                                 "conflict = ?, burst = ? WHERE rel = ?", out)
                for k, v in (("clock_offset", info["offset"]), ("clock_stable", int(info["stable"])),
                             ("clock_anchors", info["anchors"]), ("assigned_at", now)):
                    conn.execute("INSERT OR REPLACE INTO photo_meta VALUES (?, ?)", (k, str(v)))
            info.update(codes_read=read, texts_read=texts, photos=len(items))
            self.assign_info = info
            self._publish_pending(out, {rel: cap for rel, cap, _k, _c in rows}, res, info, now)
            return info
        finally:
            if own:
                conn.close()

    organ_embedder = None                        # tests: a stand-in for organ_check.Embedder (a callable)

    def check_organs(self, conn=None, stop=None, now: float | None = None):
        """Organ check of the photos of the last 45 days that are filed or offered (organ_check.check_index): the
        two columns of the index file and the list for „Predlozi”. Needs the department database; off without the
        classifier, the ONNX file or the Administrator's tick. Never stops a pass: any error leaves it for the next.
        Returns the organ_check.CheckResult, or None."""
        if _SHARED_DB is None:
            return None
        shared = _shared_conn()
        if shared is None:
            return None
        own = conn is None
        conn = conn or self._connect()
        try:
            from . import organ_check as OC, photo_store
            decided = _own(photo_store.decisions(shared), self.src)
            self.organ_info = OC.check_index(conn, shared, _SHARED_DB[0], self.src, self.root, decided, stop, now,
                                             embedder_factory=self.organ_embedder)
            return self.organ_info
        except Exception:
            return None
        finally:
            shared.close()
            if own:
                conn.close()

    def _publish_pending(self, out, taken: dict, res: dict, info: dict, now: float) -> None:
        """v0.63 (Bojan 29 Nov): the photos not filed go to the department database (photo_store.photo_pending),
        so every computer – the Makroskop too – lists them and counts them without an index of its own.
        v0.66: each folder replaces only its own rows; only the main folder sets the camera clock."""
        from . import photo_assign as PA, photo_store
        conn = _shared_conn()
        if conn is None:
            return
        rows = []
        for status, source, filed, suggest, reason, conflict, burst, rel in out:
            if rel in res and status in (PA.SUGGESTED, PA.CONFLICT, PA.NONE):
                rows.append((self.gkey(rel), taken.get(rel) or 0.0, status, source, filed, suggest, reason,
                             conflict, burst))
        try:
            photo_store.publish_pending(conn, rows, src=self.src)
            if self.main:
                photo_store.publish_clock(conn, info, now)
        except Exception:
            pass                                 # an older database or the network: the next pass tries again
        finally:
            conn.close()

    def _read_codes(self, conn, stop, since: float, budget: float) -> int:
        """Codes of photos taken from `since` on; older ones (an archive indexed for the first time) are not read:
        about 2 s a photo would keep the Grossing PC busy for days."""
        from . import photo_assign as PA
        with conn:
            conn.execute("UPDATE photo_file SET codes = '' WHERE codes IS NULL AND COALESCE(capture, taken) < ?",
                         (since,))
        if not PA.decoder_available() or budget <= 0:
            return 0
        rows = conn.execute("SELECT rel FROM photo_file WHERE codes IS NULL AND state != 'missing' "
                            "ORDER BY COALESCE(capture, taken) DESC").fetchall()
        end, done = time.time() + budget, 0
        for (rel,) in rows:
            if time.time() > end or (stop is not None and stop()):
                break
            if os.path.splitext(rel)[1].lower() in VIDEO_EXT:
                codes = ""
            else:
                codes = ";".join(PA.keys_text(k) for k in PA.read_codes(self.path(rel)))
            with conn:
                conn.execute("UPDATE photo_file SET codes = ? WHERE rel = ?", (codes, rel))
            done += 1
        return done

    def _read_text(self, conn, stop, since: float, budget: float) -> int:
        """v0.63: text on photos with no number in the name and no code read (photo_ocr): each piece that may be
        a tag or a label is turned upright, then read by RapidOCR and Tesseract; GLM-OCR follows through the
        queue (_sync_third). Photos older than `since` are not read, as with the codes."""
        from . import photo_ocr
        with conn:
            conn.execute("UPDATE photo_file SET ocr = '' WHERE ocr IS NULL AND COALESCE(capture, taken) < ?",
                         (since,))
        if budget <= 0 or not ocr_ready():
            return 0
        from . import photo_assign as PA
        codes_done = "codes = ''" if PA.decoder_available() else "COALESCE(codes, '') = ''"   # no code reader here
        rows = conn.execute(f"SELECT rel FROM photo_file WHERE ocr IS NULL AND {codes_done} AND COALESCE(keys, '') = ''"
                            " AND state != 'missing' ORDER BY COALESCE(capture, taken) DESC").fetchall()
        end, done = time.time() + budget, 0
        for (rel,) in rows:
            if time.time() > end or (stop is not None and stop()):
                break
            if os.path.splitext(rel)[1].lower() in VIDEO_EXT:
                found = photo_ocr.PhotoText()
            else:
                try:
                    found = photo_ocr.read_photo(self.path(rel))
                except Exception:                    # one bad picture never stops the pass
                    found = photo_ocr.PhotoText()
            with conn:
                conn.execute("UPDATE photo_file SET ocr = ?, ocr_tiles = ? WHERE rel = ?",
                             (photo_ocr.keys_of(found.agreed()), found.dumps(), rel))
            done += 1
        return done

    def _sync_third(self, conn) -> dict:
        """v0.63: GLM-OCR's readings of photo tiles taken in from the shared queue (ocr3, kind photo_tile), then
        every upright tile not read by it yet put in the queue with its angle. Nothing without the department
        database. Returns {'taken', 'queued'}."""
        from . import ocr3, photo_ocr
        out = {"taken": 0, "queued": 0}
        shared = _shared_conn()
        if shared is None:
            return out
        try:
            ocr3.ensure_queue(shared)
            mine = {rel: photo_ocr.PhotoText.loads(t) for rel, t in conn.execute(
                "SELECT rel, ocr_tiles FROM photo_file WHERE ocr_tiles IS NOT NULL AND ocr_tiles != '[]' "
                "AND state != 'missing'")}
            changed, done = set(), []
            for it, queued_at, _read_at, _by, _dev, case_c, code_c, _text, _err in \
                    ocr3.readings_since(shared, "", photo_ocr.KIND):
                key, box = photo_ocr.split(it)
                from .sources import split as _split
                s, rel = _split(key)
                if s != self.src or rel not in mine:
                    continue                          # not a photo of this folder: left for its own index
                for t in mine[rel].tiles:
                    if tuple(t.box) == box and t.q == queued_at:
                        t.c = (case_c, code_c)
                        changed.add(rel)
                        out["taken"] += 1
                done.append(it)
            ocr3.taken(shared, done, photo_ocr.KIND)
            queue = ocr3.queued(shared, photo_ocr.KIND)
            todo = []
            for rel, pt in mine.items():
                agreed = bool(pt.agreed())
                for t in pt.tiles:
                    it = photo_ocr.item(self.gkey(rel), t.box)
                    if t.angle is None or t.c is not None or (t.q and queue.get(it, (None,))[0] == t.q):
                        continue
                    todo.append((it, 2 if agreed else 1, t.angle, rel, t))
            if todo:
                stamp = ocr3._utc()
                ocr3.enqueue(shared, [x[:3] for x in todo], stamp, kind=photo_ocr.KIND)
                for *_x, rel, t in todo:
                    t.q = stamp
                    changed.add(rel)
                out["queued"] = len(todo)
            if changed:
                with conn:
                    conn.executemany("UPDATE photo_file SET ocr = ?, ocr_tiles = ? WHERE rel = ?",
                                     [(photo_ocr.keys_of(mine[r].agreed()), mine[r].dumps(), r) for r in changed])
        except Exception:
            pass                                      # the database is away or older: next time
        finally:
            shared.close()
        return out

    def suggestions(self) -> list[dict]:
        """Photos for the „Predlozi” list: offered a case, or filed with sources that disagree (newest first).
        A decision of a person already taken hides the photo."""
        try:
            conn = self._connect()
            rows = conn.execute("SELECT rel, COALESCE(capture, taken), status, source, filed, suggest, reason, "
                                "conflict, burst FROM photo_file WHERE state != 'missing' AND status IN "
                                "('predlog', 'sukob') ORDER BY COALESCE(capture, taken) DESC, rel").fetchall()
            conn.close()
        except Exception:
            return []
        decided = decisions(self.src)
        out = []
        for rel, cap, status, source, filed, suggest, reason, conflict, burst in rows:
            if rel in decided:
                continue
            out.append({"rel": self.gkey(rel), "path": Path(self.path(rel)), "taken": cap or 0.0,
                        "status": status, "source": source, "filed": filed or "", "suggest": suggest or "",
                        "reason": reason or "", "conflict": conflict or "", "burst": burst or 0})
        return out

    def stats(self) -> dict:
        """Numbers for the 'Indeksiranje' window (from the last pass)."""
        n_folders = sum(len(v) for v in self.folders.values())
        photos = {os.path.normcase(str(p)) for v in self.files.values() for p in v}
        n_bad = sum(self.unmatched.values())
        cases = set(self.folders) | set(self.files)
        known = len(photos)
        return {"built": self.built, "seconds": self.seconds, "dirs": self.dirs, "cases": len(cases),
                "case_folders": n_folders, "loose": known, "photos": known, "year_guess": len(self.year_guess),
                "relisted": self.relisted, "unmatched": n_bad, "indexed": self.counts["indexed"],
                "pending": self.counts["pending"], "missing": self.counts["missing"],
                "worked": self.counts["worked"], "found": known + n_bad,
                "unreadable": list(getattr(self, "unreadable", [])), "unreachable": self.unreachable,
                "src": self.src, "name": self.name, "root": self.root,
                "unmatched_dirs": sorted(self.unmatched.items(), key=lambda kv: -kv[1]),
                "percent": 100.0 * known / (known + n_bad) if known + n_bad else 100.0}

    def lookup(self, key: CaseKey, max_age: float = INDEX_MAX_AGE) -> tuple[list[Path], list[Path]]:
        """(case folders, photo files) for a case. When the index is old a new pass runs first (in the photo
        panel's own thread); only the very first pass after the program starts runs in the background when the
        index file already knows photos, so they are shown at once."""
        if self.passive:
            pass                                 # kept up to date from outside (v0.53)
        elif time.time() - self.built > max_age:
            if self._loaded and not self.built:
                self.build_in_background()
            else:
                self.build(code_budget=LOOKUP_CODE_BUDGET)      # someone waits for the photos of a case
        return list(self.folders.get(key, [])), list(self.files.get(key, []))

    def path(self, rel: str) -> str:
        return os.path.join(self.root, *rel.split("/"))

    def guessed(self, path: str | Path) -> bool:
        return os.path.normcase(str(path)) in self.year_guess

    def note(self, path: str | Path) -> str:
        return self.notes.get(os.path.normcase(str(path)), "")

    def organ_note(self, path: str | Path) -> str:
        """The organ check's warning of a photo ('' = none)."""
        return self.organ.get(os.path.normcase(str(path)), "")


@dataclass
class Photo:
    path: Path
    part: str          # "1", "2" … or "" (not named by the rule)
    seq: int | None
    label: str         # optional word after the number ("presek", "blokovi")
    mtime: float
    video: bool = False
    year_guess: bool = False   # the case number had no year: the year is the photo's (v0.39.2)
    note: str = ""             # 'iz opsega 1234-1237/26' when the name or folder is a range of cases
    size: int = 0              # v0.66: with name and time it tells a copy in a second folder (shown once)
    where: str = ""            # v0.66: name of the source folder, shown when there are several
    organ: str = ""            # organ check: „Ne liči na fotografiju dojke, proveriti …” ('' = none)

    @property
    def taken(self) -> str:
        return datetime.fromtimestamp(self.mtime).strftime("%d.%m.%Y. %H:%M")

    @property
    def caption(self) -> str:
        bits = [f"Deo {self.part}" if self.part else "", f"{self.seq:02d}" if self.seq is not None else "",
                self.label.replace("_", " ")]
        head = " · ".join(b for b in bits if b) or self.path.stem
        extra = [b for b in (self.note, "godina iz datuma" if self.year_guess else "",
                             f"folder {self.where}" if self.where else "") if b]
        return f"{head}\n{self.taken}" + "".join(f"\n{b}" for b in extra)


def parse_file_name(stem: str, key: CaseKey | None) -> tuple[str, int | None, str]:
    """'1234-26_1_02_presek' -> ('1', 2, 'presek'); '1234-26_03' -> ('', 3, ''); other -> ('', None, '')."""
    rest = stem
    if key is not None:
        m = re.match(r"^\s*[A-Za-z]{0,3}[-_ ]?0*" + str(key.number) + r"[-_ ]" + r"(?:20)?" + key.yy + r"(?=[_\- ]|$)",
                     stem, re.I)
        if not m:
            return "", None, ""
        rest = stem[m.end():]
    tokens = [t for t in re.split(r"[_\- ]+", rest) if t]
    nums = []
    while tokens and tokens[0].isdigit() and len(nums) < 2:
        nums.append(tokens.pop(0))
    label = "_".join(tokens)
    if len(nums) == 2:
        return str(int(nums[0])), int(nums[1]), label
    if len(nums) == 1:
        return "", int(nums[0]), label
    return "", None, label


def _part_sort(p: Photo):
    part = int(p.part) if p.part.isdigit() else 10 ** 6
    return (part, p.seq if p.seq is not None else 10 ** 6, p.mtime, p.path.name.lower())


def find_photos(root: str | Path | None, case_number: str, index: "FolderIndex | None" = None
                ) -> tuple[Path | None, list[Photo]]:
    """(first case folder or None, photos sorted by part, number, time). Photos of every folder named for the
    case are shown together (1234-26, C-1234-26, 1234_26 dojka …, anywhere under the root), and so are photos
    whose own name starts with the case number wherever they lie (see FolderIndex).
    Reads only; subfolders one level deep (e.g. a folder per part) are included and their name is used as the
    part when the file has none."""
    if not root or not (case_number or "").strip():
        return None, []
    key = parse_case_number(case_number)
    if key is None:
        return None, []
    folders: list[Path] = []
    for f in candidate_folders(root, case_number):              # the usual place: found without the index
        try:
            if f.is_dir():
                folders.append(f)
                break
        except OSError:
            continue
    index = index or FolderIndex.for_root(root)
    others, loose = index.lookup(key, INDEX_MAX_AGE if folders else INDEX_MISS_AGE)
    seen = {os.path.normcase(str(f)) for f in folders}
    for f in others:
        if os.path.normcase(str(f)) not in seen:
            seen.add(os.path.normcase(str(f)))
            folders.append(f)
    if not folders and not loose:
        return None, []
    folder = folders[0] if folders else loose[0].parent
    photos: list[Photo] = []
    shown: set[str] = set()

    def scan(d: Path, sub_part: str):
        try:
            entries = list(os.scandir(d))
        except OSError:
            return
        for e in sorted(entries, key=lambda e: e.name.lower()):
            if len(photos) >= MAX_FILES:
                return
            try:
                if e.is_dir():
                    if not sub_part and d == folder:
                        m = re.search(r"(\d+)\s*$", e.name)
                        scan(Path(e.path), (m.group(1).lstrip("0") or "0") if m else e.name)
                    continue
                ext = os.path.splitext(e.name)[1].lower()
                if ext not in IMAGE_EXT and ext not in VIDEO_EXT:
                    continue
                stem = os.path.splitext(e.name)[0]
                part, seq, label = parse_file_name(stem, key)
                other = name_keys(stem)
                if other and key not in other:
                    continue                      # named for another case: shown there
                shown.add(os.path.normcase(e.path))
                st = e.stat()
                photos.append(Photo(Path(e.path), part or sub_part, seq, label, st.st_mtime,
                                    video=ext in VIDEO_EXT, note=index.note(e.path), size=st.st_size,
                                    organ=index.organ_note(e.path)))
            except OSError:
                continue

    for f in folders:
        folder = f
        scan(f, "")
    for f in loose:
        if len(photos) >= MAX_FILES:
            break
        if os.path.normcase(str(f)) in shown:
            continue
        try:
            ext = f.suffix.lower()
            part, seq, label = parse_file_name(f.stem, key)
            if not part:                          # deeper in a case folder: the folder below it is the part
                part = _part_from_folder(f, folders)
            shown.add(os.path.normcase(str(f)))
            st = f.stat()
            photos.append(Photo(f, part, seq, label, st.st_mtime, video=ext in VIDEO_EXT,
                                year_guess=index.guessed(f), note=index.note(f), size=st.st_size,
                                organ=index.organ_note(f)))
        except OSError:
            continue
    folder = folders[0] if folders else loose[0].parent
    photos.sort(key=_part_sort)
    return folder, photos


def find_all(case_number: str, folders=None) -> tuple[Path | None, list[Photo], list[str]]:
    """v0.66: photos of a case from every photo folder in the Administrator's lists (sources.py): (first case
    folder or None, photos, names of the folders that could not be reached – „nedostupan”). A photo that is in
    two folders (same name, size and time) is shown once, from the first folder in the list. A folder that
    cannot be reached is skipped at once (its computer is off), so the others still show."""
    from . import sources
    items = sources.current(sources.PHOTOS) if folders is None else list(folders)
    first, out, away, seen = None, [], [], set()
    many = len(items) > 1
    for f in items:
        if not sources.reachable(f):
            away.append(f.name)
            continue
        idx = FolderIndex.for_folder(f)
        try:
            folder, photos = find_photos(f.where, case_number, index=idx)
        except OSError:
            away.append(f.name)
            continue
        if idx.unreachable:
            away.append(f.name)
        if first is None and folder is not None:
            first = folder
        for ph in photos:
            twin = sources.photo_twin(ph.path.name, ph.size, ph.mtime)
            if twin in seen:
                continue                                 # the same photo in an earlier folder
            seen.add(twin)
            if many:
                ph.where = f.name
            out.append(ph)
    out.sort(key=_part_sort)
    return first, out[:MAX_FILES * max(1, len(items))], away


def _part_from_folder(f: Path, folders: list[Path]) -> str:
    for top in folders:
        try:
            rel = f.parent.relative_to(top)
        except ValueError:
            continue
        if rel.parts:
            m = re.search(r"(\d+)\s*$", rel.parts[0])
            return (m.group(1).lstrip("0") or "0") if m else rel.parts[0]
    return ""


def year_folder(root: str | Path) -> Path | None:
    r"""The folder above when `root` is one year's folder of the old layout (\\SERVER\Makroskopija\2026):
    only that year would be indexed. None otherwise."""
    from pathlib import PureWindowsPath
    text = str(root).rstrip("\\/") or str(root)
    p = PureWindowsPath(text) if "\\" in text else Path(text)
    if re.fullmatch(r"(19|20)\d\d", p.name) and p.parent != p:
        return Path(str(p.parent))
    return None


def check_root(root: str | Path) -> str | None:
    """None when the folder can be read, otherwise a message in Serbian."""
    p = Path(root)
    try:
        if not p.is_dir():
            return f"Folder {p} ne postoji ili nije dostupan."
        next(os.scandir(p), None)
    except OSError as e:
        return f"Folder {p} nije moguće pročitati: {e}"
    return None
