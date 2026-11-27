"""Case code: the PH number printed as QR code + Code 128, read back by a USB scanner (v0.42).

Printing: the code carries only the case number nnnnn/yy (the first number of a range 110-114/26 -> 110/26),
without leading zeros. Reading: a USB barcode scanner in keyboard mode types the content very fast and ends with
Enter. ScanDetector tells such a burst from normal typing by its timing alone, without any driver:

- a burst starts with a digit; every next key must come within MAX_GAP seconds of the previous one;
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
MAX_LEN = 12                 # characters before Enter: '15000/26' has 8, leading zeros allowed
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

    def feed(self, text: str, t: float, enter: bool = False, payload=None) -> bool:
        self.released = []
        if self.held and t - self.held[-1].t > self.max_gap:    # the timer has not come yet: the burst ended
            self.released = self.held
            self.held = []
        if not self.held:
            if not enter and len(text) == 1 and text.isdigit():
                self.held = [Key(text, t, payload)]
                return True
            return False
        if enter:
            raw = "".join(k.text for k in self.held)
            number = parse_scan(raw)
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


def _could_be_scan(raw: str) -> bool:
    return bool(_PREFIX_RE.fullmatch(raw))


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
