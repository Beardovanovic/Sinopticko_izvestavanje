"""Case code: the PH number printed as QR code + Code 128, read back by a USB scanner (v0.42).

Printing: the code carries only the case number nnnnn/yy (the first number of a range 110-114/26 -> 110/26),
without leading zeros. Reading: a USB barcode scanner in keyboard mode types the content very fast and ends with
Enter. ScanDetector tells such a burst from normal typing by its timing alone, without any driver:

- a burst starts with a digit that follows a pause (no key within MAX_GAP before it); every next key must come
  within MAX_GAP seconds of the previous one. RO5a (code review 2): an order code 'IMG-0042/26' is typed by the
  scanner as fast letters and then digits; its digits are no burst of their own, so '0042/26' never opens PH 42/26;
- it ends with Enter; digits, ONE separator of any kind (a Serbian keyboard layout turns the scanner's "/" into
  another character), two digits -> nnnnn/yy;
- anything else (a pause, a second separator, a letter, too long) is not a scan, and the held-back keys are given
  back to the program in their order, so normal typing is not changed, only delayed by up to MAX_GAP.

What a scan does depends on the user's own activity: no keyboard or mouse input in the program for IDLE_SECONDS
opens the case straight away, otherwise the program asks first (decide).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import casenum

MAX_GAP = 0.060              # s between two keys of a scanner burst (scanners: ~2-20 ms, hands: > 60 ms)
MAX_LEN = 24                 # characters before Enter: '15000/26' has 8; a slide label '15000/26-000012-3' 17 (P9)
IDLE_SECONDS = 60            # Bojan's rule: no input for a minute -> open at once, else ask

_SCAN_RE = re.compile(r"([0-9]{1,8})([^0-9])([0-9]{2})")
_AROUND = re.compile(r"[^\S\r\n]*/[^\S\r\n]*")


def content(case_number: str) -> str:
    """What the code carries: 'n/yy' of the case's main number ('' when it is not a case number)."""
    return casenum.first_key(case_number or "")


def parse_scan(text: str) -> str | None:
    """'1234/26', '1234-26', '01234&26' (any one separator) -> '1234/26'; None when it is not a valid case number."""
    m = _SCAN_RE.fullmatch(_AROUND.sub("/", text or ""))      # '1234 / 26': spaces never matter (v0.42.2)
    if not m:
        return None
    number, why = casenum.check(f"{int(m.group(1))}/{m.group(3)}")
    if number is None:
        return None
    return number.text()


def decide(now: float, last_input: float | None) -> str:
    """'open' when the user has not touched the program for IDLE_SECONDS, else 'ask'."""
    if last_input is None or now - last_input >= IDLE_SECONDS:
        return "open"
    return "ask"


@dataclass
class Key:
    """One held-back key press; `payload` is whatever the UI needs to give it back (a copy of the event)."""
    text: str
    t: float
    payload: object = None


@dataclass
class ScanDetector:
    """Feed every key press (not lone modifier keys): feed() returns True when the caller must eat the event and
    False when it passes through. Before either, the caller gives back `released` (keys of an ended burst, in
    order, possibly with the current key last), so the order of keys never changes.

    The caller asks `flush_due(now)` from a timer; it returns the held-back keys to give back when the burst has
    stopped without Enter. A burst ending in Enter that is a case number comes out of `feed` via `scanned`.
    """
    max_gap: float = MAX_GAP
    held: list[Key] = field(default_factory=list)
    scanned: str | None = None        # set by feed when Enter completed a scan; the caller reads and clears it
    released: list[Key] = field(default_factory=list)  # keys to give back now (before the current one)
    last_key: float | None = None     # when the previous key of any kind came

    def feed(self, text: str, t: float, enter: bool = False, payload=None) -> bool:
        self.released = []
        prev, self.last_key = self.last_key, t
        if self.held and t - self.held[-1].t > self.max_gap:    # the timer has not come yet: the burst ended
            self.released = self.held
            self.held = []
        if not self.held:
            after_pause = prev is None or t - prev > self.max_gap  # RO5a: digits of a longer code ('IMG-0042/26')
            if not enter and len(text) == 1 and text.isdigit() and after_pause:
                self.held = [Key(text, t, payload)]
                return True
            return False
        if enter:
            raw = "".join(k.text for k in self.held)
            number = parse_scan(raw) or label_scan(raw)          # P9: cassette and slide labels too
            if number is not None:
                self.held = []
                self.scanned = number
                return True                                       # Enter of the scanner is eaten too
            self.released, self.held = self.released + self.held, []
            return False
        self.held.append(Key(text, t, payload))
        raw = "".join(k.text for k in self.held)
        if len(raw) > MAX_LEN or not _could_be_scan(raw):
            self.released, self.held = self.released + self.held, []
            return True                                           # given back with the others, in order
        return True

    def flush_due(self, now: float) -> list[Key]:
        if self.held and now - self.held[-1].t > self.max_gap:
            out, self.held = self.held, []
            return out
        return []

    def flush(self) -> list[Key]:
        out, self.held = self.held, []
        return out


_PREFIX_RE = re.compile(r"[0-9]{1,8}([^0-9][0-9]{0,2})?")
# P9: the start of a cassette/slide label payload '10926/26-000001-2' / '10926/26-EXT1' (labels.payload), with the
# separators a scanner types on any keyboard layout (never letters or digits)
_SEP = r"[^0-9A-Za-z]{1,3}"
_LABEL_PREFIX_RE = re.compile(r"[0-9]{1,8}[^0-9][0-9]{2}" + _SEP
                              + r"(?:0*(?:[Ee](?:[Xx](?:[Tt][0-9]{0,6})?)?|[0-9]{1,6})"
                              + r"(?:(?<=[0-9])" + _SEP + r"[0-9]{0,3})?)?")


def _could_be_scan(raw: str) -> bool:
    return bool(_PREFIX_RE.fullmatch(raw) or _LABEL_PREFIX_RE.fullmatch(raw))


def label_scan(raw: str) -> str | None:
    """A cassette or slide label as a scanner typed it -> its payload as printed ('10926/26-000001-2'); None when
    it is not one of ours or its case number is not valid (P9)."""
    from . import labels
    p = labels.parse_payload(raw)
    if p is None:
        return None
    number, _why = casenum.check(p[0])
    if number is None:
        return None
    out = f"{number.text()}-{p[1]}"
    return f"{out}-{p[2]}" if p[2] else out


# ---------------------------------------------------------------- the printed code and its place on A4 (v0.42)
# One code is printed (v0.42.1): a Code 128 barcode (default: cheap 1D scanners and 2D scanners read it) or a QR
# code (2D scanners only, smaller), chosen by the administrator (KIND_KEY), with the number in small letters
# centred beneath it. The A4 sheet (21.0 × 29.7 cm, portrait) is a grid of 1 cm cells: 21 columns across, 29 rows
# down (the last 0.7 cm is no cell). The administrator picks the cell of the code's top-left corner; the footprint
# of the chosen kind (enough for the longest number 15000/26) stays out of the outer 1 cm band, where office
# printers cannot print. Positions are from the edge of the paper, so they are the same on every printer. Both
# settings are shared by all computers (database settings).

GRID_COLS, GRID_ROWS = 21, 29
PAGE_W_MM, PAGE_H_MM = 210.0, 297.0
EDGE_MM = 10.0
# Bojan (26 Nov): the whole mark at most about 4 × 2 cm. Module sizes are whole dots of 300/600/1200 dpi printers.
MAX_W_MM, MAX_H_MM = 40.0, 20.0
QR_MODULE_MM = 0.508         # 12 dots at 600 dpi; 21 + 8 quiet modules -> 14.7 mm (above the 0.4 mm minimum)
QR_QUIET = 4
BAR_MODULE_MM = 0.254        # "10 mil" Code 128 (6 dots at 600 dpi), the usual size for 1D scanners
BAR_QUIET = 10
BAR_HEIGHT_MM = 13.0
NUMBER_MM = 2.8              # the number's letters: about 8 pt, readable but secondary
NUMBER_GAP_MM = 0.6
POSITION_KEY = "case_code_cell"
KIND_KEY = "case_code_kind"
KINDS = {"bar": "Bar kod (Code 128)", "qr": "QR kod"}
DEFAULT_KIND = "bar"
LONGEST = "15000/26"


def parse_kind(text: str | None) -> str:
    return text if text in KINDS else DEFAULT_KIND


def code_size_mm(number: str = LONGEST, kind: str = DEFAULT_KIND) -> tuple[float, float]:
    """Width and height of the printed code with the number beneath it, quiet zones included."""
    from . import code128, qrcode
    text_h = NUMBER_GAP_MM + NUMBER_MM * 1.3
    if kind == "qr":
        q = (len(qrcode.encode(number)) + 2 * QR_QUIET) * QR_MODULE_MM
        return q, q + text_h
    b = (len(code128.modules(number)) + 2 * BAR_QUIET) * BAR_MODULE_MM
    return b, BAR_HEIGHT_MM + text_h


def footprint(kind: str = DEFAULT_KIND) -> tuple[int, int]:
    """Cells (columns, rows) the code covers."""
    import math
    w, h = code_size_mm(LONGEST, kind)
    return math.ceil(w / 10 - 1e-9), math.ceil(h / 10 - 1e-9)


def limits(kind: str = DEFAULT_KIND) -> tuple[int, int, int, int]:
    """(first column, last column, first row, last row) the top-left cell may take."""
    fw, fh = footprint(kind)
    edge = int(EDGE_MM // 10)
    return edge, int((PAGE_W_MM - EDGE_MM) // 10) - fw, edge, int((PAGE_H_MM - EDGE_MM) // 10) - fh


def clamp(col: int, row: int, kind: str = DEFAULT_KIND) -> tuple[int, int]:
    """A click that would push the code off the printable part is moved back inside."""
    c0, c1, r0, r1 = limits(kind)
    return min(max(col, c0), c1), min(max(row, r0), r1)


def default_cell(kind: str = DEFAULT_KIND) -> tuple[int, int]:
    """Top right."""
    c0, c1, r0, r1 = limits(kind)
    return c1, r0


def parse_cell(text: str | None, kind: str = DEFAULT_KIND) -> tuple[int, int]:
    """The stored cell 'col,row' (cm from the left and top edge of the paper); the default when unset/invalid."""
    try:
        col, row = (int(v) for v in (text or "").split(","))
    except ValueError:
        return default_cell(kind)
    return clamp(col, row, kind)


def cell_text(col: int, row: int, kind: str = DEFAULT_KIND) -> str:
    col, row = clamp(col, row, kind)
    return f"{col},{row}"


def code_rect_mm(cell: tuple[int, int], number: str = LONGEST, kind: str = DEFAULT_KIND
                 ) -> tuple[float, float, float, float]:
    """(x, y, w, h) on the paper in mm of the code of `number` drawn at `cell`."""
    w, h = code_size_mm(number, kind)
    return cell[0] * 10.0, cell[1] * 10.0, w, h


# ---------------------------------------------------------------- one reader for every printed code (v0.63)
# Every code Sinoptik prints carries the case number in one of two forms: the case code 'n/yy' (grossing sheet,
# cut-out slips, photo tag: Code 128 or QR) and the label payload 'n/yy-000001[-2]' (cassettes and slides:
# DataMatrix, labels.payload). case_of_code() turns either into the case number; read_image_codes() finds every
# such code in a picture (a grossing photo): zxing-cpp for all three symbologies, then libdmtx for DataMatrix
# only when zxing-cpp found nothing.
# C57 (v0.154.0): the separator is never a digit (it was `\S`: '2026/12345' read as 2/26, '1234567/26' as 1234/67).
_IN_CODE = re.compile(r"(?<!\d)0*(\d{1,6})\s*[^\s\d]\s*(\d{2})(?!\d)")
# C57: exactly what BRPIS itself prints into a code – the case code 'n/yy' (casecode.content: no leading zeros) and
# the label payload 'n/yy-000001[-2]' or 'n/yy-EXT1[-2]' (labels.Label.payload). A code in a grossing photo files
# the photo only in one of these shapes; any other bar code (a clinic's container label, a lot, an expiry date)
# is never read as a case number.
_OWN_CODE = re.compile(r"([1-9]\d{0,4})/(\d{2})(?:-(?:\d{6}|EXT[1-9]\d{0,2})(?:-[1-9]\d{0,2})?)?")
DMTX_TIMEOUT_MS = 700
IMAGE_SIDES = (2400, 0)      # longest side of the first reading of a photo; 0 = full size, when nothing was found


def case_of_code(text: str | None) -> str | None:
    """'1234/26' (case code, any one separator as a scanner types it) or a label payload '1234/26-000002-1' ->
    '1234/26'; None when the code holds no valid case number."""
    t = (text or "").strip()
    number = parse_scan(t)
    if number is not None:
        return number
    from . import labels
    p = labels.parse_payload(t)
    if p is not None:
        n, _why = casenum.check(p[0])
        return n.text() if n is not None else None
    m = _IN_CODE.match(t)
    if m and m.end() < len(t) and not t[m.end()].isdigit():
        n, _why = casenum.check(f"{int(m.group(1))}/{m.group(2)}")
        return n.text() if n is not None and year_in_use(n.year) else None
    return None


def year_in_use(year: int, today=None) -> bool:
    """C57: a case year that can be on a code today: not later than this year (a two-digit '27' read in 2026 is
    an expiry date or a lot, never a case). `year` has four digits."""
    import datetime
    today = today or datetime.date.today()
    return 2000 <= int(year) <= today.year


def own_code_case(text: str | None, today=None) -> str | None:
    """C57: the case number of a code BRPIS itself printed ('1234/26' from '1234/26' or '1234/26-000002-1'), None
    for every other text. Strict: no spaces, no other separator, no leading zeros, no year in the future. Whether
    such a case exists is the caller's question (case_lookup)."""
    m = _OWN_CODE.fullmatch(text or "")
    if not m:
        return None
    n, _why = casenum.check(f"{m.group(1)}/{m.group(2)}")
    if n is None or not year_in_use(n.year, today):
        return None
    return n.text()


def reader_available() -> bool:
    try:
        import zxingcpp  # noqa: F401
        return True
    except Exception:
        return False


def gray_array(img):
    """A QImage as a 2-D uint8 numpy array (what both readers take)."""
    import numpy as np
    from PySide6.QtGui import QImage
    g = img.convertToFormat(QImage.Format_Grayscale8)
    w, h, bpl = g.width(), g.height(), g.bytesPerLine()
    return np.frombuffer(bytes(g.constBits()), dtype=np.uint8).reshape(h, bpl)[:, :w].copy()


def decode_zxing(gray) -> list[str]:
    import zxingcpp
    F = zxingcpp.BarcodeFormat
    try:
        found = zxingcpp.read_barcodes(gray, formats=(F.Code128, F.QRCode, F.DataMatrix))
    except TypeError:                                     # an older zxing-cpp: formats as flags
        found = zxingcpp.read_barcodes(gray, formats=F.Code128 | F.QRCode | F.DataMatrix)
    return [r.text for r in found]


class _LooseVersion:
    """Enough of distutils' LooseVersion for pylibdmtx: it only compares libdmtx's version with '0.7.5'."""

    def __init__(self, text):
        self.parts = tuple(int(p) if p.isdigit() else p for p in re.findall(r"\d+|[a-z]+", str(text).lower()))

    def _key(self, other):
        other = other if isinstance(other, _LooseVersion) else _LooseVersion(other)
        return [(0, p) if isinstance(p, int) else (1, p) for p in self.parts], \
            [(0, p) if isinstance(p, int) else (1, p) for p in other.parts]

    def __lt__(self, other):
        a, b = self._key(other)
        return a < b

    def __eq__(self, other):
        a, b = self._key(other)
        return a == b

    def __le__(self, other):
        return self < other or self == other

    def __gt__(self, other):
        return not self <= other

    def __ge__(self, other):
        return not self < other


def ensure_distutils_version() -> None:
    """pylibdmtx 0.1.10 imports distutils.version.LooseVersion. distutils left Python in 3.12, and the zip's own
    Python has no setuptools to stand in for it, so libdmtx was silently off in v0.63.0-v0.66.0 (the zip's check
    caught it). Put a small distutils.version in place only when the real one is missing."""
    import sys
    import types
    try:
        from distutils.version import LooseVersion  # noqa: F401
        return
    except Exception:
        pass
    pkg = types.ModuleType("distutils")
    pkg.__path__ = []
    ver = types.ModuleType("distutils.version")
    ver.LooseVersion = _LooseVersion
    pkg.version = ver
    sys.modules["distutils"] = pkg
    sys.modules["distutils.version"] = ver


def load_dmtx():
    """The pylibdmtx module, or None when it or libdmtx's library is missing."""
    ensure_distutils_version()
    try:
        from pylibdmtx import pylibdmtx
    except Exception:                                     # not installed, or its library is missing
        return None
    return pylibdmtx


def decode_dmtx(gray) -> list[str]:
    """libdmtx (pylibdmtx), the second reader for DataMatrix only."""
    pylibdmtx = load_dmtx()
    if pylibdmtx is None:
        return []
    try:
        h, w = gray.shape[:2]
        found = pylibdmtx.decode((gray.tobytes(), w, h), timeout=DMTX_TIMEOUT_MS, max_count=4)
    except Exception:
        return []
    return [r.data.decode("latin-1", "replace") for r in found]


def read_image_codes(source) -> list[str]:
    """Case numbers ('1234/26', distinct, in the order found) of every Sinoptik code in a picture: a file path or
    a QImage. [] when there is none or no reader is installed. Never writes anything."""
    try:
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QImage, QImageReader
    except Exception:
        return []
    zx = reader_available()
    first = None
    for side in IMAGE_SIDES:
        if isinstance(source, QImage):
            img = source
            if side and max(img.width(), img.height()) > side:
                img = img.scaled(QSize(side, side), Qt_keep(), Qt_smooth())
            elif side:
                continue
        else:
            reader = QImageReader(str(source))
            reader.setAutoTransform(True)
            size = reader.size()
            if side and size.isValid() and max(size.width(), size.height()) > side:
                f = side / max(size.width(), size.height())
                reader.setScaledSize(QSize(max(1, int(size.width() * f)), max(1, int(size.height() * f))))
            elif side and size.isValid():
                continue                                  # already small: the full-size reading does it
            img = reader.read()
        if img.isNull():
            return []
        gray = gray_array(img)
        first = gray if first is None else first
        try:
            out = _numbers(decode_zxing(gray) if zx else [])
        except Exception:
            out = []
        if out:
            return out
    return _numbers(decode_dmtx(first)) if first is not None else []


def Qt_keep():
    from PySide6.QtCore import Qt
    return Qt.KeepAspectRatio


def Qt_smooth():
    from PySide6.QtCore import Qt
    return Qt.SmoothTransformation


def _numbers(texts) -> list[str]:
    out: list[str] = []
    for t in texts:
        n = own_code_case(t)                 # C57: only codes BRPIS printed, never a clinic's or a maker's code
        if n and n not in out:
            out.append(n)
    return out


# ---------------------------------------------------------------- photo tag (v0.63)
# „Oznaka za fotografiju”: a single-use paper put beside the specimen when it is photographed. Only the case
# number in large digits (read by eye and by the label readers) and the case code (the same payload and kind as
# every case code, case_code_kind) – no patient data. Sizes assume the whole specimen fills a frame about 40 cm
# wide photographed with at least 4000 px across it (10 px/mm; 6 px/mm in the first, smaller reading): a module
# of 1.5 mm (QR) / 0.6 mm (bar) is then 9 / 3.6 px, above the ~3 px a reader needs. The module is an
# Administrator setting (TAG_MODULE_KEY, QR module in mm; the bar module follows at 0.4 of it).
TAG_MODULE_KEY = "photo_tag_module_mm"
TAG_SIZES = {"a6": ("A6 list (105 × 148 mm)", 105.0, 148.0, 1.5),
             "a5": ("A5 list (148 × 210 mm)", 148.0, 210.0, 2.0),
             "label": ("Nalepnica 60 × 40 mm (štampač nalepnica)", 60.0, 40.0, 1.0)}
DEFAULT_TAG = "a6"
TAG_MARGIN_MM = 4.0
TAG_BAR_RATIO = 0.4          # bar module = 0.4 × QR module (0.6 mm on A6)
TAG_MODULE_MIN, TAG_MODULE_MAX = 0.5, 4.0


def tag_module(size: str, setting: str | None = None) -> float:
    """The QR module (mm) of a tag: the Administrator's setting when it is a number in range, else the size's own."""
    default = TAG_SIZES.get(size, TAG_SIZES[DEFAULT_TAG])[3]
    try:
        v = float(str(setting).replace(",", "."))
    except (TypeError, ValueError):
        return default
    return v if TAG_MODULE_MIN <= v <= TAG_MODULE_MAX else default


def tag_layout(number: str, kind: str = DEFAULT_KIND, size: str = DEFAULT_TAG, module_mm: float | None = None
               ) -> dict:
    """Where the parts of a tag go, in mm from its top-left corner: {'w', 'h', 'digits': (x, y, w, h),
    'code': (x, y, w, h), 'scale': the case code's own size × scale}. The module shrinks only when the code
    would not fit the tag."""
    from . import code128, qrcode
    _label, W, H, own = TAG_SIZES.get(size, TAG_SIZES[DEFAULT_TAG])
    m = module_mm or own
    inner_w, inner_h = W - 2 * TAG_MARGIN_MM, H - 2 * TAG_MARGIN_MM
    digits_h = min(inner_h * 0.3, inner_w / (0.62 * max(len(number), 1)))     # Arial digits ~0.55 em wide
    room_h = inner_h - digits_h - TAG_MARGIN_MM
    if kind == "qr":
        modules = len(qrcode.encode(number)) + 2 * QR_QUIET
        m = min(m, inner_w / modules, room_h / modules)
        scale = m / QR_MODULE_MM
        cw = ch = modules * m
    else:
        modules = len(code128.modules(number)) + 2 * BAR_QUIET
        bm = min(m * TAG_BAR_RATIO, inner_w / modules)
        scale = bm / BAR_MODULE_MM
        cw = modules * bm
        ch = min(room_h, BAR_HEIGHT_MM * scale)
    x = (W - cw) / 2
    code_y = TAG_MARGIN_MM + digits_h + TAG_MARGIN_MM + max(0.0, (room_h - ch) / 2)
    return {"w": W, "h": H, "digits": (TAG_MARGIN_MM, TAG_MARGIN_MM, inner_w, digits_h),
            "code": (x, code_y, cw, ch), "scale": scale}
