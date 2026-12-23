"""Ex tempore versus the final diagnosis (1b, coordinator's design of 2 Dec 2026).

A record of whether the frozen-section diagnosis agreed with the final one, kept for the department's quality record
(accreditation). It is a record, not peer review and not turnaround tracking. One row of `et_agreement` per ex
tempore case:

    et_case       the ex tempore case (cases.id)
    linked_case   its linked regular case (cases.et_case = et_case), NULL for „bez daljeg materijala”
    category      saglasno | odlozeno | manja | veca | bez_materijala      (CATEGORIES)
    reason        free text, required for the two differences (REASON_NEEDED)
    by_user       who judged it (by_name keeps the name as it was then), at: when

- The pathologist who signs the linked regular case is asked in its sign-out chain (needs_answer): the choice is
  required, „Saglasno” is one click. The answer is written once the case is signed.
- An ex tempore that has no regular case can be closed as „Bez daljeg materijala” (close_without_material). If the
  material gets a regular number later after all, that case is asked as usual and its answer replaces the closing.
- Shown on both cases (describe); the Administrator lists a period with counts per category and Excel export.

Like „Saopšteno”, the table lives outside the answers (no re-signing) and is made at every start with CREATE TABLE IF
NOT EXISTS (no schema number of its own). Every record also writes an audit row on both cases. No Qt here.
"""
from __future__ import annotations

from datetime import datetime

from . import audit_store, case_sections, storage
from . import xlsx_out

CATEGORIES = {"saglasno": "Saglasno", "odlozeno": "Odloženo", "manja": "Manja razlika", "veca": "Veća razlika",
              "bez_materijala": "Bez daljeg materijala"}
ASKED = ("saglasno", "odlozeno", "manja", "veca")       # the choices of the sign-out of the linked case
REASON_NEEDED = ("manja", "veca")
CLOSED = "bez_materijala"
MAX_REASON = 500
TITLE = "Ex tempore i definitivna dijagnoza"
CLOSE_BUTTON = "Bez daljeg materijala"
CLOSE_TIP = ("Ex tempore nema redovnu obradu (nema daljeg materijala): zatvara se bez ocene saglasnosti. Ako materijal "
             "ipak dobije broj za redovnu obradu, ocena se daje pri potpisu tog slučaja.")

SCHEMA = """
CREATE TABLE IF NOT EXISTS et_agreement (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    et_case     INTEGER NOT NULL UNIQUE,
    linked_case INTEGER,
    category    TEXT NOT NULL,             -- saglasno | odlozeno | manja | veca | bez_materijala
    reason      TEXT,
    by_user     TEXT,
    by_name     TEXT,
    at          TEXT NOT NULL,             -- local time, ISO
    host        TEXT
);
CREATE INDEX IF NOT EXISTS idx_eta_linked ON et_agreement(linked_case);
CREATE INDEX IF NOT EXISTS idx_eta_at ON et_agreement(at);
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def create(conn) -> None:
    """The table (CaseDB.upgrade, at every start, before live.create)."""
    conn.executescript(SCHEMA)


def _date(iso: str | None) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}." if iso and len(iso) >= 10 else (iso or "")


def get(conn, et_case: int | None) -> dict | None:
    if et_case is None:
        return None
    r = conn.execute("SELECT * FROM et_agreement WHERE et_case=?", (et_case,)).fetchone()
    return dict(r) if r else None


def for_case(conn, case_id: int | None) -> dict | None:
    """The record shown on a case: of the ex tempore case itself or of the regular case linked to one."""
    if case_id is None:
        return None
    r = conn.execute("SELECT a.* FROM et_agreement a LEFT JOIN cases c ON c.id=? WHERE a.et_case=?"
                     " OR a.et_case = c.et_case", (case_id, case_id)).fetchone()
    return dict(r) if r else None


def et_of(conn, case_id: int | None) -> dict | None:
    """The ex tempore case of a linked regular case (id, case_number, answers as text), or None."""
    if case_id is None:
        return None
    r = conn.execute("SELECT e.id, e.case_number, e.answers, e.status FROM cases c JOIN cases e ON e.id = c.et_case"
                     " WHERE c.id=?", (case_id,)).fetchone()
    return dict(r) if r else None


def et_finding(et: dict | None) -> str:
    """The EX TEMPORE NALAZ of the ex tempore case, for the comparison in the dialog."""
    import json
    if not et:
        return ""
    try:
        answers = json.loads(et.get("answers") or "{}")
    except ValueError:
        return ""
    return case_sections.frozen_text(answers)


def needs_answer(conn, case_id: int | None) -> bool:
    """A regular case linked to an ex tempore whose agreement has not been judged (a closing „bez daljeg materijala”
    made before the link does not count)."""
    et = et_of(conn, case_id)
    if et is None:
        return False
    rec = get(conn, et["id"])
    return rec is None or rec["category"] == CLOSED


def may_close(conn, case_id: int | None) -> bool:
    """A signed ex tempore case without a regular case and without a record."""
    if case_id is None:
        return False
    r = conn.execute("SELECT status, et_stage, (SELECT COUNT(*) FROM cases l WHERE l.et_case = cases.id) AS linked"
                     " FROM cases WHERE id=?", (case_id,)).fetchone()
    return (r is not None and r["status"] == "final" and r["et_stage"] is not None and not r["linked"]
            and get(conn, case_id) is None)


def _audit(conn, case_ids, text: str, user) -> None:
    for cid in case_ids:
        if cid is not None:
            conn.execute("INSERT INTO audit (case_id, at, action, snapshot, user) VALUES (?,?,?,?,?)",
                         (cid, _now(), "ex tempore saglasnost", audit_store.pack(text),
                          user.username if user else None))


def _write(conn, et_case: int, linked_case: int | None, category: str, reason: str, user, host) -> int:
    rec = {"category": category, "reason": reason, "by_name": user.display if user else None, "at": _now()}
    conn.execute(
        "INSERT INTO et_agreement (et_case, linked_case, category, reason, by_user, by_name, at, host)"
        " VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(et_case) DO UPDATE SET linked_case=excluded.linked_case,"
        " category=excluded.category, reason=excluded.reason, by_user=excluded.by_user, by_name=excluded.by_name,"
        " at=excluded.at, host=excluded.host",
        (et_case, linked_case, category, reason or None, user.username if user else None, rec["by_name"], rec["at"],
         host if host is not None else storage.hostname()))
    _audit(conn, (et_case, linked_case), describe(rec), user)
    return conn.execute("SELECT id FROM et_agreement WHERE et_case=?", (et_case,)).fetchone()[0]


def check(category: str, reason: str = "") -> str:
    """The reason as kept; raises ValueError for what the dialog must ask again."""
    if category not in ASKED:
        raise ValueError("Izaberite ocenu saglasnosti ex tempore i definitivne dijagnoze.")
    reason = " ".join(str(reason or "").split())[:MAX_REASON]
    if category in REASON_NEEDED and not reason:
        raise ValueError(f"Za ocenu „{CATEGORIES[category]}” upišite razlog.")
    return reason


def record(conn, linked_case: int, category: str, reason: str = "", user=None, host: str | None = None) -> int:
    """The answer of the sign-out of the linked regular case; replaces a closing „bez daljeg materijala”."""
    from .auth import require
    require(user, "edit", what="upis saglasnosti ex tempore")       # C24: the store checks it too
    reason = check(category, reason)
    with conn:
        et = et_of(conn, linked_case)
        if et is None:
            raise ValueError("Slučaj nije povezan sa ex tempore slučajem.")
        rec = get(conn, et["id"])
        if rec is not None and rec["category"] != CLOSED:
            raise ValueError("Saglasnost za ovaj ex tempore je već upisana.")
        return _write(conn, et["id"], linked_case, category, reason, user, host)


def close_without_material(conn, et_case: int, user=None, host: str | None = None) -> int:
    with conn:
        if not may_close(conn, et_case):
            raise ValueError("Zatvara se samo potpisan ex tempore bez broja za redovnu obradu i bez upisane ocene.")
        return _write(conn, et_case, None, CLOSED, "", user, host)


def describe(rec: dict | None) -> str:
    if not rec:
        return ""
    parts = [CATEGORIES.get(rec.get("category"), rec.get("category") or "")]
    if rec.get("reason"):
        parts[0] += f" ({rec['reason']})"
    if rec.get("by_name") or rec.get("by_user"):
        parts.append(rec.get("by_name") or rec.get("by_user"))
    parts.append(_date(rec.get("at")))
    return " · ".join(p for p in parts if p)


# ---------------------------------------------------------------- the Administrator's list
HEADER = ["Datum", "Ex tempore", "Redovna obrada", "ID pacijenta", "Ocena", "Razlog", "Ocenio/la"]


def period(conn, date_from: str, date_to: str) -> list[dict]:
    """Every record judged between the two dates (inclusive, 'YYYY-MM-DD'), newest first, with both numbers."""
    return [dict(r) for r in conn.execute(
        "SELECT a.*, e.case_number AS et_number, e.patient_id, l.case_number AS linked_number FROM et_agreement a"
        " LEFT JOIN cases e ON e.id = a.et_case LEFT JOIN cases l ON l.id = a.linked_case"
        " WHERE substr(a.at, 1, 10) BETWEEN ? AND ? ORDER BY a.at DESC, a.id DESC", (date_from, date_to))]


def counts(recs: list[dict]) -> dict[str, int]:
    """{category: n} in the order of CATEGORIES, every category listed."""
    out = {k: 0 for k in CATEGORIES}
    for r in recs:
        if r["category"] in out:
            out[r["category"]] += 1
    return out


def table_rows(recs: list[dict]) -> list[list[str]]:
    return [[_date(r["at"]), r.get("et_number") or "", r.get("linked_number") or "", r.get("patient_id") or "",
             CATEGORIES.get(r["category"], r["category"]), r.get("reason") or "", r.get("by_name") or
             r.get("by_user") or ""] for r in recs]


def to_xlsx(path, recs: list[dict]) -> None:
    """The records and, on a second sheet, the counts per category."""
    from openpyxl import load_workbook
    from .search_export import to_xlsx as write
    write(path, HEADER, table_rows(recs), title="Ex tempore saglasnost")
    wb = load_workbook(path)
    ws = wb.create_sheet("Zbir")
    xlsx_out.append(ws, ["Ocena", "Broj"])
    for k, n in counts(recs).items():
        xlsx_out.append(ws, [CATEGORIES[k], n])
    xlsx_out.append(ws, ["Ukupno", len(recs)])
    xlsx_out.save(wb, path)
