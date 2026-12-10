"""Fixation times of breast specimens (research item P6, coordinator's design of 4 Dec 2026).

ER, PR and HER2 results depend on how the tissue was fixed. The ASCO/CAP breast guidelines ask for the cold
ischaemia time (tissue removed -> put in formalin) to be at most 1 hour and for fixation in 10 % neutral buffered
formalin to last 6 to 72 hours. Three times are kept per case:

- removed_at   the tissue was removed (Uzeto),
- formalin_in  it was put in formalin (U formalinu),
- formalin_out it was taken out of formalin (processing started; Iz formalina).

Whoever has a time writes it: the technician at the grossing table, the pathologist when reporting. The first two
are taken from the linked order of the imaging centre (B1: taken_at, formalin_at) until someone writes them here.

- Missing or out-of-range times are shown as a row of the reminder strip and in the one warning before the
  signature; they never block it.
- The report: when all three times are written before signing, the signed report text holds one sentence with the
  cold ischaemia and the fixation time; the caveat about ER, PR and HER2 is added only when a time is out of range.
  Missing times print nothing (coordinator, 4 Dec 19:05). The sentence is part of the signed report (medical
  content, seen by the centres); it is kept in `signed_line` at signing, so a signed report never changes later.
- Administrator (Podešavanja → Podsetnici…): on/off and the three limits.

Table `case_fixation` is made at every start with CREATE TABLE IF NOT EXISTS (no schema number of its own). No Qt.
"""
from __future__ import annotations

from datetime import datetime

from . import storage

PROTOCOLS = frozenset({"breast_invasive_bx", "breast_invasive_res", "breast_dcis", "breast_dcis_bx", "breast_bmk"})
FIELDS = (("removed_at", "Vreme uzimanja tkiva"), ("formalin_in", "Vreme stavljanja u formalin"),
          ("formalin_out", "Vreme vađenja iz formalina"))
ON_KEY = "fiksacija_ukljucena"
CI_MAX_KEY = "fiksacija_ishemija_max_min"
FIX_MIN_KEY = "fiksacija_min_h"
FIX_MAX_KEY = "fiksacija_max_h"
DEFAULTS = {"on": True, "ci_max": 60, "fix_min": 6, "fix_max": 72}
CAVEAT = "što može uticati na rezultate ER, PR i HER2"

SCHEMA = """
CREATE TABLE IF NOT EXISTS case_fixation (
    case_id      INTEGER PRIMARY KEY,
    removed_at   TEXT,                      -- ISO date and time to the minute
    formalin_in  TEXT,
    formalin_out TEXT,
    signed_line  TEXT,                      -- the sentence of the report as signed ('' = none)
    by_user      TEXT,
    by_name      TEXT,
    at           TEXT
);
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def create(conn) -> None:
    conn.executescript(SCHEMA)


def applies(protocol_id: str | None) -> bool:
    return protocol_id in PROTOCOLS


def _setting(conn, key: str) -> str | None:
    try:
        r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    except storage.Errors:
        return None
    return r[0] if r else None


def _number(conn, key: str, default: float) -> float:
    try:
        return float(_setting(conn, key) or default)
    except ValueError:
        return default


def limits(conn) -> dict:
    """The Administrator's choice: on/off, cold ischaemia at most (minutes), fixation from/to (hours)."""
    return {"on": (_setting(conn, ON_KEY) or "1") != "0",
            "ci_max": _number(conn, CI_MAX_KEY, DEFAULTS["ci_max"]),
            "fix_min": _number(conn, FIX_MIN_KEY, DEFAULTS["fix_min"]),
            "fix_max": _number(conn, FIX_MAX_KEY, DEFAULTS["fix_max"])}


def set_limits(conn, on: bool, ci_max: float, fix_min: float, fix_max: float) -> None:
    if not (0 < ci_max <= 24 * 60):
        raise ValueError("Najduža hladna ishemija mora biti između 1 i 1440 minuta.")
    if not (0 <= fix_min < fix_max <= 24 * 30):
        raise ValueError("Najkraća fiksacija mora biti manja od najduže (najviše 720 sati).")
    with conn:
        for key, value in ((ON_KEY, "1" if on else "0"), (CI_MAX_KEY, _num(ci_max)), (FIX_MIN_KEY, _num(fix_min)),
                           (FIX_MAX_KEY, _num(fix_max))):
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, value))


def _num(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{float(x):g}"


def _dt(iso: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(iso) if iso else None
    except ValueError:
        return None


def when(iso: str | None) -> str:
    d = _dt(iso)
    return d.strftime("%d.%m.%Y. %H:%M") if d else ""


# ---------------------------------------------------------------- the times of a case
def saved(conn, case_id: int | None) -> dict:
    """The row of the case ({} when there is none)."""
    if case_id is None:
        return {}
    try:
        r = conn.execute("SELECT * FROM case_fixation WHERE case_id=?", (case_id,)).fetchone()
    except storage.Errors:
        return {}
    return dict(r) if r else {}


def from_order(conn, case_id: int | None, case_number: str | None) -> dict:
    """removed_at / formalin_in of the linked order of the imaging centre (B1), {} when there is none. Which orders
    give these times, and how, is the source's fixation() in order_sources.py (today only a tissue biopsy of the
    imaging centre)."""
    from . import order_links, order_sources
    try:
        links = order_links.links_of_case(conn, case_id, case_number)
    except storage.Errors:
        return {}
    for link in links:
        o = link.get("order")
        src = order_sources.get(link.get("source"))
        if src is None or src.fixation is None or not o or o.get("status") == "cancelled":
            continue
        times = src.fixation(o)
        if times:
            return times
    return {}


def effective(conn, case_id: int | None, case_number: str | None, pending: dict | None = None) -> dict:
    """The three times as they count now: written here (saved, or still pending for a case not saved yet), else
    taken from the linked order. 'source' tells, per field, 'case' or 'order'."""
    row = {**saved(conn, case_id), **{k: v for k, v in (pending or {}).items()}}
    order = from_order(conn, case_id, case_number)
    out = {"source": {}}
    for key, _label in FIELDS:
        if row.get(key):
            out[key], out["source"][key] = row[key], "case"
        elif order.get(key):
            out[key], out["source"][key] = order[key], "order"
        else:
            out[key] = None
    return out


def check_times(times: dict) -> str:
    """'' or the reason the times cannot be right (order, future)."""
    t = {k: _dt(times.get(k)) for k, _ in FIELDS}
    for key, label in FIELDS:
        if times.get(key) and t[key] is None:
            return f"Vreme nije ispravno: {label}."
    soon = datetime.now().replace(second=0, microsecond=0)
    for key, label in FIELDS:
        if t[key] is not None and (t[key] - soon).total_seconds() > 600:
            return f"Vreme je u budućnosti: {label}."
    if t["removed_at"] and t["formalin_in"] and t["formalin_in"] < t["removed_at"]:
        return "Vreme stavljanja u formalin je pre vremena uzimanja tkiva."
    if t["formalin_in"] and t["formalin_out"] and t["formalin_out"] < t["formalin_in"]:
        return "Vreme vađenja iz formalina je pre vremena stavljanja u formalin."
    return ""


def save_times(conn, case_id: int, times: dict, user=None) -> None:
    """Writes the times given (keys of FIELDS; None clears one). The signed sentence is not touched."""
    times = {k: (times.get(k) or None) for k, _ in FIELDS if k in times}
    if not times:
        return
    merged = {**{k: saved(conn, case_id).get(k) for k, _ in FIELDS}, **times}
    why = check_times(merged)
    if why:
        raise ValueError(why)
    who = (getattr(user, "username", None), getattr(user, "display", None))
    with conn:
        conn.execute("INSERT OR IGNORE INTO case_fixation (case_id) VALUES (?)", (case_id,))
        conn.execute("UPDATE case_fixation SET " + ", ".join(f"{k}=?" for k in times) + ", by_user=?, by_name=?, at=? "
                     "WHERE case_id=?", (*times.values(), *who, _now(), case_id))


def keep_signed_line(conn, case_id: int, line: str) -> None:
    """At signing: the sentence the signed report holds ('' = none)."""
    if not line and not saved(conn, case_id):
        return
    with conn:
        conn.execute("INSERT OR IGNORE INTO case_fixation (case_id) VALUES (?)", (case_id,))
        conn.execute("UPDATE case_fixation SET signed_line=? WHERE case_id=?", (line or "", case_id))


# ---------------------------------------------------------------- the measures
def assess(times: dict, lim: dict) -> dict:
    """ci = cold ischaemia in minutes, fx = fixation in hours (None when a time is missing), missing = labels of the
    missing times, bad = why the times are wrong ('' when they are not), out = what is out of range (texts)."""
    t = {k: _dt(times.get(k)) for k, _ in FIELDS}
    bad = check_times(times)
    ci = fx = None
    if not bad and t["removed_at"] and t["formalin_in"]:
        ci = int((t["formalin_in"] - t["removed_at"]).total_seconds() // 60)
    if not bad and t["formalin_in"] and t["formalin_out"]:
        fx = (t["formalin_out"] - t["formalin_in"]).total_seconds() / 3600
    out = []
    if ci is not None and ci > lim["ci_max"]:
        out.append(f"hladna ishemija {ci} min (do {_num(lim['ci_max'])} min)")
    if fx is not None and fx < lim["fix_min"]:
        out.append(f"fiksacija {hours(fx)} h (najmanje {_num(lim['fix_min'])} h)")
    if fx is not None and fx > lim["fix_max"]:
        out.append(f"fiksacija {hours(fx)} h (najviše {_num(lim['fix_max'])} h)")
    missing = [label for key, label in FIELDS if t[key] is None]
    return {"ci": ci, "fx": fx, "missing": missing, "bad": bad, "out": out}


def hours(fx: float) -> str:
    """24 -> '24', 24.5 -> '24,5' (one decimal, decimal comma)."""
    r = round(fx, 1)
    return str(int(r)) if r.is_integer() else f"{r:.1f}".replace(".", ",")


def report_line(times: dict, lim: dict) -> str:
    """The sentence of the report: only when the check is on and all three times are written and right."""
    if not lim.get("on"):
        return ""
    a = assess(times, lim)
    if a["bad"] or a["ci"] is None or a["fx"] is None:
        return ""
    line = f"Hladna ishemija: {a['ci']} min; trajanje fiksacije u formalinu: {hours(a['fx'])} h."
    if a["out"]:
        line += (f" Van preporučenog opsega ({'; '.join(a['out'])}), {CAVEAT}.")
    return line


def reminder(times: dict, lim: dict) -> str:
    """The text of the reminder row ('' = nothing to remind of)."""
    if not lim.get("on"):
        return ""
    a = assess(times, lim)
    if a["bad"]:
        return f"Fiksacija: {a['bad']}"
    parts = []
    if a["missing"]:
        parts.append("nedostaje " + ", ".join(m.lower() for m in a["missing"]))
    if a["out"]:
        parts.append("van opsega: " + "; ".join(a["out"]))
    return ("Fiksacija: " + "; ".join(parts) + ".") if parts else ""
