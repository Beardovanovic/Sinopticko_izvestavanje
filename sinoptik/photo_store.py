"""What the department database keeps for giving grossing photos to cases (v0.59.0, schema 17).

gross_activity  which case was open on which Grossing PC and when (point B of photo_assign): written by the
                Grossing PC, read by the computer that indexes the photos.
photo_assign    what a person decided about a photo in the „Predlozi” list: confirmed, changed to another case
                or rejected. It wins over everything the index works out, on every computer, and survives
                every new pass (re-indexing never undoes it).

Both are in the shared database because any computer may write them; the photos themselves are never touched.
"""
from __future__ import annotations

import time
from datetime import datetime

from . import photo_assign as PA

SCHEMA = """
CREATE TABLE IF NOT EXISTS gross_activity (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    host        TEXT NOT NULL,
    case_number TEXT NOT NULL,
    user        TEXT,
    started_at  REAL NOT NULL,
    seen_at     REAL NOT NULL,          -- last input on the PC while the case was open
    ended_at    REAL                    -- NULL: still open (or the program stopped; seen_at + idle then ends it)
);
CREATE INDEX IF NOT EXISTS idx_gross_activity_time ON gross_activity(started_at);
CREATE TABLE IF NOT EXISTS photo_assign (
    rel         TEXT PRIMARY KEY,       -- path under the photo folder, '/' separated (as in the index file)
    case_number TEXT,                   -- NULL with action 'rejected'
    action      TEXT NOT NULL,          -- confirmed | changed | rejected
    by_user     TEXT,
    at          TEXT NOT NULL
);
"""
CONFIRMED, CHANGED, REJECTED = "confirmed", "changed", "rejected"
SEEN_EVERY = 120                        # s: input refreshes seen_at at most this often (few writes)
KEEP_DAYS = 400                         # activity older than this is of no use any more


def create(conn) -> None:
    conn.executescript(SCHEMA)


# ---------------------------------------------------------------- activity at the Grossing PC
def start(conn, host: str, case_number: str, user: str | None, now: float | None = None) -> int | None:
    """A case is open on this Grossing PC from now: ends whatever else was open there. Returns the row id,
    None for something that is not a case number."""
    if not PA.case_keys(case_number):
        return None
    now = time.time() if now is None else now
    with conn:
        conn.execute("UPDATE gross_activity SET ended_at = ? WHERE host = ? AND ended_at IS NULL", (now, host))
        cur = conn.execute("INSERT INTO gross_activity (host, case_number, user, started_at, seen_at) "
                           "VALUES (?,?,?,?,?)", (host, case_number, user, now, now))
    return cur.lastrowid


def seen(conn, row_id: int, when: float) -> None:
    """Input on the PC at `when` while the case is open (the caller writes at most every SEEN_EVERY s)."""
    with conn:
        conn.execute("UPDATE gross_activity SET seen_at = MAX(seen_at, ?) WHERE id = ? AND ended_at IS NULL",
                     (when, row_id))


def end(conn, row_id: int, when: float | None = None) -> None:
    """The case is no longer open (another case, the window closed, the program stopped)."""
    when = time.time() if when is None else when
    with conn:
        conn.execute("UPDATE gross_activity SET ended_at = ? WHERE id = ? AND ended_at IS NULL", (when, row_id))


def intervals(conn, since: float, now: float | None = None) -> list[PA.Interval]:
    """Every interval that touches the time from `since` on. An interval with no end ends IDLE_SECONDS after the
    last input on the PC (a program that was closed by force, or a case left open overnight)."""
    now = time.time() if now is None else now
    out = []
    for host, case_number, s, seen_at, e in conn.execute(
            "SELECT host, case_number, started_at, seen_at, ended_at FROM gross_activity "
            "WHERE COALESCE(ended_at, seen_at + ?) >= ? ORDER BY started_at", (PA.IDLE_SECONDS, since)):
        keys = PA.case_keys(case_number)
        if not keys:
            continue
        idle_end = seen_at + PA.IDLE_SECONDS
        if e is None:
            e = None if idle_end > now else idle_end
        else:
            e = min(e, idle_end)
        out.append(PA.Interval(keys, host, s, e))
    return out


def prune(conn, now: float | None = None) -> None:
    now = time.time() if now is None else now
    with conn:
        conn.execute("DELETE FROM gross_activity WHERE started_at < ?", (now - KEEP_DAYS * 86400,))


def ex_tempore_cases(conn, since: float) -> list[tuple[tuple, float]]:
    """(keys, when it was made) of ex tempore cases made from `since` on (cases.et_stage is set for them)."""
    stamp = datetime.fromtimestamp(since).isoformat(timespec="seconds")
    out = []
    try:
        rows = conn.execute("SELECT case_number, created_at FROM cases WHERE et_stage IS NOT NULL AND created_at >= ?",
                            (stamp,)).fetchall()
    except Exception:
        return []
    for number, created in rows:
        keys = PA.case_keys(number)
        try:
            t = datetime.fromisoformat(str(created)).timestamp()
        except ValueError:
            continue
        if keys:
            out.append((keys, t))
    return out


# ---------------------------------------------------------------- what a person decided
def decide(conn, rels: list[str], action: str, case_number: str | None, user: str | None) -> None:
    """Potvrdi / Promeni / Odbaci for one photo or a whole burst."""
    if action not in (CONFIRMED, CHANGED, REJECTED):
        raise ValueError(action)
    if action != REJECTED and not PA.case_keys(case_number):
        raise ValueError(f"„{case_number}” nije broj slučaja.")
    at = datetime.now().isoformat(timespec="seconds")
    with conn:
        conn.executemany("INSERT OR REPLACE INTO photo_assign (rel, case_number, action, by_user, at) "
                         "VALUES (?,?,?,?,?)",
                         [(r, None if action == REJECTED else case_number, action, user, at) for r in rels])


def undo(conn, rels: list[str]) -> None:
    with conn:
        conn.executemany("DELETE FROM photo_assign WHERE rel = ?", [(r,) for r in rels])


def decisions(conn) -> dict[str, tuple[str, tuple]]:
    """{rel: (action, keys)} for photo_assign.Item.person."""
    out = {}
    try:
        rows = conn.execute("SELECT rel, action, case_number FROM photo_assign").fetchall()
    except Exception:
        return out
    for rel, action, number in rows:
        out[rel] = (action, PA.case_keys(number) if number else ())
    return out
