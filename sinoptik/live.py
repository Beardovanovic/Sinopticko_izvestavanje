"""Live refresh (v0.52.0, schema 15): one cheap change counter per area in the shared database.

Every open program asks the database every 15 seconds (Administrator setting) which areas changed and redraws
only those. The counters are kept by SQL triggers inside the database, so every write of every PC counts,
whatever part of the program made it; parts that change something outside the database (a published photo or
slide index, v0.53) call bump(). One check is one short read of a table of a few rows: no lock is held between
checks and nothing is written.
"""
from __future__ import annotations

from . import storage

CASES, LOCKS, LAB, IHC, PHOTOS, SLIDES, WORKPLACE = (
    "cases", "locks", "lab", "ihc", "photos", "slides", "workplace")
AREAS = (CASES, LOCKS, LAB, IHC, PHOTOS, SLIDES, WORKPLACE)
INTERVAL_KEY = "live_refresh_seconds"
DEFAULT_SECONDS = 15
MIN_SECONDS, MAX_SECONDS = 5, 300

SCHEMA = """
CREATE TABLE IF NOT EXISTS changes (
    area TEXT PRIMARY KEY,
    n    INTEGER NOT NULL DEFAULT 0,
    at   TEXT
);
"""
# table -> (area, events). case_locks: taking and releasing a lock, never the heartbeat that keeps it alive.
_TRIGGERS = (
    ("cases", CASES, ("INSERT", "UPDATE", "DELETE")),
    ("addenda", CASES, ("INSERT", "UPDATE", "DELETE")),
    ("case_locks", LOCKS, ("INSERT", "DELETE", "UPDATE OF username, host")),
    ("lab_log", LAB, ("INSERT",)),
    ("ihc_results", IHC, ("INSERT", "UPDATE", "DELETE")),
    ("workplaces", WORKPLACE, ("INSERT", "UPDATE OF role", "DELETE")),
    ("photo_assign", PHOTOS, ("INSERT", "UPDATE", "DELETE")),
    ("photo_pending", PHOTOS, ("INSERT", "UPDATE", "DELETE")),        # v0.59: the photos not filed (indexing PC)
)
# a running PC's first row (no role yet) is no change for the others
_WHEN = {("workplaces", "INSERT"): "NEW.role IS NOT NULL"}


def _bump_sql(area: str) -> str:
    return f"UPDATE changes SET n = n + 1, at = datetime('now') WHERE area = '{area}';"


def create(conn) -> None:
    """The counters and their triggers (run by CaseDB.upgrade after every table exists)."""
    conn.executescript(SCHEMA)
    conn.executemany("INSERT OR IGNORE INTO changes (area, n) VALUES (?, 0)", [(a,) for a in AREAS])
    existing = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table, area, events in _TRIGGERS:
        if table not in existing:
            continue
        for ev in events:
            name = f"live_{table}_{ev.split()[0].lower()}"
            when = _WHEN.get((table, ev))
            conn.execute(f"CREATE TRIGGER IF NOT EXISTS {name} AFTER {ev} ON {table}"
                         + (f" WHEN {when}" if when else "") + f" BEGIN {_bump_sql(area)} END")
    conn.commit()


def counters(conn) -> dict[str, int]:
    """The whole check: {area: counter}."""
    return {r[0]: r[1] for r in conn.execute("SELECT area, n FROM changes")}


def bump(conn, area: str) -> None:
    """Something of the area changed outside the database tables (e.g. a published index)."""
    if area not in AREAS:
        raise ValueError(f"Nepoznata oblast osvežavanja: {area}")
    with conn:
        conn.execute(_bump_sql(area))


def interval_seconds(db) -> int:
    """The Administrator's interval (settings table, the same for every PC)."""
    try:
        v = int(db.setting(INTERVAL_KEY) or DEFAULT_SECONDS)
    except (ValueError, TypeError, *storage.Errors):
        v = DEFAULT_SECONDS
    return max(MIN_SECONDS, min(MAX_SECONDS, v))


def set_interval(db, seconds: int, user=None) -> int:
    if user is not None and not user.can("manage"):
        from .auth import AuthError
        raise AuthError("Interval osvežavanja podešava administrator.")
    seconds = max(MIN_SECONDS, min(MAX_SECONDS, int(seconds)))
    db.set_setting(INTERVAL_KEY, str(seconds))
    return seconds


def case_stamp(conn, case_id: int) -> dict | None:
    """What the open case's window compares: revision, status, who saved it last and when, addenda."""
    r = conn.execute("SELECT rev, status, updated_by, updated_at, (SELECT COUNT(*) FROM addenda a WHERE"
                     " a.case_id = cases.id) AS n_addenda FROM cases WHERE id=?", (case_id,)).fetchone()
    return dict(r) if r else None


class Watch:
    """Remembers the counters of the last check; check() returns the areas that changed since. The first check
    only remembers (the window has just read everything)."""

    def __init__(self, db):
        self.db = db
        self.last: dict[str, int] | None = None

    def check(self) -> set[str]:
        now = counters(self.db.conn)
        if self.last is None:
            self.last = now
            return set()
        changed = {a for a, n in now.items() if self.last.get(a) != n}
        self.last = now
        return changed
