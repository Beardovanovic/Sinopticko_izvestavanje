"""Scan a slide or cassette label to open its case (market research P9).

Every cassette and slide label printed by BRPIS (labels.py, since v0.37) already carries a DataMatrix with the case
number and the cassette, and on a slide also the slide's number: "10926/26-000001" / "10926/26-000001-2", "EXT1"
for ex tempore. The case code of the grossing sheet (casecode.py, v0.42) carries only the case number "10926/26".
A keyboard-mode USB scanner types either; the field „Skeniraj ili upiši broj” takes the same text typed by hand.

parse() turns any of them into a Target: the case number, the cassette code ('000002' / 'EXT1', None for a case
code) and the slide number (0 = no slide). Nothing here touches the database or Qt; the windows decide what a
target opens (ui/scan_open.py), always within the user's own rights.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import casenum

NOT_FOUND = "Nije pronađen slučaj za „{text}”."
FIELD_TEXT = "Skeniraj ili upiši broj"
FIELD_TIP = ("Skenirajte kod sa nalepnice kasetice ili pločice (ili kod slučaja), ili upišite broj slučaja, npr. "
             "1234/26 ili 1234/26-2 (kalup 2) – Enter otvara (Ctrl+K)")
SHORTCUT = "Ctrl+K"


@dataclass(frozen=True)
class Target:
    case: str                 # '10926/26' – one number, also when it is a number of a range
    code: str | None = None   # cassette '000002' | 'EXT1'; None: the whole case
    slide: int = 0            # slide of that cassette; 0: the cassette (or no slide)

    def what(self) -> str:
        """'10926/26', '10926/26, kalup 2', '10926/26, kalup 2, pločica 1' (status lines)."""
        from .labels import describe
        out = self.case
        if self.code:
            out += f", {describe(self.code).replace('Kalup', 'kalup')}"
        if self.slide:
            out += f", pločica {self.slide}"
        return out

    def block_number(self) -> int | None:
        """2 for '000002', None for ex tempore or no cassette."""
        return int(self.code) if self.code and self.code.isdigit() else None


# typed by hand: '1234/26 2', '1234/26-2', '1234/26 EXT1', '1234/26 kalup 2' (label payloads are matched first)
_TYPED_RE = re.compile(r"^\s*0*(\d{1,6})\s*[^\w\s]\s*(\d{2})\s*(?:[^\w]+|\s*kalup\s*)(0*EXT\d+|E\d+|\d{1,6})\s*$",
                       re.I)


def _valid_case(number: int | str, yy: str) -> str | None:
    n, _why = casenum.check(f"{int(number)}/{yy}")
    return n.text() if n is not None else None


def refusal(text: str | None) -> str:
    """The message for an order number (RO5a) or a PH number with letters other than C (24 Dec 2026) scanned or
    typed where a case is opened ('' for anything else)."""
    return casenum.refusal((text or "").strip())


def parse(text: str | None) -> Target | None:
    """What a scanner or a person typed -> Target; None when it names no valid case number (also for an order
    number: refusal() says why)."""
    from . import casecode, labels
    t = (text or "").strip()
    if not t or casenum.order_number(t):              # RO5a: an order number ('IMG-0042/26') names no case
        return None
    m = _TYPED_RE.match(t)                            # typed '1234/26 E1' before labels' looser separators
    if m:
        case = _valid_case(m.group(1), m.group(2))
        try:
            code = labels.cassette_code(m.group(3))
        except ValueError:
            return None
        return Target(case, code) if case else None
    p = labels.parse_payload(t)                       # cassette or slide label (any separator, as scanners type)
    if p is not None:
        case = _valid_case(*p[0].split("/"))
        return Target(case, p[1], p[2]) if case else None
    case = casecode.parse_scan(t)                     # the case code of the grossing sheet / a typed number
    if case is not None:
        return Target(case)
    n, _why = casenum.check(t)                        # a typed range '11123-11128/26' opens it by its first number
    if n is not None and casenum.first_key(t):
        return Target(casenum.first_key(t))
    return None


def block_matches(block: str | None, code: str | None) -> bool:
    """Whether the block written on a laboratory order ('2', '000002', '1, 2', 'EXT1') names the scanned cassette.
    Letter blocks of the cassette key ('A1') are never guessed: the card of the case is shown instead."""
    from . import labels
    if not code or not block:
        return False
    for part in re.split(r"[,;\s]+", block.strip()):
        try:
            if part and labels.cassette_code(part) == code:
                return True
        except ValueError:
            continue
    return False


def order_matches(order: dict, target: Target) -> bool:
    """A laboratory order (board card) of the scanned case: its case number, or for a range case the number the
    block is from (schema 22, order['num'])."""
    num = (order.get("num") or "").strip()
    if num:
        return casenum.first_key(num) == target.case
    return target.case in casenum.case_numbers(order.get("case_number") or "", saved=True)


_IN_TEXT = re.compile(r"(?<!\d)0*(\d{1,6})\s*\D\s*(\d{2})(?!\d)")


def text_names(text: str | None, case: str) -> bool:
    """Whether a reading of a label ('10741/26 000001', '10741-26') names this case number."""
    for m in _IN_TEXT.finditer(text or ""):
        if _valid_case(m.group(1), m.group(2)) == case:
            return True
    return False


_LINE_RE = r"^\s*(?:kalup\s*)?0*{n}(?!\d)"


def cassette_line(text: str, code: str | None) -> int:
    """The character position of the line of the cassette key („Ključ kaseta”) that starts with the cassette
    ('2 – tumor…', 'Kalup 2: …', 'EXT1 …'); -1 when no line does."""
    if not code or not text:
        return -1
    n = str(int(code)) if code.isdigit() else re.escape(code)
    m = re.search(_LINE_RE.format(n=n), text, re.I | re.M)
    return m.start() if m else -1
