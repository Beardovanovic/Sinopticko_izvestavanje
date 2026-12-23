"""RFZO 4c: the „Pregled” code of every PH number (the coordinator's design of 4 Dec 2026, Bojan 18:07 and 18:09).

The largest part of the RFZO list (282 codes) is the pathologist's examination of a specimen, one code per organ and
kind of specimen („Pregled isečka larinksa”, „… celog uklonjenog larinksa”). BRPIS cannot know for sure which one a
case is, so every PH number gets a line with a searchable list of ALL codes of the RFZO list:
  - suggestions first: from the template, its kind, the procedure, the specimen site and type, the label on the
    container and the description of what arrived (data/rfzo_pregled_predlozi.json, the Administrator's changes
    always win) and from the codes picked before for the same template and procedure (local counts);
  - nothing is saved until someone picks a code (or confirms the suggestion);
  - several codes on one number (a colon resection plus a group of lymph nodes); a line for the whole range of a
    range case is entered once and sits under the first number, with the range shown beside it;
  - whoever has the laboratory's RFZO list (lab_work) or edits cases (edit) sets them; it never blocks sign-out;
    a change after „Uneto u BIRPIS” shows as a correction, as for every other code.
The lines join rfzo.events() with their own code; the histology Pregled codes are ticked for the RFZO workplace
„Patohistološki pregled”, the cytology ones for Citologija (the Administrator moves them freely).
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path

DATA_FILE = Path(__file__).resolve().parent / "data" / "rfzo_pregled_predlozi.json"
OVERRIDES_KEY = "rfzo_pregled_predlozi"          # settings: the Administrator's changes (JSON)
WORKPLACE = "pregled"
WORKPLACE_NAME = "Patohistološki pregled"
HISTO_GROUP = "patohistološke analize"           # every group of the list whose name starts so
RANGE, NUM = "range", "num"
CONTEXT_PREFIXES = ("procedure", "specimen_site", "specimen_type", "specimen_laterality", "tumor_site",
                    "gross_label", "gross_description")
NO_PREGLED = ("cp_", "autopsy")                  # biomarker and autopsy templates get no Pregled line
LEARN_POINTS, LEARN_MAX = 3, 9

SCHEMA = """
CREATE TABLE IF NOT EXISTS rfzo_pregled (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    case_number TEXT NOT NULL,                   -- the case's number as written (a range: 11123-11128/26)
    num         TEXT NOT NULL,                   -- the PH number of the line (a range line: the first number)
    scope       TEXT NOT NULL DEFAULT 'num',     -- num | range
    code        TEXT NOT NULL,
    protocol_id TEXT,                            -- for the learning: template and procedure when it was picked
    procedure   TEXT,
    by_user     TEXT,
    by_name     TEXT,
    at          TEXT NOT NULL,
    removed_at  TEXT,
    removed_by  TEXT
);
CREATE INDEX IF NOT EXISTS idx_rfzo_pregled_num ON rfzo_pregled(num);
CREATE INDEX IF NOT EXISTS idx_rfzo_pregled_case ON rfzo_pregled(case_number);
CREATE INDEX IF NOT EXISTS idx_rfzo_pregled_at ON rfzo_pregled(at);            -- v0.156.0 (RF3)
"""


class PregledError(Exception):
    pass


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def fold(text: str) -> str:
    """Lower case without diacritics: „Štitnjača” -> „stitnjaca”, đ -> dj."""
    t = (text or "").lower().replace("đ", "dj")
    t = "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", t).strip()


def matches(query: str, code: str, name: str) -> bool:
    """Every word of the query (or a part of a word) is in the code or the name, case and diacritics ignored."""
    hay = fold(f"{code} {name}")
    return all(w in hay for w in fold(query).split())


def _has(text: str, word: str) -> bool:
    return re.search(r"(?<![a-z])" + re.escape(fold(word)), text) is not None


def may_set(user) -> bool:
    return user is None or user.can("lab_work") or user.can("edit")


def applies(protocol_id: str) -> bool:
    return not (protocol_id or "").startswith(NO_PREGLED) and not (protocol_id or "").endswith("_bmk")


# ---------------------------------------------------------------- the suggestion data
def shipped() -> dict:
    return json.loads(DATA_FILE.read_text(encoding="utf-8"))


def overrides(conn) -> dict:
    r = conn.execute("SELECT value FROM settings WHERE key=?", (OVERRIDES_KEY,)).fetchone()
    try:
        return json.loads(r[0]) if r and r[0] else {}
    except ValueError:
        return {}


def data(conn) -> dict:
    """The shipped data with the Administrator's changes over it (organs by name, codes by code)."""
    d, o = shipped(), overrides(conn)
    organs = {x["organ"]: dict(x) for x in d["organi"]}
    for name, v in (o.get("organi") or {}).items():
        organs[name] = dict(organ=name, reci=list(v.get("reci") or []), sabloni=list(v.get("sabloni") or []))
    d["organi"] = list(organs.values())
    for code, v in (o.get("sifre") or {}).items():
        d["sifre"][code] = dict(organ=list(v.get("organ") or []), vrsta=list(v.get("vrsta") or []))
    for code, words in (o.get("samo_uz") or {}).items():
        if words:
            d["samo_uz"][code] = list(words)
        else:
            d["samo_uz"].pop(code, None)
    return d


def save_overrides(conn, user, changes: dict) -> None:
    """changes: {"organi": {organ: {reci, sabloni}}, "sifre": {code: {organ, vrsta}}, "samo_uz": {code: [..]}};
    merged into what the Administrator saved before."""
    if user is not None and not user.can("manage"):
        from .auth import AuthError
        raise AuthError("Predloge šifara pregleda uređuje administrator.")
    known = {r[0] for r in conn.execute("SELECT code FROM rfzo_codes")}
    cur = overrides(conn)
    for part in ("organi", "sifre", "samo_uz"):
        for k, v in (changes.get(part) or {}).items():
            if part != "organi" and k not in known:
                raise PregledError(f"Šifra {k} nije u spisku RFZO šifara.")
            cur.setdefault(part, {})[k] = v
    with conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)",
                     (OVERRIDES_KEY, json.dumps(cur, ensure_ascii=False, sort_keys=True)))


# ---------------------------------------------------------------- what a case says about its material
def _answer_text(item, value) -> list[str]:
    vals = value if isinstance(value, list) else [value]
    out = []
    for v in vals:
        if isinstance(v, dict):
            out += [str(x) for x in v.values() if isinstance(x, (str, int, float))]
            continue
        if v in (None, ""):
            continue
        opt = next((o for o in getattr(item, "options", []) or [] if o.id == v), None)
        out.append(opt.label if opt else str(v))
    return out


def context(protocol, answers: dict | None, number: str | None = None) -> dict:
    """{protocol_id, kind, procedure, text, answers_text}: what the suggestions read (text: the template's title and
    the answers, for the organ; answers_text: the answers alone, for the kind of specimen – a title such as „…
    (resekcija)” says nothing about this specimen). number: one PH number of a range – its own Makroskopski opis
    (gross.PARTS_KEY) is read as well."""
    answers = answers or {}
    if protocol is None:
        return dict(protocol_id="", kind="", procedure="", text="", answers_text="")
    from .gross import PARTS_KEY
    parts = []
    procedure = []
    own = [answers]
    if number:
        own += [p for p in answers.get(PARTS_KEY) or [] if isinstance(p, dict) and p.get("num") == number]
    for it in protocol.items():
        if not it.id.startswith(CONTEXT_PREFIXES):
            continue
        for a in own:
            if it.id in a:
                parts += _answer_text(it, a[it.id])
                if it.id.startswith("procedure") and a is answers:
                    v = a[it.id]
                    procedure += [str(x) for x in (v if isinstance(v, list) else [v]) if x not in (None, "")]
    said = fold(" · ".join(p for p in parts if p))
    return dict(protocol_id=protocol.id, kind=protocol.kind, procedure=",".join(sorted(procedure)),
                text=fold(protocol.title) + " · " + said, answers_text=said)


def learned(conn, protocol_id: str, procedure: str) -> dict:
    return {r[0]: r[1] for r in conn.execute(
        "SELECT code, COUNT(*) FROM rfzo_pregled WHERE removed_at IS NULL AND protocol_id=? AND procedure=?"
        " GROUP BY code", (protocol_id or "", procedure or ""))}


def suggest(conn, ctx: dict, limit: int | None = None) -> list[tuple[str, int]]:
    """[(code, points)] best first."""
    d = data(conn)
    pts = d["bodovi"]
    limit = limit or pts.get("najvise_predloga", 8)
    text, template = ctx.get("text", ""), ctx.get("protocol_id", "")
    organ_pts = {}
    for o in d["organi"]:
        s = (pts["sablon"] if template and template in o["sabloni"] else 0) + \
            (pts["organ_rec"] if any(_has(text, w) for w in o["reci"]) else 0)
        if s:
            organ_pts[o["organ"]] = s
    said = ctx.get("answers_text", text)
    kinds = {k for k, ws in d["vrste"].items() if any(_has(said, w) for w in ws)}
    if "whole" in kinds:
        kinds.discard("part")
    if ctx.get("kind") == "Biopsija":
        kinds.add("bx")
    elif ctx.get("kind") == "Resekcija" and "whole" not in kinds:
        kinds.add("part")
    only = d.get("samo_uz", {})
    score: dict[str, int] = {}
    for code, v in d["sifre"].items():
        s = max([organ_pts.get(o, 0) for o in v["organ"]] + [0])
        if not s or (code in only and not any(_has(text, w) for w in only[code])):
            continue
        need = set(v["vrsta"])
        s += pts["vrsta"] * len((kinds & need) - {"tumor"}) + (pts["tumor"] if {"tumor"} <= kinds & need else 0)
        s -= len(need - kinds - {"tumor", "margins"})
        score[code] = s
    for e in d.get("citologija", []):
        code = e["sifra"]
        if code in only and not any(_has(text, w) for w in only[code]):
            continue
        s = (pts["sablon"] if template and template in e["sabloni"] else 0) + \
            (pts["organ_rec"] if any(_has(text, w) for w in e["reci"]) else 0)
        if s:
            score[code] = max(score.get(code, 0), s)
    for code, n in learned(conn, template, ctx.get("procedure", "")).items():
        score[code] = score.get(code, 0) + min(LEARN_MAX, LEARN_POINTS * n)
    ranked = sorted(score.items(), key=lambda kv: (-kv[1], kv[0]))
    return [kv for kv in ranked if kv[1] > 0][:limit]


def choices(conn, ctx: dict) -> list[dict]:
    """Every code of the RFZO list for the dropdown: suggestions first (suggested=True), then the rest in list order."""
    from . import rfzo as R
    all_codes = R.codes(conn)
    names = {c["code"]: c["name"] for c in all_codes}
    sug = [c for c, _p in suggest(conn, ctx) if c in names]
    first = [dict(code=c, name=names[c], suggested=True) for c in sug]
    return first + [dict(c, suggested=False) for c in all_codes if c["code"] not in set(sug)]


# ---------------------------------------------------------------- the lines of a case
def numbers(case_number: str) -> list[str]:
    from .casenum import case_numbers
    return case_numbers(case_number) or ([case_number] if case_number else [])


def add(conn, user, case_number: str, code: str, num: str | None = None, scope: str = NUM,
        ctx: dict | None = None) -> int:
    """A Pregled code on one PH number of the case (num; the first when None) or on the whole range (scope range)."""
    if not may_set(user):
        from .auth import AuthError
        raise AuthError("Šifru pregleda upisuje laboratorijski tehničar, patolog ili specijalizant.")
    code = (code or "").strip().upper()
    if not conn.execute("SELECT 1 FROM rfzo_codes WHERE code=?", (code,)).fetchone():
        raise PregledError(f"Šifra {code or '(prazno)'} nije u spisku RFZO šifara.")
    nums = numbers(case_number)
    if not nums:
        raise PregledError("Slučaj nema broj.")
    if scope == RANGE:
        num = nums[0]
    elif scope != NUM:
        raise PregledError("Nepoznat obuhvat šifre.")
    num = num or nums[0]
    if num not in nums:
        raise PregledError(f"Broj {num} nije broj ovog slučaja.")
    ctx = ctx or {}
    with conn:
        cur = conn.execute(
            "INSERT INTO rfzo_pregled (case_number, num, scope, code, protocol_id, procedure, by_user, by_name, at)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (case_number, num, scope if len(nums) > 1 else NUM, code, ctx.get("protocol_id", ""),
             ctx.get("procedure", ""), user.username if user else None, user.display if user else None, _now()))
    return cur.lastrowid


def remove(conn, user, line_id: int) -> None:
    if not may_set(user):
        from .auth import AuthError
        raise AuthError("Šifru pregleda menja laboratorijski tehničar, patolog ili specijalizant.")
    with conn:
        conn.execute("UPDATE rfzo_pregled SET removed_at=?, removed_by=? WHERE id=? AND removed_at IS NULL",
                     (_now(), user.username if user else None, line_id))


def case_lines(conn, case_number: str) -> list[dict]:
    """The lines of a case (every number of a range), oldest first (v0.156.0: read by number, not all lines)."""
    from . import rfzo as R
    names = R.code_names(conn)
    nums = sorted(set(numbers(case_number)))
    q = ",".join("?" * len(nums)) or "NULL"
    out = []
    for r in conn.execute("SELECT id, case_number, num, scope, code, by_name, at FROM rfzo_pregled"
                          f" WHERE removed_at IS NULL AND (num IN ({q}) OR case_number = ?) ORDER BY id",
                          (*nums, case_number)):
        out.append(dict(id=r[0], case_number=r[1], num=r[2], scope=r[3], code=r[4], name=names.get(r[4], ""),
                        by_name=r[5] or "", at=r[6]))
    return out


def line_text(line: dict) -> str:
    where = f"ceo raspon {line['case_number']}" if line["scope"] == RANGE else line["num"]
    return f"{line['code']} – {line['name']} ({where})"


def events(conn, patient_ids: dict, nums=None) -> list[dict]:
    """The lines as rfzo events, each with its own code (v0.156.0: with `nums`, only the lines of those numbers)."""
    sql = "SELECT case_number, num, scope, code, substr(at, 1, 10) FROM rfzo_pregled WHERE removed_at IS NULL"
    if nums is None:
        rows = conn.execute(sql).fetchall()
    else:
        from .rfzo import _chunks
        found = {}
        for part in _chunks(nums):
            q = ",".join("?" * len(part))
            for r in conn.execute("SELECT id, case_number, num, scope, code, substr(at, 1, 10) FROM rfzo_pregled"
                                  f" WHERE removed_at IS NULL AND num IN ({q})", tuple(part)):
                found[r[0]] = tuple(r)[1:]
        rows = [found[k] for k in sorted(found)]
    out = []
    for case_number, num, scope, code, day in rows:
        rng = case_number if scope == RANGE else ""
        out.append(dict(day=day, case_number=num, patient_id=patient_ids.get(num, ""), key="pregled", code=code,
                        kind="plain", units=dict(order=1, block=1, level=1), workplace=WORKPLACE,
                        what="Pregled" + (f" (ceo raspon {rng})" if rng else ""), range=rng))
    return out


def missing(conn, date_from: str, date_to: str) -> list[dict]:
    """PH numbers of cases started in date_from..date_to without any Pregled code (a range line covers every number
    of its range): [{case_id, case_number, num, patient_id, protocol_id}]."""
    cases = conn.execute(
        "SELECT id, case_number, patient_id, protocol_id FROM cases WHERE et_stage IS NULL"
        " AND substr(created_at, 1, 10) BETWEEN ? AND ? ORDER BY created_at", (date_from, date_to)).fetchall()
    have_num, have_range = set(), set()                # v0.156.0 (RF3): only the lines of these cases
    from .rfzo import _chunks
    wanted_nums = {n for c in cases for n in numbers(c[1])}
    for part in _chunks(wanted_nums | {c[1] for c in cases}):
        q = ",".join("?" * len(part))
        for case_number, num, scope in conn.execute("SELECT case_number, num, scope FROM rfzo_pregled"
                                                    f" WHERE removed_at IS NULL AND (num IN ({q})"
                                                    f" OR case_number IN ({q}))", (*part, *part)):
            (have_range if scope == RANGE else have_num).add(case_number if scope == RANGE else num)
    out = []
    for cid, number, pid, protocol_id in cases:
        if not applies(protocol_id) or number in have_range:
            continue
        for num in numbers(number):
            if num not in have_num:
                out.append(dict(case_id=cid, case_number=number, num=num, patient_id=pid or "",
                                protocol_id=protocol_id))
    return out
