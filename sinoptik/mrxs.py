"""3DHISTECH .mrxs slides: reading the label (barcode area), macro and preview images (v0.31).

A .mrxs slide is a small `<name>.mrxs` file plus a folder `<name>\\` with Slidedat.ini, Index.dat and Data*.dat.
Only Slidedat.ini, a few bytes of Index.dat and one small JPEG from a Data file are read – never the slide.
The format follows OpenSlide (src/openslide-vendor-mirax.c).
"""
from __future__ import annotations

import configparser
import struct
from pathlib import Path


class SlideFormatError(Exception):
    pass


# associated images in Slidedat.ini ([HIERARCHICAL] NONHIER_x_NAME = "Scan data layer")
# label = glass label, macro = overview of the tissue area, preview = smaller overview,
# whole = photo of the whole glass with the label (newer scanner software)
LABEL, MACRO, PREVIEW, WHOLE = "label", "macro", "preview", "whole"
_LAYER_VALUES = {MACRO: ("ScanDataLayer_SlideThumbnail", "THUMBNAIL_IMAGE_TYPE"),
                 LABEL: ("ScanDataLayer_SlideBarcode", "BARCODE_IMAGE_TYPE"),
                 PREVIEW: ("ScanDataLayer_SlidePreview", "PREVIEW_IMAGE_TYPE"),
                 WHOLE: ("ScanDataLayer_WholeSlide", "WHOLE_SLIDE_IMAGE_TYPE")}
_INDEX_VERSION = b"01.02"
_SLIDEDAT_MAX = 1 << 20
_IMAGE_MAX = 32 << 20                 # an associated JPEG is ~50–500 KB; anything huge is a broken index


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


def read_associated(mrxs: str | Path, which: str = LABEL, locate_only: bool = False):
    """JPEG bytes of the label, macro or preview image of a .mrxs slide; None if the slide has no such image.
    Raises OSError (share not reachable) or SlideFormatError (incomplete scan, unknown format)."""
    p = Path(mrxs)
    data_dir = p if p.suffix.lower() != ".mrxs" else p.with_suffix("")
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
    if locate_only:
        return files[fileno], position, size
    with open(data_dir / files[fileno], "rb") as d:
        d.seek(position)
        data = d.read(size)
    if len(data) != size or not data.startswith(b"\xff\xd8"):
        raise SlideFormatError("Slika u preparatu nije JPEG")
    return data




# ---------------------------------------------------------------- scan details from Slidedat.ini

def _get(cp, section, key) -> str | None:
    try:
        v = cp[section][key].strip().strip('"')
    except KeyError:
        return None
    return v or None


def _num(text) -> float | None:
    try:
        return float(str(text).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _section_of(cp, value: str) -> str | None:
    """Slidedat section that describes a non-hierarchical record (e.g. the whole-slide photo)."""
    h = cp["HIERARCHICAL"] if "HIERARCHICAL" in cp else {}
    for k, v in h.items():
        if v.strip() == value and k.startswith("NONHIER_") and "_VAL_" in k and not k.endswith("_SECTION"):
            return h.get(k + "_SECTION", "").strip() or None
    return None


def slide_info(mrxs: str | Path) -> dict:
    """What the scanner wrote about the slide (only Slidedat.ini is read). Missing values are left out.
    Keys: created, finished, scanner, software, objective, mpp, area_mm, scan_seconds, fields, slide_type,
    disk_bytes, images (names of the associated images present)."""
    p = Path(mrxs)
    data_dir = p if p.suffix.lower() != ".mrxs" else p.with_suffix("")
    cp = _read_slidedat(data_dir)
    g = "GENERAL"
    info: dict = {}
    if _get(cp, g, "SLIDE_CREATIONDATETIME"):
        info["created"] = _get(cp, g, "SLIDE_CREATIONDATETIME")
    if _get(cp, g, "SLIDE_CREATION_FINISHED"):
        info["finished"] = _get(cp, g, "SLIDE_CREATION_FINISHED").lower() == "true"
    n0 = "NONHIERLAYER_0_SECTION"
    for key, name in (("scanner", "SCANNER_HARDWARE_VERSION"), ("software", "SCANNER_SOFTWARE_VERSION")):
        if _get(cp, n0, name):
            info[key] = _get(cp, n0, name)
    mag, obj = _get(cp, g, "OBJECTIVE_MAGNIFICATION"), _get(cp, g, "OBJECTIVE_NAME")
    if mag or obj:
        info["objective"] = " ".join(x for x in (f"{mag}×" if mag else "", obj or "") if x)
    level0 = _get(cp, "HIERARCHICAL", "HIER_0_VAL_0_SECTION") or "LAYER_0_LEVEL_0_SECTION"
    mx, my = _num(_get(cp, level0, "MICROMETER_PER_PIXEL_X")), _num(_get(cp, level0, "MICROMETER_PER_PIXEL_Y"))
    if mx:
        info["mpp"] = (mx, my or mx)
    st = "NONHIERLAYER_2_LEVEL_0_SECTION"
    pre = "COMPRESSED_STITCHING_ORIG_SLIDE_SCANNED_AREA_IN_PIXELS__"
    box = [_num(_get(cp, st, pre + k)) for k in ("LEFT", "TOP", "RIGHT", "BOTTOM")]
    if mx and None not in box and box[2] > box[0] and box[3] > box[1]:
        info["area_mm"] = ((box[2] - box[0]) * mx / 1000, (box[3] - box[1]) * (my or mx) / 1000)
    secs = _num(_get(cp, n0, "SCANNING_TIME_IN_SEC"))
    if secs is not None:
        info["scan_seconds"] = int(secs)
    fov = _num(_get(cp, n0, "SCANNED_FOV_COUNT"))
    if fov is not None:
        info["fields"] = int(fov)
    if _get(cp, g, "SLIDE_TYPE"):
        info["slide_type"] = _get(cp, g, "SLIDE_TYPE").replace("SLIDE_TYPE_", "").lower()
    try:
        files = [_get(cp, "DATAFILE", f"FILE_{i}") for i in range(int(_get(cp, "DATAFILE", "FILE_COUNT") or 0))]
        info["disk_bytes"] = sum((data_dir / f).stat().st_size for f in files if f and (data_dir / f).is_file())
    except (OSError, ValueError):
        pass
    info["images"] = [k for k, (value, _) in _LAYER_VALUES.items() if _section_of(cp, value)]
    return info
