"""Narudžbenice za skener (v0.62.0): an order for the Skener workplace for every newly scanned slide the reading
could not file.

Bojan, 29 Nov 2026: "we are adding one more workplace, and that's Skener. They get an automatic Narudžbenica
whenever it cannot index new slides. If in meantime pathologist adds a number, Narudžbenica is automatically
canceled, and it's not seen anywhere."

- The computer that indexes the slides (workplace Storage) makes the orders, after every pass (`sync`): one per
  slide that ended without a case number after the whole reading – RapidOCR, Tesseract and GLM-OCR – with the
  reason in plain Serbian. A slide waits for its third reading; only when no computer reads with GLM-OCR does it
  wait GRACE_MINUTES instead, so that a slow third pass raises no false orders. Slides that are only "za
  proveru" (filed, two readings of three) get none. Only slides scanned after the orders were switched on (the
  first pass with a Skener workplace on the network) count, so an old backlog does not flood the board.
- One order per slide, ever: indexing the slide again never makes a second one.
- The operator at the scanner rescans the slide, turns the label and reads it again, types or scans the case
  number, or marks "ne može se utvrditi" with a note (the slide stays in Nerazvrstani for a pathologist). Those
  orders stay in the list of finished ones.
- As soon as the slide gets a case number any other way (a pathologist assigns it, a new reading files it, the
  scan is removed), its open order is deleted: no notice, no history, nothing printed.

The orders are a shared table of the department database, made on first use like the third-reading queue
(ocr3.QUEUE): no schema step. Every change bumps the live area "scanner", so the board of every computer follows
at the next refresh. No patient data, only the case number once it is known (v0.32).
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import storage
from . import hitno as H

GRACE_MINUTES = 30                     # without a third reader: how long a slide waits before its order
SINCE_KEY = "scanner_orders_since"     # shared setting: when the orders were switched on (UTC)
LABEL_SIDE = 480                       # px: the label picture kept with the order
LIVE_AREA = "scanner"

OPEN, DONE, UNRESOLVED = "open", "done", "unresolved"
UNREADABLE, NOT_ORIENTED, DISAGREE = ("nalepnica nečitljiva", "nalepnica nije orijentisana ili je nečitljiva",
                                      "očitavanja se ne slažu")
# how the operator finished an order (shown in the list of finished ones)
RESCANNED, TYPED, REREAD = "ponovo skeniran", "upisan broj", "okrenuto i pročitano ponovo"
CANNOT = "ne može se utvrditi"

TABLE = """
CREATE TABLE IF NOT EXISTS scanner_orders (
    folder      TEXT PRIMARY KEY,          -- slide folder under the scanner folder (slides.SlideIndex)
    scanned     TEXT,                      -- scan time from the folder name
    created_at  TEXT NOT NULL,             -- UTC
    reason      TEXT NOT NULL,             -- UNREADABLE | NOT_ORIENTED | DISAGREE
    readings    TEXT,                      -- JSON {"a": case or null, "b": …, "c": …}
    label       BLOB,                      -- the label picture, turned as the reading left it
    state       TEXT NOT NULL DEFAULT 'open',   -- open | done | unresolved
    done_by     TEXT,
    done_at     TEXT,
    how         TEXT,                      -- RESCANNED | TYPED | REREAD | CANNOT
    case_number TEXT,                      -- the number the operator gave (TYPED, REREAD)
    note        TEXT,
    hitno       INTEGER NOT NULL DEFAULT 0  -- schema 21: urgent (hitno.py), on top of the board
);
CREATE INDEX IF NOT EXISTS idx_scanner_orders_state ON scanner_orders(state, created_at);
CREATE TABLE IF NOT EXISTS scanner_order_log (   -- Hitno, part B: who switched the mark, and when
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    folder  TEXT NOT NULL,
    at      TEXT NOT NULL,                     -- UTC
    user    TEXT,
    action  TEXT NOT NULL                      -- hitno.ON_ACTION | hitno.OFF_ACTION
);
"""


def _utc(dt: datetime | None = None) -> str:
    return (dt or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(at: str | None) -> datetime | None:
    try:
        return datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def ensure(conn) -> None:
    conn.executescript(TABLE)
    try:                                              # the live counter of the area (live.AREAS has it from now on)
        with conn:
            conn.execute("INSERT OR IGNORE INTO changes (area, n) VALUES (?, 0)", (LIVE_AREA,))
    except storage.Errors:
        pass                                          # a database without live refresh (tests)


def _bump(conn) -> None:
    try:
        with conn:
            conn.execute("UPDATE changes SET n = n + 1, at = datetime('now') WHERE area = ?", (LIVE_AREA,))
    except storage.Errors:
        pass


def _setting(conn, key: str) -> str | None:
    try:
        r = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    except storage.Errors:
        return None
    return r[0] if r else None


def switched_on(conn, now: datetime | None = None) -> str | None:
    """When the orders started (UTC): the first pass that saw a Skener workplace on the network sets it. None
    while no computer is a Skener."""
    since = _setting(conn, SINCE_KEY)
    if since:
        return since
    from . import workplace
    try:
        if workplace.scanner_pc(conn) is None:
            return None
    except storage.Errors:
        return None
    since = _utc(now)
    with conn:
        conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (SINCE_KEY, since))
    return _setting(conn, SINCE_KEY)


def _local(at_utc: str) -> str:
    """The UTC switch-on time as local time, the way slide folder names and the index carry time."""
    dt = _parse(at_utc)
    return dt.astimezone().replace(tzinfo=None).isoformat(timespec="seconds") if dt else at_utc


def reason(case_a, case_b, case_c, unoriented: bool) -> str:
    """Why the slide was not filed, in plain Serbian."""
    if unoriented:
        return NOT_ORIENTED
    if len([c for c in (case_a, case_b, case_c) if c]) >= 2:
        return DISAGREE                    # two or three readings, and no two of them agree
    return UNREADABLE


def _label(root, folder: str, angle) -> bytes | None:
    if not root:
        return None
    from . import orient, slides as S
    try:
        jpeg = S.read_image(Path(root) / folder, "LABEL")
    except Exception:
        return None
    if not jpeg:
        return None
    if angle:
        jpeg = orient.turn_jpeg(jpeg, angle) or jpeg
    try:
        import cv2
        import numpy as np
        img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if img is not None and max(img.shape[:2]) > LABEL_SIDE:
            f = LABEL_SIDE / max(img.shape[:2])
            img = cv2.resize(img, (max(1, int(img.shape[1] * f)), max(1, int(img.shape[0] * f))),
                             interpolation=cv2.INTER_AREA)
            ok, enc = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])
            if ok:
                jpeg = enc.tobytes()
    except Exception:
        pass
    return jpeg


# ---------------------------------------------------------------- on the computer that indexes the slides
def sync(shared, local, root=None, now: datetime | None = None, src: int | None = None) -> dict:
    """After a slide pass and sync_third(): new orders for slides that ended unfiled, open orders of slides that
    got a number (or whose scan is gone) deleted. `shared` the department database, `local` this computer's
    slide index connection, `root` the scanner folder (for the label picture). Returns {'created', 'cancelled'}.
    v0.66: `src` = the source folder of that index (sources.py); orders name slides by gkey ('3:slide-…'), and a
    slide already ordered from another folder (the same folder name and scan time) gets no second order."""
    from .sources import gkey, slide_twin, split
    out = {"created": 0, "cancelled": 0}
    now = now or datetime.now(timezone.utc)
    try:
        ensure(shared)
        since = switched_on(shared, now)
        if since is None:
            return out
        out["cancelled"] = _cancel_filed(shared, local, src)
        from . import ocr3
        reader = bool(ocr3.workers(shared, now))
        late = (now - timedelta(minutes=GRACE_MINUTES)).astimezone().replace(tzinfo=None).isoformat(
            timespec="seconds")
        orders = shared.execute("SELECT folder, scanned FROM scanner_orders").fetchall()
        have = {r[0] for r in orders}
        twins = {slide_twin(split(f)[1], sc) for f, sc in orders}
        rows = local.execute(
            "SELECT folder, scanned, updated_at, case_a, case_b, case_c, unoriented, ocr3_state, angle, rotated "
            "FROM slide_index WHERE case_number IS NULL AND source != 'manual' AND state != 'missing' "
            "AND COALESCE(scanned, updated_at) >= ?", (_local(since),)).fetchall()
        assigned = _assigned_elsewhere(shared, [gkey(src, r[0]) for r in rows if gkey(src, r[0]) not in have])
        new = []
        for folder, scanned, updated, a, b, c, unoriented, third, angle, rotated in rows:
            key = gkey(src, folder)
            if key in have or key in assigned or slide_twin(folder, scanned) in twins:
                continue
            if third == "waiting" and (reader or (updated or "") > late):
                continue                   # the third reading is still to come
            if angle is None:
                angle = 180 if rotated else 0
            twins.add(slide_twin(folder, scanned))
            new.append((key, scanned, _utc(now), reason(a, b, c, bool(unoriented)),
                        json.dumps({"a": a, "b": b, "c": c}), _label(root, folder, angle)))
        if new:
            with shared:
                shared.executemany("INSERT OR IGNORE INTO scanner_orders (folder, scanned, created_at, reason, "
                                   "readings, label) VALUES (?,?,?,?,?,?)", new)
            out["created"] = len(new)
        if out["created"] or out["cancelled"]:
            _bump(shared)
    except storage.Errors:
        pass                               # the database is away: next pass
    return out


def _assigned_elsewhere(shared, folders: list[str]) -> set[str]:
    """Slides assigned by hand on another computer that this index has not taken in yet."""
    out: set[str] = set()
    for i in range(0, len(folders), 500):
        part = folders[i:i + 500]
        try:
            out |= {r[0] for r in shared.execute(
                "SELECT folder FROM slide_index WHERE source = 'manual' AND case_number IS NOT NULL "
                f"AND folder IN ({','.join('?' * len(part))})", part)}
        except storage.Errors:
            pass
    return out


def _cancel_filed(shared, local, src: int | None = None) -> int:
    """Open orders whose slide has a case number now (any route) or whose scan is gone: deleted, silently.
    v0.66: only the orders of this index's source folder."""
    from .sources import split
    open_ = [r[0] for r in shared.execute("SELECT folder FROM scanner_orders WHERE state = 'open'")
             if split(r[0])[0] == src]
    if not open_:
        return 0
    gone = set(_assigned_elsewhere(shared, open_))
    for key in open_:
        folder = split(key)[1]
        r = local.execute("SELECT case_number, state FROM slide_index WHERE folder = ?", (folder,)).fetchone()
        if r is not None and (r[0] or r[1] == "missing"):
            gone.add(key)
    gone = sorted(gone)
    if gone:
        with shared:
            shared.executemany("DELETE FROM scanner_orders WHERE folder = ? AND state = 'open'",
                               [(f,) for f in gone])
    return len(gone)


def cancel(shared, folder: str) -> bool:
    """The slide got a case number (SlideIndex.assign on any computer): its open order goes, silently."""
    try:
        if not shared.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'scanner_orders'"
                              ).fetchone():
            return False
        with shared:
            n = shared.execute("DELETE FROM scanner_orders WHERE folder = ? AND state = 'open'", (folder,)).rowcount
    except storage.Errors:
        return False
    if n:
        _bump(shared)
    return bool(n)


# ---------------------------------------------------------------- the board
def _rows(conn, where: str, args=(), order: str = "created_at") -> list[dict]:
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'scanner_orders'").fetchone():
        ensure(conn)                                  # a database from before v0.153.0 that db.upgrade() missed
    # C50 (v0.153.0): rows as dicts from the cursor's own column names. Setting sqlite3.Row as the row factory
    # broke the whole board on the encrypted database (SQLCipher's cursor is not an sqlite3.Cursor).
    cur = conn.execute(f"SELECT * FROM scanner_orders WHERE {where} ORDER BY {order}", args)
    names = [c[0] for c in cur.description]
    out = []
    for r in cur.fetchall():
        d = dict(zip(names, r))
        try:
            d["readings"] = json.loads(d.get("readings") or "{}")
        except ValueError:
            d["readings"] = {}
        out.append(d)
    return out


def open_orders(conn) -> list[dict]:
    return _rows(conn, "state = 'open'", order=f"{H.order_sql()}, COALESCE(scanned, created_at), folder")


def finished(conn, limit: int = 200) -> list[dict]:
    """Orders the operator finished (cancelled ones are not anywhere)."""
    return _rows(conn, "state != 'open'", order="done_at DESC LIMIT %d" % int(limit))


def get(conn, folder: str) -> dict | None:
    rows = _rows(conn, "folder = ?", (folder,))
    return rows[0] if rows else None


def counts(conn) -> dict:
    ensure(conn)
    r = conn.execute("SELECT SUM(state = 'open'), SUM(state = 'done'), SUM(state = 'unresolved') "
                     "FROM scanner_orders").fetchone()
    return {"open": r[0] or 0, "done": r[1] or 0, "unresolved": r[2] or 0}


class OrderGone(Exception):
    """The order is no longer open (the slide got its number meanwhile, or another operator finished it)."""


def finish(conn, folder: str, user: str | None, how: str, case_number: str | None = None,
           note: str | None = None) -> None:
    """The operator finished the order. CANNOT needs a note and leaves the slide in Nerazvrstani."""
    if how not in (RESCANNED, TYPED, REREAD, CANNOT):
        raise ValueError(how)
    note = (note or "").strip() or None
    if how == CANNOT and not note:
        raise ValueError("Upišite napomenu: zašto se broj ne može utvrditi.")
    if how in (TYPED, REREAD) and not case_number:
        raise ValueError("Upišite broj slučaja.")
    ensure(conn)
    with conn:
        n = conn.execute(
            "UPDATE scanner_orders SET state = ?, done_by = ?, done_at = ?, how = ?, case_number = ?, note = ? "
            "WHERE folder = ? AND state = 'open'",
            (UNRESOLVED if how == CANNOT else DONE, user, _utc(), how, case_number, note, folder)).rowcount
    if not n:
        raise OrderGone("Ova narudžbenica više nije otvorena: preparat je u međuvremenu dobio broj ili ju je "
                        "završio neko drugi.")
    _bump(conn)


HITNO_REFUSED = "Oznaku „Hitno” stavlja i skida samo patolog ili administrator."


def set_hitno(conn, folder: str, user, on: bool) -> bool:
    """Hitno, part B: a pathologist or the Administrator switches the mark of an open order; the urgent cards stand
    on top of the board of every Skener computer (live area „scanner”). Who and when go to scanner_order_log.
    Returns whether it changed (False: it already was so)."""
    if not H.may_set(user):
        raise ValueError(HITNO_REFUSED)
    ensure(conn)
    with conn:
        row = conn.execute("SELECT hitno FROM scanner_orders WHERE folder = ? AND state = 'open'", (folder,)).fetchone()
        if row is None:
            raise OrderGone("Ova narudžbenica više nije otvorena: preparat je u međuvremenu dobio broj ili ju je "
                            "završio neko drugi.")
        if bool(row[0]) == bool(on):
            return False
        conn.execute("UPDATE scanner_orders SET hitno = ? WHERE folder = ? AND state = 'open'",
                     (1 if on else 0, folder))
        conn.execute("INSERT INTO scanner_order_log (folder, at, user, action) VALUES (?, ?, ?, ?)",
                     (folder, _utc(), getattr(user, "username", None), H.ON_ACTION if on else H.OFF_ACTION))
    _bump(conn)
    return True


def hitno_log(conn, folder: str) -> list[dict]:
    ensure(conn)
    return [{"at": r[0], "user": r[1], "action": r[2]} for r in conn.execute(
        "SELECT at, user, action FROM scanner_order_log WHERE folder = ? ORDER BY id", (folder,))]


def may_assign(user) -> bool:
    """Who may give a slide its case number from an order card: whoever may assign slides (pathologist,
    resident, Administrator), and the technician on a Skener computer (only there, only from the card)."""
    if user is None:
        return True
    if user.can("slide_assign"):
        return True
    from . import workplace
    return workplace.current_role() == workplace.SCANNER and user.can("scanner_work")
