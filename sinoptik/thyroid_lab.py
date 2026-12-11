"""Nuklearna medicina, v0.124.0: „Laboratorijski nalazi” of a thyroid ultrasound report – hormones and antibodies.

Bojan, 7 Dec 2026: "add an option for hormone and antibodies levels" and "add option for Administrator to manually add
reference ranges based on lab values used for tests". Coordinator's design (11:04, 11:06):
- one optional section of the report (not per nodule): TSH, fT4, fT3, tireoglobulin, kalcitonin, anti-TPO, anti-Tg,
  TRAb; each row a value, a unit, the date of the test; rows left empty are not printed;
- the Administrator keeps the laboratory's list (settings key RANGES_KEY, the shared database, every PC the same): name,
  unit, lower and upper limit (either may be empty – no limit is invented by the program, the eight defaults come with
  EMPTY limits), on/off (an analyte switched off is hidden on new reports and kept on old ones), order, new analytes;
- a value outside the range is marked „ispod/iznad referentnog opsega” by itself (↓ / ↑ in print); with no range set
  the doctor ticks „van referentnog opsega” and may write the range as free text;
- the unit and the range in force are saved INSIDE the report row, so a later change of the list never alters a saved
  or signed report;
- decimal comma on input and print; „<0,01” and „>1000” are accepted and compared sensibly;
- no interpretation: these values change no TIRADS category and no recommendation.
No schema bump: the list lives in the settings table, the rows in the report's JSON (report["lab"]).
"""
from __future__ import annotations

import json
import re

RANGES_KEY = "nm_lab_ranges"

# id, name, default unit – the limits are left to the Administrator (they depend on the laboratory's assay)
DEFAULTS = (
    ("tsh", "TSH", "mIU/L"),
    ("ft4", "fT4", "pmol/L"),
    ("ft3", "fT3", "pmol/L"),
    ("tg", "Tireoglobulin", "µg/L"),
    ("ctn", "Kalcitonin", "pg/mL"),
    ("tpo", "Anti-TPO", "IU/mL"),
    ("atg", "Anti-Tg", "IU/mL"),
    ("trab", "TRAb", "IU/L"),
)

FLAG_TEXT = {"low": "ispod referentnog opsega", "high": "iznad referentnog opsega"}
ARROW = {"low": "↓", "high": "↑"}
MANUAL_TEXT = "van referentnog opsega"


class LabError(Exception):
    pass


# ---------------------------------------------------------------- numbers
_NUM = re.compile(r"^\s*(<=|>=|≤|≥|<|>)?\s*([0-9]+(?:[.,][0-9]+)?)\s*$")


def parse(text) -> tuple[str, float] | None:
    """('<', 0.01) for „<0,01”, ('', 6.8) for „6,8”, ('>', 1000.0) for „> 1000”; None for anything else (empty, words).
    ≤ and ≥ read as < and > (the comparison below treats them the same way)."""
    m = _NUM.match(str(text or ""))
    if not m:
        return None
    op = {"<=": "<", "≤": "<", ">=": ">", "≥": ">"}.get(m.group(1) or "", m.group(1) or "")
    return op, float(m.group(2).replace(",", "."))


def limit(text) -> float | None:
    """A reference limit typed by the Administrator: a plain number (decimal comma or point), else None."""
    p = parse(text)
    return p[1] if p and not p[0] else None


def num_text(x: float | None) -> str:
    """6.8 -> „6,8”, 4.0 -> „4”, 0.01 -> „0,01” (decimal comma, no trailing zeros)."""
    if x is None:
        return ""
    s = f"{x:.6f}".rstrip("0").rstrip(".")
    return s.replace(".", ",")


def value_text(text) -> str:
    """The value as printed: „<0,01”, „6,8”; text that is not a number is printed as typed."""
    p = parse(text)
    if p is None:
        return str(text or "").strip()
    return f"{p[0]}{num_text(p[1])}"


def range_text(low: float | None, high: float | None) -> str:
    """„0,4–4”, „< 34” (only an upper limit), „> 0,4” (only a lower one), '' without limits."""
    if low is not None and high is not None:
        return f"{num_text(low)}–{num_text(high)}"
    if high is not None:
        return f"< {num_text(high)}"
    if low is not None:
        return f"> {num_text(low)}"
    return ""


def flag(text, low: float | None, high: float | None) -> str | None:
    """'low' / 'high' when the value is surely outside the range, else None (inside, unknown or no range).
    „<x” is below the range only when x ≤ the lower limit (every value under x is under it); never above.
    „>x” is above the range only when x ≥ the upper limit; never below. A plain value compares directly."""
    p = parse(text)
    if p is None:
        return None
    op, x = p
    if op == "<":
        return "low" if low is not None and x <= low else None
    if op == ">":
        return "high" if high is not None and x >= high else None
    if low is not None and x < low:
        return "low"
    if high is not None and x > high:
        return "high"
    return None


# ---------------------------------------------------------------- the Administrator's list
def defaults(base=DEFAULTS) -> list[dict]:
    """base: (id, name, unit) rows; another report kind (O-RADS, v0.137.0) passes its own analytes."""
    return [{"id": i, "name": n, "unit": u, "low": "", "high": "", "active": True} for i, n, u in base]


def _clean(rows) -> list[dict]:
    out, seen = [], set()
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        rid, name = str(r.get("id") or "").strip(), str(r.get("name") or "").strip()
        if not rid or not name or rid in seen:
            continue
        seen.add(rid)
        out.append({"id": rid, "name": name, "unit": str(r.get("unit") or "").strip(),
                    "low": str(r.get("low") or "").strip(), "high": str(r.get("high") or "").strip(),
                    "active": bool(r.get("active", True))})
    return out


def ranges(get_setting, key: str = RANGES_KEY, base=DEFAULTS) -> list[dict]:
    """The list in force, in the Administrator's order. get_setting: db.setting (key -> str | None).
    Nothing saved yet (or unreadable): the eight defaults with empty limits. key/base: another report kind's own
    list (O-RADS, v0.137.0: its own settings key and analytes)."""
    raw = get_setting(key)
    if not raw:
        return defaults(base)
    try:
        rows = _clean(json.loads(raw))
    except (TypeError, ValueError):
        return defaults(base)
    return rows or defaults(base)


def validate(rows: list[dict]) -> list[dict]:
    """The rows as they will be saved, or LabError naming what is wrong (Serbian, shown to the Administrator)."""
    rows = _clean(rows)
    names = [r["name"].lower() for r in rows]
    for r in rows:
        if names.count(r["name"].lower()) > 1:
            raise LabError(f"Analit „{r['name']}” je naveden dva puta.")
        for key, what in (("low", "donja"), ("high", "gornja")):
            if r[key] and limit(r[key]) is None:
                raise LabError(f"{r['name']}: {what} granica „{r[key]}” nije broj.")
        lo, hi = limit(r["low"]), limit(r["high"])
        if lo is not None and hi is not None and lo > hi:
            raise LabError(f"{r['name']}: donja granica je veća od gornje.")
        r["low"] = num_text(lo) if lo is not None else ""
        r["high"] = num_text(hi) if hi is not None else ""
    if not rows:
        raise LabError("Spisak analita ne može biti prazan.")
    return rows


def may_edit(user) -> bool:
    return user is None or user.can("settings")


def save_ranges(set_setting, user, rows: list[dict], key: str = RANGES_KEY) -> list[dict]:
    """Administrator only. set_setting: db.set_setting (key, value)."""
    if not may_edit(user):
        raise LabError("Referentne opsege menja samo administrator.")
    rows = validate(rows)
    set_setting(key, json.dumps(rows, ensure_ascii=False))
    return rows


def new_id(rows: list[dict]) -> str:
    taken = {r.get("id") for r in rows}
    n = 1
    while f"x{n}" in taken:
        n += 1
    return f"x{n}"


# ---------------------------------------------------------------- the rows of a report
def row_from(analyte: dict) -> dict:
    """An empty report row for an analyte of the list: its name, unit and limits as they are now (kept in the row)."""
    return {"id": analyte["id"], "name": analyte["name"], "unit": analyte.get("unit") or "",
            "low": analyte.get("low") or "", "high": analyte.get("high") or "", "value": "", "date": "",
            "out": False, "ref": ""}


def filled(row: dict) -> bool:
    return bool(str(row.get("value") or "").strip())


def form_rows(saved: list[dict] | None, current: list[dict]) -> list[dict]:
    """The rows the form shows: every filled row of the report as saved (its own unit and range, also of an analyte
    switched off or removed since), then the active analytes of the list not in the report yet."""
    out = [dict(r) for r in saved or [] if isinstance(r, dict) and r.get("id")]
    out = [r for r in out if filled(r) or any(a["id"] == r["id"] and a.get("active", True) for a in current)]
    have = {r["id"] for r in out}
    for a in current:
        if a.get("active", True) and a["id"] not in have:
            out.append(row_from(a))
    order = {a["id"]: i for i, a in enumerate(current)}
    return sorted(out, key=lambda r: order.get(r["id"], len(order)))


def stamp(row: dict, current: list[dict]) -> dict:
    """A row as saved: an EMPTY row takes the list's unit/limits as they are now; a filled row keeps what it has
    (the range in force when the value was entered and saved)."""
    if filled(row):
        return row
    a = next((x for x in current if x["id"] == row.get("id")), None)
    return row_from(a) if a else row


def row_flag(row: dict) -> str | None:
    """'low' / 'high' (automatic, from the row's own limits) or 'manual' (the doctor's tick, only without limits)."""
    lo, hi = limit(row.get("low")), limit(row.get("high"))
    if lo is None and hi is None:
        return "manual" if row.get("out") and filled(row) else None
    return flag(row.get("value"), lo, hi)


def row_range(row: dict) -> str:
    lo, hi = limit(row.get("low")), limit(row.get("high"))
    return range_text(lo, hi) or str(row.get("ref") or "").strip()


def row_text(row: dict) -> str:
    """„TSH 6,8 mIU/L (0,4–4) ↑ 03.12.2026.” – the line of one analyte (empty rows give '')."""
    if not filled(row):
        return ""
    t = f"{row.get('name')} {value_text(row.get('value'))}"
    if str(row.get("unit") or "").strip():
        t += f" {row['unit'].strip()}"
    rng = row_range(row)
    if rng:
        t += f" ({rng})"
    fl = row_flag(row)
    if fl in ARROW:
        t += f" {ARROW[fl]}"
    elif fl == "manual":
        t += f" – {MANUAL_TEXT}"
    d = str(row.get("date") or "").strip()
    if d:
        t += f" {d}"
    return t


def lines(report: dict) -> list[str]:
    """The printed part: „Laboratorijski nalazi: TSH 6,8 mIU/L (0,4–4) ↑ 03.12.2026.; fT4 …” or nothing."""
    rows = [row_text(r) for r in report.get("lab") or [] if isinstance(r, dict)]
    rows = [r for r in rows if r]
    if not rows:
        return []
    text = "Laboratorijski nalazi: " + "; ".join(rows)
    return [text if text.endswith(".") else text + "."]
