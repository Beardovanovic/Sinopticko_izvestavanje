"""PH case numbers: one number nnnnn/yy or a range nnnnn-nnnnn/yy (v0.40).

One patient can send several materials at once; they get consecutive numbers, written first to last:
110-114/26. Such a range is ONE case whose main number is the first one (110/26); it is shown and printed in
full. Every number of the range finds the case (typing it in „Broj slučaja”, the case list search, Pretraga),
and photos and slides filed under any of its numbers belong to it (case_numbers).

The numbers of every case are kept in the table case_nums (case_id, year, num), so a lookup by any number is
one indexed query; db.CaseDB fills it on every save.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

MAX_NUMBER = 15000           # PH numbers per year
MAX_RANGE = 50               # numbers in one range
FORMAT_HINT = "Broj slučaja se piše kao 1234/26 ili, za više materijala istog pacijenta, 110-114/26."

_RANGE_RE = re.compile(r"^\s*0*(\d{1,6})\s*-\s*0*(\d{1,6})\s*/\s*(\d{4}|\d{2})\s*$")
_SINGLE_RE = re.compile(r"^\s*(?:[A-Za-z]{1,3}\s*[-_ ]?\s*)?0*(\d{1,6})\s*[/\-_. ]\s*(\d{4}|\d{2})\s*$")


@dataclass(frozen=True)
class CaseNo:
    first: int
    last: int
    year: int                # four digits

    @property
    def yy(self) -> str:
        return f"{self.year % 100:02d}"

    @property
    def is_range(self) -> bool:
        return self.last > self.first

    def numbers(self) -> list[int]:
        return list(range(self.first, self.last + 1))

    def text(self) -> str:
        """'110-114/26' or '110/26'."""
        return f"{self.first}-{self.last}/{self.yy}" if self.is_range else f"{self.first}/{self.yy}"

    def keys(self) -> list[str]:
        """Every number as 'n/yy'."""
        return [f"{n}/{self.yy}" for n in self.numbers()]


def _year(y: str) -> int:
    return int(y) + 2000 if len(y) == 2 else int(y)


def parse(text: str) -> CaseNo | None:
    """'110-114/26', '0110 - 0114/2026', '1234/26', '1234-26', 'C-1234/26' -> CaseNo; anything else -> None.
    Limits are not checked here (see check)."""
    m = _RANGE_RE.match(text or "")
    if m:
        return CaseNo(int(m.group(1)), int(m.group(2)), _year(m.group(3)))
    m = _SINGLE_RE.match(text or "")
    if m:
        n = int(m.group(1))
        return CaseNo(n, n, _year(m.group(2)))
    return None


def check(text: str) -> tuple[CaseNo | None, str]:
    """(number, "") when the text is a valid case number or range, else (None, the reason in Serbian)."""
    t = (text or "").strip()
    if not t:
        return None, "Unesite broj slučaja. " + FORMAT_HINT
    k = parse(t)
    if k is None:
        return None, f"„{t}” nije broj slučaja. " + FORMAT_HINT
    if not (1 <= k.first <= MAX_NUMBER and 1 <= k.last <= MAX_NUMBER):
        return None, f"Broj slučaja mora biti od 1 do {MAX_NUMBER}."
    if k.last < k.first or (k.last == k.first and _RANGE_RE.match(t)):
        return None, "U rasponu brojeva drugi broj mora biti veći od prvog (npr. 110-114/26)."
    if k.last - k.first + 1 > MAX_RANGE:
        return None, f"Raspon može imati najviše {MAX_RANGE} brojeva."
    return k, ""


def case_numbers(case_number: str) -> list[str]:
    """All numbers of a case as 'n/yy' (one for a single number, every number of a range); [] when the text is
    not a case number. Photo and slide panels look a case up under each of them."""
    k = parse(case_number)
    if k is None or k.last < k.first or k.last - k.first + 1 > MAX_RANGE:
        return []
    return k.keys()


def first_key(case_number: str) -> str:
    """The main number of a case as 'n/yy' (the first of a range); '' when it is not a case number."""
    nums = case_numbers(case_number)
    return nums[0] if nums else ""
