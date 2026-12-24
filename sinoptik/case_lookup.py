"""One lookup for a case number that a person typed or scanned, or that a code in a photo holds (v0.154.0).

Before v0.154.0 a number given by hand (Skener board „Dodeli”, a slide given to another case, a photo given to a
case, the case number of the label window) was taken as soon as it had the shape nnnnn/yy, and a code in a
grossing photo filed the photo even when no such case existed (review findings SB2, C57, PS1). Every one of those
places now asks this module: does a case with this number exist, and which one is it („understood as”), so a slip
of the finger or a misread code never files a slide, a photo or a label under a number nobody has.

A number of a range (112/26 of 110-114/26) finds the range, as everywhere else (table case_nums). Nothing here
writes: plain SELECTs on a connection of the department database.
"""
from __future__ import annotations

from dataclasses import dataclass

from . import casenum

NOT_FOUND = ("Slučaj {number} ne postoji u bazi. Proverite broj (upisan ili skeniran) – ništa nije dodeljeno ni "
             "odštampano.")


@dataclass(frozen=True)
class Found:
    id: int
    case_number: str           # as saved: '1234/26' or the whole range '110-114/26'
    protocol_id: str
    status: str                # draft | final

    def understood(self, protocols: dict | None = None) -> str:
        """„1234/26 – Dojka – invazivni karcinom (resekcija), nacrt”: what the number was understood as."""
        p = (protocols or {}).get(self.protocol_id)
        title = getattr(p, "title", "") or self.protocol_id
        state = "potpisan" if self.status == "final" else "nacrt"
        return f"{self.case_number} – {title}, {state}"


def _key(number: str):
    """casenum.CaseNo of a valid number or range (limits checked), else None."""
    k, _why = casenum.check(number or "")
    return k


def find(conn, number: str) -> Found | None:
    """The case that holds `number` ('1234/26', any number of a range, or a range itself: its first number);
    None when no case holds it or the text is not a valid case number. With several cases under one number
    (separate reports of one PH number) the oldest is returned."""
    k = _key(number)
    if k is None or conn is None:
        return None
    row = conn.execute(
        "SELECT id, case_number, protocol_id, status FROM cases WHERE id IN "
        "(SELECT case_id FROM case_nums WHERE year=? AND num=?) ORDER BY id LIMIT 1", (k.year, k.first)).fetchone()
    if row is None:                          # a case saved before its numbers were indexed (should not happen)
        row = conn.execute("SELECT id, case_number, protocol_id, status FROM cases WHERE case_number=? "
                           "ORDER BY id LIMIT 1", (k.text(),)).fetchone()
    if row is None:
        return None
    return Found(int(row[0]), str(row[1]), str(row[2] or ""), str(row[3] or ""))


def exists(conn, number: str) -> bool:
    return find(conn, number) is not None


def existing(conn, numbers) -> set[tuple[int, int]]:
    """Of the (num, four-digit year) pairs given, those that some case holds (one query per year)."""
    by_year: dict[int, set[int]] = {}
    for num, year in numbers:
        by_year.setdefault(int(year), set()).add(int(num))
    out: set[tuple[int, int]] = set()
    if conn is None:
        return out
    for year, nums in by_year.items():
        nums = sorted(nums)
        for i in range(0, len(nums), 500):
            part = nums[i:i + 500]
            marks = ",".join("?" * len(part))
            for (num,) in conn.execute(f"SELECT DISTINCT num FROM case_nums WHERE year=? AND num IN ({marks})",
                                       (year, *part)):
                out.add((int(num), year))
    return out


def not_found(number: str) -> str:
    """Why `number` found no case; for an order number (RO5a) that it is an order number and belongs at reception,
    for letters other than C before a PH number that they are not allowed (24 Dec 2026)."""
    return casenum.refusal(number) or NOT_FOUND.format(number=number)
