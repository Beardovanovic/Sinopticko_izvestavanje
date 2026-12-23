"""One cell writer for every Excel export of the program (no Qt here).

Code review v0.152.1, findings C64, C40 and C39 (v0.155.0):

- C64: text typed or pasted into the program can hold control characters that Excel refuses (Word's soft line break
  \\x0b, the group separator \\x1d of a scanned code, a bell \\x07 …). openpyxl raises IllegalCharacterError on such a
  cell and no file was written – for the append-only registers (Saopštenja, lot verification …) never again, because
  the record cannot be changed. Here a soft line break or a page break becomes a line break and every other such
  character is left out; what is stored in the database is not touched, so an export that was broken works again
  with every row.
- C40: a text that starts with „=” is never written as a formula (and „#N/A”, „#DIV/0!” … never as an Excel error):
  it stays the text the user typed. Only a formula the program itself builds (`formula=True`) stays a formula.
- C39: a text is written as text, so a patient ID, a protocol number, a lot or any other code keeps its leading
  zeros and all of its digits; a text that looks like a number also gets the text format „@”, so Excel does not
  turn it into a number when the cell is edited. A text becomes a number only where the caller declares the column
  numeric (`number()`), and even then not „007” or a code of more than 15 digits.

Every writer goes through `append()` / `put()` and saves with `save()`, which writes to a temporary file in the same
folder and puts it in place only when the whole file is written (no half-written workbook under the right name), and
which turns into text any formula that did not come through `put(..., formula=True)`.
"""
from __future__ import annotations

import logging
import os
import re
import tempfile
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")   # what openpyxl (and the xlsx format) refuses in a cell
BREAKS = re.compile(r"[\x0b\x0c]")                       # soft line break (Word, Shift+Enter) and page break
TEXT_MAX = 32767                                         # the most characters Excel keeps in one cell
_NUMBER_LIKE = re.compile(r"^\s*[-+]?[\d.,]")            # a text Excel would read as a number (or a date) on edit
_PLAIN_NUMBER = re.compile(r"^-?\d+([.,]\d+)?$")
_CSV_DANGER = ("=", "+", "-", "@", "\t", "\r")
_KEEP = (bool, int, float, Decimal, datetime, date, time)
_FORMULAS = "_brpis_formulas"                            # cells a writer built as formulas on purpose (per sheet)
log = logging.getLogger(__name__)


def text(s: str) -> str:
    """The text without the characters Excel refuses; a soft line break or a page break becomes a line break."""
    if ILLEGAL.search(s):
        s = ILLEGAL.sub("", BREAKS.sub("\n", s))
    return s if len(s) <= TEXT_MAX else s[:TEXT_MAX - 1] + "…"


def value(v):
    """What may go into a cell: numbers, dates and times as they are, everything else as clean text."""
    if v is None or isinstance(v, _KEEP):
        return v
    return text(v if isinstance(v, str) else str(v))


def number(v):
    """A value of a column the caller declares numeric: a plain number written as text („12”, „-1,5”) becomes a
    number (decimal comma accepted); a code with a leading zero („007”), one of more than 15 digits, an empty cell
    and any other text stay as they are."""
    if not isinstance(v, str):
        return v
    s = v.strip()
    if not _PLAIN_NUMBER.match(s):
        return v
    digits = s.lstrip("-")
    whole = re.split(r"[.,]", digits)[0]
    if (len(whole) > 1 and whole.startswith("0")) or sum(ch.isdigit() for ch in digits) > 15:
        return v
    f = float(s.replace(",", "."))
    return int(f) if re.fullmatch(r"-?\d+", s) else f


def _bind(c, v, formula: bool) -> None:
    if isinstance(v, str):
        if c.data_type in ("f", "e") and not formula:     # „=…” or „#N/A” typed by a user: text
            c.data_type = "s"
        if c.data_type == "s" and _NUMBER_LIKE.match(v):
            c.number_format = "@"


def put(ws, row: int, column: int, v, *, formula: bool = False):
    """One cell; returns it (for the font, alignment …). formula=True only for a formula the program builds."""
    v = value(v)
    c = ws.cell(row=row, column=column)
    c.value = v
    _bind(c, v, formula)
    if formula and c.data_type == "f":
        _formulas(ws).add(c.coordinate)
    return c


def append(ws, values=()) -> int:
    """One row below the last one (like Worksheet.append, without asking the sheet for its size, C41); returns its
    number. No cell of it is ever a formula."""
    from openpyxl.cell.cell import Cell
    cells = []
    for v in values:
        v = value(v)
        c = Cell(ws, value=v)
        _bind(c, v, False)
        cells.append(c)
    ws.append(cells)
    return ws._current_row


def _formulas(ws) -> set:
    s = ws.__dict__.get(_FORMULAS)
    if s is None:
        s = set()
        setattr(ws, _FORMULAS, s)
    return s


def guard(wb) -> None:
    """Every formula that a writer did not build on purpose becomes text (also in a sheet written without put())."""
    for ws in wb.worksheets:
        ok = ws.__dict__.get(_FORMULAS) or set()
        for c in list(getattr(ws, "_cells", {}).values()):
            if c.data_type in ("f", "e") and c.coordinate not in ok:
                c.data_type = "s"


def save(wb, path) -> None:
    """Guard the workbook, write it next to `path` and put it in place only when it is complete."""
    guard(wb)
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.stem[:40]}-", suffix=".tmp", dir=str(path.parent) or ".")
    os.close(fd)
    try:
        wb.save(tmp)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def csv_value(v) -> str:
    """A CSV cell that Excel never runs as a formula: a text starting with = + - @ gets an apostrophe in front
    (a plain negative number such as „-7” stays as it is)."""
    s = "" if v is None else str(v)
    if s.startswith(_CSV_DANGER) and not _PLAIN_NUMBER.match(s.strip()):
        return "'" + s
    return s


def failure(e: BaseException) -> str:
    """The message of a failed export for the window (and the error in the program's log): the file was not
    saved, and why – instead of the general error box (C64)."""
    if isinstance(e, OSError):
        log.warning("Izvoz nije sačuvan: %s", e)
        return (f"Datoteka nije sačuvana: {e}\n\nAko je datoteka otvorena u Excelu, zatvorite je i pokušajte "
                "ponovo.")
    log.error("Izvoz nije uspeo", exc_info=e)
    return f"Izvoz nije uspeo, datoteka nije sačuvana ({type(e).__name__}: {e})."
