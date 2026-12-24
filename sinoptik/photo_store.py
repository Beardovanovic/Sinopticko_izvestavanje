"""What the department database keeps for giving grossing photos to cases (v0.63.0, schema 18).

gross_activity  which case was open on which Grossing PC and when (point B of photo_assign): written by the
                Grossing PC, read by the computer that indexes the photos.
photo_assign    what a person decided about a photo in the „Predlozi” list: confirmed, changed to another case
                or rejected. It wins over everything the index works out, on every computer, and survives
                every new pass (re-indexing never undoes it).
photo_pending   the photos of the last ASSIGN_DAYS that are not filed: offered a case, in conflict, or with no
                trace at all. Written by the computer that indexes the photos after each pass (only when it
                changed), read by every computer for the „Predlozi” list and, when the Administrator turns on
                „Obavezno dodeljivanje fotografija”, for the duty of the Makroskop and Grossing workplaces
                (Bojan, 29 Nov 2026) – so a PC needs no photo index of its own to show them.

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
    ended_at    REAL,                   -- NULL: still open (or the program stopped; seen_at + idle then ends it)
    num         TEXT                    -- range PR 4: the number of a range whose box was in use ('11124/26');
                                        -- NULL = the whole case (one number, or no box of a range used yet)
);
CREATE INDEX IF NOT EXISTS idx_gross_activity_time ON gross_activity(started_at);
CREATE TABLE IF NOT EXISTS photo_assign (
    rel         TEXT PRIMARY KEY,       -- '<folder id>:<path under the photo folder>' (v0.66, sources.gkey)
    case_number TEXT,                   -- NULL with action 'rejected'
    action      TEXT NOT NULL,          -- confirmed | changed | rejected
    by_user     TEXT,
    at          TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS photo_pending (
    rel         TEXT PRIMARY KEY,
    taken       REAL,                   -- capture time by the camera's clock (EXIF), else the file's
    status      TEXT NOT NULL,          -- predlog | sukob | none (photo_assign.SUGGESTED, CONFLICT, NONE)
    source      TEXT,
    filed       TEXT,                   -- index form ('201/2026'), what a „sukob” is filed under now
    suggest     TEXT,
    reason      TEXT,
    conflict    TEXT,
    burst       INTEGER
);
"""
CONFIRMED, CHANGED, REJECTED = "confirmed", "changed", "rejected"
SEEN_EVERY = 120                        # s: input refreshes seen_at at most this often (few writes)
KEEP_DAYS = 400                         # activity older than this is of no use any more
REQUIRED_KEY = "photo_assign_required"  # shared setting: when „Obavezno dodeljivanje fotografija” was turned on
CLOCK_KEY = "photo_clock"               # shared setting: the camera clock as the indexing PC worked it out (JSON)
DUTY_DAYS = 45                          # photos older than this are never a duty (photos.ASSIGN_DAYS)
PENDING_COLUMNS = ("rel", "taken", "status", "source", "filed", "suggest", "reason", "conflict", "burst")


def create(conn) -> None:
    from . import storage
    conn.executescript(SCHEMA)
    if storage.add_column(conn, "gross_activity", "num", "TEXT"):   # a database from before range PR 4 (C3)
        conn.commit()


def activity_keys(case_number: str | None, num: str | None) -> PA.Keys:
    """The cases a stretch of grossing gives its photos to: the number of the range whose box was in use, when it is
    one of the case's numbers; else every number of the case (as before range PR 4)."""
    keys = PA.case_keys(case_number, saved=True)
    if num:
        own = PA.case_keys(num)
        if len(own) == 1 and own[0] in keys:
            return own
    return keys


# ---------------------------------------------------------------- activity at the Grossing PC
def start(conn, host: str, case_number: str, user: str | None, now: float | None = None,
          num: str | None = None) -> int | None:
    """A case is open on this Grossing PC from now: ends whatever else was open there. Returns the row id,
    None for something that is not a case number. num: range PR 4 – the number of a range case whose box is in
    use (its photos go to that number only)."""
    if not PA.case_keys(case_number, saved=True):     # the case open in the window, by the number it was saved with
        return None
    now = time.time() if now is None else now
    with conn:
        conn.execute("UPDATE gross_activity SET ended_at = ? WHERE host = ? AND ended_at IS NULL", (now, host))
        cur = conn.execute("INSERT INTO gross_activity (host, case_number, user, started_at, seen_at, num) "
                           "VALUES (?,?,?,?,?,?)", (host, case_number, user, now, now, num or None))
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
    for host, case_number, s, seen_at, e, num in conn.execute(
            "SELECT host, case_number, started_at, seen_at, ended_at, num FROM gross_activity "
            "WHERE COALESCE(ended_at, seen_at + ?) >= ? ORDER BY started_at", (PA.IDLE_SECONDS, since)):
        keys = activity_keys(case_number, num)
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
        keys = PA.case_keys(number, saved=True)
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
    if action != REJECTED:                   # SB2 (v0.154.0): never a photo under a number no case has
        from . import case_lookup
        if case_lookup.find(conn, case_number) is None:
            raise ValueError(case_lookup.not_found(case_number))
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
        out[rel] = (action, PA.case_keys(number, saved=True) if number else ())
    return out


def user_intervals(conn, user: str | None, since: float, now: float | None = None) -> list[PA.Interval]:
    """Intervals of one person's cases at the Grossing PC (for „their own” photos first)."""
    if not user:
        return []
    now = time.time() if now is None else now
    rows = conn.execute("SELECT host, case_number, started_at, seen_at, ended_at, num FROM gross_activity "
                        "WHERE user = ? AND COALESCE(ended_at, seen_at + ?) >= ? ORDER BY started_at",
                        (user, PA.IDLE_SECONDS, since)).fetchall()
    out = []
    for host, number, s, seen_at, e, num in rows:
        keys = activity_keys(number, num)
        if keys:
            end_ = min(e if e is not None else now, seen_at + PA.IDLE_SECONDS)
            out.append(PA.Interval(keys, host, s, end_))
    return out


# ---------------------------------------------------------------- photos not filed (written by the indexing PC)
def publish_pending(conn, rows: list[tuple], src: int | None = None) -> bool:
    """Puts the photos not filed (tuples in PENDING_COLUMNS order) in place of the earlier list; writes nothing
    when the list is the same (no needless refresh on every PC). True when it changed. v0.66: only the rows of
    photo folder `src` ('<src>:…' keys) are replaced – every folder has its own indexing PC."""
    from .sources import split
    new = {r[0]: tuple(r) for r in rows}
    old = {r[0]: tuple(r) for r in conn.execute(f"SELECT {', '.join(PENDING_COLUMNS)} FROM photo_pending")
           if split(r[0])[0] == src}
    if new == old:
        return False
    with conn:
        gone = [(k,) for k in old if k not in new]
        if gone:
            conn.executemany("DELETE FROM photo_pending WHERE rel = ?", gone)
        changed = [r for k, r in new.items() if old.get(k) != r]
        conn.executemany(f"INSERT OR REPLACE INTO photo_pending ({', '.join(PENDING_COLUMNS)}) "
                         f"VALUES ({', '.join('?' * len(PENDING_COLUMNS))})", changed)
    return True


def publish_clock(conn, info: dict, now: float) -> None:
    import json
    value = json.dumps({"offset": info.get("offset", 0.0), "stable": bool(info.get("stable")),
                        "anchors": int(info.get("anchors", 0)), "at": now})
    old = conn.execute("SELECT value FROM settings WHERE key = ?", (CLOCK_KEY,)).fetchone()
    if old is None or _clock_core(old[0]) != _clock_core(value):
        with conn:
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (CLOCK_KEY, value))


def _clock_core(value) -> tuple:
    c = clock(value)
    return round(c["offset"]), c["stable"], c["anchors"]


def clock(value) -> dict:
    """{'offset', 'stable', 'anchors'} from the CLOCK_KEY setting (or its text); zeros when unknown."""
    import json
    if not isinstance(value, str):
        try:
            row = value.execute("SELECT value FROM settings WHERE key = ?", (CLOCK_KEY,)).fetchone()
        except Exception:
            row = None
        value = row[0] if row else ""
    try:
        d = json.loads(value or "{}")
        return {"offset": float(d.get("offset", 0.0)), "stable": bool(d.get("stable")),
                "anchors": int(d.get("anchors", 0))}
    except (ValueError, TypeError, AttributeError):
        return {"offset": 0.0, "stable": False, "anchors": 0}


def pending(conn, since: float | None = None, now: float | None = None) -> list[dict]:
    """Photos not filed and not decided by a person (newest first): dicts with PENDING_COLUMNS."""
    now = time.time() if now is None else now
    since = now - DUTY_DAYS * 86400 if since is None else since
    try:
        rows = conn.execute(f"SELECT {', '.join(PENDING_COLUMNS)} FROM photo_pending WHERE COALESCE(taken, 0) >= ? "
                            "ORDER BY taken DESC, rel", (since,)).fetchall()
    except Exception:
        return []
    decided = decisions(conn)
    from .sources import hidden
    out = []
    for r in rows:
        if r[0] in decided or hidden(r[0]):
            continue                                 # decided, or its folder was removed from the list (v0.66)
        d = dict(zip(PENDING_COLUMNS, r))
        for k in ("source", "filed", "suggest", "reason", "conflict"):
            d[k] = d[k] or ""
        d["taken"], d["burst"] = d["taken"] or 0.0, d["burst"] or 0
        out.append(d)
    return out


# ---------------------------------------------------------------- „Obavezno dodeljivanje fotografija”
def required_since(conn) -> float | None:
    """When the Administrator turned the duty on (epoch s), None when it is off."""
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (REQUIRED_KEY,)).fetchone()
        return float(row[0]) if row and row[0] else None
    except (ValueError, TypeError, Exception):
        return None


def set_required(conn, on: bool, now: float | None = None) -> None:
    now = time.time() if now is None else now
    with conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                     (REQUIRED_KEY, str(now) if on else ""))


def duty(conn, user: str | None = None, now: float | None = None) -> list[dict]:
    """The photos the duty asks for (taken since it was turned on, DUTY_DAYS at most), each with 'own' = taken
    while one of `user`'s cases was open at the Grossing PC; own photos first, then newest first. [] when off."""
    start = required_since(conn)
    if start is None:
        return []
    now = time.time() if now is None else now
    since = max(start, now - DUTY_DAYS * 86400)
    rows = pending(conn, since, now)
    mark_own(conn, rows, user, now)
    rows.sort(key=lambda r: (not r["own"], -r["taken"], r["rel"]))
    return rows


def mark_own(conn, rows: list[dict], user: str | None, now: float | None = None) -> None:
    """Sets 'own' on each row: taken (on the PC's clock, by the camera offset) during one of `user`'s cases."""
    if not rows:
        return
    offset = clock(conn)["offset"]
    ivs = user_intervals(conn, user, min(r["taken"] for r in rows) + offset - 86400, now)
    for r in rows:
        t = r["taken"] + offset
        r["own"] = any(iv.start <= t <= iv.end for iv in ivs)


def tied_to(conn, rows: list[dict], case_number: str, now: float | None = None) -> None:
    """Sets 'tied' on each row: offered `case_number`, in a conflict that names it, or taken while it was open
    at a Grossing PC (by anyone)."""
    keys = set(PA.case_keys(case_number))
    if not rows:
        return
    if not keys:
        for r in rows:
            r["tied"] = False
        return
    offset = clock(conn)["offset"]
    ivs = [iv for iv in intervals(conn, min(r["taken"] for r in rows) + offset - 86400, now) if keys & set(iv.keys)]
    now = time.time() if now is None else now
    for r in rows:
        named = set(PA.keys_parse(r["suggest"])) | set(PA.keys_parse(r["filed"]))
        for part in r["conflict"].split(";"):
            if "=" in part:
                named |= set(PA.keys_parse(part.split("=", 1)[1]))
        t = r["taken"] + offset
        r["tied"] = bool(named & keys) or any(iv.start <= t <= (iv.end if iv.end is not None else now) for iv in ivs)
