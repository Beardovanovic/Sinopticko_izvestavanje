"""Cytology versus histology (coordinator's design of 5 Dec 2026, after the cytology templates of v0.97.0).

A record of whether a patient's cytology agreed with the histology that followed it, kept for the department's
quality record (accreditation, CAP CYP.07543). It is a record, not peer review: no rates, no statistics, nothing on
the printed report. One row of `cyto_histo` per pair:

    histo_case   the histology case (cases.id)
    cyto_case    the signed cytology case (a cy_* template) of the same patient
    category     saglasno | manja | veca | neuporedivo | ceka      (CATEGORIES; ceka = asked, answered later)
    reason       free text, required for the two differences (REASON_NEEDED)
    by_user      who judged it (by_name keeps the name as it was then), at: when

Pairing (candidates): the histology case has a hospital patient ID (no names are ever compared) and a protocol that
data/cyto_histo.json maps to a cytology template; the cytology case of that template has the same patient ID, is
signed, and was signed at most WINDOW_DAYS before the histology case was opened. A cytology already judged against
another histology case is not offered again. Serous and other fluids are never paired by themselves.

- Signing the histology case: the pathologist judges each open pair in the sign-out chain (after the reminders and the
  ex tempore agreement). Nothing is preselected. „Kasnije” signs without an answer: the pairs are kept as „Čeka”
  and are offered again at the next signature; the line on the case answers them at any time.
- Both cases show the record in a line under the number of the case.
- Podešavanja → „Citologija – histologija…” (Administrator): a period with Excel export and a total only.

Like „Saopšteno”, the table lives outside the answers (no re-signing) and is made at every start with CREATE TABLE IF
NOT EXISTS (no schema number of its own). Every record writes an audit row on both cases. No Qt here.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from . import audit_store, storage

CATEGORIES = {"saglasno": "Saglasno", "manja": "Manja razlika", "veca": "Veća razlika",
              "neuporedivo": "Nije uporedivo (drugo mesto ili lezija)", "ceka": "Čeka"}
ASKED = ("saglasno", "manja", "veca", "neuporedivo")
REASON_NEEDED = ("manja", "veca")
OPEN = "ceka"
MAX_REASON = 500
WINDOW_DAYS = 365
TITLE = "Korelacija citologija – histologija"
CYTO_PREFIX = "cy_"
CATEGORY_ITEM = "category"            # the diagnostic category of every cy_* template (cyto.CATEGORY_ITEM)
MAP_FILE = Path(__file__).resolve().parent / "data" / "cyto_histo.json"

SCHEMA = """
CREATE TABLE IF NOT EXISTS cyto_histo (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    histo_case  INTEGER NOT NULL,
    cyto_case   INTEGER NOT NULL,
    category    TEXT NOT NULL,             -- saglasno | manja | veca | neuporedivo | ceka
    reason      TEXT,
    by_user     TEXT,
    by_name     TEXT,
    at          TEXT NOT NULL,             -- local time, ISO
    host        TEXT,
    UNIQUE (histo_case, cyto_case)
);
CREATE INDEX IF NOT EXISTS idx_ch_cyto ON cyto_histo(cyto_case);
CREATE INDEX IF NOT EXISTS idx_ch_at ON cyto_histo(at);
"""

_MAP: dict[str, frozenset] | None = None


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def create(conn) -> None:
    """The table (CaseDB.upgrade, at every start, before live.create)."""
    conn.executescript(SCHEMA)


def organ_map() -> dict[str, frozenset]:
    """{cytology template: histology protocols of the same organ} from data/cyto_histo.json."""
    global _MAP
    if _MAP is None:
        d = json.loads(MAP_FILE.read_text(encoding="utf-8"))
        never = set(d.get("never") or ())
        _MAP = {k: frozenset(v) for k, v in (d.get("map") or {}).items() if k not in never}
    return _MAP


def templates_for(histo_protocol: str | None) -> list[str]:
    """The cytology templates a histology protocol is paired with (none for a cytology template itself)."""
    if not histo_protocol or histo_protocol.startswith(CYTO_PREFIX):
        return []
    return sorted(k for k, v in organ_map().items() if histo_protocol in v)


def _date(iso: str | None) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}." if iso and len(iso) >= 10 else (iso or "")


def _case(conn, case_id: int | None) -> dict | None:
    if case_id is None:
        return None
    r = conn.execute("SELECT id, case_number, patient_id, protocol_id, status, answers, created_at, finalized_at"
                     " FROM cases WHERE id=?", (case_id,)).fetchone()
    return dict(r) if r else None


def category_text(case: dict | None, protocols: dict | None = None) -> str:
    """The diagnostic category of a cytology case as its template names it („V – Suspektno na malignitet”)."""
    if not case:
        return ""
    try:
        cat = json.loads(case.get("answers") or "{}").get(CATEGORY_ITEM)
    except ValueError:
        return ""
    if not cat:
        return ""
    proto = (protocols or {}).get(case.get("protocol_id"))
    if proto is not None:
        try:
            opt = proto.item(CATEGORY_ITEM).option(cat)
        except (KeyError, AttributeError):
            opt = None
        if opt is not None:
            return opt.label
    return str(cat)


def template_title(protocol_id: str | None, protocols: dict | None = None) -> str:
    p = (protocols or {}).get(protocol_id)
    return getattr(p, "title", None) or protocol_id or ""


def get(conn, histo_case: int, cyto_case: int) -> dict | None:
    r = conn.execute("SELECT * FROM cyto_histo WHERE histo_case=? AND cyto_case=?", (histo_case, cyto_case)).fetchone()
    return dict(r) if r else None


def candidates(conn, histo_case: int | None, protocol_id: str | None = None, patient_id: str | None = None,
               opened_at: str | None = None) -> list[dict]:
    """The signed cytology cases this histology case is paired with and not yet judged (an open „Čeka” counts as not
    judged), oldest first. protocol_id / patient_id / opened_at: what the window shows now (an unsaved case)."""
    h = _case(conn, histo_case) or {}
    protocol_id = protocol_id or h.get("protocol_id")
    pid = " ".join(str(patient_id if patient_id is not None else h.get("patient_id") or "").split())
    templates = templates_for(protocol_id)
    if not pid or not templates:
        return []
    opened = opened_at or h.get("created_at") or _now()
    try:
        since = (datetime.fromisoformat(opened[:19]) - timedelta(days=WINDOW_DAYS)).isoformat(timespec="seconds")
    except ValueError:
        since = ""
    marks = ",".join("?" * len(templates))
    rows = conn.execute(
        f"SELECT id, case_number, patient_id, protocol_id, status, answers, created_at, finalized_at FROM cases"
        f" WHERE status='final' AND protocol_id IN ({marks}) AND TRIM(patient_id)=? AND finalized_at >= ?"
        f" AND (? IS NULL OR id <> ?) ORDER BY finalized_at, id", (*templates, pid, since, histo_case, histo_case))
    out = []
    for r in rows:
        c = dict(r)
        judged = conn.execute("SELECT histo_case, category FROM cyto_histo WHERE cyto_case=? AND category<>?",
                              (c["id"], OPEN)).fetchall()
        if judged:                      # judged here, or against another histology case
            continue
        out.append(c)
    return out


def needs_answer(conn, histo_case: int | None, **now) -> bool:
    try:
        return bool(candidates(conn, histo_case, **now))
    except storage.Errors:
        return False


def check(category: str, reason: str = "") -> str:
    """The reason as kept; raises ValueError for what the dialog must ask again."""
    if category not in ASKED:
        raise ValueError("Izaberite ocenu korelacije citologije i histologije.")
    reason = " ".join(str(reason or "").split())[:MAX_REASON]
    if category in REASON_NEEDED and not reason:
        raise ValueError(f"Za ocenu „{CATEGORIES[category]}” upišite razlog.")
    return reason


def _audit(conn, case_ids, text: str, user) -> None:
    for cid in case_ids:
        conn.execute("INSERT INTO audit (case_id, at, action, snapshot, user) VALUES (?,?,?,?,?)",
                     (cid, _now(), "korelacija citologija-histologija", audit_store.pack(text),
                      user.username if user else None))


def _write(conn, histo_case: int, cyto_case: int, category: str, reason: str, user, host) -> None:
    rec = {"category": category, "reason": reason, "by_name": user.display if user else None, "at": _now()}
    conn.execute(
        "INSERT INTO cyto_histo (histo_case, cyto_case, category, reason, by_user, by_name, at, host)"
        " VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(histo_case, cyto_case) DO UPDATE SET category=excluded.category,"
        " reason=excluded.reason, by_user=excluded.by_user, by_name=excluded.by_name, at=excluded.at,"
        " host=excluded.host",
        (histo_case, cyto_case, category, reason or None, user.username if user else None, rec["by_name"], rec["at"],
         host if host is not None else storage.hostname()))
    _audit(conn, (histo_case, cyto_case), describe(rec), user)


def record(conn, histo_case: int, answers: dict, user=None, host: str | None = None) -> int:
    """answers {cyto_case: (category, reason)} for the open pairs of a signed histology case. A pair left out of
    answers stays (or becomes) „Čeka”. Returns how many pairs were judged."""
    checked = {int(k): (cat, check(cat, reason)) for k, (cat, reason) in (answers or {}).items()}
    with conn:
        open_ids = [c["id"] for c in candidates(conn, histo_case)]
        for cid, (cat, reason) in checked.items():
            if cid not in open_ids:
                raise ValueError("Ova citologija nije otvoren par ovog slučaja (ocenjena je ili ne odgovara).")
            _write(conn, histo_case, cid, cat, reason, user, host)
        for cid in open_ids:
            if cid not in checked and get(conn, histo_case, cid) is None:
                _write(conn, histo_case, cid, OPEN, "", user, host)
    return len(checked)


def later(conn, histo_case: int, user=None, host: str | None = None) -> int:
    """„Kasnije”: every open pair is kept as „Čeka”. Returns how many."""
    record(conn, histo_case, {}, user, host)
    return conn.execute("SELECT COUNT(*) FROM cyto_histo WHERE histo_case=? AND category=?",
                        (histo_case, OPEN)).fetchone()[0]


def describe(rec: dict | None) -> str:
    if not rec:
        return ""
    parts = [CATEGORIES.get(rec.get("category"), rec.get("category") or "")]
    if rec.get("reason"):
        parts[0] += f" ({rec['reason']})"
    if rec.get("category") != OPEN and (rec.get("by_name") or rec.get("by_user")):
        parts.append(rec.get("by_name") or rec.get("by_user"))
    if rec.get("category") != OPEN:
        parts.append(_date(rec.get("at")))
    return " · ".join(p for p in parts if p)


def for_case(conn, case_id: int | None) -> list[dict]:
    """The records of a case as either side, with the other case's number ('other_number') and side ('side').
    Pair order (by case), never the time of judging, which made the order depend on the clock."""
    if case_id is None:
        return []
    rows = conn.execute(
        "SELECT x.*, h.case_number AS histo_number, c.case_number AS cyto_number FROM cyto_histo x"
        " LEFT JOIN cases h ON h.id = x.histo_case LEFT JOIN cases c ON c.id = x.cyto_case"
        " WHERE x.histo_case=? OR x.cyto_case=? ORDER BY x.histo_case, x.cyto_case", (case_id, case_id)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["side"] = "histo" if d["histo_case"] == case_id else "cyto"
        d["other_number"] = d["cyto_number"] if d["side"] == "histo" else d["histo_number"]
        out.append(d)
    return out


def line(conn, case_id: int | None) -> str:
    """„Korelacija sa citologijom: 1234/26 · Saglasno · dr X · 05.12.2026.” ('' when none)."""
    recs = for_case(conn, case_id)
    if not recs:
        return ""
    word = "citologijom" if recs[0]["side"] == "histo" else "histologijom"
    return f"Korelacija sa {word}: " + "; ".join(f"{r['other_number'] or '—'} · {describe(r)}" for r in recs)


# ---------------------------------------------------------------- the Administrator's list
HEADER = ["Datum", "Citologija", "Histologija", "ID pacijenta", "Ocena", "Razlog", "Ocenio/la"]


def period(conn, date_from: str, date_to: str) -> list[dict]:
    """Every record of the period (inclusive, 'YYYY-MM-DD'), newest first, with both numbers; „Čeka” included."""
    return [dict(r) for r in conn.execute(
        "SELECT x.*, h.case_number AS histo_number, h.patient_id, c.case_number AS cyto_number FROM cyto_histo x"
        " LEFT JOIN cases h ON h.id = x.histo_case LEFT JOIN cases c ON c.id = x.cyto_case"
        " WHERE substr(x.at, 1, 10) BETWEEN ? AND ? ORDER BY x.at DESC, x.id DESC", (date_from, date_to))]


def table_rows(recs: list[dict]) -> list[list[str]]:
    return [[_date(r["at"]), r.get("cyto_number") or "", r.get("histo_number") or "", r.get("patient_id") or "",
             CATEGORIES.get(r["category"], r["category"]), r.get("reason") or "",
             "" if r["category"] == OPEN else (r.get("by_name") or r.get("by_user") or "")] for r in recs]


def to_xlsx(path, recs: list[dict]) -> None:
    from .search_export import to_xlsx as write
    write(path, HEADER, table_rows(recs), title="Citologija – histologija")
