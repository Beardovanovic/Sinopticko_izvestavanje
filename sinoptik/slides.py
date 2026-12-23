"""Scanned slides (3DHISTECH Pannoramic) of the open case (v0.31).

The scanner keeps every slide in one big folder, one subfolder per slide, named only by scan time and slot.
Two formats are read:

    DICOM:  Root directory\\slide-2026-11-04T07-06-34-R1-S1\\1_Map, 2, 3, 4_0 … 13_0  (+ slide-….xml beside it)
            files without an extension – "2" is the LABEL image, "3" the OVERVIEW, "4_0" … the pyramid (large)
    MRXS:   slide-2026-11-04T07-06-34-R1-S1.mrxs + folder slide-…-R1-S1\\Slidedat.ini, Index.dat, Data*.dat
            the label is one small JPEG inside a Data file (mrxs.py)

Nothing on disk says which case a slide belongs to: the case number is only printed on the glass label
("10741/26" above, cassette "000001" below). So Sinoptik reads the label image (well under 1 MB, never the
slide itself), recognises the printed number (ocr.py) and keeps the result in the shared database (table
slide_index). The label image of .mrxs slides comes out upside down; that is recognised from the order of the
two lines and the thumbnail is turned. A slide that cannot be read goes to the list of unassigned slides, where
it is assigned by hand; a manual assignment always wins over OCR.

Nothing is ever written to the scanner folder.
"""
from __future__ import annotations

import os
import re
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import storage
from . import mrxs
from .mrxs import SlideFormatError
from . import casenum
from .casenum import tidy
from .photos import CaseKey, parse_case_number

NOT_ORIENTED_TITLE = "Nalepnica nije orijentisana ili je nečitljiva"     # v0.60: the list for a person
DONE_KEY = "slide_index_done_at"      # shared setting: when the scanner folder was last fully indexed
SETTING_KEY = "slide_root"            # shared database (all computers); QSettings key of the same name overrides
VIEWER_KEY = "slideviewer_path"       # QSettings only (this computer); empty = find SlideViewer by itself
_LABEL_FILES = ("2", "3", "1_Map")    # tried first; the image type in the header decides, not the name
_SMALL = 8 << 20                      # label/overview files are < 3 MB; pyramid files (4_0 …) are skipped
_NAME_RE = re.compile(r"^slide-(\d{4})-(\d{2})-(\d{2})T(\d{2})-(\d{2})-(\d{2})(?:-R(\d+))?(?:-S(\d+))?", re.I)

_SECOND_COLS = (("case_a", "TEXT"), ("code_a", "TEXT"), ("case_b", "TEXT"), ("code_b", "TEXT"),
                ("ocr_text_b", "TEXT"), ("code_unsure", "INTEGER NOT NULL DEFAULT 0"),
                # v0.41, the index file on this computer: the slide's time on the disk and how its reading went
                ("mtime", "REAL"), ("state", "TEXT NOT NULL DEFAULT 'ok'"), ("reason", "TEXT"))
# v0.60: the third reading (GLM-OCR, ocr3.py) and what came of it, only in the index file on the computers
_THIRD_COLS = (("case_c", "TEXT"), ("code_c", "TEXT"), ("ocr_text_c", "TEXT"),
               ("ocr3_state", "TEXT"),          # waiting | done; NULL = no label reading to check (assigned by hand)
               ("ocr3_queued", "TEXT"),         # when it was put in the shared queue (ocr3_queue.queued_at)
               ("ocr3_by", "TEXT"), ("ocr3_at", "TEXT"),
               ("za_proveru", "INTEGER NOT NULL DEFAULT 0"),   # 1 = RapidOCR and Tesseract agreed, GLM-OCR not
               # v0.60: the turn that made the label upright before reading, how it was found (orient.py), and
               # 1 = no turn read like a label ("nalepnica nije orijentisana ili je nečitljiva", for a person)
               ("angle", "INTEGER"), ("orient_how", "TEXT"), ("unoriented", "INTEGER NOT NULL DEFAULT 0"),
               # v0.66: Tesseract's reading of the black-and-white crop, and 1 = it was Tesseract's vote (the
               # original crop missed RapidOCR's number and the black-and-white one read it)
               ("ocr_text_bw", "TEXT"), ("b_bw", "INTEGER NOT NULL DEFAULT 0"))
# v0.76: every engine also reads the black-and-white picture (six readings). six = 1: the label was read so and is
# decided by consensus(); its RapidOCR and Tesseract black-and-white readings ('' text = read, nothing found) and
# GLM-OCR's (NULL text = not read yet). Tesseract's black-and-white text stays in ocr_text_bw.
_SIX_COLS = (("six", "INTEGER NOT NULL DEFAULT 0"), ("case_a_bw", "TEXT"), ("code_a_bw", "TEXT"),
             ("ocr_text_a_bw", "TEXT"), ("case_b_bw", "TEXT"), ("code_b_bw", "TEXT"), ("case_c_bw", "TEXT"),
             ("code_c_bw", "TEXT"), ("ocr_text_c_bw", "TEXT"))
_COLS = ("folder, scanned, case_number, code, source, rotated, case_a, code_a, case_b, code_b, code_unsure, "
         "case_c, code_c, za_proveru, ocr3_state, angle, orient_how, unoriented, six, case_a_bw, code_a_bw, "
         "case_b_bw, code_b_bw, case_c_bw, code_c_bw, ocr_text_b IS NOT NULL, ocr_text_c_bw IS NOT NULL")

SCHEMA = """
CREATE TABLE IF NOT EXISTS slide_meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS slide_index (
    folder      TEXT PRIMARY KEY,         -- slide folder path under the scanner folder, '/' separated
    scanned     TEXT,                     -- ISO time from the name
    case_number TEXT,                     -- normalised '10741/26', NULL = not known
    code        TEXT,                     -- second label line: cassette '000001' (or another printed code)
    rotated     INTEGER NOT NULL DEFAULT 0,  -- 1 = label image is upside down (thumbnail is turned)
    source      TEXT NOT NULL,            -- ocr | manual | none
    ocr_text    TEXT,
    updated_at  TEXT NOT NULL,
    updated_by  TEXT,
    case_a      TEXT,                     -- v0.32.2: what engine A (RapidOCR) read …
    code_a      TEXT,
    case_b      TEXT,                     -- … and engine B (Tesseract); NULL = B did not run
    code_b      TEXT,
    ocr_text_b  TEXT,
    code_unsure INTEGER NOT NULL DEFAULT 0   -- 1 = case agreed, cassette read differently: shown with '?'
);
CREATE INDEX IF NOT EXISTS idx_slide_case ON slide_index(case_number);
"""


# ---------------------------------------------------------------- folder names

def scan_time(name: str) -> datetime | None:
    m = _NAME_RE.match(Path(name).name)
    if not m:
        return None
    try:
        return datetime(*(int(g) for g in m.groups()[:6]))
    except ValueError:
        return None


def slot(name: str) -> str:
    """'slide-…-R1-S12' -> 'R1-S12' (rack and position in the scanner)."""
    m = _NAME_RE.match(Path(name).name)
    if m and m.group(7):
        return f"R{m.group(7)}-S{m.group(8)}" if m.group(8) else f"R{m.group(7)}"
    return ""


MAX_DEPTH = 64                        # every subfolder down to the bottom (v0.41); this only stops a loop


def list_slides(root: str | Path, max_depth: int = MAX_DEPTH) -> tuple[list[tuple[Path, float]], bool]:
    """([(slide folder, time on the disk)], every folder could be read). All slide folders under the scanner
    folder, in any subfolders at any depth and whatever they are called, newest first (scan time from the
    name, else the folder's time). A folder is a slide when its name starts with 'slide-', when a .mrxs file
    of the same name sits beside it, when it holds Slidedat.ini (.mrxs data) or when it holds only files
    (DICOM slide). A slide folder itself is never opened, so each slide costs nothing beyond its parent's
    listing. Links to folders are followed once (never in a loop)."""
    out: list[tuple[Path, float]] = []
    ok = [True]

    visited = {os.path.normcase(os.path.normpath(str(root))): ""}       # real folder -> the link that led there

    def _is_dir(e) -> bool:
        """A folder; a link or junction to a folder too (v0.42.3), unless it leads to one already seen."""
        try:
            if not e.is_dir():
                return False
            if e.is_symlink() or (hasattr(e, "is_junction") and e.is_junction()):
                real = os.path.normcase(os.path.normpath(os.path.realpath(e.path)))
                if visited.setdefault(real, e.path) != e.path:
                    return False
            return True
        except OSError:
            return False

    def _mtime(e) -> float:
        try:
            return e.stat().st_mtime
        except OSError:
            return 0.0

    def walk(d: str, depth: int):
        try:
            with os.scandir(d) as it:
                entries = list(it)
        except OSError:
            ok[0] = False
            return
        mrxs = {e.name[:-5].lower(): e for e in entries if e.name.lower().endswith(".mrxs")}
        for e in entries:
            if not _is_dir(e):
                continue
            if e.name.lower().startswith("slide-") or e.name.lower() in mrxs:
                twin = mrxs.get(e.name.lower())
                out.append((Path(e.path), max(_mtime(e), _mtime(twin) if twin else 0.0)))
            elif depth < max_depth:
                _look(e, depth + 1)

    def _look(entry, depth: int):
        try:
            with os.scandir(entry.path) as it:
                entries = list(it)
        except OSError:
            ok[0] = False
            return
        names = {e.name.lower() for e in entries}
        dirs = [e for e in entries if _is_dir(e)]
        if "slidedat.ini" in names or (entries and not dirs):
            out.append((Path(entry.path), _mtime(entry)))
        elif dirs:
            walk(entry.path, depth)

    walk(str(root), 0)
    out.sort(key=lambda t: ((scan_time(t[0].name) or datetime.fromtimestamp(t[1] or 0)), str(t[0])), reverse=True)
    return out, ok[0]


def list_slide_folders(root: str | Path, max_depth: int = MAX_DEPTH) -> list[Path]:
    """All slide folders (see list_slides), oldest first."""
    return [p for p, _ in reversed(list_slides(root, max_depth)[0])]


def slide_key(root: str | Path, slide_dir: str | Path) -> str:
    """How a slide is named in the index: its path under the scanner folder with '/' ('slide-…' when it sits
    directly in the scanner folder, as in v0.31 before subfolders were searched)."""
    return Path(os.path.relpath(slide_dir, root)).as_posix()


# ---------------------------------------------------------------- DICOM label / overview

def _dicom_image(path: Path, kind: str) -> bytes | None:
    """JPEG bytes of the first frame if the DICOM file's ImageType contains `kind`, else None."""
    import pydicom
    from pydicom.encaps import generate_frames
    try:
        ds = pydicom.dcmread(str(path), stop_before_pixels=True)
    except Exception:                       # not DICOM (or truncated): just not this file
        return None
    try:
        if kind not in [str(t).upper() for t in (ds.get("ImageType") or [])]:
            return None
        ds = pydicom.dcmread(str(path))
        syntax = ds.file_meta.get("TransferSyntaxUID")
        if syntax is None or not syntax.is_compressed:
            raise SlideFormatError("Slika nije JPEG (nekomprimovan DICOM nije podržan)")
        frame = next(generate_frames(ds.PixelData, number_of_frames=int(ds.get("NumberOfFrames", 1) or 1)))
    except (SlideFormatError, OSError):
        raise
    except Exception as e:                  # C53: a file cut short (still being written by the scanner) or broken
        raise SlideFormatError(f"Slika nalepnice je oštećena ili još nije potpuno upisana "
                               f"({type(e).__name__}: {e})") from e
    if not frame.startswith(b"\xff\xd8"):
        raise SlideFormatError("Slika u preparatu nije JPEG")
    return bytes(frame)


def is_mrxs(slide_dir: str | Path) -> bool:
    return (Path(slide_dir) / "Slidedat.ini").is_file()


def viewer_target(slide_dir: str | Path) -> Path:
    """What SlideViewer is given: the .mrxs file beside an MRXS folder, otherwise the slide folder itself."""
    d = Path(slide_dir)
    f = d.parent / (d.name + ".mrxs")
    return f if f.is_file() else d


def read_image(slide_dir: str | Path, kind: str = "LABEL") -> bytes | None:
    """An associated image of a slide folder as JPEG bytes; None if the folder has none.
    kind: LABEL (glass label), OVERVIEW (tissue area), WHOLE (photo of the whole glass, .mrxs only),
    PREVIEW (smaller overview, .mrxs only).
    MRXS: that record of the slide. DICOM: the known small files first, then any other small file – never
    the pyramid."""
    d = Path(slide_dir)
    if is_mrxs(d):
        which = {"LABEL": mrxs.LABEL, "OVERVIEW": mrxs.MACRO, "WHOLE": mrxs.WHOLE,
                 "PREVIEW": mrxs.PREVIEW}.get(kind.upper())
        return mrxs.read_associated(d, which) if which else None
    if kind.upper() == "WHOLE":
        kind = "OVERVIEW"                    # the DICOM overview is the photo of the whole glass with the label
    if kind.upper() not in ("LABEL", "OVERVIEW"):
        return None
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


# ---------------------------------------------------------------- the processed scan at low zoom

SCAN_MAX_SIDE = 6000         # px: a few MB of tiles, ~30 MB in memory


def _dicom_scan_tiles(d: Path, max_side: int):
    """Lowest-resolution DICOM pyramid level that is still detailed enough (VOLUME files, TILED_FULL)."""
    import pydicom
    from pydicom.encaps import generate_frames
    best = None
    try:
        entries = [e for e in os.scandir(d) if e.is_file() and "_" in e.name]
    except OSError:
        return None
    for e in entries:
        try:
            ds = pydicom.dcmread(e.path, stop_before_pixels=True)
        except Exception:
            continue
        if "VOLUME" not in [str(t).upper() for t in (ds.get("ImageType") or [])]:
            continue
        w, h = int(ds.get("TotalPixelMatrixColumns") or 0), int(ds.get("TotalPixelMatrixRows") or 0)
        if not w or not h or max(w, h) > max_side:
            continue
        syntax = ds.file_meta.get("TransferSyntaxUID")
        if syntax is None or "JPEG" not in syntax.name.upper() or "2000" in syntax.name:
            continue
        if best is None or w > best[0]:
            best = (w, h, e.path)
    if best is None:
        return None
    w, h, path = best
    ds = pydicom.dcmread(path)
    tw, th = int(ds.Columns), int(ds.Rows)
    per_row = -(-w // tw)
    n = int(ds.get("NumberOfFrames", 1) or 1)
    tiles = []
    for i, frame in enumerate(generate_frames(ds.PixelData, number_of_frames=n)):
        y, x = divmod(i, per_row)
        tiles.append((x * tw, y * th, bytes(frame)))
    mpp = None
    try:
        mpp = float(ds.SharedFunctionalGroupsSequence[0].PixelMeasuresSequence[0].PixelSpacing[1]) * 1000
    except Exception:
        pass
    return w, h, tiles, {"mpp": mpp}


def scan_tiles(slide_dir: str | Path, max_side: int = SCAN_MAX_SIDE):
    """The processed (stitched, colour-corrected) scan at low zoom as tiles: (width, height, [(x, y, jpeg)],
    info with 'mpp'), or None. This is the slide as SlideViewer shows it when zoomed out – not a camera photo."""
    d = Path(slide_dir)
    try:
        return mrxs.scan_tiles(d, max_side) if is_mrxs(d) else _dicom_scan_tiles(d, max_side)
    except Exception:                       # noqa: BLE001 - C53: a damaged slide simply has no scan picture
        return None


# ---------------------------------------------------------------- scan details for the preview window

def _size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}".replace(".", ",")
        n /= 1024
    return ""


def _mm(x: float) -> str:
    return f"{x:.1f}".replace(".", ",")


def _dicom_details(d: Path) -> dict:
    """Scanner, objective and image size from the DICOM headers (only the headers are read; no patient
    fields are ever taken)."""
    import pydicom
    from pydicom.multival import MultiValue
    info: dict = {}
    total = 0
    biggest = None
    try:
        entries = [e for e in os.scandir(d) if e.is_file()]
    except OSError:
        return info
    for e in entries:
        try:
            total += e.stat().st_size
            ds = pydicom.dcmread(e.path, stop_before_pixels=True)
        except Exception:
            continue
        if "scanner" not in info and ds.get("ManufacturerModelName"):
            info["scanner"] = " ".join(str(x) for x in (ds.get("Manufacturer"), ds.get("ManufacturerModelName")) if x)
            sw = ds.get("SoftwareVersions")
            if sw:
                info["software"] = " ".join(map(str, sw)) if isinstance(sw, MultiValue) else str(sw)
        when = ds.get("AcquisitionDateTime") or ds.get("ContentDate")
        if "created" not in info and when:
            w = str(when)
            info["created"] = f"{w[6:8]}/{w[4:6]}/{w[0:4]}" + (f" {w[8:10]}:{w[10:12]}" if len(w) >= 12 else "")
        if "VOLUME" in [str(t).upper() for t in (ds.get("ImageType") or [])]:
            cols = int(ds.get("TotalPixelMatrixColumns") or 0)
            if biggest is None or cols > biggest[0]:
                biggest = (cols, ds)
    if biggest is not None:
        ds = biggest[1]
        try:
            sq = ds.SharedFunctionalGroupsSequence[0].PixelMeasuresSequence[0].PixelSpacing
            info["mpp"] = (float(sq[1]) * 1000, float(sq[0]) * 1000)
        except Exception:
            pass
        w, h = ds.get("ImagedVolumeWidth"), ds.get("ImagedVolumeHeight")
        if w and h:
            info["area_mm"] = (float(w), float(h))
        try:
            mag = ds.OpticalPathSequence[0].ObjectiveLensPower
            if mag:
                info["objective"] = f"{float(mag):g}×"
        except Exception:
            pass
    info["disk_bytes"] = total
    return info


def slide_details(slide_dir: str | Path) -> list[tuple[str, str]]:
    """Rows for the preview window: what the scanner recorded about the slide, in Serbian. Never raises:
    a slide that cannot be read gives a row that says so."""
    d = Path(slide_dir)
    try:
        info = mrxs.slide_info(d) if is_mrxs(d) else _dicom_details(d)
    except (OSError, SlideFormatError) as e:
        return [("Greška", str(e))]
    except Exception as e:                  # noqa: BLE001 - C53: never raises, whatever the file holds
        return [("Greška", f"preparat je oštećen ({type(e).__name__}: {e})")]
    rows = [("Format", ".mrxs (3DHISTECH)" if is_mrxs(d) else "DICOM")]
    if info.get("created"):
        rows.append(("Skenirano", info["created"].replace("/", ".")))
    if info.get("finished") is False:
        rows.append(("Upozorenje", "skeniranje nije završeno"))
    if info.get("scanner"):
        rows.append(("Skener", info["scanner"] + (f" (program {info['software']})" if info.get("software") else "")))
    if info.get("objective"):
        rows.append(("Objektiv", info["objective"]))
    if info.get("mpp"):
        rows.append(("Rezolucija", f"{info['mpp'][0]:.3f} µm/piksel".replace(".", ",")))
    if info.get("area_mm"):
        a = info["area_mm"]
        rows.append(("Skenirana površina", f"{_mm(a[0])} × {_mm(a[1])} mm"))
    if info.get("scan_seconds") is not None:
        m, sec = divmod(info["scan_seconds"], 60)
        rows.append(("Trajanje skeniranja", (f"{m} min " if m else "") + f"{sec} s" +
                     (f" ({info['fields']} polja)" if info.get("fields") else "")))
    if info.get("slide_type") and info["slide_type"] != "brightfield":
        rows.append(("Vrsta", info["slide_type"]))
    if info.get("disk_bytes"):
        rows.append(("Veličina na disku", _size(info["disk_bytes"])))
    rows.append(("Folder", d.name))
    return rows


# ---------------------------------------------------------------- reading the printed number

# 10741/26 or 10741-26; letter O where a digit belongs is an OCR slip (O0123/26 = 123/26). Spaces never matter
# (Bojan, 26 Nov 2026, v0.39.1): '10926 /26', '10926/ 26', '10 926 / 26' are all 10926/26.
_CASE_IN_TEXT = re.compile(r"(?<![0-9])([0-9Oo](?:\s*[0-9Oo]){0,9})\s*[/-]\s*([0-9Oo]\s*[0-9Oo])(?![0-9])")
# 'EXT 10926/26', 'EXT10926 / 26', '0EXT 10926/26': ex tempore label, indexed under the case number after EXT
# '10926   26': with a wide gap RapidOCR does not see the '/' at all; a line that is only a number and two digits
# after a space is read as nnnnn/yy (a cassette line never has a space in it)
_NO_SLASH = re.compile(r"^\s*((?:[0Oo]*E\s*X\s*T)?)\s*([0-9Oo](?:\s*[0-9Oo]){0,6})\s+([0-9Oo]{2})\s*$", re.I)
_EXT_BEFORE = re.compile(r"[0Oo]*E\s*X\s*T\s*$", re.I)
LABEL_RULES = "2"                        # v0.42.2: a change has labels without a case number read again
# C51 (v0.156.0): the stored texts are worked out again (_normalise_old_rows, _reparse_stored_text) once per program
# version on the whole index, and later only for the slides whose row changed since (column `parsed` = 0, set back
# to 0 by a trigger at every change of a reading – by any program, also an older one on the indexing computer)
PARSED_KEY = "parsed_rules"
PARSE_COLS = ("case_number", "code", "source", "ocr_text", "ocr_text_b", "code_unsure", "za_proveru", "ocr3_state",
              "case_c", "code_c", "ocr_text_c", "b_bw", "ocr_text_bw", "six", "ocr_text_a_bw", "ocr_text_c_bw",
              "case_a", "code_a", "case_b", "code_b", "unoriented")
CASE_MIN, CASE_MAX = 1, 15000            # every printed case number is in this range (Bojan, 26 Nov 2026)
_CODE_IN_TEXT = re.compile(r"[A-Za-z0-9]{2,10}")


_EXT_RE = re.compile(r"^[0O]*EXT(\d*)$")
# 'EXT 2' as OCR reads it: the cassette number after EXT, not the start of a case number ('EXT 123/26')
_EXT_SPACE = re.compile(r"EXT\s+0*(\d+)(?![\d/-])", re.I)


def clean_code(code: str | None) -> str | None:
    """Upper case; ex tempore '0EXT2', '00EXT2', 'OEXT2' (0s or letter Os in front) is stored as 'EXT2'.
    Cassette codes stay as printed ('000002'; '00000' = reading error on the label)."""
    code = (code or "").strip().upper()
    if not code:
        return None
    m = _EXT_RE.match(code)
    if m:
        return f"EXT{int(m.group(1))}" if m.group(1) else "EXT"
    return code


def describe_code(code: str | None) -> str:
    """'000002' -> 'Kalup 2', 'EXT2' (also 0EXT2, OEXT2) -> 'EXT2' (ex tempore / frozen section)."""
    code = clean_code(code)
    if not code:
        return ""
    m = _EXT_RE.match(code)
    if m:
        return code
    return f"Kalup {int(code)}" if code.isdigit() else code


def _code_order(slide) -> tuple:
    code = clean_code(slide.code)
    if code is None:
        return (3, 0, "")
    m = _EXT_RE.match(code)
    if m:
        return (1, int(m.group(1) or 0), code)
    return (0, int(code), code) if code.isdigit() else (2, 0, code)


def _code(text: str) -> str | None:
    m = _CODE_IN_TEXT.search(text)
    return clean_code(m.group(0)) if m else None


def parse_label_text(lines: list[str], join: bool = True) -> tuple[str | None, str | None, bool]:
    """OCR lines of a label (top to bottom) -> ('10741/26', '000001', upside_down).

    The case number must be read with its '/' (or '-': 10741-26) – a number read without it (handwriting, smudge) is not guessed
    at; the slide then waits to be assigned by hand. The code is the line below the case number (cassette
    000001; 0EXT1 = ex tempore / frozen section 1). If the code line comes out *above* the case number and nothing is
    below it, the label image is upside down (upside_down=True)."""
    norm = [tidy(str(line), ocr=True) for line in lines]                     # spaces never matter (v0.42.2)
    norm = [_EXT_SPACE.sub(r"EXT\1", t) for t in norm]   # v0.62: 'EXT 2', 'EXT 02' = cassette EXT2 (Bojan)
    if join:                                     # join=False: as read, for the orientation step (orient.py)
        norm = _join_split_number(norm)
    for i, t in enumerate(norm):
        found = _case_in(t)
        if found is None:
            continue
        case, end, ext = found
        code = _code(t[end:])
        if code is None and i + 1 < len(norm):
            code = _code(norm[i + 1])
        flipped = False
        if code is None and i + 1 == len(norm) and i > 0:
            code = _code(norm[i - 1])
            flipped = code is not None
        if ext:
            code = _ext_code(code)
        return case, code, flipped
    return None, None, False


_ONLY_NUMBER = re.compile(r"^(?:[0Oo]*E ?X ?T ?)?[0-9Oo](?: ?[0-9Oo]){0,6}$", re.I)
_ONLY_YEAR = re.compile(r"^[/-][0-9Oo] ?[0-9Oo](?![0-9])")


def _join_split_number(lines: list[str]) -> list[str]:
    """'10926' and '/26' on two lines (the OCR put the number and '/yy' in boxes it did not see as one line, or
    a label read before v0.39.1) -> '10926/26'. Only a line that is just a number followed by a line starting
    with '/yy' or '-yy' is joined; nothing else is ever joined across lines."""
    out: list[str] = []
    for t in lines:
        if out and _ONLY_NUMBER.match(out[-1]) and _ONLY_YEAR.match(t):
            out[-1] = out[-1] + t
        else:
            out.append(t)
    return out


def _best_digits(groups: list[str]) -> tuple[int, str] | None:
    """Digit groups of one number as the OCR split them -> (index of the first group used, digits). All of them
    joined when that is 1–15000 ('10 926'); else the longest run of neighbouring groups that is: a stray digit in
    front ('2 10926/26') or a speck in the gap before '/' ('10926 5 /26', '10926 1 26') is left out."""
    joined = "".join(groups)
    if len(joined) <= 7 and CASE_MIN <= int(joined) <= CASE_MAX:
        return 0, joined
    best = None
    for i in range(len(groups)):
        for j in range(i + 1, len(groups) + 1):
            if (i, j) == (0, len(groups)):
                continue
            d = "".join(groups[i:j])
            if len(d) <= 7 and CASE_MIN <= int(d) <= CASE_MAX:
                rank = (len(d), j)                 # more digits first, then the run closest to the '/'
                if best is None or rank > best[0]:
                    best = (rank, i, d)
    return (best[1], best[2]) if best else None


def _case_in(text: str) -> tuple[str, int, bool] | None:
    """First case number in one line of text -> ('10926/26', end of the match, EXT in front). Spaces inside the
    number (the OCR splits '10 926') are dropped; when the digits joined that way are out of range, the longest
    run of groups that is in range is taken (_best_digits)."""
    for m in _CASE_IN_TEXT.finditer(text):
        groups = m.group(1).upper().replace("O", "0").split()
        year = re.sub(r"\s+", "", m.group(2)).upper().replace("O", "0")
        best = _best_digits(groups)
        if best is not None:
            k, digits = best
            start = m.start(1) + m.group(1).upper().replace("O", "0").find(groups[k]) if k else m.start(1)
            ext = bool(_EXT_BEFORE.search(text[:start]))
            return f"{int(digits)}/{year}", m.end(), ext
    m = _NO_SLASH.match(text)
    if m:
        best = _best_digits(m.group(2).upper().replace("O", "0").split())
        if best is not None:
            return f"{int(best[1])}/{m.group(3).upper().replace('O', '0')}", m.end(), bool(m.group(1))
    return None                                    # not a case number (0/00000 …): a reading error


def _ext_code(code: str | None) -> str:
    """Code of an 'EXT nnnnn/yy' label: the frozen-section mark stays on the slide (cassette n -> EXTn)."""
    code = clean_code(code)
    if code is None:
        return "EXT"
    if _EXT_RE.match(code):
        return code
    return f"EXT{int(code)}" if code.isdigit() else code


def _vote(codes: list[str | None]) -> tuple[str | None, bool]:
    """The cassette of the engines that read the case: one read by two of them wins; else the first one read
    (RapidOCR's, as before v0.60) and the cassette is unsure when they differ."""
    known = [k for k in codes if k is not None]
    for k in known:
        if known.count(k) >= 2:
            return k, False
    return (known[0] if known else None), len(set(codes)) > 1


def decide(a: tuple | None, b: tuple | None = None, c: tuple | None = None
           ) -> tuple[str | None, str | None, bool, bool]:
    """The filing rule of v0.60, two of three: (case, code, cassette unsure, za proveru) from the (case, code)
    readings of RapidOCR (a), Tesseract (b) and GLM-OCR (c); None = that engine did not read the label.

    - RapidOCR and Tesseract read the same number: filed under it at once (as before). When GLM-OCR then reads
      another number, the slide stays on that case but is marked za proveru for a person.
    - They did not agree (or Tesseract did not run): filed only when GLM-OCR read the same number as one of
      them; GLM-OCR alone never files, and nothing is filed on RapidOCR alone."""
    if a is not None and b is not None and a[0] is not None and a[0] == b[0]:
        voters = [a, b] + ([c] if c is not None and c[0] == a[0] else [])
        code, unsure = _vote([v[1] for v in voters])
        check = c is not None and c[0] is not None and c[0] != a[0]
        return a[0], code, unsure, check
    if c is None or c[0] is None:
        return None, None, False, False
    voters = [r for r in (a, b) if r is not None and r[0] == c[0]]
    if not voters:
        return None, None, False, False
    code, unsure = _vote([c[1]] + [v[1] for v in voters])    # GLM-OCR's cassette first: the fast engines erred
    return c[0], code, unsure, False


# v0.76 (Bojan, 2 Dec 2026): every engine reads the original label AND its black-and-white picture, six readings decide
ENGINES = ("RapidOCR", "Tesseract", "GLM-OCR")
ORIGINAL, BW = "original", "c-b"                    # the two pictures; 'c-b' = crno-belo (black and white)


@dataclass
class Verdict:
    """What the six readings give (consensus). `case` None = nesigurno: the slide waits for a person, `best` (the
    candidate offered first) with `engines` and `count` (how many engines and readings support it)."""
    case: str | None
    code: str | None = None
    unsure: bool = False                 # the cassette: supporting readings do not agree on it
    check: bool = False                  # za proveru: an engine read only another valid number
    best: str | None = None
    engines: int = 0
    count: int = 0
    other: str | None = None             # the other number behind za proveru (or the runner-up when nesigurno)

    def tuple(self) -> tuple[str | None, str | None, bool, bool]:
        return self.case, self.code, self.unsure, self.check


def _code_vote(codes: list[str | None]) -> tuple[str | None, bool]:
    """The cassette among the readings that support the accepted case: the one read most often; sure only when it
    was read at least twice and more often than any other cassette (a reading without one does not contradict)."""
    known = [k for k in codes if k is not None]
    if not known:
        return None, False
    tally: dict[str, int] = {}
    for k in known:
        tally[k] = tally.get(k, 0) + 1
    order = sorted(tally, key=lambda k: -tally[k])                 # stable: the first one read wins a tie
    top = order[0]
    sure = tally[top] >= 2 and all(tally[k] < tally[top] for k in order[1:])
    if len(order) == 1 and len(known) == len(codes):
        sure = True                                                # every supporting reading has the same one
    return top, not sure


def consensus(readings) -> Verdict:
    """The filing rule of v0.76. `readings`: (engine, picture, case, code) of each reading taken – RapidOCR, Tesseract
    and GLM-OCR, each on the original and on the black-and-white picture; case None = nothing valid read.

    Candidates are compared first by how many DIFFERENT engines read them (on either picture), then by how many
    readings. A number is accepted when it is read by at least two engines and beats every other candidate on that
    order. Two readings by one engine (original + black and white) are never enough. Anything else is nesigurno
    (no number with two engines, or two numbers equal on engines and readings): the slide waits for a person with
    the best candidate offered first. Accepted, and some engine read another valid number on each of its pictures:
    za proveru, as when GLM-OCR disagreed with the pair before (a lone misread on one picture is not). The
    coordinator's refinement of 3 Dec 2026."""
    support: dict[str, list] = {}
    taken: dict[str, list] = {}                     # engine -> the numbers of each of its readings (None = empty)
    for engine, _pic, case, code in readings:
        taken.setdefault(engine, []).append(case)
        if case is None:
            continue
        support.setdefault(case, []).append((engine, code))
    if not support:
        return Verdict(None)

    def rank(case):
        return len({e for e, _ in support[case]}), len(support[case])
    order = sorted(support, key=lambda c: rank(c), reverse=True)    # stable: first read wins a full tie
    top = order[0]
    engines, count = rank(top)
    runner = order[1] if len(order) > 1 else None
    if engines < 2 or (runner is not None and rank(runner) == rank(top)):
        return Verdict(None, best=top, engines=engines, count=count, other=runner)
    code, unsure = _code_vote([k for _, k in support[top]])
    # za proveru: an engine whose every reading taken (both pictures; one when an older computer read only the
    # original) is a valid number other than the accepted one
    dissent = [e for e, got in taken.items() if all(c is not None and c != top for c in got)]
    other = None
    if dissent:
        other = next(c for c in order[1:] if any(e in dissent for e, _ in support[c]))
    return Verdict(top, code, unsure, bool(dissent), top, engines, count, other)


def settled(reading: "LabelReading") -> tuple[str | None, str | None, bool, bool]:
    """(case, code, unsure, check) of a v0.76 label once GLM-OCR has read it: by all readings (consensus), except that a
    number accepted on the first pass (RapidOCR and Tesseract, both pictures) is never changed or taken away by
    GLM-OCR's readings – the slide stays on it and is marked za proveru (coordinator, 3 Dec 2026)."""
    now = reading.judged()
    first = consensus([r for r in reading.readings() if r[0] != ENGINES[2]]) if reading.angle is not None else Verdict(None)
    if first.case is not None and now.case != first.case:
        return first.case, first.code, first.unsure, True
    return now.tuple()


@dataclass
class LabelReading:
    """Both engines' readings of one label (v0.32.2). `second` False = engine B did not run (missing, failed)."""
    case: str | None
    code: str | None
    rotated: bool
    text: str
    second: bool = False
    case_b: str | None = None
    code_b: str | None = None
    text_b: str = ""
    third: bool = False                         # v0.60: GLM-OCR read it (case_c None = no case number)
    case_c: str | None = None
    code_c: str | None = None
    angle: int | None = 0                       # v0.60: the turn that made the label upright; None = not found
    how: str = ""                               # how it was decided (orient.BY_*)
    text_bw: str = ""                           # v0.66: Tesseract on the black-and-white crop ('' = not run)
    b_bw: bool = False                          # v0.66: Tesseract's vote came from the black-and-white crop
    six: bool = False                           # v0.76: every engine reads the black-and-white picture too
    case_a_bw: str | None = None                # v0.76: RapidOCR on the black-and-white picture
    code_a_bw: str | None = None
    text_a_bw: str = ""
    case_b_bw: str | None = None                # v0.76: Tesseract on the black-and-white crops (text in text_bw)
    code_b_bw: str | None = None
    third_bw: bool = False                      # v0.76: GLM-OCR read the black-and-white picture
    case_c_bw: str | None = None
    code_c_bw: str | None = None
    text_c_bw: str = ""
    text_c: str = ""

    def readings(self) -> list[tuple]:
        """v0.76: (engine, picture, case, code) of every reading taken (consensus); an engine that did not run gives none."""
        a, b, c = ENGINES
        out = [(a, ORIGINAL, self.case, self.code)]
        if self.six:
            out.append((a, BW, self.case_a_bw, self.code_a_bw))
        if self.second:
            out.append((b, ORIGINAL, self.case_b, self.code_b))
            if self.six:
                out.append((b, BW, self.case_b_bw, self.code_b_bw))
        if self.third:
            out.append((c, ORIGINAL, self.case_c, self.code_c))
        if self.third_bw:
            out.append((c, BW, self.case_c_bw, self.code_c_bw))
        return out

    def judged(self) -> Verdict:
        """v0.76: the six readings' Verdict (the two-of-three rule gives one too, for labels read before)."""
        if self.angle is None:
            return Verdict(None)
        if self.six:
            return consensus(self.readings())
        c, k, u, chk = decide((self.case, self.code), (self.case_b, self.code_b) if self.second else None,
                              (self.case_c, self.code_c) if self.third else None)
        return Verdict(c, k, u, chk, c, other=self.case_c if chk else None)

    def verdict(self) -> tuple[str | None, str | None, bool, bool]:
        """(case, code, cassette unsure, za proveru): by the six readings (consensus) since v0.76, by two of three
        (decide) for labels read before. Nothing read from a label whose upright position was not established
        counts (Bojan, 29 Nov 2026)."""
        return self.judged().tuple()

    def decided(self) -> tuple[str | None, str | None, bool]:
        """(case, code, cassette unsure). The case is accepted only when both engines read the same number;
        otherwise the slide waits in Nerazvrstani. With the case agreed and the cassette read differently, the
        slide stays on the case and the cassette is unsure. v0.60: when engine B did not run (Tesseract missing
        or failed) nothing is filed on engine A alone: an upside-down label whose number and '/yy' come out as
        two boxes ('000029' over '/25 12624') is joined into a wrong number ('29/25') that only a second
        engine catches. Such a slide waits for the third reading (GLM-OCR) or for a person."""
        return self.verdict()[:3]

    def __iter__(self):                         # old callers: case, code, rotated, text = read_label(...)
        case, code, _ = self.decided()
        return iter((case, code, self.rotated, self.text))

    def __getitem__(self, i):
        return tuple(self)[i]


def _second(lines: list, second) -> list[str] | None:
    """Engine B on engine A's lines; None when it did not run or failed on a line."""
    if second is None or not lines:
        return None
    try:
        got = [second(ln) for ln in lines]
    except Exception:
        return None
    return got if all(g is not None for g in got) else None


def _with_bw(case_a: str | None, lines: list, got: list[str] | None, second) -> tuple[list[str] | None, str, bool]:
    """v0.66, Tesseract only: (Tesseract's vote, text of the black-and-white pass, the vote is that pass). The vote
    is the original crop's reading; only when it misses RapidOCR's number and the black-and-white crop reads
    exactly that number is the black-and-white reading the vote. So it can turn a lone Tesseract misread into
    agreement, but never brings a number of its own: the two-of-three rule (decide) stays as it is."""
    bw = getattr(second, "bw", None)
    if bw is None or case_a is None or (got is not None and parse_label_text(got)[0] == case_a):
        return got, "", False                        # (a failed original reading misses the number too)
    clean = _second(lines, bw)
    if clean is None:
        return got, "", False
    if parse_label_text(clean)[0] == case_a:
        return clean, "\n".join(clean), True
    return got, "\n".join(clean), False


def _parse_lines(lines) -> tuple[str | None, str | None]:
    return parse_label_text([str(ln) for ln in lines])[:2]


def _fill_six(reading: LabelReading, lines: list, ocr, second) -> LabelReading:
    """v0.76: the black-and-white readings of the label at its upright turn – RapidOCR on the black-and-white picture
    (`ocr.bw(lines)`) and Tesseract on the black-and-white crops (`second.bw`). GLM-OCR reads both pictures later
    in the background (ocr3.py). An engine missing here gives an empty reading, never a guess."""
    reading.six = True
    bw_a = getattr(ocr, "bw", None)
    got = []
    if bw_a is not None and lines:
        try:
            got = list(bw_a(lines) or [])
        except Exception:
            got = []
    reading.case_a_bw, reading.code_a_bw = _parse_lines(got)
    reading.text_a_bw = "\n".join(str(ln) for ln in got)
    bw_b = getattr(second, "bw", None) if reading.second else None
    clean = _second(lines, bw_b) if bw_b is not None else None
    if clean is not None:
        reading.case_b_bw, reading.code_b_bw = _parse_lines(clean)
        reading.text_bw = "\n".join(clean)
    reading.b_bw = False
    return reading


def read_label(jpeg: bytes, ocr, second=None, angle: int | None = None, six: bool = False) -> LabelReading:
    """Recognises the label. `ocr(jpeg, upside_down=False) -> lines` (engine A; str or ocr.Line), `second(line) ->
    str | None` (engine B on the same line; None = it failed).

    v0.60 (Bojan: the label is turned upright before it is read): orient.label() finds the turn (0/90/180/270)
    and engine B reads engine A's lines of that turn. When it is not found the reading files nothing
    (LabelReading.angle None). When both engines do not read the same valid number at the found turn (a nonsense
    reading suggests a wrong turn), the other turns are read once by both; one where they agree is taken.
    `angle`: the turn a person chose (the label is read only so).

    `six` (slide labels since v0.76): RapidOCR and Tesseract also read the black-and-white picture (_fill_six) and the
    four readings decide by consensus(); GLM-OCR's two follow in the background. Without it (grossing photo tiles)
    the v0.66 rule stays: Tesseract's black-and-white crop only as a tiebreak."""
    from . import orient as O
    if angle is not None:
        if angle % 360 == 0:
            lines = list(ocr(jpeg))
        elif angle % 360 == 180:
            lines = list(ocr(jpeg, upside_down=True))
        else:
            turned = O.turn_jpeg(jpeg, angle)
            lines = list(ocr(turned)) if turned is not None else []
        found = O.Orientation(angle % 360, O.BY_PERSON, {angle % 360: O.judge_label(angle % 360, lines)})
    else:
        found = O.label(jpeg, ocr)
    shown = found.chosen or found.tries.get(0) or next(iter(found.tries.values()), None)
    lines = shown.lines if shown is not None else []
    case, code, _ = parse_label_text([str(ln) for ln in lines])
    reading = LabelReading(case, code, found.angle == 180, "\n".join(str(ln) for ln in lines),
                           angle=found.angle, how=found.how)
    got = _second(lines, second) if found.angle is not None else None
    if got is not None:
        vote, reading.text_bw, reading.b_bw = _with_bw(case, lines, got, second) if not six else (got, "", False)
        cb, kb, _ = parse_label_text(vote)
        reading.second, reading.case_b, reading.code_b, reading.text_b = True, cb, kb, "\n".join(got)
    if six and found.angle is not None:
        _fill_six(reading, lines, ocr, second)
    if angle is None and second is not None and reading.decided()[0] is None:
        for a in O.ANGLES:                           # a nonsense reading: maybe the label is turned otherwise
            if a == found.angle:
                continue
            t = found.tries.get(a)
            if t is None:
                if a in (90, 270) and O.turn_jpeg(jpeg, 90) is None:
                    continue
                t = O.judge_label(a, (lambda: list(ocr(jpeg, upside_down=True)) if a == 180 else
                                      list(ocr(O.turn_jpeg(jpeg, a))) if a else list(ocr(jpeg)))())
            info = t.info
            if info["case"] is None or info["flipped"] or not O.plausible_year(info["case"].split("/")[1]):
                continue
            got = _second(t.lines, second)
            if got is None:
                continue
            if six:
                cb, kb, _ = parse_label_text(got)
                other = LabelReading(info["case"], info["code"], a == 180, "\n".join(str(ln) for ln in t.lines),
                                     True, cb, kb, "\n".join(got), angle=a, how=O.BY_PAIR)
                if _fill_six(other, t.lines, ocr, second).decided()[0] is not None:
                    return other
                continue
            vote, bw_text, used = _with_bw(info["case"], t.lines, got, second)
            cb, kb, _ = parse_label_text(vote)
            if cb == info["case"]:
                return LabelReading(info["case"], info["code"], a == 180, "\n".join(str(ln) for ln in t.lines),
                                    True, cb, kb, "\n".join(got), angle=a, how=O.BY_PAIR, text_bw=bw_text, b_bw=used)
    return reading


def next_code(code: str | None, step: int) -> str | None:
    """'000001' + 2 -> '000003' (zeros kept); a code that is not a number stays as it is."""
    if code and code.isdigit():
        return str(int(code) + step).zfill(len(code))
    return code


def normalise_case(text: str) -> str | None:
    if casenum.order_number(text):            # RO5a: an order number (IMG-0042/26) is never a case number
        return None
    k = parse_case_number(text)
    return f"{k.number}/{k.yy}" if k else None


# ---------------------------------------------------------------- index in the shared database

@dataclass
class Slide:
    folder: str
    path: Path | None          # None when the scanner folder is not set
    scanned: datetime | None
    case_number: str | None
    code: str | None
    source: str
    rotated: bool = False
    case_a: str | None = None          # the two engines' readings (v0.32.2); case_b None = engine B did not run
    code_a: str | None = None
    case_b: str | None = None
    code_b: str | None = None
    code_unsure: bool = False          # the case was read the same by both, the cassette not
    case_c: str | None = None          # v0.60: GLM-OCR's reading
    code_c: str | None = None
    check: bool = False                # za proveru: RapidOCR and Tesseract agreed, GLM-OCR read another number
    third: str | None = None           # waiting | done | None
    angle: int | None = None           # v0.60: the turn that made the label upright (None: old or not found)
    how: str | None = None
    unoriented: bool = False           # no turn read like a label: for a person (turn and read again)
    src: int | None = None             # v0.66: the source folder (sources.py); `folder` is then its gkey
    where: str = ""                    # v0.66: the source folder's name, shown when there are several
    six: bool = False                  # v0.76: read six ways (each engine on the original and black and white)
    case_a_bw: str | None = None
    code_a_bw: str | None = None
    case_b_bw: str | None = None
    code_b_bw: str | None = None
    case_c_bw: str | None = None
    code_c_bw: str | None = None
    has_b: bool = True                 # Tesseract ran (v0.76 rows: its readings count)
    has_c_bw: bool = False             # GLM-OCR's black-and-white reading is in

    def label_reading(self) -> LabelReading:
        """The stored readings as a LabelReading (for its Verdict: the best candidate, the other number)."""
        return LabelReading(self.case_a, self.code_a, self.rotated, "", self.has_b, self.case_b, self.code_b,
                            third=self.third == "done", case_c=self.case_c, code_c=self.code_c,
                            angle=0 if not self.unoriented else None, six=self.six, case_a_bw=self.case_a_bw,
                            code_a_bw=self.code_a_bw, case_b_bw=self.case_b_bw, code_b_bw=self.code_b_bw,
                            third_bw=self.third == "done" and self.has_c_bw, case_c_bw=self.case_c_bw,
                            code_c_bw=self.code_c_bw)

    @property
    def best(self) -> str | None:
        """v0.76: the number offered first when the slide waits for a person (most engines, then most readings)."""
        if self.source == "manual":
            return None
        return self.label_reading().judged().best

    @property
    def other_case(self) -> str | None:
        """The other number behind za proveru (GLM-OCR's before v0.76)."""
        if not self.six:
            return self.case_c
        return self.label_reading().judged().other

    @property
    def other_code(self) -> str | None:
        """The cassette another engine read, when they differ."""
        if not self.code_unsure:
            return None
        return next((k for k in self.codes if k is not None and k != self.code), None)

    @property
    def codes(self) -> tuple:
        """Every cassette an engine read (v0.76: on both pictures)."""
        return (self.code_a, self.code_b, self.code_c, self.code_a_bw, self.code_b_bw, self.code_c_bw)

    @property
    def readings(self) -> str:
        """'RapidOCR: 10926/26 EXT2 · Tesseract: 10928/26 EXT2' – empty when there is nothing to compare."""
        if self.source == "manual" or (self.case_a is None and self.case_b is None and self.code_b is None
                                       and not (self.six and (self.case_a_bw or self.case_b_bw))):
            return ""
        def one(case, code):
            return " ".join(x for x in (case or "nije pročitan", describe_code(code)) if x)
        if self.six:                       # v0.76: 'RapidOCR: 10926/26 Kalup 2 (c-b: 10926/26 Kalup 2)'
            def both(case, code, case_bw, code_bw):
                return f"{one(case, code)} (c-b: {one(case_bw, code_bw)})"
            text = (f"RapidOCR: {both(self.case_a, self.code_a, self.case_a_bw, self.code_a_bw)} · Tesseract: "
                    f"{both(self.case_b, self.code_b, self.case_b_bw, self.code_b_bw)}")
            if self.third == "done":
                text += (f" · GLM-OCR: {both(self.case_c, self.code_c, self.case_c_bw, self.code_c_bw)}"
                         if self.has_c_bw else f" · GLM-OCR: {one(self.case_c, self.code_c)}")
            elif self.third == "waiting":
                text += " · GLM-OCR: čeka"
            return text
        text = f"RapidOCR: {one(self.case_a, self.code_a)} · Tesseract: {one(self.case_b, self.code_b)}"
        if self.third == "done":
            text += f" · GLM-OCR: {one(self.case_c, self.code_c)}"
        elif self.third == "waiting":
            text += " · GLM-OCR: čeka"
        return text

    @property
    def caption(self) -> str:
        bits = []
        if self.code and self.other_code:
            bits.append(f"{describe_code(self.code)} ili {describe_code(self.other_code)}?")
        elif self.code:
            bits.append(describe_code(self.code) + ("?" if self.code_unsure else ""))
        elif self.other_code:
            bits.append(f"{describe_code(self.other_code)}?")
        bits.append(slot(self.folder) or self.folder)
        if self.check and self.source != "manual":
            bits.insert(0, f"ZA PROVERU ({'GLM-OCR: ' if not self.six else 'drugo čitanje: '}{self.other_case})")
        when = self.scanned.strftime("%d.%m.%Y. %H:%M") if self.scanned else ""
        return " · ".join(bits) + (f"\n{when}" if when else "")


@dataclass
class SlideRead:
    """What one pass found out about a slide, handed from the background job to SlideIndex.record_read:
    a label reading (or `reason` why the label could not be read) with the slide's time on the disk; or only
    `touch` [(folder, time)] for slides known from before v0.41 (their time is noted, nothing read again);
    or `missing` [folder] that are gone from the scanner folder."""
    reading: "LabelReading | None" = None
    mtime: float | None = None
    reason: str | None = None
    touch: list = field(default_factory=list)
    missing: list = field(default_factory=list)
    damaged: bool = False          # C53: the slide's files could not be read (cut short, broken, still written)


class SlideIndex:
    """slide folder -> case number. Since v0.41 `conn` is the index file on this computer (localindex.SLIDES):
    each slide's label is read once per computer, or once in all when the fullest index file is copied to the
    others. With `shared` (the department database) the index is filled from the shared table the first time,
    so nothing is read again, and manual assignments are written there as well and taken from there: a
    correction made on one computer reaches every computer, and it wins over a reading by OCR. Older Sinoptik
    versions keep reading and writing the shared table as before."""

    def __init__(self, conn: sqlite3.Connection, shared: sqlite3.Connection | None = None, src: int | None = None):
        self.shared = shared
        # v0.66: the source folder this index is of (sources.py): its id is in front of every key the department
        # database has of it ('3:slide-…'); None = the one folder of v0.65 (keys as they are)
        self.src = src
        self._setup(conn)

    # ------------------------------------------------------------ v0.66: keys of the department database
    def gkey(self, folder: str) -> str:
        from .sources import gkey
        return gkey(self.src, folder)

    def own(self, key: str) -> str | None:
        """The slide folder of a department database key when it is of this index's source folder, else None."""
        from .sources import split
        src, rel = split(key)
        return rel if src == self.src else None

    def _glob(self) -> tuple[str, str]:
        if self.src is not None:
            return "folder GLOB ?", f"{int(self.src)}:*"
        return "folder NOT GLOB ?", "[0-9]*:*"

    def reopen(self, conn: sqlite3.Connection) -> None:
        """v0.53: works on another index file from now on (the copy the indexing computer published was put in
        place of this computer's file); manual assignments are taken from the shared database again."""
        self._setup(conn)

    def _setup(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        shared = self.shared
        self._synced = ""
        conn.executescript(SCHEMA)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(slide_index)")}
        with conn:                                    # a table made by an early test build of v0.31
            # C3 (v0.153.0): storage.add_column – another program on this PC may add a column at the same second
            storage.add_column(conn, "slide_index", "code", "TEXT")
            storage.add_column(conn, "slide_index", "rotated", "INTEGER NOT NULL DEFAULT 0")
            for col, kind in _SECOND_COLS + _THIRD_COLS + _SIX_COLS:   # v0.32.2 two engines; v0.60 third; v0.76 six
                storage.add_column(conn, "slide_index", col, kind)
            if "ocr3_state" not in cols:                  # every label read before v0.60 is read a third time
                conn.execute("UPDATE slide_index SET ocr3_state = 'waiting' WHERE source != 'manual' "
                             "AND ocr_text IS NOT NULL")
            storage.add_column(conn, "slide_index", "parsed", "INTEGER NOT NULL DEFAULT 0")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_slide_unparsed ON slide_index(folder) WHERE parsed = 0")
            conn.execute("CREATE TRIGGER IF NOT EXISTS slide_index_changed AFTER UPDATE OF "
                         + ", ".join(PARSE_COLS) + " ON slide_index WHEN OLD.parsed = 1 BEGIN "
                         "UPDATE slide_index SET parsed = 0 WHERE folder = NEW.folder; END")
            if shared is not None:
                self._fill_from_shared()
            self._parse_stored()
            self._reread_unread()
        if shared is not None:
            self._shared_table()
            self.sync_manual()

    def _shared_table(self) -> None:
        """v0.53: the shared table that carries manual assignments between computers, made the way v0.31–v0.40
        made it when a database never had it (a database started with v0.41 or later); user_version stays."""
        try:
            if not self.shared.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'slide_index'"
                                       ).fetchone():
                self.shared.executescript(SCHEMA)
        except storage.Errors:
            pass

    # ------------------------------------------------------------ the shared table (v0.41)
    def _fill_from_shared(self) -> None:
        """The first time on this computer: every slide the shared table knows (read by any computer)."""
        if self.conn.execute("SELECT 1 FROM slide_index LIMIT 1").fetchone():
            return
        try:
            theirs = {r[1] for r in self.shared.execute("PRAGMA table_info(slide_index)")}
        except storage.Errors:
            return
        cols = [c for c in ("folder", "scanned", "case_number", "code", "rotated", "source", "ocr_text",
                            "updated_at", "updated_by", "case_a", "code_a", "case_b", "code_b", "ocr_text_b",
                            "code_unsure") if c in theirs]
        if "folder" not in cols:
            return
        where, pat = self._glob()
        i = cols.index("folder")
        rows = [r[:i] + (self.own(r[i]),) + r[i + 1:] for r in
                self.shared.execute(f"SELECT {', '.join(cols)} FROM slide_index WHERE {where}", (pat,)).fetchall()]
        self.conn.executemany(f"INSERT OR IGNORE INTO slide_index ({', '.join(cols)}) "
                              f"VALUES ({', '.join('?' * len(cols))})", rows)

    def sync_manual(self) -> int:
        """Manual assignments made on any computer since the last call are taken into this index (they win
        over a reading by OCR); assignments made here while the shared database could not be written are
        sent to it. Returns how many were taken over."""
        if self.shared is None:
            return 0
        where, pat = self._glob()
        try:
            rows = self.shared.execute(
                "SELECT folder, scanned, case_number, code, updated_at, updated_by FROM slide_index "
                f"WHERE source = 'manual' AND updated_at > ? AND {where} ORDER BY updated_at",
                (self._synced, pat)).fetchall()
        except storage.Errors:
            return 0
        n = 0
        with self.conn:
            for key, scanned, case, code, at, by in rows:
                folder = self.own(key)
                mine = self.conn.execute("SELECT source, updated_at FROM slide_index WHERE folder = ?",
                                         (folder,)).fetchone()
                if mine and mine[0] == "manual" and mine[1] >= at:
                    continue
                self.conn.execute(
                    "INSERT INTO slide_index (folder, scanned, case_number, code, source, updated_at, updated_by) "
                    "VALUES (?,?,?,?,'manual',?,?) ON CONFLICT(folder) DO UPDATE SET "
                    "case_number=excluded.case_number, code=excluded.code, source='manual', "
                    "updated_at=excluded.updated_at, updated_by=excluded.updated_by, code_unsure=0, za_proveru=0, "
                    "unoriented=0",
                    (folder, scanned, case, code, at, by))
                n += 1
        if rows:
            self._synced = rows[-1][4]
        self._push_manual()
        return n

    def _push_manual(self) -> None:
        where, pat = self._glob()
        try:
            theirs = {self.own(r[0]): r[1] for r in self.shared.execute(
                f"SELECT folder, updated_at FROM slide_index WHERE source = 'manual' AND {where}", (pat,))}
            mine = self.conn.execute("SELECT folder, scanned, case_number, code, updated_at, updated_by "
                                     "FROM slide_index WHERE source = 'manual'").fetchall()
            todo = [r for r in mine if theirs.get(r[0], "") < r[4]]
            if todo:
                with self.shared:
                    for r in todo:
                        self._shared_upsert(*r)
        except storage.Errors:
            pass

    def _shared_upsert(self, folder, scanned, case, code, at, by) -> None:
        self.shared.execute(
            "INSERT INTO slide_index (folder, scanned, case_number, code, source, updated_at, updated_by) "
            "VALUES (?,?,?,?,'manual',?,?) ON CONFLICT(folder) DO UPDATE SET case_number=excluded.case_number, "
            "code=excluded.code, source='manual', updated_at=excluded.updated_at, updated_by=excluded.updated_by",
            (self.gkey(folder), scanned, case, code, at, by))

    @staticmethod
    def parse_rules() -> str:
        from . import __version__
        return f"{LABEL_RULES}/{__version__}"

    def _parse_stored(self) -> None:
        """C51: the whole index when the program version is new to this index file (or the file came from a PC
        with another version), else only the rows changed since the last time; then every row counts as worked
        out under this version's rules."""
        row = self.conn.execute("SELECT value FROM slide_meta WHERE key = ?", (PARSED_KEY,)).fetchone()
        whole = not row or row[0] != self.parse_rules()
        self._normalise_old_rows(only_changed=not whole)
        self.conn.execute("UPDATE slide_index SET parsed = 1" + ("" if whole else " WHERE parsed = 0"))
        if whole:
            self.conn.execute("INSERT OR REPLACE INTO slide_meta VALUES (?, ?)", (PARSED_KEY, self.parse_rules()))

    def _normalise_old_rows(self, only_changed: bool = False) -> None:
        """Rows read by older builds: 0EXT2 -> EXT2, and OCR case numbers outside 1–15000 -> not read (C51: of
        the rows changed since the last pass only, when only_changed)."""
        changed = " AND parsed = 0" if only_changed else ""
        for folder, code in self.conn.execute(
                "SELECT folder, code FROM slide_index WHERE code LIKE '%EXT%' AND code NOT LIKE 'EXT%'"
                + changed).fetchall():
            self.conn.execute("UPDATE slide_index SET code = ? WHERE folder = ?", (clean_code(code), folder))
        for folder, case in self.conn.execute(
                "SELECT folder, case_number FROM slide_index WHERE source = 'ocr'" + changed).fetchall():
            try:
                ok = CASE_MIN <= int(case.split("/")[0]) <= CASE_MAX
            except (AttributeError, ValueError):
                ok = False
            if not ok:
                self.conn.execute("UPDATE slide_index SET case_number = NULL, source = 'none' WHERE folder = ?",
                                  (folder,))
        self._reparse_stored_text(only_changed)

    def _reparse_stored_text(self, only_changed: bool = False) -> None:
        """v0.39.1: labels read before spaces stopped mattering ('10926 /26', '10 926/26' read as 926/26,
        'EXT 10926/26') are worked out again from the text both engines stored; only rows that change are
        written. A number the OCR split over two boxes was stored as two lines and needs the admin re-read."""
        rows = self.conn.execute(
            "SELECT folder, case_number, code, ocr_text, ocr_text_b, code_unsure, za_proveru, ocr3_state, "
            "case_c, code_c, b_bw, ocr_text_bw, six, ocr_text_a_bw, ocr_text_c, ocr_text_c_bw, "
            "case_a, code_a, case_b, code_b "
            "FROM slide_index WHERE source != 'manual' AND ocr_text IS NOT NULL AND unoriented = 0"
            + (" AND parsed = 0" if only_changed else "")).fetchall()
        for (folder, case, code, text, text_b, unsure, check, third, case_c, code_c, b_bw, text_bw, six, text_a_bw,
             text_c, text_c_bw, *old) in rows:
            ca, ka, _ = parse_label_text((text or "").split("\n"))
            reading = LabelReading(ca, ka, False, text or "")
            if text_b is not None:
                vote = text_bw if b_bw and text_bw and not six else text_b   # v0.66: the vote came from b/w
                cb, kb, _ = parse_label_text(vote.split("\n"))
                reading.second, reading.case_b, reading.code_b, reading.text_b = True, cb, kb, text_b
            if third == "done":                # v0.60: GLM-OCR's reading counts as before
                reading.third, reading.case_c, reading.code_c = True, case_c, code_c
            if six:                            # v0.76: every reading is worked out again from its stored text
                reading.six = True
                reading.case_a_bw, reading.code_a_bw = _parse_lines((text_a_bw or "").split("\n"))
                if reading.second:
                    reading.case_b_bw, reading.code_b_bw = _parse_lines((text_bw or "").split("\n"))
                if third == "done":
                    reading.case_c, reading.code_c = _parse_lines((text_c or "").split("\n"))
                    if text_c_bw is not None:
                        reading.third_bw = True
                        reading.case_c_bw, reading.code_c_bw = _parse_lines(text_c_bw.split("\n"))
            c, k, u, chk = settled(reading) if six and third == "done" else reading.verdict()
            new_old = [ca, ka] + ([reading.case_b, reading.code_b] if reading.second else old[2:])
            if c is None or ((c, k, int(bool(u)), int(bool(chk))) == (case, code, unsure, check or 0)
                             and new_old == list(old)):
                continue                       # only ever newly found or corrected, never taken away
            self.conn.execute(
                "UPDATE slide_index SET case_number = ?, code = ?, code_unsure = ?, za_proveru = ?, source = ?, "
                "case_a = ?, code_a = ?, case_b = ?, code_b = ? WHERE folder = ?",
                (c, k, int(bool(u)), int(bool(chk)), "ocr" if c else "none", *new_old, folder))

    def _reread_unread(self) -> None:
        """v0.42.2: when the rules for reading the case number change (LABEL_RULES), every label that was read
        without a case number is read once more by the normal pass (state 'reread'); the text stored from a
        reading under the old rules is not enough (engine B read such a line as a cassette)."""
        row = self.conn.execute("SELECT value FROM slide_meta WHERE key = 'label_rules'").fetchone()
        if row and row[0] == LABEL_RULES:
            return
        self.conn.execute("UPDATE slide_index SET state = 'reread' WHERE source != 'manual' AND case_number IS NULL "
                          "AND state = 'ok'")
        self.conn.execute("INSERT OR REPLACE INTO slide_meta VALUES ('label_rules', ?)", (LABEL_RULES,))

    def known(self) -> dict[str, tuple]:
        """folder -> (time on the disk or None, state, source) of every slide in the index."""
        return {r[0]: (r[1], r[2], r[3]) for r in
                self.conn.execute("SELECT folder, mtime, state, source FROM slide_index")}

    def record_read(self, folder: str, read) -> None:
        """A result of the background pass (SlideRead; a bare LabelReading as before v0.41)."""
        if not isinstance(read, SlideRead):
            read = SlideRead(read)
        with self.conn:
            if read.touch:
                self.conn.executemany("UPDATE slide_index SET mtime = ?, state = CASE state WHEN 'missing' "
                                      "THEN 'ok' ELSE state END WHERE folder = ?",
                                      [(t, f) for f, t in read.touch])
            if read.missing:
                self.conn.executemany("UPDATE slide_index SET state = 'missing' WHERE folder = ?",
                                      [(f,) for f in read.missing])
        if not folder:
            return
        self.record_ocr(folder, None, None, "", False, read.reading)
        with self.conn:
            self.conn.execute("UPDATE slide_index SET mtime = ?, state = ?, reason = ? WHERE folder = ?",
                              (read.mtime, "failed" if read.reason else "ok", read.reason, folder))

    def todo(self, listing: list[tuple[Path, float]], root: str | Path) -> tuple[list, list, list]:
        return plan(self.known(), listing, root)

    def failed_list(self, limit: int = 500) -> list[tuple[str, str]]:
        """C53: [(slide folder, why its label could not be read)] of every slide whose reading failed, newest scan
        first (the slides behind the "failed" count of the Fotografije/Sken window). Each is tried again at
        every pass."""
        rows = self.conn.execute("SELECT folder, COALESCE(reason, '') FROM slide_index WHERE state = 'failed' "
                                 "ORDER BY folder DESC LIMIT ?", (limit,)).fetchall()
        return [(r[0], r[1]) for r in rows]

    def status(self) -> dict:
        """How far the index is: read, failed, missing (for the Fotografije/Sken window)."""
        r = self.conn.execute("SELECT SUM(state IN ('ok', 'reread')), SUM(state = 'failed'), SUM(state = 'missing') "
                              "FROM slide_index").fetchone()
        return {"ok": r[0] or 0, "failed": r[1] or 0, "missing": r[2] or 0}

    def record_ocr(self, folder: str, case_number: str | None, code: str | None, text: str,
                   rotated: bool = False, reading: "LabelReading | None" = None) -> None:
        """What the label reading gave. With `reading` (both engines, v0.32.2) the case and code come from
        reading.decided(); case_number/code/text/rotated are then ignored."""
        st = scan_time(folder)
        a = b = (None, None)
        text_b, unsure = None, False
        text_bw, b_bw = None, 0
        six = (0, None, None, None, None, None)
        third = None
        angle, how, unoriented = (180 if rotated else 0), None, 0
        if reading is not None:
            angle, how, unoriented = reading.angle, reading.how or None, int(reading.angle is None)
            third = None if unoriented else "waiting"          # v0.60: GLM-OCR reads it again in the background
            case_number, code, unsure = reading.decided()
            text, rotated = reading.text, reading.rotated
            a = (reading.case, reading.code)
            if reading.second:
                b, text_b = (reading.case_b, reading.code_b), reading.text_b
                text_bw, b_bw = reading.text_bw or None, int(bool(reading.b_bw))
            if reading.six:                                    # v0.76: the black-and-white readings
                six = (1, reading.case_a_bw, reading.code_a_bw, reading.text_a_bw or "",
                       reading.case_b_bw, reading.code_b_bw)
                if reading.second and text_bw is None:
                    text_bw = ""                               # Tesseract read it: nothing found
        with self.conn:
            self.conn.execute(
                "INSERT INTO slide_index (folder, scanned, case_number, code, rotated, source, ocr_text, updated_at, "
                "case_a, code_a, case_b, code_b, ocr_text_b, code_unsure, case_c, code_c, ocr_text_c, ocr3_state, "
                "ocr3_queued, ocr3_by, ocr3_at, za_proveru, angle, orient_how, unoriented, ocr_text_bw, b_bw, "
                "six, case_a_bw, code_a_bw, ocr_text_a_bw, case_b_bw, code_b_bw, case_c_bw, code_c_bw, ocr_text_c_bw) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL,?,NULL,NULL,NULL,0,?,?,?,?,?,?,?,?,?,?,?,"
                "NULL,NULL,NULL) "
                "ON CONFLICT(folder) DO UPDATE SET case_number=excluded.case_number, "
                "code=excluded.code, rotated=excluded.rotated, source=excluded.source, ocr_text=excluded.ocr_text, "
                "updated_at=excluded.updated_at, case_a=excluded.case_a, code_a=excluded.code_a, "
                "case_b=excluded.case_b, code_b=excluded.code_b, ocr_text_b=excluded.ocr_text_b, "
                "code_unsure=excluded.code_unsure, case_c=NULL, code_c=NULL, ocr_text_c=NULL, "
                "ocr3_state=excluded.ocr3_state, ocr3_queued=NULL, ocr3_by=NULL, ocr3_at=NULL, za_proveru=0, "
                "angle=excluded.angle, orient_how=excluded.orient_how, unoriented=excluded.unoriented, "
                "ocr_text_bw=excluded.ocr_text_bw, b_bw=excluded.b_bw, six=excluded.six, "
                "case_a_bw=excluded.case_a_bw, code_a_bw=excluded.code_a_bw, ocr_text_a_bw=excluded.ocr_text_a_bw, "
                "case_b_bw=excluded.case_b_bw, code_b_bw=excluded.code_b_bw, case_c_bw=NULL, code_c_bw=NULL, "
                "ocr_text_c_bw=NULL "
                "WHERE slide_index.source != 'manual'",
                (folder, st.isoformat() if st else None, case_number, code, int(bool(rotated)),
                 "ocr" if case_number else "none", text, datetime.now().isoformat(timespec="seconds"),
                 a[0], a[1], b[0], b[1], text_b, int(bool(unsure)), third, angle, how, unoriented, text_bw, b_bw,
                 *six))

    def assign(self, folder: str, case_number: str | None, code: str | None, user: str | None = None,
               keep_order: bool = False) -> None:
        """Manual assignment (None = back to unassigned); always wins over OCR. keep_order (SB1, v0.154.0): the
        Skener board closes the slide's order itself, with who and how, after this assignment succeeded."""
        st = scan_time(folder)
        case = normalise_case(case_number) if case_number else None
        if case_number and case is None:
            raise ValueError(f"Broj slučaja „{case_number}” nije u obliku 1234/26.")
        code = clean_code(code)
        now = datetime.now().isoformat(timespec="seconds")
        with self.conn:
            self.conn.execute(
                "INSERT INTO slide_index (folder, scanned, case_number, code, source, updated_at, updated_by) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(folder) DO UPDATE SET case_number=excluded.case_number, "
                "code=excluded.code, source='manual', updated_at=excluded.updated_at, "
                "updated_by=excluded.updated_by, code_unsure=0, za_proveru=0, unoriented=0",
                (folder, st.isoformat() if st else None, case, code, "manual", now, user))
        if self.shared is not None:                   # every computer gets it (v0.41)
            try:
                with self.shared:
                    self._shared_upsert(folder, st.isoformat() if st else None, case, code, now, user)
            except storage.Errors:
                pass                                  # sent with the next sync_manual()
            if case and not keep_order:               # v0.62: its open order for the scanner goes, silently
                from . import scanner_orders
                scanner_orders.cancel(self.shared, self.gkey(folder))

    def sync_orders(self, root=None) -> dict:
        """v0.62, on the computer that indexes the slides, after sync_third(): orders for the Skener workplace
        for new slides that ended unfiled, and open orders of slides that got a number deleted."""
        if self.shared is None:
            return {"created": 0, "cancelled": 0}
        from . import scanner_orders
        return scanner_orders.sync(self.shared, self.conn, root, src=self.src)

    def _rows(self, where: str, args=()) -> list[Slide]:
        rows = self.conn.execute(
            f"SELECT {_COLS} FROM slide_index WHERE ({where}) AND state != 'missing' ORDER BY scanned, folder",
            args).fetchall()
        return sorted((_slide(r) for r in rows), key=_code_order)  # Kalup 1, 2 … 10, then EXT1, EXT2 …, the rest                 # Kalup 1, 2 … 10, then EXT1, EXT2 …, then the rest

    def for_case(self, case_number: str) -> list[Slide]:
        case = normalise_case(case_number)
        return self._rows("case_number = ?", (case,)) if case else []

    def maybe_for_case(self, case_number: str, assigned: list[Slide] | None = None,
                       minutes: int = 30, same_day: bool = False) -> list[Slide]:
        """Slides that may belong to the case although they are not filed under it („MOŽDA pripada slučaju”).
        C52 (v0.154.0, coordinator's design): only a slide that is filed under NO case and whose label reading
        was uncertain – the readings did not agree on one number, and at least one of them gave this case or a
        number one character away from it (10816/26 for 10818/26). A slide filed under another case, a manual
        assignment and a slide nobody read anything on are never offered: before, every case listed 145-180 slides
        of its neighbouring numbers, of other patients, each one wrong click away from leaving its own case.
        `minutes` and `same_day` only order the list now (scanned the same day as the case's slides, then
        nearest in time first)."""
        case = normalise_case(case_number)
        if not case:
            return []
        assigned = assigned if assigned is not None else self.for_case(case)
        times = [sl.scanned for sl in assigned if sl.scanned]
        days = {t.date() for t in times}
        rows = self.conn.execute(
            f"SELECT {_COLS} FROM slide_index WHERE source != 'manual' AND state != 'missing' "
            "AND case_number IS NULL").fetchall()
        out = [sl for sl in map(_slide, rows) if uncertain_for(sl, case)]

        def rank(sl):
            if sl.scanned is None or not times:
                return (2, float("inf"), sl.folder)
            gap = min(abs((sl.scanned - t).total_seconds()) for t in times)
            return (0 if sl.scanned.date() in days else 1, gap, sl.folder)
        return sorted(out, key=rank)

    def counts(self) -> dict:
        """How many slides the index holds: all, with a case read by OCR, assigned by hand, not read."""
        r = self.conn.execute(
            "SELECT COUNT(*), SUM(source='ocr'), SUM(source='manual'), SUM(case_number IS NULL) "
            "FROM slide_index").fetchone()
        return {"indexed": r[0] or 0, "ocr": r[1] or 0, "manual": r[2] or 0, "unread": r[3] or 0}

    def forget_ocr(self) -> int:
        """Forgets every label that was read by OCR (or not read), so they are all read again; slides
        assigned by hand stay as they are. Returns how many will be read again."""
        with self.conn:
            return self.conn.execute("DELETE FROM slide_index WHERE source != 'manual'").rowcount

    def unassigned(self, limit: int = 500) -> list[Slide]:
        rows = self.conn.execute(
            f"SELECT {_COLS} FROM slide_index WHERE case_number IS NULL AND state != 'missing' "
            "ORDER BY scanned, folder").fetchall()
        return [_slide(r) for r in rows][-limit:]

    def unsure_counts(self) -> dict:
        """Slides where the two engines disagreed: case (in Nerazvrstani) or only the cassette."""
        r = self.conn.execute(
            "SELECT SUM(source != 'manual' AND case_number IS NULL AND (case_a IS NOT NULL OR case_b IS NOT NULL)), "
            "SUM(source = 'ocr' AND code_unsure = 1), SUM(case_b IS NOT NULL OR code_b IS NOT NULL OR "
            "ocr_text_b IS NOT NULL) FROM slide_index").fetchone()
        return {"case": r[0] or 0, "code": r[1] or 0, "both": r[2] or 0}

    # ------------------------------------------------------------ the third reading (v0.60, ocr3.py)
    def record_third(self, folder: str, case: str | None, code: str | None, text: str, by: str | None = None,
                     at: str | None = None, bw: tuple | None = None) -> tuple | None:
        """GLM-OCR's reading of a label: decided again. Returns (case, code, unsure, check), or None when the slide was
        assigned by hand meanwhile (a person's decision is never changed). Labels read before v0.76: two of three.
        v0.76 labels: `bw` (case, code, text) is GLM-OCR's reading of the black-and-white picture (None = an older
        computer read only the original) and all readings decide (consensus). A slide filed on the first pass
        (RapidOCR and Tesseract) is never moved by GLM-OCR: when the six readings say otherwise it stays on its
        case and is marked za proveru (coordinator, 3 Dec 2026)."""
        row = self.conn.execute(
            "SELECT case_a, code_a, case_b, code_b, ocr_text, ocr_text_b, source, six, case_a_bw, code_a_bw, "
            "case_b_bw, code_b_bw, angle, unoriented FROM slide_index WHERE folder = ?", (folder,)).fetchone()
        if row is None or row[6] == "manual":
            return None
        case_a, code_a, case_b, code_b, text, text_b, _, six, *rest = row
        if text and case_a is None and code_a is None:        # read before v0.32.2 kept the engines apart
            case_a, code_a, _ = parse_label_text(text.split("\n"))
        bw_c = (None, None, None)
        if six:
            reading = LabelReading(case_a, code_a, False, text or "", text_b is not None, case_b, code_b,
                                   angle=0, six=True, case_a_bw=rest[0], code_a_bw=rest[1], case_b_bw=rest[2],
                                   code_b_bw=rest[3])
            reading.third, reading.case_c, reading.code_c = True, case, code
            if bw is not None:
                bw_c = (bw[0], bw[1], bw[2] or "")
                reading.third_bw, reading.case_c_bw, reading.code_c_bw = True, bw[0], bw[1]
            verdict = settled(reading)
        else:
            verdict = decide((case_a, code_a), (case_b, code_b) if text_b is not None else None, (case, code))
        c, k, unsure, check = verdict
        with self.conn:
            self.conn.execute(
                "UPDATE slide_index SET case_number = ?, code = ?, code_unsure = ?, za_proveru = ?, source = ?, "
                "case_c = ?, code_c = ?, ocr_text_c = ?, ocr3_state = 'done', ocr3_by = ?, ocr3_at = ?, "
                "case_c_bw = ?, code_c_bw = ?, ocr_text_c_bw = ? WHERE folder = ? AND source != 'manual'",
                (c, k, int(bool(unsure)), int(bool(check)), "ocr" if c else "none", case, code, text, by,
                 at or datetime.now().isoformat(timespec="seconds"), *bw_c, folder))
        return verdict

    def sync_third(self) -> dict:
        """On the computer that indexes the slides, next to sync_manual(): readings the computers with the model
        wrote to the shared queue are taken into this index (and taken off the queue), and every label still
        waiting for its third reading is put in the queue (the ones without a case first). Returns {'taken',
        'queued'}. Nothing happens without the department database."""
        out = {"taken": 0, "queued": 0}
        if self.shared is None:
            return out
        from . import ocr3
        try:
            ocr3.ensure_queue(self.shared)
            mine = {r[0]: r[1] for r in self.conn.execute(
                "SELECT folder, ocr3_queued FROM slide_index WHERE ocr3_state = 'waiting' AND source != 'manual'")}
            done = []
            for key, queued_at, read_at, read_by, _dev, case_c, code_c, text_c, _err, *bw in \
                    ocr3.readings_since(self.shared, bw=True):
                folder = self.own(key)
                if folder is None:
                    continue                          # v0.66: a slide of another folder, for its own index
                if folder in mine and mine[folder] == queued_at:
                    # v0.76: GLM-OCR's black-and-white reading (text NULL = a computer of an older version read it)
                    self.record_third(folder, case_c, code_c, text_c or "", read_by, read_at,
                                      tuple(bw) if bw and bw[2] is not None else None)
                    mine.pop(folder)
                    out["taken"] += 1
                done.append(key)
            ocr3.taken(self.shared, done)
            queue = ocr3.queued(self.shared)
            todo = []
            rows = self.conn.execute(
                "SELECT folder, ocr3_queued, case_number IS NULL, COALESCE(angle, CASE rotated WHEN 1 THEN 180 "
                "ELSE 0 END) FROM slide_index WHERE ocr3_state = 'waiting' AND source != 'manual' "
                "AND state != 'missing' AND unoriented = 0").fetchall()
            for folder, stamp, unread, angle in rows:
                if stamp is None or queue.get(self.gkey(folder), (None,))[0] != stamp:
                    todo.append((folder, 0 if unread else 1, angle))   # GLM-OCR reads it turned upright too
            if todo:
                stamp = ocr3._utc()
                ocr3.enqueue(self.shared, [(self.gkey(f), p, a) for f, p, a in todo], stamp)
                with self.conn:
                    self.conn.executemany("UPDATE slide_index SET ocr3_queued = ? WHERE folder = ?",
                                          [(stamp, t[0]) for t in todo])
                out["queued"] = len(todo)
        except storage.Errors:
            pass                                      # the database is away: next time
        return out

    def unoriented_slides(self, limit: int = 500) -> list[Slide]:
        """Labels no turn read like a label: "nalepnica nije orijentisana ili je nečitljiva" (a person turns the
        picture and reads it again, or assigns the slide)."""
        rows = self.conn.execute(
            f"SELECT {_COLS} FROM slide_index WHERE unoriented = 1 AND source != 'manual' AND state != 'missing' "
            "ORDER BY scanned, folder").fetchall()
        return [_slide(r) for r in rows][-limit:]

    def third_counts(self) -> dict:
        """The third reading: labels waiting for it, read, and slides marked za proveru."""
        try:
            r = self.conn.execute(
                "SELECT SUM(ocr3_state = 'waiting' AND source != 'manual' AND state != 'missing'), "
                "SUM(ocr3_state = 'done'), SUM(za_proveru = 1 AND source != 'manual' AND state != 'missing'), "
                "SUM(unoriented = 1 AND source != 'manual' AND state != 'missing') FROM slide_index").fetchone()
        except storage.Errors:
            return {"waiting": 0, "done": 0, "check": 0, "unoriented": 0}
        return {"waiting": r[0] or 0, "done": r[1] or 0, "check": r[2] or 0, "unoriented": r[3] or 0}

    def for_check(self, limit: int = 500) -> list[Slide]:
        """Slides marked za proveru: on their case, but GLM-OCR read another number. A person confirms or moves
        each (assign), which clears the mark."""
        rows = self.conn.execute(
            f"SELECT {_COLS} FROM slide_index WHERE za_proveru = 1 AND source != 'manual' AND state != 'missing' "
            "ORDER BY scanned, folder").fetchall()
        return [_slide(r) for r in rows][-limit:]


class SlideSet:
    """v0.66: the slide indexes of every source folder in the Administrator's list „Folderi preparata”
    (sources.py), used as one by the panels and lists. Each folder keeps its own index file (localindex) and its
    own SlideIndex; the slides handed out carry `folder` = gkey ('3:slide-…'), `src`, `path` and the folder's
    name, and every call that names a slide is passed to the index of its folder. A slide that is in two
    folders (same folder name and scan time) is shown once, from the first folder in the list."""

    def __init__(self, shared: sqlite3.Connection | None = None, connect=None):
        self.shared = shared
        self._connect = connect
        self.parts: dict[int, tuple] = {}          # folder id -> (sources.Folder, SlideIndex)

    def _open(self, f):
        from . import localindex
        if f.migrated:
            localindex.adopt_legacy("slides", f.id)
        name = localindex.file_name("slides", f.id)
        conn = self._connect(name) if self._connect else localindex.connect(name)
        try:
            return SlideIndex(conn, shared=self.shared, src=f.id)
        except storage.Errors:
            conn.close()
            raise

    def set_folders(self, folders) -> None:
        """Opens the indexes of folders new to the list and closes those of folders no longer in it."""
        keep = {}
        for f in folders:
            old = self.parts.get(f.id)
            if old is not None:
                keep[f.id] = (f, old[1])
                continue
            try:
                keep[f.id] = (f, self._open(f))
            except Exception:
                continue                                # an index file that cannot be opened: shown without it
        for fid, (_f, idx) in self.parts.items():
            if fid not in keep:
                try:
                    idx.conn.close()
                except Exception:
                    pass
        self.parts = keep

    def folders(self) -> list:
        return [f for f, _ in self.parts.values()]

    def close(self) -> None:
        for _f, idx in self.parts.values():
            try:
                idx.conn.close()
            except Exception:
                pass
        self.parts = {}

    def index_of(self, src: int | None) -> "SlideIndex | None":
        got = self.parts.get(src) if src is not None else None
        return got[1] if got else None

    def folder_of(self, src: int | None):
        got = self.parts.get(src) if src is not None else None
        return got[0] if got else None

    def reopen(self, src: int, conn: sqlite3.Connection) -> None:
        got = self.parts.get(src)
        if got is not None:
            got[1].reopen(conn)

    def _route(self, key: str) -> tuple["SlideIndex", str]:
        from .sources import split
        src, rel = split(key)
        idx = self.index_of(src)
        if idx is None:
            raise ValueError(f"Preparat {key} nije ni u jednom folderu preparata.")
        return idx, rel

    def path_of(self, key: str) -> Path | None:
        from .sources import split
        src, rel = split(key)
        f = self.folder_of(src)
        return Path(f.file(rel)) if f is not None else None

    def _wrap(self, src: int, slides: list[Slide]) -> list[Slide]:
        from .sources import gkey
        f = self.folder_of(src)
        many = len(self.parts) > 1
        for sl in slides:
            sl.path = Path(f.file(sl.folder)) if f is not None else None
            sl.folder, sl.src = gkey(src, sl.folder), src
            sl.where = f.name if many and f is not None else ""
        return slides

    def _all(self, call, *args, **kw) -> list[Slide]:
        from .sources import slide_twin, split
        out, seen = [], set()
        for fid, (_f, idx) in self.parts.items():
            for sl in self._wrap(fid, getattr(idx, call)(*args, **kw)):
                twin = slide_twin(split(sl.folder)[1], sl.scanned)
                if twin in seen:
                    continue
                seen.add(twin)
                out.append(sl)
        return out

    # ------------------------------------------------------------ lists
    def for_case(self, case_number: str) -> list[Slide]:
        return sorted(self._all("for_case", case_number), key=_code_order)

    def maybe_for_case(self, case_number: str, assigned: list[Slide] | None = None, minutes: int = 30,
                       same_day: bool = False) -> list[Slide]:
        assigned = assigned if assigned is not None else self.for_case(case_number)
        out = self._all("maybe_for_case", case_number, assigned, minutes, same_day)
        times = [sl.scanned for sl in assigned if sl.scanned]
        days = {t.date() for t in times}

        def rank(sl):
            if sl.scanned is None or not times:
                return (2, float("inf"), sl.folder)
            gap = min(abs((sl.scanned - t).total_seconds()) for t in times)
            return (0 if sl.scanned.date() in days else 1, gap, sl.folder)
        return sorted(out, key=rank)

    def _by_time(self, call: str, limit: int) -> list[Slide]:
        out = self._all(call, limit)
        out.sort(key=lambda sl: (sl.scanned or datetime.min, sl.folder))
        return out[-limit:]

    def unassigned(self, limit: int = 500) -> list[Slide]:
        return self._by_time("unassigned", limit)

    def unoriented_slides(self, limit: int = 500) -> list[Slide]:
        return self._by_time("unoriented_slides", limit)

    def for_check(self, limit: int = 500) -> list[Slide]:
        return self._by_time("for_check", limit)

    # ------------------------------------------------------------ numbers
    def _sum(self, call: str) -> dict:
        out: dict = {}
        for _f, idx in self.parts.values():
            for k, v in getattr(idx, call)().items():
                out[k] = out.get(k, 0) + (v or 0)
        return out

    def counts(self) -> dict:
        return self._sum("counts") or {"indexed": 0, "ocr": 0, "manual": 0, "unread": 0}

    def status(self) -> dict:
        return self._sum("status") or {"ok": 0, "failed": 0, "missing": 0}

    def failed_list(self, limit: int = 500) -> list[tuple[str, str]]:
        """C53: the failed slides of every source folder, keys as known() gives them ('<folder id>:<folder>')."""
        from .sources import gkey
        out = [(gkey(fid, f), why) for fid, (_f, idx) in self.parts.items() for f, why in idx.failed_list(limit)]
        out.sort(key=lambda t: t[0], reverse=True)
        return out[:limit]

    def unsure_counts(self) -> dict:
        return self._sum("unsure_counts") or {"case": 0, "code": 0, "both": 0}

    def third_counts(self) -> dict:
        return self._sum("third_counts") or {"waiting": 0, "done": 0, "check": 0, "unoriented": 0}

    def known(self) -> dict[str, tuple]:
        from .sources import gkey
        return {gkey(fid, k): v for fid, (_f, idx) in self.parts.items() for k, v in idx.known().items()}

    # ------------------------------------------------------------ changes (passed to the slide's folder)
    def assign(self, key: str, case_number: str | None, code: str | None, user: str | None = None,
               keep_order: bool = False) -> None:
        idx, rel = self._route(key)
        idx.assign(rel, case_number, code, user, keep_order=keep_order)

    def record_ocr(self, key: str, *args, **kw) -> None:
        idx, rel = self._route(key)
        idx.record_ocr(rel, *args, **kw)

    def record_read(self, key: str, read) -> None:
        idx, rel = self._route(key)
        idx.record_read(rel, read)

    def sync_manual(self) -> int:
        return sum(idx.sync_manual() for _f, idx in self.parts.values())

    def forget_ocr(self) -> int:
        return sum(idx.forget_ocr() for _f, idx in self.parts.values())


def plan(known: dict[str, tuple], listing: list[tuple[Path, float]], root: str | Path) -> tuple[list, list, list]:
    """(slides to read, newest first, [(folder, time)] to note, [folder] missing) for one pass over a full
    listing (SlideIndex.known() and list_slides()). A slide is read when it is new, when its time on the disk
    changed (and nobody assigned it by hand) or when reading it failed last time (those come last). It never
    stops at the first known slide: an old slide that was never read is read as well."""
    new, failed, touch = [], [], []
    seen = set()
    for p, mtime in listing:
        key = slide_key(root, p)
        seen.add(key)
        k = known.get(key)
        if k is None:
            new.append((p, mtime))
        elif k[1] in ("failed", "reread"):
            failed.append((p, mtime))
        elif k[0] is None or k[1] == "missing":
            touch.append((key, mtime))               # known from before v0.41 (or back again): not read again
        elif k[2] != "manual" and abs(k[0] - mtime) > 1:
            new.append((p, mtime))
    missing = [f for f, k in known.items() if f not in seen and k[1] != "missing"]
    return new + failed, touch, missing


def missing_numbers(slides: list[Slide]) -> dict[str, tuple[list[int], list[int]]]:
    """case -> (Kalup numbers missing, EXT numbers missing) between 1 and the highest number seen on the case's
    slides: Kalup 1, 2, 4, 8 -> [3, 5, 6, 7]. The printed cassette code is the only numbering on the label, so
    cassettes and frozen sections (EXTn) are two series per case. 00000 (a reading error on the label) and an
    unread cassette do not count; a cassette the two engines read differently counts as both, so it never
    raises an alarm by itself. Cases with nothing missing are left out."""
    seen: dict[str, tuple[set, set]] = {}
    for sl in slides:
        if not sl.case_number:
            continue
        kal, ext = seen.setdefault(sl.case_number, (set(), set()))
        codes = {sl.code} | ({sl.code_a, sl.code_b} if sl.code_unsure else set())
        for code in codes:
            code = clean_code(code)
            if not code:
                continue
            m = _EXT_RE.match(code)
            if m:
                if m.group(1):
                    ext.add(int(m.group(1)))
            elif code.isdigit() and int(code) > 0:
                kal.add(int(code))
    out = {}
    for case, (kal, ext) in seen.items():
        gaps = ([n for n in range(1, max(kal) + 1) if n not in kal] if kal else [],
                [n for n in range(1, max(ext) + 1) if n not in ext] if ext else [])
        if gaps[0] or gaps[1]:
            out[case] = gaps
    return out


def _slide(r) -> Slide:
    return Slide(r[0], None, datetime.fromisoformat(r[1]) if r[1] else None, r[2], r[3], r[4], bool(r[5]),
                 r[6], r[7], r[8], r[9], bool(r[10]), r[11], r[12], bool(r[13]), r[14], r[15], r[16], bool(r[17]),
                 six=bool(r[18]), case_a_bw=r[19], code_a_bw=r[20], case_b_bw=r[21], code_b_bw=r[22],
                 case_c_bw=r[23], code_c_bw=r[24], has_b=bool(r[25]), has_c_bw=bool(r[26]))


def readings_of(sl: "Slide") -> list[str]:
    """Every case number any engine read on the slide's label (original and black-and-white), normalised."""
    out = []
    for c in (sl.case_a, sl.case_b, sl.case_c, sl.case_a_bw, sl.case_b_bw, sl.case_c_bw):
        n = normalise_case(c) if c else None
        if n and n not in out:
            out.append(n)
    return out


def uncertain_for(sl: "Slide", case: str) -> bool:
    """C52: an unfiled, machine-read slide whose readings make it a candidate for `case`: one reading gave the
    case or one slip from it. An unfiled slide with a reading is uncertain by definition (the readings did not
    agree enough to file it)."""
    if sl.case_number or sl.source == "manual":
        return False
    return any(r == case or _one_off(r, case) for r in readings_of(sl))


def _one_off(a: str, b: str) -> bool:
    """True when two case numbers differ by one OCR slip: one character changed, added or dropped."""
    if a == b:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    if abs(len(a) - len(b)) != 1:
        return False
    short, long_ = sorted((a, b), key=len)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))


def shown_turned(slide: "Slide") -> bool:
    """Should the pictures of this slide be turned by 180° so the label reads upright? OCR decides when it
    read the label; otherwise .mrxs slides are turned (the scanner stores their pictures upside down) and
    DICOM slides are not."""
    if slide.source == "ocr":
        return slide.rotated
    return slide.rotated or (slide.path is not None and is_mrxs(slide.path))


def slide_path(root: str | Path | None, folder: str) -> Path | None:
    """Full path of a slide: v0.66 keys '3:…' name their source folder (sources.py) and are found through it
    whatever `root` is; a plain folder name is under `root`."""
    from . import sources
    if sources.split(folder)[0] is not None:
        got = sources.path_of(folder, sources.SLIDES)
        return Path(got) if got else None
    return Path(root) / folder if root else None


def attach_paths(slides: list[Slide], root: str | Path | None) -> list[Slide]:
    for s in slides:
        s.path = slide_path(root, s.folder)
    return slides


SETTLE_SECONDS = 60      # C53: a slide whose files changed this recently may still be being written by the scanner


def recently_changed(p: str | Path, seconds: float = SETTLE_SECONDS, now: float | None = None) -> bool:
    """True when the slide folder or a file in it (or the .mrxs file beside it) changed in the last `seconds`
    (by this computer's clock, either way: a share whose clock runs ahead does not hold a slide back for ever)."""
    now = time.time() if now is None else now
    d = Path(p)
    paths = [d, d.parent / (d.name + ".mrxs")]
    try:
        with os.scandir(d) as it:
            paths += [Path(e.path) for e in it]
    except OSError:
        pass
    for q in paths:
        try:
            if abs(now - q.stat().st_mtime) < seconds:
                return True
        except OSError:
            continue
    return False


def _note_damaged(p: Path, why: str) -> None:
    """C53: a damaged slide in sinoptik.log once per program run (every pass tries it again)."""
    try:
        from . import errorhook
        errorhook.log_once(("slide", str(p), why), f"Preparat {p}: nalepnica ne može da se pročita ({why}); "
                                                   "preparat je preskočen i pokušava se ponovo.")
    except Exception:                       # noqa: BLE001 - the log must never stop a pass
        pass


def read_slide(p: Path, ocr, second=None) -> SlideRead:
    """Reads one slide's label (what the background pass does for each slide). Never raises (C53): a slide whose
    files cannot be read comes back with `reason` and damaged=True, and the pass goes on with the next one."""
    if ocr is None:
        return SlideRead(reason="čitanje nalepnica nije instalirano")
    try:
        label = read_image(p, "LABEL")
    except (OSError, SlideFormatError) as e:
        _note_damaged(Path(p), str(e))
        return SlideRead(reason=f"nalepnica ne može da se pročita ({e})", damaged=True)
    except Exception as e:                  # noqa: BLE001 - whatever a broken file makes a reader raise
        why = f"{type(e).__name__}: {e}"
        _note_damaged(Path(p), why)
        return SlideRead(reason=f"nalepnica ne može da se pročita ({why})", damaged=True)
    if not label:
        return SlideRead(reason="preparat nema sliku nalepnice")
    try:
        return SlideRead(read_label(label, ocr, second, six=True))
    except Exception as e:
        return SlideRead(reason=f"greška pri čitanju ({e})")


def index_new(index: SlideIndex, root: str | Path, ocr, limit: int | None = None, stop=None, second=None,
              times: list | None = None) -> int:
    """One pass over the whole scanner folder: reads the labels of slides that are new, changed or failed last
    time (newest first), notes the rest and marks slides that are gone as missing. `ocr(jpeg_bytes,
    upside_down=False) -> list[str]` returns text lines. Returns how many labels were read; `times` (a list)
    gets the seconds each slide took (PR B: the log line per pass). C53: a slide that cannot be read is recorded
    as failed with the reason (tried again in later passes) and the pass goes on; one whose files changed in the
    last SETTLE_SECONDS and could not be read is left for the next pass without a mark (the scanner is still
    writing it)."""
    listing, complete = list_slides(root)
    todo, touch, missing = index.todo(listing, root)
    index.record_read("", SlideRead(touch=touch, missing=missing if complete else []))
    n = 0
    for p, mtime in todo[:limit] if limit else todo:
        if stop is not None and stop():
            break
        t0 = time.perf_counter()
        read = read_slide(p, ocr, second)
        if times is not None:
            times.append(time.perf_counter() - t0)
        if read.damaged and recently_changed(p):
            continue
        read.mtime = mtime
        index.record_read(slide_key(root, p), read)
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


__all__ = ["CaseKey", "Slide", "SlideIndex", "SlideFormatError", "read_image", "read_label", "parse_label_text",
           "index_new", "LabelReading", "find_slideviewer", "viewer_target", "next_code"]
