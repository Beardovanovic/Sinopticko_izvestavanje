"""Raniji nalazi pacijenta: the patient's earlier signed cases and the values that disagree with them (P12,
coordinator's design of 4 Dec 2026).

- While a case is open, the reporting window shows a quiet strip: how many earlier SIGNED cases the same patient has
  (matched ONLY by the hospital patient ID – BRPIS keeps no names), each with PH number, date, protocol and the
  diagnosis line; one click shows it read only in the tab „Pacijent”.
- At sign-out, structured values that disagree with an earlier case of the same organ or site are listed once (never
  blocking): biopsy against resection (histological type, grade, ER, PR, HER2, Ki-67 class of the breast), thyroid
  cytology against histology, a result without malignancy after a malignant one at the same site and the reverse.
  Ex tempore against the final diagnosis is the agreement of 1b (et_agreement.py) and is not repeated here: a case
  is never compared with its own ex tempore.
- The rules are data (sinoptik/data/raniji_nalazi.json): a field says how a value of a protocol, of a biomarker
  addendum or of an IHC row becomes a class; a rule says which protocols are compared (a with b), within how many
  days, and whether it is on by default. The Administrator switches each rule on or off (settings key RULES_KEY).
  Two values disagree when their sets of classes have nothing in common (an IHC row „pozitivan” without a percent
  is „low or pos”, so it agrees with both).
- „Provereno”: the pathologist marks a listed disagreement as checked, with an optional short note. The record
  (who, when, both values) is kept in prior_checks and the line is not listed again – unless one of the two values
  changes, which makes it a new disagreement. The Administrator lists the records of a period, Excel export; no
  counts per person.

Like „Saopšteno”, the table lives outside the answers and is made at every start with CREATE TABLE IF NOT EXISTS
(no schema number of its own). No Qt here.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path

from . import audit_store, storage

DATA_FILE = Path(__file__).resolve().parent / "data" / "raniji_nalazi.json"
RULES_KEY = "raniji_nalazi_pravila"        # settings: {"rule id": true | false} – the Administrator's choices
TITLE = "Raniji nalazi"
CHECKED = "Provereno"
MAX_NOTE = 200
IHC_KEY = "_ihc"

SCHEMA = """
CREATE TABLE IF NOT EXISTS prior_checks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id     INTEGER NOT NULL,          -- the case being signed (cases.id)
    prior_case  INTEGER NOT NULL,          -- the earlier signed case it disagreed with
    rule_id     TEXT NOT NULL,
    now_key     TEXT NOT NULL,             -- classes of the value of the case, sorted, comma separated
    prior_key   TEXT NOT NULL,
    now_text    TEXT,                      -- as it was shown
    prior_text  TEXT,
    rule_label  TEXT,
    note        TEXT,
    by_user     TEXT,
    by_name     TEXT,
    at          TEXT NOT NULL,             -- local time, ISO
    host        TEXT,
    UNIQUE (case_id, prior_case, rule_id, now_key, prior_key)
);
CREATE INDEX IF NOT EXISTS idx_prior_checks_case ON prior_checks(case_id);
CREATE INDEX IF NOT EXISTS idx_prior_checks_at ON prior_checks(at);
"""


def create(conn) -> None:
    """The table (CaseDB.upgrade, at every start, before live.create)."""
    conn.executescript(SCHEMA)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def fmt_date(iso: str | None) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}." if iso and len(iso) >= 10 else (iso or "")


# ---------------------------------------------------------------- the rules (data)
@lru_cache(maxsize=4)
def _load(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def rules_data(path: str | Path | None = None) -> dict:
    return _load(str(path or DATA_FILE))


def rule_choices(conn) -> dict[str, bool]:
    """The Administrator's on/off per rule id (only the rules he changed)."""
    try:
        r = conn.execute("SELECT value FROM settings WHERE key=?", (RULES_KEY,)).fetchone()
        data = json.loads(r[0]) if r and r[0] else {}
    except (ValueError, TypeError, *storage.Errors):
        return {}
    return {str(k): bool(v) for k, v in data.items()} if isinstance(data, dict) else {}


def set_rule_choices(conn, choices: dict[str, bool]) -> None:
    with conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)",
                     (RULES_KEY, json.dumps({k: bool(v) for k, v in choices.items()}, sort_keys=True)))


def rules(data: dict, choices: dict[str, bool] | None = None) -> list[dict]:
    """Every rule with "on" as it applies now (the Administrator's choice, else the default of the file)."""
    choices = choices or {}
    return [{**r, "on": choices.get(r["id"], bool(r.get("on")))} for r in data.get("rules", [])]


def active_rules(conn, data: dict) -> list[dict]:
    return [r for r in rules(data, rule_choices(conn)) if r["on"]]


# ---------------------------------------------------------------- values of a case -> classes
def _band(num: float, bands) -> str | None:
    for upper, cls in bands:
        if upper is None or num <= upper:
            return cls
    return None


def _as_set(v) -> set[str]:
    if v is None:
        return set()
    return {str(x) for x in v} if isinstance(v, (list, tuple)) else {str(v)}


def _code_classes(src: dict, code: str | None) -> set[str]:
    if code is None:
        return set()
    if code in (src.get("map") or {}):
        return _as_set(src["map"][code])
    for prefix, cls in (src.get("prefix") or {}).items():
        if code.startswith(prefix):
            return _as_set(cls)
    return set()


def _ihc_rows(answers: dict) -> list[dict]:
    from . import ihc
    return ihc.rows_of(answers.get(IHC_KEY)) if isinstance(answers, dict) else []


def _ihc_classes(src: dict, rows: list[dict]) -> set[str]:
    from . import ihc
    rx = re.compile(src["ihc"], re.IGNORECASE)
    out: set[str] = set()
    for row in rows:
        if not rx.search(row.get("antibody") or ""):
            continue
        group = ihc.group_of(row.get("result"))
        if group is None or group == "uninterpretable":
            continue
        if group == "negative":
            out |= _as_set(src.get("negative"))
        elif row.get("percent") is not None and src.get("bands"):
            cls = _band(float(row["percent"]), src["bands"])
            if cls:
                out.add(cls)
        elif group == "positive":
            out |= _as_set(src.get("positive"))
    return out


def _value_rows(protocols: dict, protocol_id: str, answers: dict, addenda=()) -> list[tuple[str, dict]]:
    """(protocol id, extracted row) of the report and of its biomarker addenda (variables.extract)."""
    from . import variables as V
    out = []
    for pid, ans in ((protocol_id, answers), *addenda):
        p = protocols.get(pid)
        if p is None or not isinstance(ans, dict):
            continue
        try:
            out += [(pid, r) for r in V.extract(p, ans, {})]
        except (KeyError, TypeError, ValueError):
            continue
    return out


def case_classes(data: dict, protocols: dict, protocol_id: str, answers: dict, addenda=()) -> dict[str, set[str]]:
    """{field: classes} of one case: its report, its biomarker addenda [(protocol id, answers)] and its IHC rows."""
    rows = _value_rows(protocols, protocol_id, answers, addenda)
    ihc_rows = _ihc_rows(answers) + [r for _pid, a in addenda for r in _ihc_rows(a)]
    out: dict[str, set[str]] = {}
    for name, field in data.get("fields", {}).items():
        got: set[str] = set()
        for src in field.get("sources", []):
            if "ihc" in src:
                got |= _ihc_classes(src, ihc_rows)
                continue
            pids = set(src.get("protocols") or [])
            if "fixed" in src:
                if protocol_id in pids:
                    got |= _as_set(src["fixed"])
                continue
            for pid, r in rows:
                if pid not in pids or r["item_id"] != src.get("item"):
                    continue
                if src.get("bands"):
                    if r["num"] is not None:
                        cls = _band(float(r["num"]), src["bands"])
                        if cls:
                            got.add(cls)
                else:
                    got |= _code_classes(src, r["code"])
        if got:
            out[name] = got
    return out


def class_text(data: dict, field: str, classes: set[str]) -> str:
    labels = data["fields"][field].get("classes", {})
    order = list(labels)
    return " ili ".join(labels.get(c, c) for c in sorted(classes, key=lambda c: (order.index(c) if c in order else 99, c)))


def _key(classes: set[str]) -> str:
    return ",".join(sorted(classes))


# ---------------------------------------------------------------- the diagnosis line of a case (strip)
def diagnosis_line(data: dict, protocol, answers: dict) -> str:
    """The histological type / diagnosis / category of a case, with its grade, as printed (engine.format_value)."""
    from .engine import format_value
    if protocol is None or not isinstance(answers, dict):
        return ""
    items = {it.id: it for s in protocol.sections for it in s.items}
    parts = []
    for group in (data.get("diagnosis_items", []), data.get("grade_items", [])):
        for iid in group:
            it = items.get(iid)
            if it is None:
                continue
            try:
                v = format_value(it, answers)
            except (ValueError, TypeError):
                v = None
            if v:
                parts.append(" ".join(str(v).split()))
                break
    return "; ".join(parts)


# ---------------------------------------------------------------- the patient's earlier signed cases
def _addenda(conn, case_id: int | None) -> list[tuple[str, dict]]:
    if case_id is None:
        return []
    out = []
    for pid, raw in conn.execute("SELECT protocol_id, answers FROM addenda WHERE case_id=? AND answers IS NOT NULL"
                                 " ORDER BY id", (case_id,)):
        try:
            out.append((pid, json.loads(raw)))
        except (TypeError, ValueError):
            continue
    return out


def _answers(raw) -> dict:
    try:
        a = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return a if isinstance(a, dict) else {}


def prior_cases(conn, patient_id: str | None, exclude: int | None = None) -> list[dict]:
    """Every SIGNED case of the same hospital patient ID except `exclude`, newest first."""
    pid = (patient_id or "").strip()
    if not pid:
        return []
    rows = conn.execute(
        "SELECT id, case_number, protocol_id, answers, finalized_at, created_at, et_case FROM cases"
        " WHERE patient_id=? AND id IS NOT ? AND status='final' ORDER BY COALESCE(finalized_at, created_at) DESC, id DESC",
        (pid, exclude)).fetchall()
    return [dict(r) for r in rows]


def strip_rows(conn, protocols: dict, data: dict, patient_id: str | None, exclude: int | None = None) -> list[dict]:
    """What the strip shows: id, number, date, protocol title, diagnosis line of each earlier signed case."""
    out = []
    for r in prior_cases(conn, patient_id, exclude):
        p = protocols.get(r["protocol_id"])
        out.append({"id": r["id"], "case_number": r["case_number"],
                    "date": fmt_date(r["finalized_at"] or r["created_at"]),
                    "protocol": p.title if p else r["protocol_id"],
                    "diagnosis": diagnosis_line(data, p, _answers(r["answers"]))})
    return out


# ---------------------------------------------------------------- disagreements
def _days(a: str | None, b: date) -> int | None:
    try:
        return abs((b - date.fromisoformat((a or "")[:10])).days)
    except ValueError:
        return None


def _pairs(rule: dict, now_pid: str, prior_pid: str) -> bool:
    a, b = set(rule.get("a") or []), set(rule.get("b") or rule.get("a") or [])
    return (now_pid in a and prior_pid in b) or (now_pid in b and prior_pid in a)


def checked(conn, case_id: int | None) -> dict[tuple, dict]:
    if case_id is None:
        return {}
    return {(r["prior_case"], r["rule_id"], r["now_key"], r["prior_key"]): dict(r) for r in conn.execute(
        "SELECT * FROM prior_checks WHERE case_id=?", (case_id,))}


def find(conn, protocols: dict, case_id: int | None, protocol_id: str, answers: dict, patient_id: str | None,
         data: dict | None = None, today: date | None = None, enabled: list[dict] | None = None,
         et_case: int | None = None) -> list[dict]:
    """Every disagreement of the case (as it is in the window, saved or not) with an earlier signed case of the
    patient, by the rules that are on. Each: rule_id, rule, field, prior_id, prior_number, prior_date, now_key,
    prior_key, now_text, prior_text, check (the „Provereno” record or None)."""
    data = data or rules_data()
    today = today or date.today()
    enabled = active_rules(conn, data) if enabled is None else enabled
    mine = [r for r in enabled if protocol_id in set(r.get("a") or []) | set(r.get("b") or [])]
    if not mine:
        return []
    if et_case is None and case_id is not None:
        r = conn.execute("SELECT et_case FROM cases WHERE id=?", (case_id,)).fetchone()
        et_case = r[0] if r else None
    side = data.get("side_field")
    now = case_classes(data, protocols, protocol_id, answers, _addenda(conn, case_id))
    done = checked(conn, case_id)
    out = []
    for prior in prior_cases(conn, patient_id, case_id):
        if (et_case is not None and prior["id"] == et_case) or (case_id is not None and prior["et_case"] == case_id):
            continue                                    # its own ex tempore: that is the agreement of 1b
        rules_here = [r for r in mine if _pairs(r, protocol_id, prior["protocol_id"])]
        if not rules_here:
            continue
        then = case_classes(data, protocols, prior["protocol_id"], _answers(prior["answers"]),
                            _addenda(conn, prior["id"]))
        if side and now.get(side) and then.get(side) and not (now[side] & then[side]):
            continue                                    # the other side: not the same lesion
        when = prior["finalized_at"] or prior["created_at"]
        for rule in rules_here:
            days = _days(when, today)
            if rule.get("days") and days is not None and days > int(rule["days"]):
                continue
            f = rule["field"]
            a, b = now.get(f), then.get(f)
            if not a or not b or a & b:
                continue
            item = {"rule_id": rule["id"], "rule": rule.get("label") or rule["id"], "field": f,
                    "field_label": data["fields"][f].get("label", f), "prior_id": prior["id"],
                    "prior_number": prior["case_number"], "prior_date": fmt_date(when),
                    "now_key": _key(a), "prior_key": _key(b), "now_text": class_text(data, f, a),
                    "prior_text": class_text(data, f, b)}
            item["check"] = done.get((prior["id"], rule["id"], item["now_key"], item["prior_key"]))
            out.append(item)
    return out


def open_lines(found: list[dict]) -> list[dict]:
    return [d for d in found if not d.get("check")]


def line_text(d: dict) -> str:
    return (f"{d['rule']}: sada {d['now_text']}; {d['prior_number']} ({d['prior_date']}): {d['prior_text']}")


def clean_note(note) -> str:
    return " ".join(str(note or "").split())[:MAX_NOTE]


def mark(conn, case_id: int, d: dict, note: str = "", user=None, host: str | None = None) -> int:
    """„Provereno” for one listed disagreement (written once; a second mark of the same line keeps the first)."""
    from .auth import require
    require(user, "edit", what="oznaka „Provereno” ranijeg nalaza")    # C24: the store checks it too
    if case_id is None:
        raise ValueError("Slučaj još nije sačuvan.")
    with conn:
        conn.execute(
            "INSERT OR IGNORE INTO prior_checks (case_id, prior_case, rule_id, now_key, prior_key, now_text,"
            " prior_text, rule_label, note, by_user, by_name, at, host) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (case_id, d["prior_id"], d["rule_id"], d["now_key"], d["prior_key"], d.get("now_text"),
             d.get("prior_text"), d.get("rule"), clean_note(note) or None, user.username if user else None,
             user.display if user else None, _now(), host if host is not None else storage.hostname()))
        conn.execute("INSERT INTO audit (case_id, at, action, snapshot, user) VALUES (?,?,?,?,?)",
                     (case_id, _now(), "raniji nalazi provereno",
                      audit_store.pack(line_text(d) + (f" – {clean_note(note)}" if clean_note(note) else "")),
                      user.username if user else None))
        r = conn.execute("SELECT id FROM prior_checks WHERE case_id=? AND prior_case=? AND rule_id=? AND now_key=?"
                         " AND prior_key=?", (case_id, d["prior_id"], d["rule_id"], d["now_key"], d["prior_key"]))
        return r.fetchone()[0]


# ---------------------------------------------------------------- the Administrator's list
HEADER = ["Datum", "PH broj", "Raniji PH broj", "ID pacijenta", "Pravilo", "Sada", "Ranije", "Napomena",
          "Proverio/la"]


def period(conn, date_from: str, date_to: str) -> list[dict]:
    """Every „Provereno” record between the two dates (inclusive, 'YYYY-MM-DD'), newest first."""
    return [dict(r) for r in conn.execute(
        "SELECT k.*, c.case_number, c.patient_id, p.case_number AS prior_number FROM prior_checks k"
        " LEFT JOIN cases c ON c.id = k.case_id LEFT JOIN cases p ON p.id = k.prior_case"
        " WHERE substr(k.at, 1, 10) BETWEEN ? AND ? ORDER BY k.at DESC, k.id DESC", (date_from, date_to))]


def table_rows(recs: list[dict]) -> list[list[str]]:
    return [[fmt_date(r["at"]), r.get("case_number") or "", r.get("prior_number") or "", r.get("patient_id") or "",
             r.get("rule_label") or r.get("rule_id") or "", r.get("now_text") or "", r.get("prior_text") or "",
             r.get("note") or "", r.get("by_name") or r.get("by_user") or ""] for r in recs]


def to_xlsx(path, recs: list[dict]) -> None:
    from .search_export import to_xlsx as write
    write(path, HEADER, table_rows(recs), title="Raniji nalazi provereno")
