"""Scanned slides (3DHISTECH Pannoramic, DICOM) of the open case (v0.31).

The scanner keeps every slide in one big folder, one subfolder per slide, named only by scan time and slot:

    \\\\SKENER\\DICOM\\Root directory\\slide-2026-11-04T07-06-34-R1-S1\\1_Map, 2, 3, 4_0 … 13_0
                                    slide-2026-11-04T07-06-34-R1-S1.xml

Inside: DICOM files without an extension – "2" is the LABEL image, "3" the OVERVIEW, "1_Map" the scan map,
"4_0" … the image pyramid (large). Nothing on disk says which case a slide belongs to: the case number is only
printed on the glass label ("10741/26" above, cassette "000001" below). So Sinoptik reads the label image
(about 400 KB, never the slide itself), recognises the printed number (ocr.py) and keeps the result in the
shared database (table slide_index). A slide that cannot be read goes to the list of unassigned slides, where
it is assigned by hand; a manual assignment always wins over OCR.

Nothing is ever written to the scanner folder.
"""
from __future__ import annotations

import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .photos import CaseKey, parse_case_number

SETTING_KEY = "slide_root"            # shared database (all computers); QSettings key of the same name overrides
VIEWER_KEY = "slideviewer_path"       # QSettings only (this computer); empty = find SlideViewer by itself
_LABEL_FILES = ("2", "3", "1_Map")    # tried first; the image type in the header decides, not the name
_SMALL = 8 << 20                      # label/overview files are < 3 MB; pyramid files (4_0 …) are skipped
_NAME_RE = re.compile(r"^slide-(\d{4})-(\d{2})-(\d{2})T(\d{2})-(\d{2})-(\d{2})(?:-R(\d+))?(?:-S(\d+))?", re.I)

SCHEMA = """
CREATE TABLE IF NOT EXISTS slide_index (
    folder      TEXT PRIMARY KEY,         -- slide folder name (unique on the scanner)
    scanned     TEXT,                     -- ISO time from the name
    case_number TEXT,                     -- normalised '10741/26', NULL = not known
    cassette    INTEGER,
    source      TEXT NOT NULL,            -- ocr | manual | none
    ocr_text    TEXT,
    updated_at  TEXT NOT NULL,
    updated_by  TEXT
);
CREATE INDEX IF NOT EXISTS idx_slide_case ON slide_index(case_number);
"""


class SlideFormatError(Exception):
    pass


# ---------------------------------------------------------------- folder names

def scan_time(name: str) -> datetime | None:
    m = _NAME_RE.match(name)
    if not m:
        return None
    try:
        return datetime(*(int(g) for g in m.groups()[:6]))
    except ValueError:
        return None


def slot(name: str) -> str:
    """'slide-…-R1-S12' -> 'R1-S12' (rack and position in the scanner)."""
    m = _NAME_RE.match(name)
    if m and m.group(7):
        return f"R{m.group(7)}-S{m.group(8)}" if m.group(8) else f"R{m.group(7)}"
    return ""


def list_slide_folders(root: str | Path) -> list[Path]:
    """All slide folders in the scanner folder, oldest first. Only names are read (one directory listing)."""
    out = []
    with os.scandir(root) as it:
        for e in it:
            try:
                if e.is_dir() and e.name.lower().startswith("slide-"):
                    out.append(Path(e.path))
            except OSError:
                continue
    out.sort(key=lambda p: (scan_time(p.name) or datetime.min, p.name))
    return out


# ---------------------------------------------------------------- DICOM label / overview

def _dicom_image(path: Path, kind: str) -> bytes | None:
    """JPEG bytes of the first frame if the DICOM file's ImageType contains `kind`, else None."""
    import pydicom
    from pydicom.encaps import generate_frames
    try:
        ds = pydicom.dcmread(str(path), stop_before_pixels=True)
    except Exception:                       # not DICOM (or truncated): just not this file
        return None
    if kind not in [str(t).upper() for t in (ds.get("ImageType") or [])]:
        return None
    ds = pydicom.dcmread(str(path))
    syntax = ds.file_meta.get("TransferSyntaxUID")
    if syntax is None or not syntax.is_compressed:
        raise SlideFormatError("Slika nije JPEG (nekomprimovan DICOM nije podržan)")
    frame = next(generate_frames(ds.PixelData, number_of_frames=int(ds.get("NumberOfFrames", 1) or 1)))
    if not frame.startswith(b"\xff\xd8"):
        raise SlideFormatError("Slika u preparatu nije JPEG")
    return bytes(frame)


def read_image(slide_dir: str | Path, kind: str = "LABEL") -> bytes | None:
    """LABEL or OVERVIEW image of a slide folder as JPEG bytes; None if the folder has none.
    Reads the known small files first, then any other small file – never the pyramid."""
    d = Path(slide_dir)
    tried = set()
    for name in _LABEL_FILES:
        p = d / name
        tried.add(name)
        try:
            if p.is_file() and p.stat().st_size < _SMALL:
                img = _dicom_image(p, kind)
                if img:
                    return img
        except OSError:
            continue
    try:
        others = sorted(e for e in os.scandir(d) if e.is_file() and e.name not in tried and "_" not in e.name)
    except OSError:
        return None
    for e in others:
        try:
            if e.stat().st_size < _SMALL:
                img = _dicom_image(Path(e.path), kind)
                if img:
                    return img
        except OSError:
            continue
    return None


# ---------------------------------------------------------------- reading the printed number

_CASE_IN_TEXT = re.compile(r"(?<!\d)(\d{1,6})/(\d{2})(?!\d)")
_CASSETTE_IN_TEXT = re.compile(r"(?<!\d)(\d{4,6})(?!\d)")


def parse_label_text(lines: list[str]) -> tuple[str | None, int | None]:
    """OCR lines of a label -> ('10741/26', 1). The case number must be read with its '/' – a number read
    without it (handwriting, smudge) is not guessed at; the slide then waits to be assigned by hand.
    The cassette is the 4–6 digit number below the case number (000001)."""
    case = cassette = None
    for line in lines:
        t = re.sub(r"\s*/\s*", "/", line)
        if case is None:
            m = _CASE_IN_TEXT.search(t)
            if m:
                case = f"{int(m.group(1))}/{m.group(2)}"
                rest = t[m.end():]
                m2 = _CASSETTE_IN_TEXT.search(rest)
                if m2:
                    cassette = int(m2.group(1))
            continue
        if cassette is None:
            m = _CASSETTE_IN_TEXT.search(t)
            if m:
                cassette = int(m.group(1))
    return case, cassette


def normalise_case(text: str) -> str | None:
    k = parse_case_number(text)
    return f"{k.number}/{k.yy}" if k else None


# ---------------------------------------------------------------- index in the shared database

@dataclass
class Slide:
    folder: str
    path: Path | None          # None when the scanner folder is not set
    scanned: datetime | None
    case_number: str | None
    cassette: int | None
    source: str

    @property
    def caption(self) -> str:
        bits = []
        if self.cassette is not None:
            bits.append(f"Kaseta {self.cassette}")
        bits.append(slot(self.folder) or self.folder)
        when = self.scanned.strftime("%d.%m.%Y. %H:%M") if self.scanned else ""
        return " · ".join(bits) + (f"\n{when}" if when else "")


class SlideIndex:
    """slide folder -> case number, kept in the shared database so every PC reads each label only once.
    The table is created on first use; older Sinoptik versions simply ignore it."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        conn.executescript(SCHEMA)

    def known(self) -> set[str]:
        return {r[0] for r in self.conn.execute("SELECT folder FROM slide_index")}

    def record_ocr(self, folder: str, case_number: str | None, cassette: int | None, text: str) -> None:
        st = scan_time(folder)
        with self.conn:
            self.conn.execute(
                "INSERT INTO slide_index (folder, scanned, case_number, cassette, source, ocr_text, updated_at) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(folder) DO UPDATE SET case_number=excluded.case_number, "
                "cassette=excluded.cassette, source=excluded.source, ocr_text=excluded.ocr_text, "
                "updated_at=excluded.updated_at WHERE slide_index.source != 'manual'",
                (folder, st.isoformat() if st else None, case_number, cassette,
                 "ocr" if case_number else "none", text, datetime.now().isoformat(timespec="seconds")))

    def assign(self, folder: str, case_number: str | None, cassette: int | None, user: str | None = None) -> None:
        """Manual assignment (or None to mark 'not a case slide' cleared); always wins over OCR."""
        st = scan_time(folder)
        case = normalise_case(case_number) if case_number else None
        if case_number and case is None:
            raise ValueError(f"Broj slučaja „{case_number}” nije u obliku 1234/26.")
        with self.conn:
            self.conn.execute(
                "INSERT INTO slide_index (folder, scanned, case_number, cassette, source, updated_at, updated_by) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(folder) DO UPDATE SET case_number=excluded.case_number, "
                "cassette=excluded.cassette, source='manual', updated_at=excluded.updated_at, "
                "updated_by=excluded.updated_by",
                (folder, st.isoformat() if st else None, case, cassette, "manual",
                 datetime.now().isoformat(timespec="seconds"), user))

    def _rows(self, where: str, args=()) -> list[Slide]:
        rows = self.conn.execute(
            f"SELECT folder, scanned, case_number, cassette, source FROM slide_index WHERE {where} "
            "ORDER BY cassette IS NULL, cassette, scanned, folder", args).fetchall()
        return [Slide(r[0], None, datetime.fromisoformat(r[1]) if r[1] else None, r[2], r[3], r[4]) for r in rows]

    def for_case(self, case_number: str) -> list[Slide]:
        case = normalise_case(case_number)
        return self._rows("case_number = ?", (case,)) if case else []

    def unassigned(self, limit: int = 500) -> list[Slide]:
        return self._rows("case_number IS NULL")[-limit:]


def attach_paths(slides: list[Slide], root: str | Path | None) -> list[Slide]:
    for s in slides:
        s.path = Path(root) / s.folder if root else None
    return slides


def index_new(index: SlideIndex, root: str | Path, ocr, limit: int | None = None, stop=None) -> int:
    """Reads the labels of slides not yet in the index (newest first) and records the recognised number.
    `ocr(jpeg_bytes) -> list[str]` returns text lines. Returns how many slides were added."""
    known = index.known()
    todo = [p for p in reversed(list_slide_folders(root)) if p.name not in known]
    n = 0
    for p in todo[:limit] if limit else todo:
        if stop is not None and stop():
            break
        try:
            label = read_image(p, "LABEL")
        except (OSError, SlideFormatError):
            label = None
        lines = []
        if label and ocr is not None:
            try:
                lines = list(ocr(label))
            except Exception:
                lines = []
        case, cassette = parse_label_text(lines)
        index.record_ocr(p.name, case, cassette, "\n".join(lines))
        n += 1
    return n


# ---------------------------------------------------------------- 3DHISTECH SlideViewer

def find_slideviewer(configured: str | None = None, env: dict | None = None) -> Path | None:
    """The configured program if it exists, otherwise SlideViewer (or CaseViewer) from Program Files."""
    if configured:
        p = Path(configured)
        return p if p.is_file() else None
    env = os.environ if env is None else env
    bases = [env.get(k) for k in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)")]
    for base in dict.fromkeys(b for b in bases if b):
        root = Path(base) / "3DHISTECH"
        try:
            dirs = sorted((d for d in root.iterdir() if d.is_dir()), key=lambda d: d.name.lower(), reverse=True)
        except OSError:
            continue
        for exe in ("SlideViewer.exe", "CaseViewer.exe"):
            for d in dirs:
                if (d / exe).is_file():
                    return d / exe
    return None


def check_root(root: str | Path) -> str | None:
    from .photos import check_root as _check
    return _check(root)


__all__ = ["CaseKey", "Slide", "SlideIndex", "read_image", "parse_label_text", "index_new", "find_slideviewer"]
