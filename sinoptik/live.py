"""Live refresh (v0.52.0, schema 15): one cheap change counter per area in the shared database.

Every open program asks the database every 15 seconds (Administrator setting, 2-120 s) which areas changed and
redraws only those. v0.59.1: the two PCs that work hand in hand – Makroskopija (grossing table) and Makroskop
(lab board, labels) – ask every 2 s (their own Administrator setting, 1-15 s), so each sees the other's change at
once; when the share is slow they fall back to the general interval for a while by themselves. The counters are kept by SQL triggers inside the database, so every write of every PC counts,
whatever part of the program made it; parts that change something outside the database (a published photo or
slide index, v0.53) call bump(). One check is one short read of a table of a few rows: no lock is held between
checks and nothing is written.
"""
from __future__ import annotations

from . import storage, workplace

CASES, LOCKS, LAB, IHC, PHOTOS, SLIDES, WORKPLACE, SCANNER = (
    "cases", "locks", "lab", "ihc", "photos", "slides", "workplace", "scanner")
PHRASES = "phrases"                                                   # Biblioteka fraza (phrases.py)
BUGS = "bugs"                                                          # „Prijavi grešku…” (bugreport.py)
AREAS = (CASES, LOCKS, LAB, IHC, PHOTOS, SLIDES, WORKPLACE, SCANNER, PHRASES, BUGS)   # scanner: scanner_orders.py
BOARD = "board"                                                        # „Oglasna tabla” (board.py)
AREAS += (BOARD,)
SOP = "sop"                                                            # „Procedure (SOP)” (sop.py)
AREAS += (SOP,)
TEACHING = "teaching"                                                  # „Nastavna zbirka” (teaching.py)
AREAS += (TEACHING,)
INTERVAL_KEY = "live_refresh_seconds"
DEFAULT_SECONDS = 15
MIN_SECONDS, MAX_SECONDS = 2, 120
# v0.59.1: the fast pair
FAST_KEY = "live_fast_seconds"
FAST_DEFAULT = 2
FAST_MIN, FAST_MAX = 1, 15
FAST_ROLES = (workplace.GROSSING, workplace.MAKROSKOP)
TICK_BUSY_MS = 300            # a check waits at most this long for a colleague's write (a save waits 15 s)
STATS_KEY = "live_ms:"        # + host: what each PC measured, for the Administrator (settings table, once a minute)

SCHEMA = """
CREATE TABLE IF NOT EXISTS changes (
    area TEXT PRIMARY KEY,
    n    INTEGER NOT NULL DEFAULT 0,
    at   TEXT
);
"""
_PHRASE_COLUMNS = ("scope", "organ_group", "protocol_id", "field", "name", "text", "proposed_scope", "rejected_at",
                   "retired", "sort_order")         # = phrases.LIVE_COLUMNS (a test checks it)
# table -> (area, events). case_locks: taking and releasing a lock, never the heartbeat that keeps it alive.
_TRIGGERS = (
    ("cases", CASES, ("INSERT", "UPDATE", "DELETE")),
    ("addenda", CASES, ("INSERT", "UPDATE", "DELETE")),
    ("case_locks", LOCKS, ("INSERT", "DELETE", "UPDATE OF username, host")),
    ("lab_log", LAB, ("INSERT",)),
    ("ihc_results", IHC, ("INSERT", "UPDATE", "DELETE")),
    ("ab_lot_checks", LAB, ("INSERT", "UPDATE", "DELETE")),          # L2: lot verification (lot_checks.py)
    ("workplaces", WORKPLACE, ("INSERT", "UPDATE OF role", "DELETE")),
    ("photo_assign", PHOTOS, ("INSERT", "UPDATE", "DELETE")),
    ("photo_pending", PHOTOS, ("INSERT", "UPDATE", "DELETE")),        # v0.63: the photos not filed (indexing PC)
    ("case_communications", CASES, ("INSERT", "UPDATE", "DELETE")),   # „Saopšteno” (communications.py)
    ("case_comm_flags", CASES, ("INSERT", "UPDATE", "DELETE")),
    ("et_agreement", CASES, ("INSERT", "UPDATE", "DELETE")),          # 1b: et_agreement.py
    ("sop_procedures", SOP, ("INSERT",)), ("sop_versions", SOP, ("INSERT", "UPDATE")),   # sop.py
    ("sop_signs", SOP, ("INSERT",)),
    ("cyto_histo", CASES, ("INSERT", "UPDATE", "DELETE")),            # cyto_histo.py: cytology vs histology
    ("lab_run_controls", IHC, ("INSERT", "UPDATE", "DELETE")),        # 3a: the pathologist's control warnings
    ("photo_drawings", PHOTOS, ("INSERT", "UPDATE", "DELETE")),       # P13: drawings on photos (photo_draw.py)
    ("chem_items", LAB, ("INSERT", "UPDATE", "DELETE")),              # L13: chemicals register (chemicals.py)
    ("chem_sds", LAB, ("INSERT", "DELETE")),
    ("chem_moves", LAB, ("INSERT",)),
    ("prior_checks", CASES, ("INSERT", "UPDATE", "DELETE")),          # P12: raniji_nalazi.py
    ("eqa_schemes", LAB, ("INSERT", "UPDATE", "DELETE")),             # L9: EQA register (eqa.py)
    ("eqa_rounds", LAB, ("INSERT", "UPDATE", "DELETE")),
    ("eqa_documents", LAB, ("INSERT", "DELETE")),
    ("case_holds", CASES, ("INSERT", "UPDATE", "DELETE")),            # „Na čekanju” (worklists.py)
    ("phrases", PHRASES, ("INSERT", "UPDATE OF " + ", ".join(_PHRASE_COLUMNS), "DELETE")),   # not „uses”
    ("bug_reports", BUGS, ("INSERT", "UPDATE", "DELETE")),            # bugreport.py: the Administrator's count
    ("temp_points", LAB, ("INSERT", "UPDATE", "DELETE")),             # L4: temperature log (temp_log.py)
    ("temp_readings", LAB, ("INSERT", "UPDATE", "DELETE")),
    ("temp_signoffs", LAB, ("INSERT", "UPDATE", "DELETE")),
    ("nonconformances", LAB, ("INSERT", "UPDATE", "DELETE")),         # L5: Neusaglašenosti (nonconformance.py)
    ("nc_kinds", LAB, ("INSERT", "UPDATE", "DELETE")),
    ("board_notices", BOARD, ("INSERT", "UPDATE", "DELETE")),         # „Oglasna tabla” (board.py)
    ("board_reads", BOARD, ("INSERT", "UPDATE", "DELETE")),
    ("positivity_settings", CASES, ("INSERT", "UPDATE", "DELETE")),   # „Stope pozitivnosti” (positivity.py)
    ("archive_places", LAB, ("INSERT", "UPDATE", "DELETE")),          # „Arhiva kalupa i pločica” (archive.py)
    ("archive_items", LAB, ("INSERT", "UPDATE", "DELETE")),
    ("archive_loans", LAB, ("INSERT", "UPDATE", "DELETE")),
    ("archive_loan_items", LAB, ("INSERT", "UPDATE", "DELETE")),
    ("konz_boards", CASES, ("INSERT", "UPDATE", "DELETE")),           # Konzilijum (konzilijum.py)
    ("konz_entries", CASES, ("INSERT", "UPDATE", "DELETE")),
    ("second_looks", CASES, ("INSERT", "UPDATE", "DELETE")),          # Drugo mišljenje (second_look.py)
    ("teach_entries", TEACHING, ("INSERT", "UPDATE", "DELETE")),      # „Nastavna zbirka” (teaching.py)
    ("teach_items", TEACHING, ("INSERT", "UPDATE", "DELETE")),
    ("track_stations", LAB, ("INSERT", "UPDATE", "DELETE")),          # „Praćenje uzoraka” (track.py)
    ("track_scans", LAB, ("INSERT",)),
    ("track_checked", LAB, ("INSERT",)),                               # v0.156.0: „Provereno” (track.py)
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
    """The counters alone: {area: counter}."""
    return {r[0]: r[1] for r in conn.execute("SELECT area, n FROM changes")}


_POLL_SQL = ("SELECT area, n FROM changes UNION ALL "
             f"SELECT key, value FROM settings WHERE key IN ('{INTERVAL_KEY}', '{FAST_KEY}')")


def poll(conn, busy_ms: int | None = TICK_BUSY_MS) -> tuple[dict[str, int], dict[str, str]]:
    """The whole check, one statement: the counters and the two intervals (so a new interval of the Administrator
    applies at the next tick without a second read). Outside a transaction and without writing anything; it waits
    at most busy_ms for a colleague's write, then raises (the caller backs off) instead of holding the window."""
    restore = None
    if busy_ms is not None and not conn.in_transaction:
        try:
            restore = conn.execute("PRAGMA busy_timeout").fetchone()[0]
            conn.execute(f"PRAGMA busy_timeout = {int(busy_ms)}")
        except storage.Errors:
            restore = None
    try:
        rows = conn.execute(_POLL_SQL).fetchall()
    finally:
        if restore is not None:
            try:
                conn.execute(f"PRAGMA busy_timeout = {int(restore)}")
            except storage.Errors:
                pass
    counts, settings = {}, {}
    for key, value in rows:
        if key in (INTERVAL_KEY, FAST_KEY):
            settings[key] = value
        else:
            counts[key] = value
    return counts, settings


def bump(conn, area: str) -> None:
    """Something of the area changed outside the database tables (e.g. a published index)."""
    if area not in AREAS:
        raise ValueError(f"Nepoznata oblast osvežavanja: {area}")
    with conn:
        conn.execute(_bump_sql(area))


def _clamp(value, default: int, low: int, high: int) -> int:
    try:
        v = int(value) if value not in (None, "") else default
    except (ValueError, TypeError):
        v = default
    return max(low, min(high, v))


def general_from(settings: dict) -> int:
    return _clamp(settings.get(INTERVAL_KEY), DEFAULT_SECONDS, MIN_SECONDS, MAX_SECONDS)


def fast_from(settings: dict) -> int:
    return _clamp(settings.get(FAST_KEY), FAST_DEFAULT, FAST_MIN, FAST_MAX)


def interval_seconds(db) -> int:
    """The Administrator's interval (settings table, the same for every PC)."""
    try:
        return general_from({INTERVAL_KEY: db.setting(INTERVAL_KEY)})
    except storage.Errors:
        return DEFAULT_SECONDS


def fast_seconds(db) -> int:
    """v0.59.1: the interval of the Makroskopija and Makroskop PCs (Administrator, the same for both)."""
    try:
        return fast_from({FAST_KEY: db.setting(FAST_KEY)})
    except storage.Errors:
        return FAST_DEFAULT


def is_fast_role(role: str | None = None) -> bool:
    """Whether a PC of this workplace role (default: this PC) checks at the fast interval."""
    return (workplace.current_role() if role is None else role) in FAST_ROLES


def _need_admin(user) -> None:
    if user is not None and not user.can("manage"):
        from .auth import AuthError
        raise AuthError("Interval osvežavanja podešava administrator.")


def set_interval(db, seconds: int, user=None) -> int:
    _need_admin(user)
    seconds = _clamp(seconds, DEFAULT_SECONDS, MIN_SECONDS, MAX_SECONDS)
    db.set_setting(INTERVAL_KEY, str(seconds))
    return seconds


def set_fast(db, seconds: int, user=None) -> int:
    _need_admin(user)
    seconds = _clamp(seconds, FAST_DEFAULT, FAST_MIN, FAST_MAX)
    db.set_setting(FAST_KEY, str(seconds))
    return seconds


# ---------------------------------------------------------------- what each PC measured (v0.59.1)
def write_stats(db, stats: dict, host: str | None = None) -> None:
    """One short write, about once a minute, next to the PC's running row: its check times."""
    import json
    db.set_setting(STATS_KEY + (host or storage.hostname()).upper(), json.dumps(stats, ensure_ascii=False))


def all_stats(conn) -> dict[str, dict]:
    """{HOST: stats} of every PC that wrote its check times."""
    import json
    out = {}
    for key, value in conn.execute("SELECT key, value FROM settings WHERE key LIKE ?", (STATS_KEY + "%",)):
        try:
            out[key[len(STATS_KEY):]] = json.loads(value)
        except (TypeError, ValueError):
            continue
    return out


def stats_text(st: dict | None) -> str:
    """„prosek 3 ms, najduže 41 ms (2 s)“ – what the Administrator reads next to a PC."""
    if not st or not st.get("n"):
        return ""
    text = f"prosek {st.get('avg_ms', 0):.0f} ms, najduže {st.get('worst_ms', 0):.0f} ms"
    every = st.get("interval_s")
    if every:
        text += f" (na {every} s)"
    if st.get("backoffs"):
        text += f", sporo {st['backoffs']}×"
    return text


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
        self.settings: dict[str, str] = {}      # the two intervals as the last check read them

    def check(self) -> set[str]:
        now, self.settings = poll(self.db.conn)
        if self.last is None:
            self.last = now
            return set()
        changed = {a for a, n in now.items() if self.last.get(a) != n}
        self.last = now
        return changed
