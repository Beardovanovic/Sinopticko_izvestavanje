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

# Spaces never matter around '/' (Bojan, 26-27 Nov 2026): every place that reads a case number from text (typed
# "Broj slučaja", search, file and folder names of photos, slide labels read by OCR, scanned codes) first passes
# it through tidy(): any kind and count of white space (tabs, non-breaking and thin spaces) becomes one space,
# slash and dash look-alikes become '/' and '-', and the spaces around '/' are dropped.
_LOOKALIKES = str.maketrans({"\u2044": "/", "\u2215": "/", "\uff0f": "/", "\u29f8": "/", "\\": "/",
                             "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-",
                             "\u2212": "-", "\ufe63": "-", "\uff0d": "-"})
_SPACES = re.compile(r"\s+")
# OCR only: with a wide gap RapidOCR finds the '/' as a box of its own and reads it as '_', '|', '!' (or 'I', 'l'
# between spaces): '10926 _ 26'. Only between a number and the next digit, never a digit itself.
_OCR_SLASH = re.compile(r"(?<=[0-9Oo]) ?[_|!] ?(?=[0-9Oo])|(?<=[0-9Oo]) [Il] (?=[0-9Oo])")
_AROUND_SLASH = re.compile(r" ?/ ?")


def tidy(text: str, ocr: bool = False) -> str:
    """'10926  \u00a0/ \t26' -> '10926/26'; with ocr=True also '10926 _ 26' -> '10926/26'."""
    t = _SPACES.sub(" ", (text or "").translate(_LOOKALIKES)).strip()
    if ocr:
        t = _OCR_SLASH.sub("/", t)
    t = _AROUND_SLASH.sub("/", t)
    return t.replace("//", "/") if ocr else t                      # '10926/ / 26': the '/' read twice


_RANGE_RE = re.compile(r"^\s*0*(\d{1,6})\s*-\s*0*(\d{1,6})\s*/\s*(\d{4}|\d{2})\s*$")
# The letter part and the number may be written apart ('C-1234/26', 'C 1234/26'), together ('C1234/26') or, as a
# scanner types 'C-1234/26' through the Serbian Latin layout, with an apostrophe ("C'1234-26").
_SINGLE_RE = re.compile(r"^\s*(?:([A-Za-z]{1,3})\s*[-_ ']?\s*)?0*(\d{1,6})\s*[/\-_. ]\s*(\d{4}|\d{2})\s*$")

# THE ONE PLACE for the letters a PH number may carry before it („C-1234/26”), upper or lower case (Bojan, 24 Dec 2026:
# letters are used, and the one he named is C). Any other letters before a number are refused wherever a PH number is
# typed or scanned (letters_refusal); frozenset() would allow none, None any one to three letters (as until v0.159.0).
# A case saved earlier with other letters keeps working from lists and search results: the readers of numbers the
# program itself stored (the case's own number) pass saved=True.
PH_LETTER_PREFIXES: frozenset[str] | None = frozenset({"C"})


def ph_letters_ok(letters: str | None, saved: bool = False) -> bool:
    """Whether letters standing before a PH number are allowed there ('' / None: no letters, always allowed).
    saved=True: a number the program already holds (any one to three letters, as before the rule)."""
    if not letters:
        return True
    if saved or PH_LETTER_PREFIXES is None:
        return True
    up = letters.translate(_CYRILLIC_KEYS).upper()
    return up in PH_LETTER_PREFIXES or up.translate(_QWERTZ) in PH_LETTER_PREFIXES


def allowed_letters_text() -> str:
    """'C' (or 'C ili X'): the allowed letters as the messages name them; '' when none are allowed."""
    return " ili ".join(sorted(PH_LETTER_PREFIXES or ()))


# ---------------------------------------------------------------- order numbers are never case numbers (RO5a)
# Since v0.157.0 the bar code of an order sheet and its container sticker holds the ORDER number (IMG-0042/26,
# GIN-0007/26, NM-0012/26). Order numbers are small running numbers per year like PH numbers, so nearly every one has
# a PH twin: read as a case number, „IMG-0042/26” would open PH 42/26 of another patient. Every place that reads a
# case number asks order_number() first. The letters come from the order-source registry (order_sources.prefixes),
# so a future order type is covered without a change here.
# A keyboard-mode scanner types through the PC's keyboard layout: on the Serbian Cyrillic layout the letter keys give
# Cyrillic letters (the key of I gives И), on the Serbian Latin layout (QWERTZ) Y and Z swap, and on both the
# separators arrive as other characters ('IMG'0042-26'). The reception dialogs read the same forms (ui/order_base).
_CYRILLIC_KEYS = str.maketrans("ЉЊЕРТЗУИОПАСДФГХЈКЛЅЏЦВБНМљњертзуиопасдфгхјклѕџцвбнм",
                               "QWERTYUIOPASDFGHJKLZXCVBNMqwertyuiopasdfghjklzxcvbnm")
_QWERTZ = str.maketrans("YZyz", "ZYzy")
_ORDER_RE = re.compile(r"([A-Za-z]{1,4})[^0-9A-Za-z]*([0-9]{1,6})[^0-9A-Za-z]+([0-9]{4}|[0-9]{2})")
ORDER_REFUSED = ("„{number}” je broj uputnice, a ne broj slučaja (PH). Uzorak po uputnici prima laboratorija u "
                 "prozoru za prijem uputnica; slučaj se otvara po svom PH broju.")


def order_prefixes() -> tuple[str, ...]:
    from . import order_sources
    return order_sources.order_prefixes()


def order_number(text: str | None) -> str | None:
    """The normalised order number ('IMG-0042/26') when the text is an order number – typed, or scanned through any
    keyboard layout ('IMG'0042-26', 'ИМГ-0042/26', 'gin 7/26') – else None. Only the letters of a registered order
    source count: 'C-1234/26' is no order number."""
    t = tidy(str(text or "")).translate(_CYRILLIC_KEYS)
    if not t or not any(ch.isalpha() for ch in t):
        return None                                   # a plain number: never an order (the quick way out)
    m = _ORDER_RE.fullmatch(t)
    if not m:
        return None
    prefixes = order_prefixes()
    letters = m.group(1).upper()
    for cand in (letters, letters.translate(_QWERTZ)):
        if cand in prefixes:
            return f"{cand}-{int(m.group(2)):04d}/{int(m.group(3)) % 100:02d}"
    return None


def order_refusal(text: str | None) -> str:
    """The message for an order number given where a case number belongs; '' when the text is no order number."""
    o = order_number(text)
    return ORDER_REFUSED.format(number=o) if o else ""


# A PH number with letters other than PH_LETTER_PREFIXES ('AB-1234/26', 'X 12/26') is refused where a number is typed
# or scanned, in the style of ORDER_REFUSED, and never opens a case (24 Dec 2026).
LETTERS_REFUSED = ("„{text}” nije broj slučaja (PH): ispred PH broja može da stoji samo {allowed} (npr. "
                   "{example}) ili nijedno slovo (1234/26). Slučaj se otvara po svom PH broju.")
NO_LETTERS_REFUSED = ("„{text}” nije broj slučaja (PH): ispred PH broja se ne pišu slova (npr. 1234/26). Slučaj se "
                      "otvara po svom PH broju.")


def _letters_match(text: str | None) -> re.Match | None:
    """The letters-and-number shape of a typed text (Cyrillic keys read as the Latin letters of the same keys)."""
    return _SINGLE_RE.match(tidy(str(text or "")).translate(_CYRILLIC_KEYS))


def letters_refusal(text: str | None) -> str:
    """The message for a typed or scanned PH number whose letters are not allowed ('AB-1234/26'); '' for anything
    else (a plain number, an allowed 'C-1234/26', an order number – order_refusal says that one – or other text)."""
    m = _letters_match(text)
    if not m or not m.group(1) or ph_letters_ok(m.group(1)) or order_number(text):
        return ""
    t = tidy(str(text))
    allowed = allowed_letters_text()
    if not allowed:
        return NO_LETTERS_REFUSED.format(text=t)
    first = sorted(PH_LETTER_PREFIXES)[0]
    return LETTERS_REFUSED.format(text=t, allowed=allowed, example=f"{first}-1234/26")


def refusal(text: str | None) -> str:
    """Why a typed or scanned text cannot be a PH number although it looks like one: an order number (RO5a) or
    letters that PH numbers do not carry; '' otherwise."""
    return order_refusal(text) or letters_refusal(text)


def order_search_re() -> re.Pattern:
    """Finds order numbers inside a longer text (the bug-report export removes them like case numbers)."""
    letters = "|".join(sorted(map(re.escape, order_prefixes()), key=len, reverse=True)) or "(?!)"
    return re.compile(rf"(?i)(?<![A-Za-z0-9])(?:{letters})[^0-9A-Za-z\n]{{0,3}}[0-9]{{1,6}}[^0-9A-Za-z\n]{{1,3}}"
                      rf"(?:[0-9]{{4}}|[0-9]{{2}})(?![0-9])")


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


def parse(text: str, saved: bool = False) -> CaseNo | None:
    """'110-114/26', '0110 - 0114/2026', '1234/26', '1234-26', 'C-1234/26' -> CaseNo; anything else -> None.
    An order number ('IMG-0042/26', order_number) is never a case number; letters other than PH_LETTER_PREFIXES
    ('AB-1234/26') make no case number, except with saved=True: a number the program itself stored (a case saved
    before the rule keeps its letters and still works). Limits are not checked here (see check)."""
    text = tidy(text)
    m = _RANGE_RE.match(text)
    if m:
        return CaseNo(int(m.group(1)), int(m.group(2)), _year(m.group(3)))
    m = _letters_match(text)
    if m and ph_letters_ok(m.group(1), saved) and not (m.group(1) and order_number(text)):
        n = int(m.group(2))
        return CaseNo(n, n, _year(m.group(3)))
    return None


def check(text: str, saved: bool = False) -> tuple[CaseNo | None, str]:
    """(number, "") when the text is a valid case number or range, else (None, the reason in Serbian).
    saved=True: the text is the number the case was saved with (old letters allowed, see parse)."""
    t = tidy(text)
    if not t:
        return None, "Unesite broj slučaja. " + FORMAT_HINT
    refused = order_refusal(t) or ("" if saved else letters_refusal(t))
    if refused:
        return None, refused
    k = parse(t, saved)
    if k is None:
        return None, f"„{t}” nije broj slučaja. " + FORMAT_HINT
    if not (1 <= k.first <= MAX_NUMBER and 1 <= k.last <= MAX_NUMBER):
        return None, f"Broj slučaja mora biti od 1 do {MAX_NUMBER}."
    if k.last < k.first or (k.last == k.first and _RANGE_RE.match(t)):
        return None, "U rasponu brojeva drugi broj mora biti veći od prvog (npr. 110-114/26)."
    if k.last - k.first + 1 > MAX_RANGE:
        return None, f"Raspon može imati najviše {MAX_RANGE} brojeva."
    return k, ""


def case_numbers(case_number: str, saved: bool = False) -> list[str]:
    """All numbers of a case as 'n/yy' (one for a single number, every number of a range); [] when the text is
    not a case number. Photo and slide panels look a case up under each of them. saved: see parse."""
    k = parse(case_number, saved)
    if k is None or k.last < k.first or k.last - k.first + 1 > MAX_RANGE:
        return []
    return k.keys()


def saved_text(case_number: str | None) -> str:
    """A number the program itself stored, in the form every reader of typed numbers takes: a case saved before the
    C-only rule with other letters ('X-12/26') -> '12/26'; anything else is returned unchanged."""
    t = case_number or ""
    if parse(t) is not None:
        return t
    k = parse(t, saved=True)
    return k.text() if k is not None else t


def first_key(case_number: str, saved: bool = False) -> str:
    """The main number of a case as 'n/yy' (the first of a range); '' when it is not a case number. saved: see
    parse."""
    nums = case_numbers(case_number, saved)
    return nums[0] if nums else ""
