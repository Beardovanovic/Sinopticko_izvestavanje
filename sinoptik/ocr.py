"""Reading the printed case number from a slide label, offline (v0.31; two engines since v0.32.2; spaces do not matter since v0.39.1).

Engine A, RapidOCR (PP-OCRv6 ONNX models inside the `rapidocr` package, run by onnxruntime, which dictation already
uses), finds the text lines on the label and reads them. Engine B, Tesseract 5 (tesseract/ folder of the portable
version, English tessdata_best model), reads the same line crops once more, one line at a time, with only the
characters a label can have. slides.read_label compares the two readings: a case number both engines read the
same is accepted, anything else waits in Nerazvrstani for a person. Since v0.76 (Bojan, 2 Dec 2026) every engine also
reads the black-and-white picture of the label (bw_picture) and six readings decide (slides.consensus).

If Tesseract is missing or does not start, nothing is filed by OCR (v0.60; before, engine A decided alone) and
Provera i dijagnostika says so. Since v0.60 the label is turned upright first (orient.py) and GLM-OCR reads it a
third time (ocr3.py). Nothing leaves the computer. Handwriting is not reliable: such labels give no case number.

Both engines stay behind small interfaces (`RapidEngine.read_lines`, `TesseractEngine.read_line`) so one can be
replaced without touching the rest.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path

from .casenum import tidy

log = logging.getLogger(__name__)

MIN_SCORE = 0.6           # lines engine A reads with less confidence are ignored
# PR B (speed review, 6 Dec 2026): rapidocr's own default is every processor core (intra_op_num_threads -1), which
# on the Storage PC competes with the file sharing that serves the scanned slides. Two threads read a label a bit
# more slowly; the 2-minute indexing rhythm still empties the backlog.
RAPID_PARAMS = {"Global.log_level": "error",
                "EngineConfig.onnxruntime.intra_op_num_threads": 2,
                "EngineConfig.onnxruntime.inter_op_num_threads": 1}
MAX_SIDE = 1200           # labels are ~1700×1300: smaller is faster and reads as well
APP_DIR = Path(__file__).resolve().parents[1]           # Sinoptik/ (portable) or the repository
CASE_CHARS = "0123456789/-"
EXT_CASE_CHARS = CASE_CHARS + "EXT"   # 'EXT 10926/26': ex tempore label with the case number
CODE_CHARS = "0123456789EXT"          # cassette 000002, 00000, ex tempore 0EXT2: only these are printed
_CASE_LIKE = re.compile(r"[0-9Oo]{1,7}\s*[/-]\s*[0-9Oo]{2}")
_CASE_NO_SLASH = re.compile(r"\s*(?:[0O]*EXT)?\s*[0-9O][0-9O\s]*\s[0-9O]{2}\s*", re.I)   # '10926   26': '/' unseen


@dataclass
class Line:
    """One text line found by engine A. `crop` is the line's image (numpy, BGR) for engine B."""
    text: str
    score: float = 1.0
    top: float = 0.0
    crop: object = field(default=None, repr=False)
    left: float = 0.0
    bottom: float = 0.0

    def __str__(self) -> str:
        return self.text


# ---------------------------------------------------------------- engine A: RapidOCR

class RapidEngine:
    """RapidOCR: `rapidocr` 3.x (PP-OCRv6) when installed, else the older `rapidocr_onnxruntime` (PP-OCRv4)."""

    def __init__(self):
        self._engine = None
        self._kind = None
        self._lock = threading.Lock()

    @staticmethod
    def version() -> str | None:
        try:
            import rapidocr  # noqa: F401
            try:
                from importlib.metadata import version
                ver = version("rapidocr")
            except Exception:
                ver = "3"
            return f"RapidOCR {ver} (PP-OCRv6)"
        except Exception:
            pass
        try:
            import rapidocr_onnxruntime  # noqa: F401
            return "RapidOCR 1.x (PP-OCRv4)"
        except Exception:
            return None

    def available(self) -> bool:
        return self.version() is not None

    def _load(self):
        try:
            from rapidocr import RapidOCR
            self._engine, self._kind = RapidOCR(params=RAPID_PARAMS), "v3"
        except ImportError:
            from rapidocr_onnxruntime import RapidOCR
            self._engine, self._kind = RapidOCR(), "v1"

    def read_lines(self, img) -> list[Line]:
        """Text lines of a BGR image, top to bottom, each with its crop."""
        import numpy as np
        with self._lock:
            if self._engine is None:
                self._load()
            out = self._engine(img)
        if self._kind == "v3":
            boxes = out.boxes if out.boxes is not None else []
            found = zip(boxes, out.txts or (), out.scores or ())
        else:
            found = ((b, t, s) for b, t, s in (out[0] or []))
        boxes = []
        for box, text, score in found:
            try:
                if float(score) < MIN_SCORE:
                    continue
                b = np.asarray(box, dtype=float)
                x0, y0 = b.min(axis=0)
                x1, y1 = b.max(axis=0)
            except (TypeError, ValueError):
                continue
            boxes.append((float(x0), float(y0), float(x1), float(y1), str(text), float(score)))
        return [_crop_line(img, row) for row in same_line_groups(boxes)]


def same_line_groups(boxes: list[tuple]) -> list[list[tuple]]:
    """Boxes (x0, y0, x1, y1, text, score) -> text lines, top to bottom, each line's boxes left to right.
    RapidOCR often finds '10926' and '/26' as two boxes when there is a gap between them: boxes that overlap
    in height by at least half of the lower one are on the same printed line. Different lines are never joined."""
    rows: list[list[tuple]] = []
    for bx in sorted(boxes, key=lambda b: b[1]):
        for row in rows:
            top, bottom = min(b[1] for b in row), max(b[3] for b in row)
            overlap = min(bottom, bx[3]) - max(top, bx[1])
            if overlap >= 0.5 * min(bottom - top, bx[3] - bx[1]):
                row.append(bx)
                break
        else:
            rows.append([bx])
    return [sorted(row, key=lambda b: b[0]) for row in rows]


def _crop_line(img, row: list[tuple]) -> Line:
    h, w = img.shape[:2]
    x0, y0 = min(b[0] for b in row), min(b[1] for b in row)
    x1, y1 = max(b[2] for b in row), max(b[3] for b in row)
    pad = max(2, int((y1 - y0) * 0.15))
    crop = img[max(0, int(y0) - pad):min(h, int(y1) + pad), max(0, int(x0) - pad):min(w, int(x1) + pad)]
    return Line(" ".join(b[4] for b in row), min(b[5] for b in row), y0, crop.copy(), x0, y1)


# ---------------------------------------------------------------- engine B: Tesseract

def _bundled() -> tuple[Path | None, Path | None]:
    d = APP_DIR / "tesseract"
    exe = d / ("tesseract.exe" if os.name == "nt" else "tesseract")
    data = d / "tessdata"
    return (exe if exe.is_file() else None), (data if (data / "eng.traineddata").is_file() else None)


class TesseractEngine:
    """Tesseract 5 run as a program (no Python binding needed): the portable version's tesseract/ folder,
    SINOPTIK_TESSERACT / SINOPTIK_TESSDATA, or tesseract on PATH."""

    def __init__(self, exe: str | Path | None = None, tessdata: str | Path | None = None):
        b_exe, b_data = _bundled()
        self.exe = Path(exe) if exe else (Path(os.environ["SINOPTIK_TESSERACT"]) if os.environ.get("SINOPTIK_TESSERACT")
                                          else b_exe or (Path(p) if (p := shutil.which("tesseract")) else None))
        self.tessdata = Path(tessdata) if tessdata else (Path(os.environ["SINOPTIK_TESSDATA"])
                                                         if os.environ.get("SINOPTIK_TESSDATA") else b_data)
        self._checked: tuple[bool, str] | None = None
        self._lock = threading.Lock()

    def _run(self, args: list[str], data: bytes | None = None, timeout: float = 15) -> subprocess.CompletedProcess:
        from .background import low_priority_flags  # no console window; below normal priority, as GLM-OCR
        return subprocess.run([str(self.exe), *args], input=data, capture_output=True, timeout=timeout,
                              creationflags=low_priority_flags())

    def check(self) -> tuple[bool, str]:
        """(works, description), worked out once: the program starts and has the English model."""
        with self._lock:
            if self._checked is None:
                self._checked = self._check()
            return self._checked

    def _check(self) -> tuple[bool, str]:
        if self.exe is None or not self.exe.is_file():
            return False, "Tesseract nije pronađen (folder tesseract uz program)"
        try:
            p = self._run(["--version"], timeout=20)
            ver = (p.stdout or p.stderr).decode("utf-8", "replace").splitlines()[0].strip()
            args = ["--list-langs"] + (["--tessdata-dir", str(self.tessdata)] if self.tessdata else [])
            langs = self._run(args, timeout=20).stdout.decode("utf-8", "replace").split()
        except (OSError, subprocess.SubprocessError, IndexError) as e:
            return False, f"Tesseract ne može da se pokrene ({e})"
        if "eng" not in langs:
            return False, f"{ver}: nema modela eng.traineddata"
        return True, ver.replace("tesseract", "Tesseract")

    def available(self) -> bool:
        return self.check()[0]

    def read_line(self, crop, chars: str) -> str | None:
        """One text line (single-line mode) with only `chars`. '' = nothing read; None = Tesseract failed."""
        import cv2
        if crop is None or getattr(crop, "size", 0) == 0:
            return ""
        g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
        f = max(1.0, 64 / max(1, g.shape[0]))                     # text about 40 px high reads best
        g = cv2.resize(g, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC)
        _, g = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        if (g < 128).mean() > 0.5:                                # light text on dark: make it dark on light
            g = 255 - g
        g = cv2.copyMakeBorder(g, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)
        ok, png = cv2.imencode(".png", g)
        if not ok:
            return ""
        args = ["stdin", "stdout", "--psm", "7", "-l", "eng", "-c", f"tessedit_char_whitelist={chars}"]
        if self.tessdata:
            args += ["--tessdata-dir", str(self.tessdata)]
        try:
            p = self._run(args, png.tobytes())
        except (OSError, subprocess.SubprocessError):
            return None
        if p.returncode != 0:
            return None
        return p.stdout.decode("utf-8", "replace").strip()


# ---------------------------------------------------------------- what the rest of the program calls

ENGINE_A = RapidEngine()
ENGINE_B = TesseractEngine()


def available() -> bool:
    return ENGINE_A.available()


def _image(jpeg: bytes, upside_down: bool):
    try:
        import numpy as np
        import cv2
    except Exception as e:                         # v0.60.2: said in the log, not only "nothing read"
        log.warning("OpenCV nije dostupan, nalepnica se ne čita: %r", e)
        return None
    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        log.warning("OpenCV %s ne otvara sliku nalepnice (%d bajtova)", cv2.__version__, len(jpeg))
        return None
    if upside_down:
        img = cv2.rotate(img, cv2.ROTATE_180)
    h, w = img.shape[:2]
    if max(h, w) > MAX_SIDE:
        f = MAX_SIDE / max(h, w)
        img = cv2.resize(img, (int(w * f), int(h * f)), interpolation=cv2.INTER_AREA)
    return img


def read_label_lines(jpeg: bytes, upside_down: bool = False) -> list[Line]:
    """Engine A: lines on the label, top to bottom (of the image turned by 180° if `upside_down`).
    Empty list if OCR is not installed or nothing was read."""
    if not ENGINE_A.available():
        return []
    img = _image(jpeg, upside_down)
    if img is None:
        return []
    try:
        return ENGINE_A.read_lines(img)
    except Exception:
        return []


def read_lines(jpeg: bytes, upside_down: bool = False) -> list[str]:
    """Engine A only, as plain text lines."""
    return [ln.text for ln in read_label_lines(jpeg, upside_down)]


def _valid_case(text: str) -> bool:
    return bool(_CASE_LIKE.search(text or ""))


def second_reading(line) -> str | None:
    """Engine B on the crop of a line engine A found. A line that looks like a case number (has / or -) is read
    with digits and / only, any other line (cassette) with letters and digits. A crop upside down is tried turned
    as well. None = Tesseract is not available (engine A then decides alone)."""
    if not ENGINE_B.available():
        return None
    crop = getattr(line, "crop", None)
    if crop is None:
        return ""
    text = tidy(str(line), ocr=True)              # '10926 _ 26' is a case number line too (v0.42.2)
    is_case = "/" in text or "-" in text or _valid_case(text) or bool(_CASE_NO_SLASH.fullmatch(text))
    chars = (EXT_CASE_CHARS if "EXT" in text.upper() else CASE_CHARS) if is_case else CODE_CHARS
    got = ENGINE_B.read_line(crop, chars)
    if got is None:
        return None
    if is_case:
        got = _slash(tidy(got, ocr=True))
        if not _in_range(got):                    # a wide gap around '/' confuses it ('109268/26'): close it
            closed = close_gaps(crop)
            again = ENGINE_B.read_line(closed, chars) if closed is not None else None
            again = _slash(tidy(again, ocr=True)) if again else again
            if again and _in_range(again):
                return again
    if (is_case and not _valid_case(got)) or (not is_case and not got):
        import cv2
        turned = ENGINE_B.read_line(cv2.rotate(crop, cv2.ROTATE_180), chars)
        turned = _slash(turned) if is_case and turned else turned
        if turned and (_valid_case(turned) or not is_case):
            return turned
    return got


_CASE_FULL = re.compile(r"(?:[0O]*EXT ?)?[0O]*(\d{1,5})/(\d{2})", re.I)


def _in_range(text: str | None) -> bool:
    """Engine B's line is one case number 1–15000/yy."""
    m = _CASE_FULL.fullmatch(tidy(text or ""))
    return bool(m) and 1 <= int(m.group(1)) <= 15000


def close_gaps(crop, keep: float = 0.4):
    """The line image with every wide blank gap between characters narrowed to `keep` × the line's height:
    '10926      /      26' is read as the printed '10926/26'. None when it cannot be done."""
    try:
        import numpy as np
        grey = crop.mean(axis=2) if crop.ndim == 3 else crop
        ink = (grey < grey.mean() - 0.35 * (grey.mean() - grey.min())).any(axis=0)
        width = max(2, int(crop.shape[0] * keep))
        cols, run = [], []
        for i, has_ink in enumerate(ink):
            if has_ink:
                cols.extend(run[:width] if len(run) > width else run)
                run = []
                cols.append(i)
            else:
                run.append(i)
        cols.extend(run[:width])
        if len(cols) == crop.shape[1] or not cols:
            return None
        return np.ascontiguousarray(crop[:, cols])
    except Exception:
        return None


def _slash(text: str) -> str:
    """Tesseract often drops the thin '/' of a case number ('1092626'): the year is always the last two digits.
    Spaces anywhere in the number do not count ('10 926 26'); an 'EXT' in front is kept ('EXT 1092626')."""
    t = re.sub(r"\s+", "", text or "")
    m = re.fullmatch(r"([0O]*EXT)?(\d{3,7})", t, re.I)
    if m:
        d = m.group(2)
        return f"{(m.group(1) or '').upper()}{' ' if m.group(1) else ''}{d[:-2]}/{d[-2:]}"
    return text


# ---------------------------------------------------------------- v0.66: black and white, Tesseract only
BW_CHARS = "0123456789/EXT"                # the only characters printed on a label line (Bojan, 29 Nov 2026)


def clean_crop(crop):
    """A line crop as black characters on white (v0.66, Bojan's black-and-white question of 29 Nov 2026):
    uneven light and stains flattened, then only blobs of a character's height and shape are kept – bits of
    the DataMatrix or bar code, ruled lines, the label's edge and specks go white. None when it cannot be done
    (no character-sized blob). Measured on 102 labels: it only stopped Tesseract's lone misreads, and it wipes
    out handwriting – so it is an extra pass for Tesseract and never replaces the original crop."""
    try:
        import cv2
        import numpy as np
    except Exception:
        return None
    if crop is None or getattr(crop, "size", 0) == 0:
        return None
    g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    f = max(1.0, 64 / max(1, g.shape[0]))
    g = cv2.resize(g, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC)
    h, w = g.shape
    k = max(31, (h * 2) | 1)
    bg = cv2.medianBlur(g, min(k, 255))
    norm = cv2.divide(g, bg, scale=255)
    _, bw = cv2.threshold(norm, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    if bw.mean() / 255 > 0.5:                                  # light text on dark
        bw = 255 - bw
    n, lab, st, _ = cv2.connectedComponentsWithStats(bw, 8)
    comps = [(i, *st[i]) for i in range(1, n)]
    tall = [c[4] for c in comps if 0.3 * h <= c[4] <= 0.98 * h and c[3] <= 1.6 * c[4]]
    if not tall:
        return None
    ch = float(np.median(tall))
    keep = np.zeros(n, bool)
    for i, x, y, cw, chh, area in comps:
        fill = area / max(1, cw * chh)
        edge = y <= 0 or y + chh >= h or x <= 0 or x + cw >= w           # a neighbour line, the label's edge
        glyph = 0.55 * ch <= chh <= 1.5 * ch and cw <= 4 * chh and fill >= 0.08
        slash = 0.55 * ch <= chh <= 1.6 * ch and cw <= 0.9 * chh            # the thin '/'
        if (glyph or slash) and not edge:
            keep[i] = True
    out = np.where(keep[lab], 0, 255).astype(np.uint8)
    if not (out < 128).any():
        return None
    return cv2.cvtColor(out, cv2.COLOR_GRAY2BGR)


def second_reading_bw(line) -> str | None:
    """Tesseract on the black-and-white crop of a line engine A found, only digits, '/' and E, X, T. '' = nothing
    read or nothing left after cleaning; None = Tesseract is not available."""
    if not ENGINE_B.available():
        return None
    clean = clean_crop(getattr(line, "crop", None))
    if clean is None:
        return ""
    got = ENGINE_B.read_line(clean, BW_CHARS)
    if got is None:
        return None
    text = tidy(str(line), ocr=True)
    if "/" in text or "-" in text or _valid_case(text) or bool(_CASE_NO_SLASH.fullmatch(text)):
        got = _slash(tidy(got, ocr=True))
    return got


second_reading.bw = second_reading_bw       # read_label (slides.py): Tesseract's black-and-white reading


# ---------------------------------------------------------------- six readings: the black-and-white label picture
BW_GAP = 0.6                               # blank space between the stacked lines, × the line height


def bw_picture(lines):
    """The black-and-white picture of a label (Bojan, 2 Dec 2026: every engine reads the original AND the
    black-and-white image): each line engine A found on the upright label cleaned by clean_crop (the v0.66
    preprocessing), stacked top to bottom on white in the label's order. RapidOCR and GLM-OCR read this picture;
    Tesseract reads the same cleaned line crops one by one. None when no line gives a cleaned crop (handwriting,
    an empty label): the black-and-white readings are then empty."""
    try:
        import numpy as np
    except Exception:
        return None
    crops = [c for c in (clean_crop(getattr(ln, "crop", None)) for ln in lines or ()) if c is not None]
    if not crops:
        return None
    h = max(c.shape[0] for c in crops)
    gap = max(8, int(h * BW_GAP))
    width = max(c.shape[1] for c in crops) + 2 * gap
    height = sum(c.shape[0] for c in crops) + gap * (len(crops) + 1)
    out = np.full((height, width, 3), 255, np.uint8)
    y = gap
    for c in crops:
        out[y:y + c.shape[0], gap:gap + c.shape[1]] = c
        y += c.shape[0] + gap
    return out


def rapid_bw_lines(lines) -> list[Line]:
    """Engine A (RapidOCR) on the black-and-white picture made from the lines it found on the original label.
    [] = no picture or nothing read."""
    if not ENGINE_A.available():
        return []
    img = bw_picture(lines)
    if img is None:
        return []
    try:
        return ENGINE_A.read_lines(img)
    except Exception:
        return []


read_label_lines.bw = rapid_bw_lines        # read_label (slides.py, six=True): RapidOCR's black-and-white reading


def bw_label_jpeg(jpeg: bytes) -> bytes | None:
    """The black-and-white picture of an upright label as JPEG, for GLM-OCR (ocr3.py): engine A finds the lines on
    this computer, the same way as on the indexing computer. None when it cannot be made."""
    img = bw_picture(read_label_lines(jpeg))
    if img is None:
        return None
    try:
        import cv2
        ok, enc = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 95])
    except Exception:
        return None
    return enc.tobytes() if ok else None


def second_engine() -> "callable | None":
    """`second_reading` when Tesseract works, else None (then nothing is filed by OCR, v0.60). Its attribute
    `bw` is the black-and-white pass of v0.66."""
    return second_reading if ENGINE_B.available() else None


def status() -> str:
    """For Provera i dijagnostika and the Sken tab: which engines read the labels."""
    a = ENGINE_A.version()
    ok, b = ENGINE_B.check()
    if not a:
        return "nije dostupno (RapidOCR nije instaliran) – preparati se dodeljuju ručno"
    if ok:
        return f"{a} + {b}: dvostruko čitanje (različita čitanja idu u Nerazvrstane)"
    return f"UPOZORENJE: radi samo {a}, bez drugog čitanja (preparati idu u Nerazvrstane) – {b}"


__all__ = ["Line", "RapidEngine", "TesseractEngine", "available", "read_label_lines", "read_lines",
           "second_reading", "second_engine", "same_line_groups", "status", "bw_picture", "rapid_bw_lines",
           "bw_label_jpeg"]
