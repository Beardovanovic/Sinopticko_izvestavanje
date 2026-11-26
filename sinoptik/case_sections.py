"""Sections of a report that belong to the case and not to its protocol (v0.38).

What an outside laboratory answered comes after the protocol is filled in, and it is the same kind of text for a
breast carcinoma, a gastric biopsy or a frozen section. So it is not a question of any protocol: it is kept with
the answers of the case under a reserved key (as the list of elements left out of the report is), which means it
is saved, versioned and exported with the case and stays when the protocol of the case is changed. Every protocol
prints it in the same place – after its own sections and before the summary line and the signature.

    answers[SENDOUT_KEY]   the text of the section „Rezultati spoljnih laboratorija”, as the pathologist left it
    answers[IHC_KEY]       the table „Imunohistohemija”: {"rows": [{block, antibody, clone, result, note, order}],
                           "orders": [ids of the finished orders whose antibodies the table took]}. A row the
                           pathologist removed does not come back, because its order stays in "orders".

The table is printed first, then the send-outs: protocol sections, IMUNOHISTOHEMIJA, REZULTATI SPOLJNIH
LABORATORIJA, the summary line, the signature.

No Qt in this module: Protocol.render_text() asks lines() for the lines, the strip „Dodatna obrada materijala”
writes the text (sinoptik/ui/lab_orders.py).
"""
from __future__ import annotations

import re

SENDOUT_KEY = "_sendouts"
SENDOUT_TITLE = "Rezultati spoljnih laboratorija"
IHC_KEY = "_ihc"
IHC_TITLE = "Imunohistohemija"
FROZEN_KEY = "_ex_tempore"          # v0.39: {"active": bool, "text": "EX TEMPORE NALAZ"} of a frozen-section case
FROZEN_TITLE = "Ex tempore nalaz"
FROZEN_REPORT_TITLE = "Ex tempore analiza (frozen section)"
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


# ---------------------------------------------------------------- the table „Imunohistohemija”
def _cell(value, most: int = MAX_CELL) -> str:
    return " ".join(str(value or "").split())[:most]


def clean_row(row) -> dict | None:
    """One row of the table as it is kept; None for a row without an antibody."""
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


def _ids(values) -> list[int]:
    out: list[int] = []
    for v in values if isinstance(values, (list, tuple)) else []:
        if isinstance(v, int) and not isinstance(v, bool) and v not in out:
            out.append(v)
    return out


def ihc_rows(answers: dict | None) -> list[dict]:
    """The rows of the table „Imunohistohemija” of a case; [] when it has none."""
    value = (answers or {}).get(IHC_KEY)
    if not isinstance(value, dict):
        return []
    return [r for r in (clean_row(x) for x in value.get("rows") or []) if r is not None]


def ihc_orders(answers: dict | None) -> list[int]:
    """The ids of the orders whose antibodies the table already took (also those whose rows were removed)."""
    value = (answers or {}).get(IHC_KEY)
    return _ids(value.get("orders")) if isinstance(value, dict) else []


def ihc_value(rows, orders=()) -> dict | None:
    """What is kept under IHC_KEY; None when there is nothing (no rows and no orders taken)."""
    rows = [r for r in (clean_row(x) for x in rows or []) if r is not None]
    orders = _ids(list(orders))
    for r in rows:
        if "order" in r and r["order"] not in orders:
            orders.append(r["order"])
    return {"rows": rows, "orders": orders} if rows or orders else None


def order_rows(order: dict) -> list[dict]:
    """The rows a finished immunohistochemistry order gives: its block and each antibody with the clone that
    was copied when the order was finished; the result is still empty."""
    return [{"block": _cell(order.get("block")), "antibody": _cell(a.get("name")), "clone": _cell(a.get("clone")),
             "result": "", "note": "", "order": order["id"]}
            for a in sorted(order.get("antibodies") or [], key=lambda a: a.get("n") or 0) if _cell(a.get("name"))]


def reported_orders(addenda) -> list[int]:
    """The orders that signed addenda of the case already reported."""
    out: list[int] = []
    for a in addenda or []:
        answers = a.get("answers") if isinstance(a, dict) else None
        for oid in ihc_orders(answers if isinstance(answers, dict) else None):
            if oid not in out:
                out.append(oid)
    return out


def pending_orders(orders, answers: dict | None, addenda=()) -> list[dict]:
    """Finished immunohistochemistry orders of the case that neither the table nor an addendum has taken."""
    taken = set(ihc_orders(answers)) | set(reported_orders(addenda))
    return [o for o in orders or [] if o.get("kind") == "antibodies" and o.get("status") == "done"
            and o.get("id") not in taken and order_rows(o)]


def with_orders(answers: dict | None, orders, addenda=()) -> dict | None:
    """The table with the rows of the orders that finished since; None when nothing is new."""
    new = pending_orders(orders, answers, addenda)
    if not new:
        return None
    rows = ihc_rows(answers) + [r for o in new for r in order_rows(o)]
    return ihc_value(rows, ihc_orders(answers) + [o["id"] for o in new])


def result_text(row: dict) -> str:
    """„pozitivno, 40%”; the note alone when there is no result yet; "" for neither."""
    return ", ".join(p for p in (row.get("result") or "", row.get("note") or "") if p)


def ihc_table(rows) -> list[str]:
    """The table as lines of the report: a header line and one line per row, in columns padded with spaces
    (the report is shown and printed in a fixed-width font)."""
    rows = [r for r in (clean_row(x) for x in rows or []) if r is not None]
    if not rows:
        return []
    cells = [list(IHC_HEAD)] + [[r["block"], r["antibody"], r["clone"], result_text(r)] for r in rows]
    width = [max(len(c[i]) for c in cells) for i in range(3)]
    return ["  ".join([*(c[i].ljust(width[i]) for i in range(3)), c[3]]).rstrip() for c in cells]


def missing_results(answers: dict | None) -> list[str]:
    """The antibodies of the rows that have no result yet."""
    return [r["antibody"] for r in ihc_rows(answers) if not r["result"]]


def addendum_text(rows) -> str:
    """The text an addendum with the table starts with."""
    table = ihc_table(rows)
    return "\n".join([IHC_TITLE.upper(), *table]) if table else ""


def for_addendum(value: dict | None, same_text: bool) -> dict:
    """What an addendum keeps of the table it reported: the rows only when its text was signed as offered
    (otherwise the text says something else than the rows), the orders always – they are not offered again."""
    if not value:
        return {}
    kept_ = {"rows": value.get("rows") or [], "orders": value.get("orders") or []} if same_text else \
        {"rows": [], "orders": value.get("orders") or []}
    return {IHC_KEY: kept_}


def kept(answers: dict | None) -> dict:
    """What a case keeps of its answers when another protocol is chosen for it."""
    return {k: v for k, v in (answers or {}).items() if k in CASE_KEYS and v}


def lines(answers: dict | None) -> list[str]:
    """The case's own sections as lines of the report, each after an empty line and under its title; [] when the
    case has none."""
    out: list[str] = []
    table = ihc_table(ihc_rows(answers))
    if table:
        out += ["", IHC_TITLE.upper(), *table]
    text = sendout_text(answers)
    if text:
        out += ["", SENDOUT_TITLE.upper(), *text.split("\n")]
    return out


def export(answers: dict | None) -> dict:
    """The case's own sections for the JSON export, under names that say what they are."""
    out = {"immunohistochemistry": [{k: r[k] for k in ("block", "antibody", "clone", "result", "note")}
                                    for r in ihc_rows(answers)],
           "outside_laboratories": sendout_text(answers)}
    if (answers or {}).get(FROZEN_KEY):              # v0.39: only cases that have it
        out["ex_tempore"] = {"active": frozen_active(answers), "finding": frozen_text(answers)}
    return out
