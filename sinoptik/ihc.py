"""Results of immunohistochemistry in the report (v0.49, schema 12).

Bojan, 27 Nov 2026: when the pathologist orders IHC, the report gets one greyed-out row per ordered antibody. While
the Imunolab stains (the card is in „U radu”) the row says so in red; when the card is green („Završeno i
predato”) the rows of that order unlock and the pathologist writes, for each antibody, the result, the percent of
cells (required for the „not easily interpretable” results), the intensity of staining and a short note. The
report says it all in one line: „Imunofenotip: …”, positive first, then the partial ones, then negative, then
uninterpretable.

What the case keeps (answers[case_sections.IHC_KEY]):

    {"v": 2,
     "rows":   [{order, n, block, antibody, clone, result, percent, intensity, note}, …],
     "orders": [ids of the orders whose every row has a result – what this report has reported]}

`order` and `n` name the antibody line of the laboratory's order (lab_order_antibodies); a row without them is
one the pathologist wrote by hand in v0.38 (kept, always editable). The rows follow the orders of the case by
themselves (rows_for); the values are typed in the report form, saved with the case and copied by CaseDB.save into
the table ihc_results (one row per antibody line) with every change in ihc_result_log.

A value of v0.38 (no "v": the table „Kalup / Antitelo / Klon / Rezultat”) stays as it is in signed reports and is
still printed as that table; a draft takes it over into rows of this kind (from_v1).

No Qt in this module.
"""
from __future__ import annotations

import re

# ---------------------------------------------------------------- the lists (data: more options can be added)
# (code, shown in the report form, word in the report, group)
RESULTS = (
    ("pozitivan", "Pozitivan", "pozitivan", "positive"),
    ("fokalno", "Fokalno pozitivan", "fokalno pozitivan", "partial"),
    ("mrljasto", "Mrljasto (patchy) pozitivan", "mrljasto pozitivan", "partial"),
    ("negativan", "Negativan", "negativan", "negative"),
    ("neinterpretabilan", "Neinterpretabilan", "neinterpretabilan", "uninterpretable"),
)
# the groups in the order the report lists them; what each asks for: percent "required" | "optional" | None,
# intensity True (required) | False (not asked)
GROUPS = {
    "positive": {"percent": "optional", "intensity": True},
    "partial": {"percent": "required", "intensity": True},       # fokalno, mrljasto and any later such option
    "negative": {"percent": None, "intensity": False},
    "uninterpretable": {"percent": None, "intensity": False},
}
# (code, shown in the report form, word in the report)
INTENSITIES = (
    ("jak", "Jak", "jak"),
    ("umeren", "Umeren", "umeren"),
    ("slab", "Slab", "slab"),
    ("mozaican", "Mozaičan", "mozaičan"),
)
# HER2-ultralow (Bojan 4 Dec 2026): an optional HER2 score on the HER2 row of a breast case – never required, the
# result fields stay as they are. (code, shown in the report form, words in the report)
HER2_SCORES = (
    ("0", "0 (bez bojenja)", "skor 0, bez bojenja"),
    ("ultralow", "0 ultranizak (HER2-ultralow)", "skor 0, ultranizak – HER2-ultralow"),
    ("1+", "1+", "skor 1+"),
    ("2+", "2+", "skor 2+"),
    ("3+", "3+", "skor 3+"),
)
HER2_NAME = re.compile(r"(?<![a-z0-9])(her[\s-]?2|c-?erb-?b-?2|erbb2|4b5|herceptest)(?![a-z0-9])", re.I)
LINE_TITLE = "Imunofenotip"
MAX_NOTE = 80                       # e.g. „membranski”, „nuklearno, heterogeno”
MAX_CELL = 60                       # kalup, antitelo, klon
VERSION = 2

# what the v0.38 table had as results, and what they are now
V1_RESULTS = {"pozitivno": "pozitivan", "fokalno pozitivno": "fokalno", "negativno": "negativan",
              "nije interpretabilno": "neinterpretabilan"}

# the state of a row, from the state of its order in the laboratory
ORDERED, STAINING, DONE, NOT_DONE, MANUAL = "ordered", "staining", "done", "not_done", "manual"
STATE_OF_STATUS = {"ordered": ORDERED, "working": STAINING, "done": DONE, "impossible": NOT_DONE}
STAINING_NOTICE = "U procesu IHC bojenja"
TAKEN_NOTICE = "Preuzeto u rad – bojenje nije započeto"    # the order is in „U radu”, this antibody not ticked yet
TAKEN = "taken"
ORDERED_NOTICE = "Naručeno – čeka laboratoriju"
NOT_DONE_NOTICE = "Nije urađeno"


def _result(code):
    return next((r for r in RESULTS if r[0] == code), None)


def result_label(code) -> str:
    r = _result(code)
    return r[1] if r else ""


def result_word(code) -> str:
    r = _result(code)
    return r[2] if r else ""


def group_of(code) -> str | None:
    r = _result(code)
    return r[3] if r else None


def percent_rule(code) -> str | None:
    """"required", "optional" or None (not offered) for the result `code`."""
    g = group_of(code)
    return GROUPS[g]["percent"] if g else None


def needs_intensity(code) -> bool:
    g = group_of(code)
    return bool(g and GROUPS[g]["intensity"])


def intensity_label(code) -> str:
    return next((i[1] for i in INTENSITIES if i[0] == code), "")


def intensity_word(code) -> str:
    return next((i[2] for i in INTENSITIES if i[0] == code), "")


def is_her2(antibody) -> bool:
    """Whether an antibody line is HER2 („HER2”, „HER-2/neu”, „c-erbB-2”, „4B5” …)."""
    return bool(HER2_NAME.search(str(antibody or "")))


def is_breast(protocol) -> bool:
    """Whether the HER2 row of this protocol's case offers the HER2 score (breast protocols only)."""
    if protocol is None:
        return False
    pid = str(getattr(protocol, "id", protocol) or "")
    return pid.startswith(("breast_", "dojka")) or getattr(protocol, "category", None) == "Dojka"


def her2_score_label(code) -> str:
    return next((h[1] for h in HER2_SCORES if h[0] == code), "")


def her2_score_word(code) -> str:
    return next((h[2] for h in HER2_SCORES if h[0] == code), "")


# ---------------------------------------------------------------- one row
def _cell(value, most: int = MAX_CELL) -> str:
    return " ".join(str(value or "").split())[:most]


def _int(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and re.fullmatch(r"\s*\d{1,3}\s*%?\s*", value):
        return int(value.strip().rstrip("%"))
    return None


def clean_row(row) -> dict | None:
    """One row as it is kept; None for a row without an antibody. What the result does not ask for is dropped
    (a percent of a negative result, an intensity of an uninterpretable one)."""
    if not isinstance(row, dict):
        return None
    out = {"block": _cell(row.get("block")), "antibody": _cell(row.get("antibody")), "clone": _cell(row.get("clone")),
           "result": row.get("result") if _result(row.get("result")) else "",
           "percent": None, "intensity": "", "note": _cell(row.get("note"), MAX_NOTE)}
    if not out["antibody"]:
        return None
    p = _int(row.get("percent"))
    if percent_rule(out["result"]) and p is not None and 1 <= p <= 100:
        out["percent"] = p
    if needs_intensity(out["result"]) and any(i[0] == row.get("intensity") for i in INTENSITIES):
        out["intensity"] = row["intensity"]
    if is_her2(out["antibody"]) and any(h[0] == row.get("her2_score") for h in HER2_SCORES):
        out["her2_score"] = row["her2_score"]          # only a HER2 line keeps a score (never written elsewhere)
    for k in ("order", "n"):
        v = row.get(k)
        if isinstance(v, int) and not isinstance(v, bool):
            out[k] = v
    if "order" not in out or "n" not in out:           # an antibody line is named by both, or it is a hand row
        out.pop("order", None)
        out.pop("n", None)
    return out


def key(row: dict):
    """(order, n) of a row from an order; None for a hand row."""
    return (row["order"], row["n"]) if "order" in row and "n" in row else None


def has_values(row: dict) -> bool:
    return bool(row.get("result") or row.get("percent") or row.get("intensity") or row.get("note")
                or row.get("her2_score"))


def missing(row: dict) -> list[str]:
    """What an unlocked row still needs before the report is signed: [] when it is complete."""
    if not row.get("result"):
        return ["rezultat"]
    out = []
    if percent_rule(row["result"]) == "required" and not row.get("percent"):
        out.append("procenat ćelija")
    if needs_intensity(row["result"]) and not row.get("intensity"):
        out.append("intenzitet")
    return out


def complete(row: dict) -> bool:
    return not missing(row)


# ---------------------------------------------------------------- what the case keeps
def is_v2(value) -> bool:
    return isinstance(value, dict) and value.get("v") == VERSION


def rows_of(value) -> list[dict]:
    if not is_v2(value):
        return []
    return [r for r in (clean_row(x) for x in value.get("rows") or []) if r is not None]


def _ids(values) -> list[int]:
    out: list[int] = []
    for v in values if isinstance(values, (list, tuple)) else []:
        if isinstance(v, int) and not isinstance(v, bool) and v not in out:
            out.append(v)
    return out


def reported(rows) -> list[int]:
    """The orders whose every row has a complete result."""
    by: dict[int, list[dict]] = {}
    for r in rows:
        if key(r):
            by.setdefault(r["order"], []).append(r)
    return [oid for oid, rs in by.items() if all(complete(r) for r in rs)]


def _lines(values) -> list[list[int]]:
    out: list[list[int]] = []
    for v in values if isinstance(values, (list, tuple)) else []:
        if (isinstance(v, (list, tuple)) and len(v) == 2 and all(isinstance(x, int) and not isinstance(x, bool)
                                                                 for x in v) and list(v) not in out):
            out.append(list(v))
    return out


def value(rows, dropped=(), dropped_lines=()) -> dict | None:
    """What is kept under IHC_KEY; None when there is nothing. dropped: orders whose rows the pathologist took out
    of a v0.38 table, dropped_lines: single antibody lines [order, n] taken out so – they give no rows again."""
    rows = [r for r in (clean_row(x) for x in rows or []) if r is not None]
    dropped, dropped_lines = _ids(list(dropped)), _lines(list(dropped_lines))
    out = {"v": VERSION, "rows": rows, "orders": reported(rows)}
    if dropped:
        out["dropped"] = dropped
    if dropped_lines:
        out["dropped_lines"] = dropped_lines
    return out if rows or dropped or dropped_lines else None


def orders_of(value_) -> list[int]:
    """The orders this value reported (every row complete)."""
    return _ids(value_.get("orders")) if is_v2(value_) else []


def dropped_of(value_) -> list[int]:
    return _ids(value_.get("dropped")) if is_v2(value_) else []


def dropped_lines_of(value_) -> list[list[int]]:
    return _lines(value_.get("dropped_lines")) if is_v2(value_) else []


# ---------------------------------------------------------------- the rows follow the orders
def order_lines(order: dict) -> list[dict]:
    """The rows one immunohistochemistry order gives, values empty: its block and each antibody line. The block of
    a range case's order names its number too (schema 22): „A1 (11124/26)”."""
    block, num = _cell(order.get("block")), _cell(order.get("num"))
    if num:
        block = f"{block} ({num})" if block else num
    return [{"order": order["id"], "n": a["n"], "block": block, "antibody": _cell(a.get("name")),
             "clone": _cell(a.get("clone")), "result": "", "percent": None, "intensity": "", "note": ""}
            for a in sorted(order.get("antibodies") or [], key=lambda a: a.get("n") or 0) if _cell(a.get("name"))]


def shown_orders(orders) -> list[dict]:
    """The immunohistochemistry orders of the case that give rows: sent to the laboratory (a resident's proposal
    not yet) and not cancelled or refused; oldest first."""
    out = [o for o in orders or [] if o.get("kind") == "antibodies" and o.get("status") in STATE_OF_STATUS]
    return sorted(out, key=lambda o: (o.get("ordered_at") or "", o.get("id") or 0))


def rows_for(value_, orders) -> list[dict]:
    """The rows of the case as the orders stand now: one per antibody line of every order that reached the
    laboratory, in the order they were ordered, with the values the case has for them; then the hand rows. A row
    of an order that left (cancelled while it waited) goes – unless it has values (it never should)."""
    have = {key(r): r for r in rows_of(value_) if key(r)}
    out, seen = [], set()
    dropped = set(dropped_of(value_))
    gone = {tuple(x) for x in dropped_lines_of(value_)}
    for o in shown_orders(orders):
        if o["id"] in dropped:
            continue
        for r in order_lines(o):
            if key(r) in gone:
                continue
            old = have.get(key(r))
            if old is not None:
                r = {**r, **{k: old[k] for k in ("result", "percent", "intensity", "note")}}
                if old.get("her2_score"):
                    r["her2_score"] = old["her2_score"]
                if not r["clone"]:
                    r["clone"] = old["clone"]
            out.append(r)
            seen.add(key(r))
    out += [r for k, r in have.items() if k not in seen and has_values(r)]
    out += [r for r in rows_of(value_) if not key(r)]
    return out


def synced(value_, orders, addenda=()) -> dict | None:
    """The value of the case with its rows following the orders; the same value when nothing changed. Orders that
    a signed addendum already reported give no rows here."""
    later = set(addenda_orders(addenda))
    rows = [r for r in rows_for(value_, orders) if not (key(r) and r["order"] in later and not has_values(r))]
    return value(rows, dropped_of(value_), dropped_lines_of(value_))


def states(orders) -> dict[int, dict]:
    """{order id: {"state", "reason", "staining"}} for the rows of the report form. staining: the antibody lines
    the technician ticked „na bojenju” (only while the order is in „U radu”)."""
    return {o["id"]: {"state": STATE_OF_STATUS[o["status"]], "reason": o.get("reason") or "",
                      "staining": {a["n"] for a in o.get("antibodies") or [] if a.get("staining_at")}}
            for o in shown_orders(orders)}


def row_state(row: dict, states_: dict) -> str:
    """The state of one row: an order in „U radu” stains only the lines that were ticked (v0.49); the others
    are taken into work, still grey."""
    if not key(row):
        return MANUAL
    st = states_.get(row["order"])
    if st is None:
        return DONE if has_values(row) else ORDERED
    if st["state"] == STAINING:
        return STAINING if row["n"] in st.get("staining", ()) else TAKEN
    return st["state"]


def unlocked(state: str) -> bool:
    return state in (DONE, MANUAL)


def blocking(rows, states_) -> list[tuple[str, list[str]]]:
    """Unlocked rows that are not complete: [(antibody, what is missing)] – the report is not signed so."""
    return [(r["antibody"], missing(r)) for r in rows if unlocked(row_state(r, states_)) and missing(r)]


def still_staining(rows, states_) -> list[str]:
    """Antibodies whose rows are still grey (ordered or being stained)."""
    return [r["antibody"] for r in rows if row_state(r, states_) in (ORDERED, TAKEN, STAINING)]


# ---------------------------------------------------------------- the line of the report
def _name(row: dict, rows: list[dict]) -> str:
    same = [r for r in rows if r["antibody"].casefold() == row["antibody"].casefold()]
    return f"{row['antibody']} [{row['block']}]" if len(same) > 1 and row.get("block") else row["antibody"]


def phrase(row: dict, rows: list[dict] | None = None) -> str:
    """„p63 pozitivan (umeren, 80%)”, „CD30 fokalno pozitivan (20%, slab)”, „ER neinterpretabilan”."""
    rows = rows if rows is not None else [row]
    g = group_of(row["result"])
    pct = f"{row['percent']}%" if row.get("percent") else ""
    inten = intensity_word(row.get("intensity"))
    details = [pct, inten] if g == "partial" else [inten, pct]
    details = [d for d in details + [her2_score_word(row.get("her2_score")), row.get("note") or ""] if d]
    return f"{_name(row, rows)} {result_word(row['result'])}" + (f" ({', '.join(details)})" if details else "")


def _block_key(row: dict) -> str:
    return " ".join((row.get("block") or "").split()).casefold()


def blocks_of(rows) -> list[str]:
    """The blocks the rows name, each once, in the order they first appear („A1”, „B2”); rows without a block
    add nothing."""
    out, seen = [], set()
    for r in rows or []:
        k = _block_key(r)
        if k and k not in seen:
            seen.add(k)
            out.append(" ".join(r["block"].split()))
    return out


def report_line(rows) -> str:
    """„Imunofenotip: CK7 pozitivan (jak), p63 pozitivan (umeren, 80%); CD30 fokalno pozitivan (20%, slab);
    CK20, S100 negativan; ER neinterpretabilan.” – only rows with a complete result (a row still being stained
    says nothing); "" when there is none.

    v0.56: when the rows name more than one block (IHC ordered on several blocks), one such line per block, in the
    order the blocks were ordered: „Imunofenotip (kalup A1): …” – lines joined by a line break. One block: the
    line is exactly as before."""
    rows = [r for r in (clean_row(x) for x in rows or []) if r is not None]
    blocks = blocks_of(rows)
    if len(blocks) < 2:
        return _line(rows, LINE_TITLE)
    lines = []
    for b in blocks:
        line = _line([r for r in rows if _block_key(r) == b.casefold()], f"{LINE_TITLE} (kalup {b})")
        if line:
            lines.append(line)
    rest = _line([r for r in rows if not _block_key(r)], LINE_TITLE)   # a row typed by hand in v0.38
    return "\n".join(lines + ([rest] if rest else []))


def _line(rows: list[dict], title: str) -> str:
    done = [r for r in rows if r["result"] and complete(r)]
    parts = []
    for g in GROUPS:
        mine = [r for r in done if group_of(r["result"]) == g]
        if not mine:
            continue
        if not GROUPS[g]["intensity"] and not GROUPS[g]["percent"]:
            # negative / uninterpretable: names without a note go together, „CK20, S100 negativan”
            by_word: dict[str, list[str]] = {}
            for r in mine:
                if not r["note"] and not r.get("her2_score"):
                    by_word.setdefault(result_word(r["result"]), []).append(_name(r, rows))
            bits = [f"{', '.join(names)} {word}" for word, names in by_word.items()]
            bits += [phrase(r, rows) for r in mine if r["note"] or r.get("her2_score")]
        else:
            bits = [phrase(r, rows) for r in mine]
        parts.append(", ".join(bits))
    return f"{title}: {'; '.join(parts)}." if parts else ""


# ---------------------------------------------------------------- signed addenda
def addenda_orders(addenda) -> list[int]:
    """The orders signed addenda of the case reported (also those of v0.38)."""
    out: list[int] = []
    for a in addenda or []:
        answers = a.get("answers") if isinstance(a, dict) else None
        v = (answers or {}).get("_ihc") if isinstance(answers, dict) else None
        ids = orders_of(v) if is_v2(v) else (_ids(v.get("orders")) if isinstance(v, dict) else [])
        for oid in ids:
            if oid not in out:
                out.append(oid)
    return out


def pending_orders(orders, value_, addenda=()) -> list[dict]:
    """Finished orders of a signed case that neither the report nor an addendum has reported."""
    taken = set(taken_orders(value_)) | set(addenda_orders(addenda))
    return [o for o in orders or [] if o.get("kind") == "antibodies" and o.get("status") == "done"
            and o.get("id") not in taken and order_lines(o)]


def taken_orders(value_) -> list[int]:
    """The orders a value of the case has dealt with: reported or dropped (v2), taken into the table (v0.38)."""
    if is_v2(value_):
        return orders_of(value_) + [o for o in dropped_of(value_) if o not in orders_of(value_)]
    return _ids(value_.get("orders")) if isinstance(value_, dict) else []


def addendum_text(rows) -> str:
    return report_line(rows)


# ---------------------------------------------------------------- v0.38 values
def from_v1(old: dict, orders=()) -> dict | None:
    """A v0.38 table as rows of this kind. A row of an order finds its antibody line by name (the first one not
    taken yet); its result is mapped (pozitivno → Pozitivan …), the note stays the note. A row whose line is not
    found becomes a hand row."""
    if not isinstance(old, dict):
        return None
    lines = {o["id"]: list(o.get("antibodies") or []) for o in orders or [] if o.get("id") is not None}
    used: set = set()
    rows = []
    for r in old.get("rows") or []:
        if not isinstance(r, dict) or not _cell(r.get("antibody")):
            continue
        new = {"block": r.get("block"), "antibody": r.get("antibody"), "clone": r.get("clone"),
               "result": V1_RESULTS.get(_cell(r.get("result")), ""), "note": r.get("note")}
        oid = r.get("order")
        if isinstance(oid, int) and oid in lines:
            name = _cell(r.get("antibody")).casefold()
            line = next((a for a in lines[oid] if _cell(a.get("name")).casefold() == name
                         and (oid, a["n"]) not in used), None)
            if line is not None:
                used.add((oid, line["n"]))
                new.update(order=oid, n=line["n"])
        rows.append(new)
    with_rows = {r.get("order") for r in rows}
    taken = [o for o in _ids(old.get("orders")) if o in lines]
    # a row the pathologist removed from the v0.38 table does not come back: its whole order, or its one line
    gone = [[oid, a["n"]] for oid in taken if oid in with_rows for a in lines[oid] if (oid, a["n"]) not in used]
    return value(rows, [o for o in _ids(old.get("orders")) if o not in with_rows], gone)


def export_rows(rows) -> list[dict]:
    """The rows for the JSON export: codes and the words of the report."""
    out = []
    for r in rows:
        out.append({"order": r.get("order"), "line": r.get("n"), "block": r["block"], "antibody": r["antibody"],
                    "clone": r["clone"], "result": r["result"] or None, "result_text": result_word(r["result"]),
                    "group": group_of(r["result"]), "percent": r["percent"],
                    "intensity": r["intensity"] or None, "intensity_text": intensity_word(r["intensity"]),
                    "note": r["note"], "text": phrase(r, rows) if r["result"] and complete(r) else ""})
        if r.get("her2_score"):                          # HER2-ultralow (4 Dec 2026): only a row that has one
            out[-1]["her2_score"] = r["her2_score"]
    return out
