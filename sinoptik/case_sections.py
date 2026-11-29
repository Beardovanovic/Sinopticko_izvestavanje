"""Sections of a report that belong to the case and not to its protocol (v0.38).

What an outside laboratory answered comes after the protocol is filled in, and it is the same kind of text for a
breast carcinoma, a gastric biopsy or a frozen section. So it is not a question of any protocol: it is kept with
the answers of the case under a reserved key (as the list of elements left out of the report is), which means it
is saved, versioned and exported with the case and stays when the protocol of the case is changed. Every protocol
prints it in the same place – after its own sections and before the summary line and the signature.

    answers[SENDOUT_KEY]   the text of the section „Rezultati spoljnih laboratorija”, as the pathologist left it
    answers[IHC_KEY]       immunohistochemistry: since v0.49 the rows of sinoptik.ihc ({"v": 2, …}), printed as
                           one line „Imunofenotip: …”; a report of v0.38 keeps its table
                           {"rows": [{block, antibody, clone, result, note, order}], "orders": [...]} and prints it.

Immunohistochemistry is printed first, then the send-outs: protocol sections, Imunofenotip (or the v0.38 table),
REZULTATI SPOLJNIH LABORATORIJA, the summary line, the signature.

No Qt in this module: Protocol.render_text() asks lines() for the lines, the strip „Dodatna obrada materijala”
writes the text (sinoptik/ui/lab_orders.py).
"""
from __future__ import annotations

import re

from . import ihc as IHC

SENDOUT_KEY = "_sendouts"
SENDOUT_TITLE = "Rezultati spoljnih laboratorija"
IHC_KEY = "_ihc"
IHC_TITLE = "Imunohistohemija"
FROZEN_KEY = "_ex_tempore"          # v0.39: {"active": bool, "text": "EX TEMPORE NALAZ"} of a frozen-section case
FROZEN_TITLE = "Ex tempore nalaz"
FROZEN_REPORT_TITLE = "Ex tempore analiza (frozen section)"
# sections the program adds after the CAP protocol: immunohistochemistry comes before them (v0.49)
CODE_SECTION_IDS = ("icd_codes", "nt_codes")
CASE_KEYS = (IHC_KEY, SENDOUT_KEY, FROZEN_KEY)  # what stays with the case when its protocol is changed
RESULTS = ("pozitivno", "negativno", "fokalno pozitivno", "nije interpretabilno")
NOTE_LABEL = "Procenat / intenzitet"
MAX_NOTE = 80                       # the short field next to the result, e.g. „40%, umeren intenzitet”
MAX_CELL = 60                       # kalup, antitelo, klon
IHC_HEAD = ("Kalup", "Antitelo", "Klon", "Rezultat")


def clean_text(text) -> str:
    """The text of a section as it is kept: no spaces at line ends, no empty lines around it, and at most one
    empty line in a row inside it."""
    lines = [ln.rstrip() for ln in str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines).strip("\n"))


def sendout_text(answers: dict | None) -> str:
    """The section „Rezultati spoljnih laboratorija” of a case; "" when the report has none."""
    value = (answers or {}).get(SENDOUT_KEY)
    return clean_text(value) if isinstance(value, str) else ""


def holds(text, block) -> bool:
    """Whether `block` (one line or several) stands in `text` as whole lines. A line that only begins or ends
    like it is another line: „… : bez mutacije” is not in a text that says „… : bez mutacije ex 19”."""
    text, block = clean_text(text), clean_text(block)
    return bool(block) and f"\n{block}\n" in f"\n{text}\n"


def _swapped(text: str, old: str, new: str) -> str:
    """`text` with the whole lines `old` replaced by `new` at their first place; new "" takes them out."""
    padded = f"\n{text}\n"
    at = padded.find(f"\n{old}\n")
    return clean_text(padded[:at] + (f"\n{new}\n" if new else "\n") + padded[at + len(old) + 2:])


def with_line(text: str, line: str, earlier=()) -> str:
    """The section's text with one more result at its end. A result that is already in the text is not added a
    second time. earlier: what the same result read before it was corrected – where such lines stand, the new
    line takes their place (once; a repeated old line is taken out)."""
    text, line = clean_text(text), clean_text(line)
    if not line:
        return text
    for old in (clean_text(e) for e in earlier):
        while old and old != line and holds(text, old):
            text = _swapped(text, old, "" if holds(text, line) else line)
    if holds(text, line):
        return text
    return f"{text}\n{line}" if text else line


# ---------------------------------------------------------------- ex tempore (v0.39)
def frozen_active(answers: dict | None) -> bool:
    """Whether the case is shown and printed as an ex tempore analysis (Makroskopski opis + EX TEMPORE NALAZ)."""
    value = (answers or {}).get(FROZEN_KEY)
    return isinstance(value, dict) and bool(value.get("active"))


def frozen_text(answers: dict | None) -> str:
    """The text of EX TEMPORE NALAZ; it is kept also while the case is not an ex tempore (box unticked)."""
    value = (answers or {}).get(FROZEN_KEY)
    return clean_text(value.get("text")) if isinstance(value, dict) else ""


def frozen_value(active: bool, text) -> dict | None:
    """What is kept under FROZEN_KEY; None when the case is not an ex tempore and has no text."""
    text = clean_text(text)
    if not active and not text:
        return None
    return {"active": bool(active), "text": text}


# ---------------------------------------------------------------- immunohistochemistry
# v0.49: the rows and the line „Imunofenotip: …” are in sinoptik/ihc.py. What is below reads the table of v0.38,
# which signed reports keep and print as it was.
def _cell(value, most: int = MAX_CELL) -> str:
    return " ".join(str(value or "").split())[:most]


def clean_row(row) -> dict | None:
    """One row of a v0.38 table as it is kept; None for a row without an antibody."""
    if not isinstance(row, dict):
        return None
    out = {"block": _cell(row.get("block")), "antibody": _cell(row.get("antibody")), "clone": _cell(row.get("clone")),
           "result": _cell(row.get("result")), "note": _cell(row.get("note"), MAX_NOTE)}
    if out["result"] not in RESULTS:
        out["result"] = ""
    if not out["antibody"]:
        return None
    if isinstance(row.get("order"), int) and not isinstance(row.get("order"), bool):
        out["order"] = row["order"]
    return out


def ihc_value_of(answers: dict | None):
    """What the case keeps under IHC_KEY (a v2 value of sinoptik.ihc, a v0.38 table, or None)."""
    v = (answers or {}).get(IHC_KEY)
    return v if isinstance(v, dict) else None


def is_v1(value) -> bool:
    return isinstance(value, dict) and not IHC.is_v2(value)


def v1_rows(answers: dict | None) -> list[dict]:
    """The rows of a v0.38 table of a case; [] when it has none (or has rows of v0.49)."""
    value = ihc_value_of(answers)
    if not is_v1(value):
        return []
    return [r for r in (clean_row(x) for x in value.get("rows") or []) if r is not None]


def ihc_rows(answers: dict | None) -> list[dict]:
    """The rows of immunohistochemistry of a case, of either kind."""
    value = ihc_value_of(answers)
    return IHC.rows_of(value) if IHC.is_v2(value) else v1_rows(answers)


def result_text(row: dict) -> str:
    """v0.38: „pozitivno, 40%”; the note alone when there is no result yet; "" for neither."""
    return ", ".join(p for p in (row.get("result") or "", row.get("note") or "") if p)


def ihc_table(rows) -> list[str]:
    """A v0.38 table as lines of the report: a header line and one line per row, in columns padded with spaces."""
    rows = [r for r in (clean_row(x) for x in rows or []) if r is not None]
    if not rows:
        return []
    cells = [list(IHC_HEAD)] + [[r["block"], r["antibody"], r["clone"], result_text(r)] for r in rows]
    width = [max(len(c[i]) for c in cells) for i in range(3)]
    return ["  ".join([*(c[i].ljust(width[i]) for i in range(3)), c[3]]).rstrip() for c in cells]


def ihc_lines(answers: dict | None) -> list[str]:
    """Immunohistochemistry as lines of the report: the line „Imunofenotip: …” (v0.49), or the table of v0.38
    of an older report."""
    value = ihc_value_of(answers)
    if IHC.is_v2(value):
        line = IHC.report_line(IHC.rows_of(value))
        return line.split("\n") if line else []     # v0.56: a line per block when IHC went to several
    table = ihc_table(v1_rows(answers))
    return [IHC_TITLE.upper(), *table] if table else []


def for_addendum(value: dict | None, same_text: bool) -> dict:
    """What an addendum keeps of the immunohistochemistry it reported: the rows only when its text was signed as
    offered (otherwise the text says something else than the rows), the orders always – they are not offered
    again."""
    if not value:
        return {}
    if IHC.is_v2(value):
        if same_text:
            return {IHC_KEY: value}
        done = IHC.taken_orders(value)
        return {IHC_KEY: {"v": IHC.VERSION, "rows": [], "orders": done}} if done else {}
    kept_ = {"rows": value.get("rows") or [], "orders": value.get("orders") or []} if same_text else \
        {"rows": [], "orders": value.get("orders") or []}
    return {IHC_KEY: kept_}


def kept(answers: dict | None) -> dict:
    """What a case keeps of its answers when another protocol is chosen for it."""
    return {k: v for k, v in (answers or {}).items() if k in CASE_KEYS and v}


def lines(answers: dict | None, ihc: bool = True) -> list[str]:
    """The case's own sections as lines of the report, each after an empty line and under its title; [] when the
    case has none."""
    out: list[str] = []
    rows = ihc_lines(answers) if ihc else []        # Protocol.render_text puts them before the codes (v0.49)
    if rows:
        out += ["", *rows]
    text = sendout_text(answers)
    if text:
        out += ["", SENDOUT_TITLE.upper(), *text.split("\n")]
    return out


def export(answers: dict | None) -> dict:
    """The case's own sections for the JSON export, under names that say what they are."""
    value = ihc_value_of(answers)
    out = {"immunohistochemistry": IHC.export_rows(IHC.rows_of(value)) if IHC.is_v2(value) else
           [{k: r[k] for k in ("block", "antibody", "clone", "result", "note")} for r in v1_rows(answers)],
           "immunophenotype": IHC.report_line(IHC.rows_of(value)) if IHC.is_v2(value) else "",
           "outside_laboratories": sendout_text(answers)}
    if (answers or {}).get(FROZEN_KEY):              # v0.39: only cases that have it
        out["ex_tempore"] = {"active": frozen_active(answers), "finding": frozen_text(answers)}
    return out
