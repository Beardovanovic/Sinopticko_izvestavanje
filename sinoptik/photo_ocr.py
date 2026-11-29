"""Text on grossing photos (v0.62.0): the digits of the printed photo tag („Oznaka za fotografiju”) and a cassette
or slide label lying in the picture, read when the photo has no number in its name and no printed code could be
decoded (a blurred or half-covered code, the tag turned away from the light).

The same rules as for slide labels (Bojan, 29 Nov 2026):

* „label must be oriented in right position before reading”: every piece of the photo that looks like text (a
  tile) is turned upright first by the shared rule (orient.py, through slides.read_label); a tile whose upright
  position is not established gives nothing, and nonsense at every turn means not oriented, never a number;
* every tile is read by RapidOCR, then Tesseract on RapidOCR's lines of the upright tile, then GLM-OCR through
  the shared third-reading queue (ocr3, kind „photo_tile”, with the angle, so the model reads the same upright
  picture); a case number counts on two of three (slides.decide); RapidOCR alone or GLM-OCR alone never;
* nothing leaves the hospital network: the tiles are read on this computer and on the computers that read the
  queue (storage PC, strong PC), from the shared photo folder.

What the readers agree on is the photo's „ocr” evidence for photo_assign (source „tekst nalepnice”). Two tiles of
one photo that agree on different cases give no evidence: such a photo is for a person.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field

KIND = "photo_tile"                   # ocr3 kind; item = 'rel#x,y,w,h' (pixels of the photo as it is on disk)
SEARCH_SIDE = 2000                    # px: the whole photo is searched for text at this size
MAX_TILES = 3                         # tiles read per photo (the ones with most digits first)
TILE_SIDE = 1600                      # px: a tile larger than this is made smaller before it is read
MIN_DIGITS = 3                        # a piece of text with fewer digits is not a case number
TALL = 1.5                            # a line this much taller than wide stands on its side (turned by 90°)
PAD = 1.2                             # margin around a block of text, in heights of its tallest line
_DIGIT = re.compile(r"\d")


@dataclass
class Tile:
    box: tuple                        # (x, y, w, h) in the photo's own pixels
    angle: int | None = None          # the upright turn; None = not established (the tile gives nothing)
    a: tuple | None = None            # (case, code) RapidOCR
    b: tuple | None = None            # (case, code) Tesseract; None = it did not run
    c: tuple | None = None            # (case, code) GLM-OCR; None = not read yet
    text: str = ""
    q: str = ""                       # when it was put in the GLM-OCR queue (ocr3 queued_at)

    def verdict(self) -> str | None:
        """The case number of this tile by the two-of-three rule; None without one, or when marked za proveru."""
        if self.angle is None:
            return None
        from .slides import decide
        case, _code, _unsure, check = decide(self.a, self.b, self.c)
        return None if check else case

    def to_json(self) -> dict:
        return {"box": list(self.box), "angle": self.angle, "a": self.a, "b": self.b, "c": self.c,
                "text": self.text[:500], "q": self.q}

    @classmethod
    def from_json(cls, d: dict) -> "Tile":
        t = lambda v: tuple(v) if v is not None else None        # noqa: E731
        return cls(tuple(d.get("box") or (0, 0, 0, 0)), d.get("angle"), t(d.get("a")), t(d.get("b")),
                   t(d.get("c")), d.get("text") or "", d.get("q") or "")


@dataclass
class PhotoText:
    tiles: list = field(default_factory=list)

    def cases(self) -> list[str]:
        out = []
        for t in self.tiles:
            v = t.verdict()
            if v and v not in out:
                out.append(v)
        return out

    def agreed(self) -> str:
        """'10926/26' when the tiles that give a number all give the same one; '' otherwise."""
        found = self.cases()
        return found[0] if len(found) == 1 else ""

    def dumps(self) -> str:
        return json.dumps([t.to_json() for t in self.tiles], ensure_ascii=False)

    @classmethod
    def loads(cls, text: str | None) -> "PhotoText":
        try:
            return cls([Tile.from_json(d) for d in json.loads(text or "[]")])
        except (ValueError, TypeError, AttributeError):
            return cls()


# ---------------------------------------------------------------- items of the queue

def item(rel: str, box) -> str:
    x, y, w, h = (int(v) for v in box)
    return f"{rel}#{x},{y},{w},{h}"


def split(it: str) -> tuple[str, tuple]:
    rel, _, box = it.rpartition("#")
    return rel, tuple(int(v) for v in box.split(","))


# ---------------------------------------------------------------- pictures

def _decode(path):
    try:
        import cv2
        import numpy as np
        with open(path, "rb") as f:          # cv2.imread does not open paths with č, ć, š … on Windows
            data = f.read()
        return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    except (OSError, ImportError, ValueError):
        return None


def crop_jpeg(img, box) -> bytes | None:
    import cv2
    h, w = img.shape[:2]
    x, y, bw, bh = box
    x0, y0, x1, y1 = max(0, int(x)), max(0, int(y)), min(w, int(x + bw)), min(h, int(y + bh))
    if x1 - x0 < 8 or y1 - y0 < 8:
        return None
    crop = img[y0:y1, x0:x1]
    side = max(crop.shape[:2])
    if side > TILE_SIDE:
        f = TILE_SIDE / side
        crop = cv2.resize(crop, (max(1, int(crop.shape[1] * f)), max(1, int(crop.shape[0] * f))),
                          interpolation=cv2.INTER_AREA)
    ok, enc = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 95])
    return enc.tobytes() if ok else None


def load(root, it: str) -> bytes | None:
    """ocr3 Kind.load: the tile of the photo, as it is on disk (the worker turns it by the stored angle)."""
    rel, box = split(it)
    path = os.path.join(str(root), *rel.split("/"))
    if not os.path.exists(path):
        raise OSError(f"nema fotografije {rel}")
    img = _decode(path)
    if img is None:
        raise ValueError("fotografija ne može da se pročita")
    return crop_jpeg(img, box)


def parse(lines):
    from .slides import parse_label_text
    return parse_label_text([str(ln) for ln in lines])[:2]


def root(conn):
    from . import indexshare
    from .ocr3 import _setting
    from .photos import SETTING_KEY
    return indexshare.local_path(_setting(conn, SETTING_KEY))


# ---------------------------------------------------------------- finding the text

def _boxes(lines, scale: float) -> list[tuple]:
    """(x0, y0, x1, y1, digits) of RapidOCR's lines that may be part of a tag or a label, in photo pixels. A line
    standing on its side counts as well: its text is nonsense until the tile is turned."""
    out = []
    for ln in lines:
        crop = getattr(ln, "crop", None)
        shape = getattr(crop, "shape", None)
        if not shape:
            continue
        x0, y0 = float(getattr(ln, "left", 0.0)), float(getattr(ln, "top", 0.0))
        x1, y1 = x0 + shape[1], max(float(getattr(ln, "bottom", 0.0)), y0 + shape[0] * 0.5)
        digits = len(_DIGIT.findall(str(ln)))
        tall = shape[0] >= TALL * shape[1]
        if digits >= MIN_DIGITS or tall:
            out.append((x0 / scale, y0 / scale, x1 / scale, y1 / scale, digits))
    return out


def _blocks(boxes: list[tuple]) -> list[tuple]:
    """Lines near each other (within one line's size) are one block: a tag or a label."""
    blocks = [list(b[:4]) + [b[4], min(b[2] - b[0], b[3] - b[1])] for b in boxes]
    # [x0, y0, x1, y1, digits, line size]: the size is the line's height (its width when it stands on its side)
    merged = True
    while merged:
        merged = False
        for i in range(len(blocks)):
            for j in range(i + 1, len(blocks)):
                a, b = blocks[i], blocks[j]
                gap = max(a[5], b[5])
                if (a[0] - gap <= b[2] and b[0] - gap <= a[2] and a[1] - gap <= b[3] and b[1] - gap <= a[3]):
                    blocks[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]),
                                 a[4] + b[4], max(a[5], b[5])]
                    del blocks[j]
                    merged = True
                    break
            if merged:
                break
    return [tuple(b) for b in blocks]


def find_tiles(img, read=None) -> list[tuple]:
    """(x, y, w, h) of up to MAX_TILES pieces of the photo with text that may be a case number, most digits
    first. `read(small_bgr) -> lines` is RapidOCR; it looks at the photo as it is and turned by 90°, so text in
    any of the four positions is found (what is read there does not count: the tile is read again upright)."""
    import cv2
    if read is None:
        from . import ocr
        if not ocr.available():
            return []
        read = ocr.ENGINE_A.read_lines
    h, w = img.shape[:2]
    scale = min(1.0, SEARCH_SIDE / max(h, w))
    small = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA) if scale < 1 else img
    boxes = []
    sh = small.shape[0]
    for turn in (0, 90):            # RapidOCR does not read a line standing on its side: look at the photo turned too
        try:
            lines = list(read(small if not turn else cv2.rotate(small, cv2.ROTATE_90_CLOCKWISE)))
        except Exception:
            continue
        for u0, v0, u1, v1, digits in _boxes(lines, scale):
            if turn:                # back to the photo: (u, v) in the turned picture is (v, height - u)
                u0, v0, u1, v1 = v0, sh / scale - u1, v1, sh / scale - u0
            boxes.append((u0, v0, u1, v1, digits))
    out = []
    for x0, y0, x1, y1, digits, size in sorted(_blocks(boxes), key=lambda b: -b[4])[:MAX_TILES]:
        pad = PAD * size
        bx0, by0 = max(0.0, x0 - pad), max(0.0, y0 - pad)
        bx1, by1 = min(float(w), x1 + pad), min(float(h), y1 + pad)
        side = max(bx1 - bx0, by1 - by0)      # square: the same margin whichever way the tile is turned
        cx, cy = (bx0 + bx1) / 2, (by0 + by1) / 2
        bx0, by0 = max(0.0, cx - side / 2), max(0.0, cy - side / 2)
        bx1, by1 = min(float(w), bx0 + side), min(float(h), by0 + side)
        out.append((int(bx0), int(by0), int(bx1 - bx0), int(by1 - by0)))
    return out


_PLAIN = None                         # RapidOCR without its own 180° turning of lines (see upright())


def _plain_cases(jpeg: bytes) -> list[tuple]:
    """(case, score) read by RapidOCR without its line classifier: a line upside down then reads as nonsense."""
    global _PLAIN
    import cv2
    import numpy as np
    from .casenum import tidy
    from .slides import parse_label_text
    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return []
    if _PLAIN is None:
        from rapidocr import RapidOCR
        _PLAIN = RapidOCR(params={"Global.log_level": "error", "Global.use_cls": False})
    out = _PLAIN(img)
    found = []
    for text, score in zip(out.txts or (), out.scores or ()):
        case = parse_label_text([tidy(str(text), ocr=True)])[0]
        if case:
            found.append((case, float(score)))
    return found


def upright(jpeg: bytes, angle: int, case: str | None, plain=None) -> int:
    """The turn of a tile, checked once more for a half turn. RapidOCR turns a line that is upside down by
    itself, so a tile read well at `angle` may still be upside down there – and GLM-OCR would get it so. Read
    without that help, the upright position is the one where the number reads (better) – kept as it is when it
    reads at neither. `plain(jpeg) -> [(case, score)]` replaces the reader in tests."""
    from .orient import turn_jpeg
    if not case:
        return angle
    plain = plain or _plain_cases

    def score(a: int) -> float:
        turned = turn_jpeg(jpeg, a)
        try:
            return max((s for c, s in plain(turned) if c == case), default=0.0) if turned else 0.0
        except Exception:
            return 0.0
    here, other = score(angle), score((angle + 180) % 360)
    return (angle + 180) % 360 if other > here else angle


def read_photo(path, ocr_lines=None, second=None, find=None, plain=None) -> PhotoText:
    """Every tile of the photo, turned upright and read by RapidOCR and Tesseract (orient.py through
    slides.read_label). `ocr_lines(jpeg, upside_down=False)`, `second(line)`, `find(img)` replace the engines in
    tests."""
    from . import slides as S
    if ocr_lines is None or second is None:
        from . import ocr
        ocr_lines = ocr_lines or (ocr.read_label_lines if ocr.available() else None)
        second = second or ocr.second_engine()
    img = _decode(path)
    if img is None or ocr_lines is None:
        return PhotoText()
    found = find(img) if find is not None else find_tiles(img)
    tiles = []
    for box in found:
        jpeg = crop_jpeg(img, box)
        if jpeg is None:
            continue
        r = S.read_label(jpeg, ocr_lines, second)
        if r.angle is None:                     # not oriented: nothing read from it counts
            tiles.append(Tile(tuple(box), None, None, None, None, r.text))
            continue
        angle = upright(jpeg, r.angle, r.case, plain) if (plain or _plain_ready()) else r.angle
        tiles.append(Tile(tuple(box), angle, (r.case, r.code), (r.case_b, r.code_b) if r.second else None,
                          None, r.text))
    return PhotoText(tiles)



def _plain_ready() -> bool:
    try:
        import rapidocr  # noqa: F401
        return True
    except ImportError:
        return False


def keys_of(case: str) -> str:
    """'10926/26' -> the photo index's keys text ('10926/2026')."""
    from .photo_assign import case_keys, keys_text
    return keys_text(case_keys(case))
