"""Scanned slides (3DHISTECH .mrxs) of the open case, read from the department share (v0.31).

The scanner saves slides to a shared folder, one folder per case grouped by year – the same rule as the
grossing photos (photos.py):

    \\\\SERVER\\Preparati\\2026\\1234-26\\1234-26_A1_HE.mrxs
                                   1234-26_A1_HE\\Slidedat.ini, Index.dat, Data0000.dat …
                                   1234-26_B2_HE.mrxs

* folder = case number with "/" replaced by "-" (C-1234/26 -> 1234-26); the year folder may be left out
* file   = <case>_<anything>.mrxs; the part after the case number ("A1_HE") is shown under the thumbnail.
  A slide whose name has no case number is still shown under its own name.
* only the case number is used – no patient ID in folder or file names

A .mrxs slide is a small .mrxs file plus a folder of the same name with Slidedat.ini, Index.dat and the large
Data*.dat files. To show a thumbnail Sinoptik reads only Slidedat.ini, a few bytes of Index.dat and one small
JPEG (label and/or macro image) from a Data file – never the slide itself, so a slow share is not a problem.
The reader follows the format as read by OpenSlide (src/openslide-vendor-mirax.c). Nothing is ever written to
the share.
"""
from __future__ import annotations

import configparser
import hashlib
import os
import re
import struct
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .photos import candidate_folders, parse_case_number

SETTING_KEY = "slide_root"            # shared database (all computers); QSettings key of the same name overrides
VIEWER_KEY = "slideviewer_path"       # QSettings only (this computer); empty = find SlideViewer by itself
SLIDE_EXT = {".mrxs"}
MAX_FILES = 200

# associated images in Slidedat.ini ([HIERARCHICAL] NONHIER_x_NAME = "Scan data layer")
LABEL, MACRO, PREVIEW = "label", "macro", "preview"
_LAYER_VALUES = {MACRO: ("ScanDataLayer_SlideThumbnail", "THUMBNAIL_IMAGE_TYPE"),
                 LABEL: ("ScanDataLayer_SlideBarcode", "BARCODE_IMAGE_TYPE"),
                 PREVIEW: ("ScanDataLayer_SlidePreview", "PREVIEW_IMAGE_TYPE")}
_INDEX_VERSION = b"01.02"
_SLIDEDAT_MAX = 1 << 20
_IMAGE_MAX = 32 << 20                 # an associated JPEG is ~50–500 KB; anything huge is a broken index


class SlideFormatError(Exception):
    pass


@dataclass
class Slide:
    path: Path         # the .mrxs file
    label: str         # name without the case number ("A1 HE"), or the whole name
    mtime: float
    size: int = 0      # bytes of the .mrxs file (the data folder is not summed: too slow on a share)

    @property
    def data_dir(self) -> Path:
        return self.path.with_suffix("")

    @property
    def scanned(self) -> str:
        return datetime.fromtimestamp(self.mtime).strftime("%d.%m.%Y. %H:%M")

    @property
    def caption(self) -> str:
        return f"{self.label}\n{self.scanned}"


def slide_label(stem: str, case_number: str) -> str:
    """'1234-26_A1_HE' -> 'A1 HE'; '1234-26' -> '1234-26'; 'Slide 7' -> 'Slide 7'."""
    key = parse_case_number(case_number)
    rest = stem
    if key is not None:
        m = re.match(r"^\s*[A-Za-z]{0,3}[-_ ]?0*" + str(key.number) + r"[-_ ](?:20)?" + key.yy + r"(?=[_\- .]|$)",
                     stem, re.I)
        if m:
            rest = stem[m.end():]
    rest = " ".join(t for t in re.split(r"[_ ]+", rest.strip("_- .")) if t)
    return rest or stem


def _natural(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def find_slides(root: str | Path | None, case_number: str) -> tuple[Path | None, list[Slide]]:
    """(case folder or None, slides sorted by name). Reads only. Subfolders one level deep (e.g. one per part
    or per staining) are included; the .mrxs data folders themselves are skipped."""
    if not root or not (case_number or "").strip():
        return None, []
    for folder in candidate_folders(root, case_number):
        try:
            if folder.is_dir():
                break
        except OSError:
            continue
    else:
        return None, []
    slides: list[Slide] = []

    def scan(d: Path, prefix: str):
        try:
            entries = sorted(os.scandir(d), key=lambda e: _natural(e.name))
        except OSError:
            return
        stems = {os.path.splitext(e.name)[0].lower() for e in entries
                 if os.path.splitext(e.name)[1].lower() in SLIDE_EXT}
        for e in entries:
            if len(slides) >= MAX_FILES:
                return
            try:
                if e.is_dir():
                    if d == folder and e.name.lower() not in stems:
                        scan(Path(e.path), e.name)
                    continue
                if os.path.splitext(e.name)[1].lower() not in SLIDE_EXT:
                    continue
                st = e.stat()
                label = slide_label(os.path.splitext(e.name)[0], case_number)
                if prefix and not label.lower().startswith(prefix.lower()):
                    label = f"{prefix} · {label}"
                slides.append(Slide(Path(e.path), label, st.st_mtime, st.st_size))
            except OSError:
                continue

    scan(folder, "")
    return folder, slides


# ---------------------------------------------------------------- reading the label / macro image of a .mrxs

def _read_slidedat(data_dir: Path) -> configparser.ConfigParser:
    p = data_dir / "Slidedat.ini"
    with open(p, "rb") as f:
        raw = f.read(_SLIDEDAT_MAX + 1)
    if len(raw) > _SLIDEDAT_MAX:
        raise SlideFormatError("Slidedat.ini je prevelik")
    text = None
    for enc in ("utf-8-sig", "cp1250", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    cp = configparser.ConfigParser(interpolation=None, strict=False, delimiters=("=",),
                                   comment_prefixes=(";", "#"), inline_comment_prefixes=None)
    cp.optionxform = str                  # keys are case sensitive
    try:
        cp.read_string(text)
    except configparser.Error as e:
        raise SlideFormatError(f"Slidedat.ini nije ispravan: {e}") from e
    return cp


def _value(cp, section, key) -> str:
    try:
        return cp[section][key].strip().strip('"')
    except KeyError:
        raise SlideFormatError(f"U Slidedat.ini nema [{section}] {key}") from None


def _nonhier_record(cp, which: str) -> int | None:
    """Index of the associated image among all non-hierarchical records, or None if the slide has none."""
    target_value, format_key = _LAYER_VALUES[which]
    count = int(_value(cp, "HIERARCHICAL", "NONHIER_COUNT"))
    offset = 0
    for i in range(count):
        name = _value(cp, "HIERARCHICAL", f"NONHIER_{i}_NAME")
        n = int(_value(cp, "HIERARCHICAL", f"NONHIER_{i}_COUNT"))
        if name == "Scan data layer":
            for j in range(n):
                if cp["HIERARCHICAL"].get(f"NONHIER_{i}_VAL_{j}", "").strip() == target_value:
                    section = _value(cp, "HIERARCHICAL", f"NONHIER_{i}_VAL_{j}_SECTION")
                    fmt = cp[section].get(format_key, "JPEG") if section in cp else "JPEG"
                    if "JPEG" not in fmt.upper():
                        return None           # only JPEG has ever been seen; anything else is not shown
                    return offset + j
            return None
        offset += n
    return None


def _i32(f) -> int:
    b = f.read(4)
    if len(b) != 4:
        raise SlideFormatError("Index.dat je kraći nego što treba")
    return struct.unpack("<i", b)[0]


def read_associated(mrxs: str | Path, which: str = LABEL) -> bytes | None:
    """JPEG bytes of the label, macro or preview image of a .mrxs slide; None if the slide has no such image.
    Raises OSError (share not reachable) or SlideFormatError (incomplete scan, unknown format)."""
    data_dir = Path(mrxs).with_suffix("")
    cp = _read_slidedat(data_dir)
    record = _nonhier_record(cp, which)
    if record is None:
        return None
    slide_id = _value(cp, "GENERAL", "SLIDE_ID").encode("utf-8")
    index_name = _value(cp, "HIERARCHICAL", "INDEXFILE")
    files = [_value(cp, "DATAFILE", f"FILE_{i}") for i in range(int(_value(cp, "DATAFILE", "FILE_COUNT")))]
    with open(data_dir / index_name, "rb") as f:
        if f.read(len(_INDEX_VERSION)) != _INDEX_VERSION:
            raise SlideFormatError("Index.dat nije očekivane verzije")
        if f.read(len(slide_id)) != slide_id:
            raise SlideFormatError("Index.dat ne pripada ovom preparatu")
        nonhier_root = len(_INDEX_VERSION) + len(slide_id) + 4
        f.seek(nonhier_root)
        f.seek(_i32(f) + 4 * record)
        f.seek(_i32(f))
        if _i32(f) != 0:
            raise SlideFormatError("Index.dat: neočekivan početak stranice")
        f.seek(_i32(f))
        if _i32(f) < 1:
            raise SlideFormatError("Index.dat: prazna stranica")
        _i32(f)                                   # next page pointer (sometimes nonzero)
        if _i32(f) != 0 or _i32(f) != 0:
            raise SlideFormatError("Index.dat: neočekivan zapis")
        position, size, fileno = _i32(f), _i32(f), _i32(f)
    if not 0 <= fileno < len(files) or position < 0 or not 0 < size <= _IMAGE_MAX:
        raise SlideFormatError("Index.dat: neispravan zapis slike")
    with open(data_dir / files[fileno], "rb") as d:
        d.seek(position)
        data = d.read(size)
    if len(data) != size or not data.startswith(b"\xff\xd8"):
        raise SlideFormatError("Slika u preparatu nije JPEG")
    return data


def cache_key(slide: Slide) -> str:
    """Changes when the slide is rescanned (the .mrxs file or Slidedat.ini is rewritten)."""
    try:
        ini = (slide.data_dir / "Slidedat.ini").stat()
        extra = f"{ini.st_mtime_ns}:{ini.st_size}"
    except OSError:
        extra = ""
    s = f"{str(slide.path).lower()}|{int(slide.mtime * 1e6)}|{slide.size}|{extra}"
    return hashlib.sha1(s.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 3DHISTECH SlideViewer

def find_slideviewer(configured: str | None = None, env: dict | None = None) -> Path | None:
    """The configured program if it exists, otherwise SlideViewer (or the older CaseViewer / Pannoramic
    Viewer) from Program Files. None when nothing is found – then Windows opens the file with whatever
    program is set for .mrxs."""
    if configured:
        p = Path(configured)
        return p if p.is_file() else None
    env = os.environ if env is None else env
    bases = [env.get(k) for k in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)")]
    found: list[Path] = []
    for base in dict.fromkeys(b for b in bases if b):
        root = Path(base) / "3DHISTECH"
        try:
            dirs = sorted((d for d in root.iterdir() if d.is_dir()), key=lambda d: _natural(d.name), reverse=True)
        except OSError:
            continue
        for exe in ("SlideViewer.exe", "CaseViewer.exe", "PannoramicViewer.exe"):
            for d in dirs:
                if (d / exe).is_file():
                    found.append(d / exe)
            if found:
                return found[0]
    return None


def check_root(root: str | Path) -> str | None:
    from .photos import check_root as _check
    return _check(root)
