"""The results of immunohistochemistry in the database (v0.49, schema 12).

The report form keeps the values with the case (answers[case_sections.IHC_KEY], see sinoptik/ihc.py): they are
saved with Ctrl+S, versioned and checked against a colleague's change like the rest of the report. Every save (and
every signed addendum) copies them here, one row per antibody line of the laboratory's order, so that a result
belongs to the line that was stained and can be found without reading reports; every change is a row of
ihc_result_log with who and when.

    ihc_results     (order_id, n) → result, percent, intensity, note; who and when last changed; source
    ihc_result_log  every change: the same values, who, when, and what wrote it (report | addendum | migration)
"""
from __future__ import annotations

import json
from datetime import datetime

from . import ihc as IHC

SCHEMA_V12 = """
CREATE TABLE IF NOT EXISTS ihc_results (
    order_id   INTEGER NOT NULL,          -- lab_orders.id
    n          INTEGER NOT NULL,          -- lab_order_antibodies.n: the antibody line
    case_id    INTEGER,
    antibody   TEXT,                      -- the name, as it was ordered
    result     TEXT,                      -- code of ihc.RESULTS; NULL = not written (yet)
    percent    INTEGER,                   -- 1..100, percent of cells
    intensity  TEXT,                      -- code of ihc.INTENSITIES
    note       TEXT,
    source     TEXT,                      -- report | addendum | migration
    set_by     TEXT, set_name TEXT, set_at TEXT,
    PRIMARY KEY (order_id, n)
);
CREATE INDEX IF NOT EXISTS idx_ihc_results_case ON ihc_results(case_id);
CREATE TABLE IF NOT EXISTS ihc_result_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id   INTEGER NOT NULL,
    n          INTEGER NOT NULL,
    case_id    INTEGER,
    at         TEXT NOT NULL,
    user       TEXT,
    name       TEXT,
    source     TEXT,
    result     TEXT, percent INTEGER, intensity TEXT, note TEXT
);
CREATE INDEX IF NOT EXISTS idx_ihc_result_log_line ON ihc_result_log(order_id, n);
"""
FIELDS = ("result", "percent", "intensity", "note")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def create(conn) -> None:
    conn.executescript(SCHEMA_V12)


def _values(row: dict) -> tuple:
    return (row.get("result") or None, row.get("percent") or None, row.get("intensity") or None,
            row.get("note") or None)


def write(conn, case_id: int, value, user=None, source: str = "report", at: str | None = None,
          who: tuple | None = None) -> int:
    """Copies the rows of `value` (a v2 value of the case) that belong to antibody lines of this case's orders into
    ihc_results; a changed line also gets a row of ihc_result_log. Inside the caller's transaction. Returns the
    number of lines changed. who: (username, name) instead of the user (migration)."""
    if not IHC.is_v2(value):
        return 0
    rows = [r for r in IHC.rows_of(value) if IHC.key(r)]
    if not rows:
        return 0
    at = at or _now()
    user_, name = who if who is not None else ((user.username, user.display) if user else (None, None))
    mine = {(r[0], r[1]) for r in conn.execute(
        "SELECT a.order_id, a.n FROM lab_order_antibodies a JOIN lab_orders o ON o.id = a.order_id"
        " WHERE o.case_id = ?", (case_id,))}
    changed = 0
    for r in rows:
        k = IHC.key(r)
        if k not in mine:                    # another case's order: never written from this one
            continue
        new = _values(r)
        old = conn.execute("SELECT result, percent, intensity, note FROM ihc_results WHERE order_id=? AND n=?",
                           k).fetchone()
        if old is None and not any(new):
            continue
        if old is not None and tuple(old) == new:
            continue
        conn.execute(
            "INSERT INTO ihc_results (order_id, n, case_id, antibody, result, percent, intensity, note, source,"
            " set_by, set_name, set_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(order_id, n) DO UPDATE SET"
            " case_id=excluded.case_id, antibody=excluded.antibody, result=excluded.result,"
            " percent=excluded.percent, intensity=excluded.intensity, note=excluded.note, source=excluded.source,"
            " set_by=excluded.set_by, set_name=excluded.set_name, set_at=excluded.set_at",
            (*k, case_id, r["antibody"], *new, source, user_, name, at))
        conn.execute("INSERT INTO ihc_result_log (order_id, n, case_id, at, user, name, source, result, percent,"
                     " intensity, note) VALUES (?,?,?,?,?,?,?,?,?,?,?)", (*k, case_id, at, user_, name, source, *new))
        changed += 1
    return changed


def results(conn, case_id: int) -> dict[tuple, dict]:
    """{(order_id, n): the row of ihc_results} of a case."""
    return {(r["order_id"], r["n"]): dict(r) for r in conn.execute(
        "SELECT * FROM ihc_results WHERE case_id=?", (case_id,))}


def history(conn, order_id: int, n: int) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM ihc_result_log WHERE order_id=? AND n=? ORDER BY id", (order_id, n))]


def _orders(conn, case_id: int) -> list[dict]:
    out = []
    for o in conn.execute("SELECT id, block, kind, status FROM lab_orders WHERE case_id=?", (case_id,)):
        out.append({**dict(o), "antibodies": [dict(a) for a in conn.execute(
            "SELECT n, name, clone FROM lab_order_antibodies WHERE order_id=? ORDER BY n", (o["id"],))]})
    return out


def migrate(conn) -> dict:
    """Schema 11 → 12. A draft with a v0.38 table gets rows of v0.49 (its text is made again when it is next
    saved); a signed report keeps its answers and its text as they are. The results of both, and of signed
    addenda, that map cleanly to an antibody line are copied into ihc_results. Inside the caller's transaction.
    Returns counts."""
    from .case_sections import IHC_KEY
    drafts = lines = 0
    for c in conn.execute("SELECT id, status, answers, updated_by, updated_at, finalized_by, finalized_at"
                          " FROM cases").fetchall():
        try:
            answers = json.loads(c["answers"] or "{}")
        except ValueError:
            continue
        old = answers.get(IHC_KEY) if isinstance(answers, dict) else None
        if not isinstance(old, dict) or IHC.is_v2(old):
            continue
        new = IHC.from_v1(old, _orders(conn, c["id"]))
        if c["status"] != "final":
            if new:
                answers[IHC_KEY] = new
            else:
                answers.pop(IHC_KEY, None)
            conn.execute("UPDATE cases SET answers=? WHERE id=?", (json.dumps(answers, ensure_ascii=False), c["id"]))
            drafts += 1
        who = (c["finalized_by"], None) if c["status"] == "final" else (c["updated_by"], None)
        at = (c["finalized_at"] if c["status"] == "final" else c["updated_at"]) or _now()
        lines += write(conn, c["id"], new, source="migration", at=at, who=who)
    for a in conn.execute("SELECT case_id, answers, signed_by, created_at FROM addenda WHERE answers IS NOT NULL"
                          ).fetchall():
        try:
            answers = json.loads(a["answers"])
        except ValueError:
            continue
        old = answers.get(IHC_KEY) if isinstance(answers, dict) else None
        if isinstance(old, dict) and not IHC.is_v2(old):
            lines += write(conn, a["case_id"], IHC.from_v1(old, _orders(conn, a["case_id"])), source="migration",
                           at=a["created_at"], who=(a["signed_by"], None))
    return {"drafts": drafts, "lines": lines}
