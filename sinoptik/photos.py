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

SETTING_KEY = "photo_root"            # shared database (all computers); QSettings key of the same name overrides
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp"}
VIDEO_EXT = {".mp4", ".avi", ".mov", ".mkv", ".wmv"}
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
    """'1234/26', '01234/26', '1234/2026', 'C-1234/26' (prefix ignored) -> CaseKey; anything else -> None."""
    m = _CASE_RE.match(text or "")
    if not m:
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
_FOLDER_RE = re.compile(r"^\s*[A-Za-z]{0,3}\s*[-_ ]?\s*0*(\d{1,6})\s*[-_. /]\s*(20\d{2}|\d{2})(?!\d)")
INDEX_DEPTH = 5                       # case folders up to 4 levels below the root; photos one level deeper
# a folder of one case with a range of its photos: 1234-0001-26, C-1234-0040_26 (on paper 1234-0001/26) –
# the first number is the case; its photos need no case number in their names
_RANGE_RE = re.compile(r"^\s*[A-Za-z]{0,3}\s*[-_ ]?\s*0*(\d{1,6})\s*-\s*0*(\d{1,6})\s*[-_. /]\s*(20\d{2}|\d{2})(?!\d)")
INDEX_MAX_AGE = 600                   # seconds; a case with no folder at all re-reads sooner (new folders)
INDEX_MISS_AGE = 60


def parse_range_name(name: str) -> tuple[int, int, int] | None:
    """'1234-0001-26' -> (1234, 1, 2026): case 1234/26, photos from no. 1 on; None for anything else."""
    m = _RANGE_RE.match(name or "")
    if not m:
        return None
    lo, hi, year = int(m.group(1)), int(m.group(2)), m.group(3)
    y = int(year) + (2000 if len(year) == 2 else 0)
    if lo == 0 or y > datetime.now().year + 1:
        return None
    return lo, hi, y


def parse_folder_name(name: str) -> CaseKey | None:
    """Case number from a folder name in any of its usual spellings; None for anything else (years, parts…)."""
    m = _FOLDER_RE.match(name or "")
    if not m:
        return None
    num, year = int(m.group(1)), m.group(2)
    if num == 0:
        return None
    if 1990 <= num <= 2100 and len(year) == 2 and int(year) <= 12:
        return None                                    # a date folder (2026-11, 2026_11_25), not a case
    y = int(year) + (2000 if len(year) == 2 else 0)
    if y > datetime.now().year + 1:
        return None
    return CaseKey(num, y)


class FolderIndex:
    """Case number -> every folder under the photo root whose name is a spelling of it, and every photo whose
    file name starts with it but that lies in some other folder (a day folder, a folder per station …).
    Built in the background from directory listings only (no file is opened), kept in memory on this
    computer and refreshed now and then; one per root. Case folders themselves are not listed here."""

    _lock = threading.Lock()
    _by_root: dict[str, "FolderIndex"] = {}

    def __init__(self, root: str | Path):
        self.root = str(root)
        self.folders: dict[CaseKey, list[Path]] = {}
        self.files: dict[CaseKey, list[Path]] = {}
        self.built = 0.0
        self.seconds = 0.0                       # how long the last pass took
        self.dirs = 0                            # folders listed in the last pass
        self.unmatched: dict[str, int] = {}      # folder -> photos in it that belong to no case

    @classmethod
    def for_root(cls, root: str | Path) -> "FolderIndex":
        with cls._lock:
            idx = cls._by_root.get(str(root))
            if idx is None:
                idx = cls._by_root[str(root)] = cls(root)
            return idx

    def build(self) -> None:
        found: dict[CaseKey, list[Path]] = {}
        files: dict[CaseKey, list[Path]] = {}
        unmatched: dict[str, int] = {}
        listed = [0]
        start = time.time()

        def walk(d: str, depth: int):
            try:
                with os.scandir(d) as it:
                    entries = list(it)
            except OSError:
                return
            listed[0] += 1
            for e in sorted(entries, key=lambda e: e.name.lower()):
                try:
                    is_dir = e.is_dir()
                except OSError:
                    continue
                if not is_dir:
                    stem, ext = os.path.splitext(e.name)
                    if ext.lower() in IMAGE_EXT or ext.lower() in VIDEO_EXT:
                        k = parse_folder_name(stem)
                        if k is not None:
                            files.setdefault(k, []).append(Path(e.path))
                        else:
                            unmatched[d] = unmatched.get(d, 0) + 1
                    continue
                r = parse_range_name(e.name)
                if r is not None:                                       # one case, a range of its photos
                    found.setdefault(CaseKey(r[0], r[2]), []).append(Path(e.path))
                    continue
                k = parse_folder_name(e.name)
                if k is not None:
                    found.setdefault(k, []).append(Path(e.path))      # a case folder: not searched further
                elif depth < INDEX_DEPTH:
                    walk(e.path, depth + 1)

        walk(self.root, 1)
        with self._lock:
            self.folders, self.files, self.built = found, files, time.time()
            self.seconds, self.dirs, self.unmatched = time.time() - start, listed[0], unmatched

    def stats(self) -> dict:
        """Numbers for the 'Indeksiranje' window (from the last pass)."""
        n_folders = sum(len(v) for v in self.folders.values())
        n_loose = sum(len(v) for v in self.files.values())
        n_bad = sum(self.unmatched.values())
        cases = set(self.folders) | set(self.files)
        known = n_folders + n_loose
        return {"built": self.built, "seconds": self.seconds, "dirs": self.dirs, "cases": len(cases),
                "case_folders": n_folders, "loose": n_loose, "unmatched": n_bad,
                "unmatched_dirs": sorted(self.unmatched.items(), key=lambda kv: -kv[1]),
                "percent": 100.0 * known / (known + n_bad) if known + n_bad else 100.0}

    def lookup(self, key: CaseKey, max_age: float = INDEX_MAX_AGE) -> tuple[list[Path], list[Path]]:
        """(case folders, loose photo files) for a case."""
        if time.time() - self.built > max_age:
            self.build()
        return list(self.folders.get(key, [])), list(self.files.get(key, []))


@dataclass
class Photo:
    path: Path
    part: str          # "1", "2" … or "" (not named by the rule)
    seq: int | None
    label: str         # optional word after the number ("presek", "blokovi")
    mtime: float
    video: bool = False

    @property
    def taken(self) -> str:
        return datetime.fromtimestamp(self.mtime).strftime("%d.%m.%Y. %H:%M")

    @property
    def caption(self) -> str:
        bits = [f"Deo {self.part}" if self.part else "", f"{self.seq:02d}" if self.seq is not None else "",
                self.label.replace("_", " ")]
        head = " · ".join(b for b in bits if b) or self.path.stem
        return f"{head}\n{self.taken}"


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


def find_photos(root: str | Path | None, case_number: str) -> tuple[Path | None, list[Photo]]:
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
    index = FolderIndex.for_root(root)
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
                photos.append(Photo(Path(e.path), part or sub_part, seq, label, e.stat().st_mtime,
                                    video=ext in VIDEO_EXT))
            except OSError:
                continue

    for f in folders:
        folder = f
        scan(f, "")
    for f in loose:
        if len(photos) >= MAX_FILES:
            break
        try:
            ext = f.suffix.lower()
            part, seq, label = parse_file_name(f.stem, key)
            photos.append(Photo(f, part, seq, label, f.stat().st_mtime, video=ext in VIDEO_EXT))
        except OSError:
            continue
    folder = folders[0] if folders else loose[0].parent
    photos.sort(key=_part_sort)
    return folder, photos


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
