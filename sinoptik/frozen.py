"""Ex tempore analysis: one material, two numbers – v0.35.

When material is sent for an intraoperative frozen section, it gets two consecutive PH numbers: nnnn/yy is the
ex tempore (frozen section) preparation and the rest of the material, processed in the usual histological way,
carries the next number nnnn+1/yy. Sinoptik keeps the pair, so each of the two cases opens the other one and
each report names the other number.

The numbers come from the hospital system and are typed in; the pair is only a link (the next number is not
reserved anywhere). Slides of the frozen section stay labelled EXTn under the ex tempore number, so the slide
panel keeps finding them by case number.

The table lives in the shared database and is created on first use (like slide_index): the database schema
number does not change and older Sinoptik versions simply ignore it.
"""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime

from . import storage
from .photos import parse_case_number

SCHEMA = """
CREATE TABLE IF NOT EXISTS frozen_pairs (
    frozen_case TEXT PRIMARY KEY,          -- normalised 'nnnn/yy' of the ex tempore preparation
    main_case   TEXT NOT NULL UNIQUE,      -- normalised 'nnnn+1/yy' of the rest of the material
    created_at  TEXT NOT NULL,
    created_by  TEXT
);
"""

_NUM_RE = re.compile(r"^\s*([A-Za-z]{0,3}\s*[-_ ]?\s*)(\d{1,6})(\s*[/\-_. ]\s*)(\d{4}|\d{2})\s*$")


def norm_case(text: str) -> str:
    """'01234/2026', '1234-26' -> '1234/26'; a range '111-114/26' -> its first number '111/26' (v0.40);
    '' when it is not a case number."""
    from .casenum import first_key
    return first_key(text or "")


def next_number(text: str) -> str:
    """The number of the rest of the material, written like the typed one: '0812/26' -> '0813/26'."""
    m = _NUM_RE.match(text or "")
    if not m:
        return ""
    prefix, num, sep, year = m.groups()
    return f"{prefix.strip()}{int(num) + 1:0{len(num)}d}{sep.strip()}{year}"


def variants(case: str) -> list[str]:
    """Spellings under which a number may have been saved ('812/26', '0812/26', '812/2026' …)."""
    k = parse_case_number(case or "")
    if not k:
        return []
    out = []
    for n in (str(k.number), f"{k.number:04d}", f"{k.number:05d}"):
        for y in (k.yy, str(k.year)):
            for sep in ("/", "-"):
                s = f"{n}{sep}{y}"
                if s not in out:
                    out.append(s)
    return out


class FrozenPairs:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        conn.executescript(SCHEMA)

    def mark(self, case_number: str, user=None) -> str:
        """The case is the ex tempore preparation; returns the (normalised) number of the rest of the material."""
        frozen = norm_case(case_number)
        if not frozen:
            raise ValueError("Za ex tempore je potreban ispravan broj slučaja (npr. 812/26).")
        from .casenum import parse
        k = parse(case_number)
        if k is not None and k.is_range:                 # v0.40: the frozen section is always one number
            raise ValueError("Ex tempore je uvek jedan broj (npr. 110/26); ostatak materijala može biti raspon "
                             "koji počinje sledećim brojem (npr. 111-114/26).")
        main = norm_case(next_number(case_number))
        with self.conn:
            for r in self.conn.execute("SELECT frozen_case, main_case FROM frozen_pairs"
                                       " WHERE main_case IN (?, ?) OR frozen_case=?", (frozen, main, main)):
                if r["frozen_case"] != frozen:
                    if r["main_case"] == frozen:
                        raise ValueError(f"Broj {frozen} je već redovna obrada uz ex tempore {r['frozen_case']}.")
                    raise ValueError(f"Broj {main} je već označen kao ex tempore.")
            self.conn.execute("INSERT OR IGNORE INTO frozen_pairs (frozen_case, main_case, created_at, created_by)"
                              " VALUES (?,?,?,?)", (frozen, main, datetime.now().isoformat(timespec="seconds"),
                                                     user.username if user is not None else None))
        return main

    def signed(self, case_number: str) -> bool:
        """Whether a report of the pair is signed: then the pair stays (the signed text names the other number)."""
        p = self.pair(case_number)
        if not p:
            return False
        nums = [norm_case(case_number), p[1]]
        return any(c["status"] == "final" or (c.get("version") or 1) > 1
                   for n in nums for c in self.find_cases(n))

    def unmark(self, case_number: str) -> None:
        if self.signed(case_number):
            raise ValueError("Izveštaj ovog ex tempore para je potpisan, pa veza dva broja ostaje.")
        with self.conn:
            self.conn.execute("DELETE FROM frozen_pairs WHERE frozen_case=?", (norm_case(case_number),))

    def pair(self, case_number: str) -> tuple[str, str] | None:
        """('frozen', number of the rest) for the ex tempore case, ('main', ex tempore number) for the rest,
        None otherwise."""
        c = norm_case(case_number)
        if not c:
            return None
        r = self.conn.execute("SELECT frozen_case, main_case FROM frozen_pairs WHERE frozen_case=? OR main_case=?",
                              (c, c)).fetchone()
        if r is None:
            return None
        return ("frozen", r[1]) if r[0] == c else ("main", r[0])

    def find_cases(self, case: str) -> list[dict]:
        """Saved cases with this number, whichever way it was written; also a range that starts with it
        (the rest of the material 111-114/26 of the ex tempore 110/26, v0.40)."""
        vs = variants(case)
        if not vs:
            return []
        ids = {r[0] for r in self.conn.execute(
            f"SELECT id FROM cases WHERE TRIM(case_number) IN ({','.join('?' * len(vs))})", vs)}
        k = parse_case_number(case or "")
        try:
            ids |= {r[0] for r in self.conn.execute(
                "SELECT case_id FROM case_nums n WHERE year=? AND num=? AND num ="
                " (SELECT MIN(num) FROM case_nums m WHERE m.case_id=n.case_id)", (k.year, k.number))}
        except storage.OperationalErrors:             # a connection without the cases' numbers (tests)
            pass
        if not ids:
            return []
        rows = self.conn.execute(f"SELECT * FROM cases WHERE id IN ({','.join('?' * len(ids))}) ORDER BY id",
                                 sorted(ids))
        return [dict(r) for r in rows]


def report_line(role: str | None, other: str) -> str:
    if role == "frozen":
        return (f"Ex tempore analiza (frozen section). Ostatak materijala se redovno histološki obrađuje "
                f"pod brojem {other}.")
    if role == "main":
        return f"Deo materijala je upućen na ex tempore analizu pod brojem {other}."
    return ""


def with_line(line: str, report_text: str) -> str:
    return f"{line}\n\n{report_text}" if line else report_text
