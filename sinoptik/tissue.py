"""Pieces of tissue on a scanned slide (I2, fragment count).

The low-zoom processed scan (slides.scan_tiles, the level nearest TARGET_MPP µm per pixel: a 3DHISTECH .mrxs has it as
zoom level 6, about 1800 × 4300 pixels, a few MB of tiles) is put together, every place the scanner did not scan is
background, and tissue is told from the glass by colour: stained tissue is saturated, the glass is white or grey.

    mask   saturation above 0.6 × Otsu's threshold of the scanned area (never below SAT_FLOOR), and not black
           (dirt, a pen line or the edge of the cover glass is dark and grey)
    clean  opening of OPEN_UM (lone stained pixels go), closing of CLOSE_UM (the frayed edge of one piece stays one
           piece, two pieces a little apart stay two), holes filled (a hole in fat or a crack is no new piece)
    count  connected pieces (8 neighbours); each piece's area in mm²; pieces under KEEP_MM2 are dropped

Every piece's area is kept, so the minimum area of a piece (Administrator, fragments.py) can be changed without reading
the slide again. Only numpy and OpenCV (already in the program for the label readers); no GPU, nothing leaves the
computer. The count is a help, never the truth: pieces that touch are one, a piece torn on the slide is two.
"""
from __future__ import annotations

from pathlib import Path

VERSION = 1                 # of the method: a count made by an older method is made again
TARGET_MPP = 12.0           # µm per pixel the count is made at
SAT_FLOOR = 20              # saturation (0-255) below which nothing is tissue, whatever Otsu says
OTSU_SHARE = 0.6            # of Otsu's threshold: pale tissue still counts (tried on a real H&E scan)
DARK = 40                   # value (0-255) below which a pixel is dirt or a pen line, not tissue
BLANK = 12                  # all channels below this: a place the scanner did not scan (black in the tiles)
OPEN_UM = 25.0
CLOSE_UM = 50.0
KEEP_MM2 = 0.005            # smaller pieces are not even kept


class TissueError(Exception):
    """The slide has no picture the pieces can be counted on (no low-zoom level, no scale)."""


def _kernel(um: float, mpp: float):
    import cv2
    n = max(1, round(um / mpp)) | 1
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (n, n))


def mask(img, mpp: float):
    """The tissue mask (uint8 0/1) of a BGR picture at `mpp` µm per pixel."""
    import cv2
    import numpy as np
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    sat, val = hsv[..., 1], hsv[..., 2]
    blank = img.max(axis=2) < BLANK
    scanned = sat[~blank]
    if scanned.size == 0:
        return np.zeros(sat.shape, np.uint8)
    t, _ = cv2.threshold(scanned.reshape(-1, 1), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    t = max(float(t) * OTSU_SHARE, SAT_FLOOR)      # Otsu alone splits pale mucosa into several pieces
    m = ((sat > t) & (val > DARK) & ~blank).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, _kernel(OPEN_UM, mpp))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, _kernel(CLOSE_UM, mpp))
    return _fill_holes(m)


def _fill_holes(m):
    """Holes inside a piece filled: background not reachable from the picture's edge becomes tissue."""
    import cv2
    import numpy as np
    h, w = m.shape
    padded = np.zeros((h + 2, w + 2), np.uint8)
    padded[1:-1, 1:-1] = m
    flood = padded.copy()
    cv2.floodFill(flood, np.zeros((h + 4, w + 4), np.uint8), (0, 0), 1)
    holes = (flood == 0)[1:-1, 1:-1]
    out = m.copy()
    out[holes] = 1
    return out


def piece_areas(img, mpp: float) -> list[float]:
    """Areas (mm², largest first) of the pieces of tissue on a BGR picture at `mpp` µm per pixel."""
    import cv2
    m = mask(img, mpp)
    n, _lab, stats, _c = cv2.connectedComponentsWithStats(m, connectivity=8)
    px = (mpp / 1000.0) ** 2
    areas = [round(float(stats[i, cv2.CC_STAT_AREA]) * px, 4) for i in range(1, n)]
    return sorted((a for a in areas if a >= KEEP_MM2), reverse=True)


def count(areas: list[float] | None, min_mm2: float) -> int | None:
    """How many of the pieces are at least `min_mm2` large (None: not counted)."""
    if areas is None:
        return None
    return sum(1 for a in areas if a >= min_mm2)


# ---------------------------------------------------------------- the picture of a slide

def _side_for(slide_dir: Path) -> int | None:
    """The `max_side` that makes slides.scan_tiles take the .mrxs level nearest TARGET_MPP (None: the default)."""
    from . import mrxs, slides
    if not slides.is_mrxs(slide_dir):
        return None
    levels = [lv for lv in mrxs.scan_levels(slide_dir) if lv["jpeg"] and lv.get("mpp")]
    if not levels:
        return None
    best = min(levels, key=lambda lv: abs(lv["mpp"] - TARGET_MPP))
    return max(best["width"], best["height"])


def picture(slide_dir: str | Path):
    """(BGR picture at about TARGET_MPP µm per pixel, its µm per pixel) of a slide's low-zoom scan; places that were
    not scanned are black. Raises TissueError when there is none or its scale is not known."""
    import cv2
    import numpy as np
    from . import slides
    d = Path(slide_dir)
    try:
        side = _side_for(d)
    except Exception:
        side = None
    got = slides.scan_tiles(d, side) if side else slides.scan_tiles(d)
    if not got:
        raise TissueError("preparat nema sken male uvećanja")
    w, h, tiles, info = got
    mpp = (info or {}).get("mpp")
    if not mpp:
        raise TissueError("nepoznata razmera skena")
    f = max(1.0, TARGET_MPP / float(mpp))           # scaled down to about TARGET_MPP (never up)
    W, H = max(1, round(w / f)), max(1, round(h / f))
    img = np.zeros((H, W, 3), np.uint8)
    for x, y, jpeg in tiles:
        tile = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if tile is None:
            continue
        x0, y0 = round(x / f), round(y / f)
        x1, y1 = min(W, round((x + tile.shape[1]) / f)), min(H, round((y + tile.shape[0]) / f))
        if x1 <= x0 or y1 <= y0:
            continue
        if f > 1.0:
            tile = cv2.resize(tile, (round((x + tile.shape[1]) / f) - x0, round((y + tile.shape[0]) / f) - y0),
                              interpolation=cv2.INTER_AREA)
        img[y0:y1, x0:x1] = tile[:y1 - y0, :x1 - x0]
    return img, float(mpp) * f


def slide_areas(slide_dir: str | Path) -> tuple[list[float], float]:
    """(areas of the pieces in mm², µm per pixel of the count) of one slide folder."""
    img, mpp = picture(slide_dir)
    return piece_areas(img, mpp), mpp
