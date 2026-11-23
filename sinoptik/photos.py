"""Grossing (makroskopija) photos on the department share (v0.30).

The grossing station saves photos to a shared folder, one folder per case, grouped by year:

    \\\\SERVER\\Makroskopija\\2026\\C-1234-26\\C-1234-26_1_01.jpg
                                         C-1234-26_1_02_presek.jpg
                                         C-1234-26_2_01.jpg

* folder = case number with "/" replaced by "-" (C-1234/26 -> C-1234-26); year folder from the /26 suffix
* file   = <case>_<part>_<nn>[_word].jpg; the part (1, 2, …) may be left out: <case>_<nn>.jpg
* only the case number is used – no patient ID in folder or file names

Sinoptik only reads: it never creates, copies, renames or deletes anything on the share. Files that do not
follow the naming rule are still shown (without a part), so a photo saved under the camera's own name is not lost.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

SETTING_KEY = "photo_root"            # stored in the shared database: same folder on every computer
DEFAULT_PREFIX = "C"
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp"}
VIDEO_EXT = {".mp4", ".avi", ".mov", ".mkv", ".wmv"}
MAX_FILES = 300                       # a case folder with more is shown truncated (protects a slow share)

_CASE_RE = re.compile(r"^\s*([A-Za-z]{1,3})?\s*[-_ ]?\s*0*(\d{1,6})\s*[/\-_. ]\s*(\d{4}|\d{2})\s*$")


@dataclass(frozen=True)
class CaseKey:
    prefix: str        # "C" (upper case) or "" when the number was typed without one
    number: int
    year: int          # four digits

    @property
    def yy(self) -> str:
        return f"{self.year % 100:02d}"

    def name(self, prefix: str | None = None) -> str:
        p = self.prefix if prefix is None else prefix
        return f"{p}-{self.number}-{self.yy}" if p else f"{self.number}-{self.yy}"


def parse_case_number(text: str) -> CaseKey | None:
    """'C-1234/26', 'c 01234/26', 'C1234/2026', '1234/26' -> CaseKey; anything else -> None."""
    m = _CASE_RE.match(text or "")
    if not m:
        return None
    prefix, num, year = (m.group(1) or "").upper(), int(m.group(2)), m.group(3)
    y = int(year)
    if len(year) == 2:
        y += 2000
    return CaseKey(prefix, num, y)


def folder_name(case_number: str) -> str | None:
    """Folder name for a case number as the grossing station should save it (C-1234/26 -> C-1234-26)."""
    k = parse_case_number(case_number)
    return k.name() if k else None


def candidate_folders(root: str | Path, case_number: str, default_prefix: str = DEFAULT_PREFIX) -> list[Path]:
    """Folders checked for a case, in order. Only exact paths are tried – the year folder (≈12 000 cases)
    is never listed, so opening a case stays fast over the network."""
    k = parse_case_number(case_number)
    if k is None:
        return []
    prefixes = [k.prefix] if k.prefix else [default_prefix, ""]
    names: list[str] = []
    for p in prefixes:
        for n in (k.name(p), (f"{p}{k.number}-{k.yy}" if p else None)):
            if n and n not in names:
                names.append(n)
    root = Path(root)
    out = []
    for parent in (root / str(k.year), root):
        out += [parent / n for n in names]
    return out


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
    """'C-1234-26_1_02_presek' -> ('1', 2, 'presek'); 'C-1234-26_03' -> ('', 3, ''); other -> ('', None, '')."""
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
    """(case folder or None, photos sorted by part, number, time). Reads only; subfolders one level deep
    (e.g. a folder per part) are included and their name is used as the part when the file has none."""
    if not root or not (case_number or "").strip():
        return None, []
    key = parse_case_number(case_number)
    for folder in candidate_folders(root, case_number):
        try:
            if folder.is_dir():
                break
        except OSError:
            continue
    else:
        return None, []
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

    scan(folder, "")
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
