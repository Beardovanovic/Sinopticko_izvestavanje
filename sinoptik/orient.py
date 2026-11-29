"""Turning a label upright before it is read (v0.60).

Bojan, 29 Nov 2026: "Absolute rule, label must be oriented in right position before reading. Nonsense reading
should suggest nonoriented slide label." Every label is brought to 0°, 90°, 180° or 270° first; RapidOCR,
Tesseract and GLM-OCR then all read the same upright picture (Tesseract reads RapidOCR's line crops of it, GLM-OCR
gets the picture turned by the stored angle). The angle is decided from evidence, strongest first:

1. a DataMatrix code on the label (the code Sinoptik prints on its slide labels, upright with the text): the
   symbol's own orientation, read by zxing-cpp when it is installed;
2. the text itself: RapidOCR at 0° finding a case number of a plausible year with the cassette line *below* it,
   read in one piece (not joined from two boxes, see slides._join_split_number) – that is how an upright label
   reads, and a turned one does not;
3. trying the other turns (180° first, then 90° and 270°) and taking the one that reads like that.

When no turn reads like a label, or two turns read different case numbers equally well, the orientation is not
established: nothing read from such a picture files the slide; it is listed for a person as "nalepnica nije
orijentisana ili je nečitljiva" with the picture and a button to turn it and read it again.

`find()` is the general part (any picture, any rules: `judge(lines)`), used for slide labels by `label()` and
open to other kinds of pictures read through ocr3 (tiles of grossing photos).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date

log = logging.getLogger(__name__)

ANGLES = (0, 90, 180, 270)            # clockwise turns that make the picture upright
MIN_SCORE = 0.8                       # RapidOCR's confidence a deciding reading must reach
MARGIN = 0.1                          # how much better one turn must read than another with a different number
WIDE = 1.5                            # an upright case-number line is at least this much wider than tall

# how the angle was decided (stored with the slide)
BY_CODE, BY_TEXT, BY_TRIES, BY_PERSON, BY_PAIR = "kod", "tekst", "okretanje", "osoba", "dva čitanja"
NOT_ORIENTED = "nalepnica nije orijentisana ili je nečitljiva"


@dataclass
class Try:
    """What one turn read: `key` is what the reading says (a case number), `good` whether it reads like an
    upright label, `rank` how well (higher is better)."""
    angle: int
    lines: list = field(default_factory=list)
    key: str | None = None
    good: bool = False
    rank: tuple = ()
    info: dict = field(default_factory=dict)


@dataclass
class Orientation:
    angle: int | None                  # None = not established
    how: str                           # BY_* or NOT_ORIENTED
    tries: dict = field(default_factory=dict)      # angle -> Try

    @property
    def chosen(self) -> Try | None:
        return self.tries.get(self.angle) if self.angle is not None else None


# ---------------------------------------------------------------- pictures

def turn_image(img, angle: int):
    """A BGR picture (numpy) turned clockwise by `angle` (0/90/180/270)."""
    import cv2
    angle %= 360
    if angle == 90:
        return cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
    if angle == 180:
        return cv2.rotate(img, cv2.ROTATE_180)
    if angle == 270:
        return cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return img


def turn_jpeg(jpeg: bytes, angle: int) -> bytes | None:
    """The JPEG turned clockwise by `angle`; the same bytes for 0°; None when it is not a picture."""
    if not angle % 360:
        return jpeg
    try:
        import cv2
        import numpy as np
        img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return None
        ok, enc = cv2.imencode(".jpg", turn_image(img, angle), [cv2.IMWRITE_JPEG_QUALITY, 95])
        return enc.tobytes() if ok else None
    except Exception as e:                         # v0.60.1: a broken OpenCV is said in the log
        log.warning("Slika ne može da se okrene za %d°: %r", angle, e)
        return None


def code_angle(jpeg: bytes) -> int | None:
    """The turn that makes a DataMatrix code on the picture upright (zxing-cpp), None without one."""
    try:
        import cv2
        import numpy as np
        import zxingcpp
    except ImportError:
        return None
    try:
        img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
        if img is None:
            return None
        found = [b for b in zxingcpp.read_barcodes(img, formats=zxingcpp.BarcodeFormat.DataMatrix) if b.valid]
    except Exception:
        return None
    if len(found) != 1:
        return None
    b = found[0]
    turned = getattr(b, "rotation", None)          # zxing-cpp 3 (orientation is deprecated there)
    if turned is None:
        turned = b.orientation
    return (-int(round(turned / 90.0)) * 90) % 360


# ---------------------------------------------------------------- the general rule

def find(read, judge, first: Try | None = None, prefer: int | None = None, angles=ANGLES) -> Orientation:
    """The upright turn of a picture. `read(angle) -> lines` reads it turned, `judge(angle, lines) -> Try`.
    `first`: the 0° reading if already made; `prefer`: an angle the picture's code points to (tried first and
    taken when it reads well); `angles`: the turns that can be tried."""
    tries: dict[int, Try] = {}

    def look(angle: int) -> Try:
        if angle not in tries:
            tries[angle] = first if angle == 0 and first is not None else judge(angle, read(angle))
        return tries[angle]

    order = [a for a in ([prefer] if prefer is not None else []) + [0, 180, 90, 270] if a in angles]
    order = list(dict.fromkeys(order))
    if prefer is not None and prefer in angles:
        t = look(prefer)
        if t.good:
            return Orientation(prefer, BY_CODE, tries)
    t0 = look(0)
    if t0.good and t0.rank[0] == 1 and prefer in (None, 0):    # read in one piece, not joined from two boxes
        return Orientation(0, BY_TEXT, tries)
    for a in order:
        if a == 0:
            continue
        t = look(a)
        if t.good and t.rank >= (1, 1):          # read in one piece with the code below: no doubt left
            break
    return decide(tries)


def decide(tries: dict[int, Try]) -> Orientation:
    """Among the turns that read well: the best one, unless a turn reading another number is about as good."""
    good = sorted((t for t in tries.values() if t.good), key=lambda t: t.rank, reverse=True)
    if not good:
        return Orientation(None, NOT_ORIENTED, tries)
    best = good[0]
    rival = next((t for t in good[1:] if t.key != best.key), None)
    if rival is not None and not _clearly_better(best.rank, rival.rank):
        return Orientation(None, NOT_ORIENTED, tries)
    return Orientation(best.angle, BY_TRIES if best.angle else BY_TEXT, tries)


def _clearly_better(a: tuple, b: tuple) -> bool:
    if a[:-1] != b[:-1]:
        return a[:-1] > b[:-1]
    return a[-1] - b[-1] >= MARGIN


# ---------------------------------------------------------------- slide labels

def plausible_year(yy: str, today: date | None = None) -> bool:
    """A case year a label can carry: not after next year (an upside-down '26' reads '97')."""
    try:
        y = int(yy)
    except (TypeError, ValueError):
        return False
    return 0 <= y <= ((today or date.today()).year % 100) + 1


def judge_label(angle: int, lines: list) -> Try:
    """How well a slide label reads at this turn: a case number of a plausible year, the code line below it
    (not above: that is a label upside down), read in one piece, with RapidOCR's confidence."""
    from . import slides as S
    text = [str(ln) for ln in lines]
    case, code, flipped = S.parse_label_text(text)
    plain = S.parse_label_text(text, join=False)[0]
    joined = case is not None and plain != case
    from .casenum import tidy
    used = [ln for ln in lines if case and (case.split("/")[0] in tidy(str(ln), ocr=True).replace(" ", "")
                                            or (code and code in tidy(str(ln), ocr=True).replace(" ", "")))]
    scores = [float(getattr(ln, "score", 1.0)) for ln in (used or lines)] or [0.0]
    score = min(scores)                            # the lines the case number and the code came from
    year_ok = case is not None and plausible_year(case.split("/")[1])
    upright = all(_wide(ln) for ln in used)        # RapidOCR also reads a line standing on its side: not upright
    good = case is not None and year_ok and not flipped and upright and score >= MIN_SCORE
    rank = (0 if joined else 1, 1 if code is not None else 0, round(score, 3))
    return Try(angle, list(lines), case, good, rank,
               {"case": case, "code": code, "flipped": flipped, "joined": joined, "score": score, "upright": upright})


def _wide(line) -> bool:
    """A printed line of a case number lies wider than tall; one standing on its side means the picture is turned
    by 90°. Lines without a picture (plain text) count as wide."""
    crop = getattr(line, "crop", None)
    shape = getattr(crop, "shape", None)
    if not shape or len(shape) < 2:
        return True
    return shape[1] >= WIDE * shape[0]


def label(jpeg: bytes, ocr, first_lines: list | None = None) -> Orientation:
    """The upright turn of a slide label read by RapidOCR `ocr(jpeg, upside_down=False) -> lines`. A picture that
    cannot be decoded (tests) is turned only by 180°, through `upside_down`."""
    turnable = turn_jpeg(jpeg, 90) is not None

    def read(angle: int) -> list:
        try:
            if angle == 0:
                return list(ocr(jpeg))
            if angle == 180:
                return list(ocr(jpeg, upside_down=True))
            turned = turn_jpeg(jpeg, angle)
            return list(ocr(turned)) if turned is not None else []
        except Exception:
            return []

    first = judge_label(0, first_lines) if first_lines is not None else None
    prefer = code_angle(jpeg) if turnable else None
    return find(read, judge_label, first, prefer, ANGLES if turnable else (0, 180))


def picture(jpeg: bytes, judge, ocr_read=None) -> Orientation:
    """Any other picture read through ocr3 (a tile of a grossing photo, v0.59): the turn at which `judge(angle,
    lines) -> Try` says it reads like what is looked for; RapidOCR reads it by default. The angle found goes to
    ocr3.enqueue([(item, priority, angle)]) so GLM-OCR reads the same upright picture."""
    if ocr_read is None:
        from . import ocr as _ocr
        ocr_read = _ocr.read_label_lines

    def read(angle: int) -> list:
        turned = turn_jpeg(jpeg, angle)
        try:
            return list(ocr_read(turned)) if turned is not None else []
        except Exception:
            return []
    return find(read, judge, prefer=code_angle(jpeg), angles=ANGLES if turn_jpeg(jpeg, 90) is not None else (0,))
