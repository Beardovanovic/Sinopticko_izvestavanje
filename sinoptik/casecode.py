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


def content(case_number: str) -> str:
    """What the code carries: 'n/yy' of the case's main number ('' when it is not a case number)."""
    return casenum.first_key(case_number or "")


def parse_scan(text: str) -> str | None:
    """'1234/26', '1234-26', '01234&26' (any one separator) -> '1234/26'; None when it is not a valid case number."""
    m = _SCAN_RE.fullmatch(text or "")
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
