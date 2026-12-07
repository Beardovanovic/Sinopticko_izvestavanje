"""„Radne liste” – saved filters over the case list – and the hold status „Na čekanju” (research item P7, coordinator's
design of 4 Dec 2026).

Worklists are filters over the existing case list of the reporting window, never a second list: they keep the
user's own cases (CaseDB._own, as the list always did) and narrow them with one SQL condition. The built-in lists
(BUILTINS) are shown to everyone who writes reports (permission "edit": pathologist, resident, Administrator);
the laboratory technician in the grossing mode gets none.

    ihc         Čeka imunohistohemiju        an open IHC order of the case (also after signing, e.g. for an addendum)
    old_drafts  Nacrti stariji od N dana     unsigned, created more than N days ago; N per user (default 7)
    hitno       Hitno                        an open laboratory order of the case marked Hitno (hitno.py), or an open
                                             scanner order marked Hitno whose slide label reads as one of the case's
                                             PH numbers (scanner_hitno_pairs)
    sendout     Čeka spoljašnju konsultaciju an open send-out order (material sent to a laboratory outside)
    held        Na čekanju                   an open hold (below)
    mine        Moji slučajevi               unsigned cases assigned to me, or entered by me and not assigned yet
                                             (a resident: prepared or entered by me)

A user saves the present filter (built-in list + search text) under a name (`user_worklists`, criteria as JSON);
saved lists are private to the user, who renames and deletes them. Every list shows its count; all the counts of the
built-in lists come from one statement.

Hold („Na čekanju”, `case_holds`): a pathologist, resident or the Administrator puts a saved, unsigned case on hold
with a reason from the Administrator's pick-list (settings REASONS_KEY) and a short note („drugo” needs the note),
and releases it. One open hold per case (a partial unique index); the released rows stay as the history. A hold never
blocks signing: an SQL trigger on cases releases the open hold when the case is signed, whatever part of the program
signs it, and records RELEASE_ON_SIGN. Nothing here measures how long a case took (Bojan declined turnaround time).

The tables are made at every start with CREATE TABLE IF NOT EXISTS (no schema number of their own, as
communications.py). No Qt here: the windows are in sinoptik/ui/worklists.py.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from . import storage

ALL = ""                                    # no worklist: the whole case list as before
ALL_LABEL = "Svi slučajevi"
BUILTINS = {
    "ihc": "Čeka imunohistohemiju",
    "old_drafts": "Nacrti stariji od {n} dana",
    "hitno": "Hitno",
    "sendout": "Čeka spoljašnju konsultaciju",
    "held": "Na čekanju",
    "mine": "Moji slučajevi",
}
TIPS = {
    "ihc": "Slučajevi sa otvorenom narudžbenicom za imunohistohemiju (predlog, naručeno ili u radu).",
    "old_drafts": "Nepotpisani slučajevi uneti pre više od zadatog broja dana (broj dana menjate u meniju ⋯).",
    "hitno": "Slučajevi sa otvorenom narudžbenicom laboratoriji označenom kao Hitno, ili sa hitnom narudžbenicom za "
             "skener čija nalepnica preparata glasi na broj slučaja.",
    "sendout": "Slučajevi čiji je materijal poslat u spoljnu laboratoriju, a rezultat još nije stigao.",
    "held": "Slučajevi stavljeni „Na čekanju” (razlog se vidi u listi i na slučaju).",
    "mine": "Nepotpisani slučajevi dodeljeni vama (lekaru na specijalizaciji: koje ste pripremili ili uneli).",
}
PERMISSION = "edit"                         # auth.PERMISSIONS: admin, pathologist, resident

DAYS_KEY = "worklist_draft_days:"           # settings + username: N of „Nacrti stariji od N dana”
DEFAULT_DAYS = 7
MIN_DAYS, MAX_DAYS = 1, 365
MAX_NAME = 40
MAX_LISTS = 30                              # saved lists of one user

REASONS_KEY = "hold_reasons"                # settings: the Administrator's pick-list, one reason per line
DEFAULT_REASONS = ("čeka IHC", "čeka kliničke podatke", "čeka konsultaciju", "čeka dodatni materijal", "drugo")
OTHER = "drugo"                             # this reason needs a note
MAX_REASON = 60
MAX_NOTE = 300
RELEASE_ON_SIGN = "automatski pri potpisivanju"
HOLD_LABEL = "Na čekanju"
BADGE = "NA ČEKANJU"
LIST_MARK = "⏸"

_OPEN_ORDER = "status IN ('proposed', 'ordered', 'working')"      # lab.OPEN

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS case_holds (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id       INTEGER NOT NULL,
    reason        TEXT NOT NULL,              -- from the Administrator's pick-list (REASONS_KEY)
    note          TEXT,
    held_by       TEXT,                       -- username
    held_name     TEXT,                       -- the name as it was then
    held_at       TEXT NOT NULL,              -- local time, as cases.updated_at
    released_by   TEXT,
    released_name TEXT,
    released_at   TEXT,                       -- NULL = the case is on hold now
    release_note  TEXT                        -- RELEASE_ON_SIGN when signing released it
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_case_holds_open ON case_holds(case_id) WHERE released_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_case_holds_case ON case_holds(case_id, held_at);
CREATE TABLE IF NOT EXISTS user_worklists (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    username   TEXT NOT NULL COLLATE NOCASE,
    name       TEXT NOT NULL COLLATE NOCASE,
    criteria   TEXT NOT NULL,                 -- JSON {{"base": built-in key or "", "text": search text}}
    sort       INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    UNIQUE (username, name)
);
CREATE TRIGGER IF NOT EXISTS case_holds_release_on_sign AFTER UPDATE OF status ON cases
WHEN NEW.status = 'final' AND OLD.status IS NOT 'final'
BEGIN
    UPDATE case_holds SET released_at = strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime'),
                          released_by = NEW.updated_by, release_note = '{RELEASE_ON_SIGN}'
     WHERE case_id = NEW.id AND released_at IS NULL;
END;
CREATE TRIGGER IF NOT EXISTS case_holds_case_deleted AFTER DELETE ON cases
BEGIN
    DELETE FROM case_holds WHERE case_id = OLD.id;
END;
"""


class WorklistError(ValueError):
    """A refused change, with the text the window shows."""


def create(conn) -> None:
    """The two tables and the triggers (CaseDB.upgrade, before live.create)."""
    conn.executescript(SCHEMA)
    conn.commit()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def uses(user) -> bool:
    """Worklists and the hold: whoever writes reports. user None = no sign-in (tests, single user)."""
    return user is None or user.can(PERMISSION)


may_hold = uses


def visible(user) -> list[str]:
    """The built-in lists the user sees, in order. „Moji slučajevi” needs a user."""
    if not uses(user):
        return []
    return [k for k in BUILTINS if k != "mine" or user is not None]


# ---------------------------------------------------------------- N of „Nacrti stariji od N dana” (per user)
def _clamp_days(value) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return DEFAULT_DAYS
    return max(MIN_DAYS, min(MAX_DAYS, n))


def draft_days(db, user) -> int:
    if user is None:
        return DEFAULT_DAYS
    try:
        return _clamp_days(db.setting(DAYS_KEY + user.username.lower(), str(DEFAULT_DAYS)))
    except storage.Errors:
        return DEFAULT_DAYS


def set_draft_days(db, user, days) -> int:
    n = _clamp_days(days)
    if user is not None:
        db.set_setting(DAYS_KEY + user.username.lower(), str(n))
    return n


def label(key: str, db=None, user=None) -> str:
    if key == ALL:
        return ALL_LABEL
    text = BUILTINS[key]
    if "{n}" in text:
        text = text.format(n=draft_days(db, user) if db is not None else DEFAULT_DAYS)
    return text


# ---------------------------------------------------------------- the conditions (SQL, cases aliased c)
def condition(key: str, db, user) -> tuple[str, list]:
    """The SQL condition of a built-in list on the cases aliased c, and its arguments."""
    if key == ALL:
        return "1", []
    if key == "ihc":
        return (f"c.id IN (SELECT case_id FROM lab_orders WHERE kind = 'antibodies' AND {_OPEN_ORDER}"
                " AND case_id IS NOT NULL)"), []
    if key == "hitno":
        sql = f"c.id IN (SELECT case_id FROM lab_orders WHERE hitno = 1 AND {_OPEN_ORDER} AND case_id IS NOT NULL)"
        pairs = scanner_hitno_pairs(db.conn)
        if not pairs:
            return sql, []
        nums = " OR ".join(["(year = ? AND num = ?)"] * len(pairs))
        return (f"({sql} OR c.id IN (SELECT case_id FROM case_nums WHERE {nums}))",
                [v for pair in pairs for v in pair])
    if key == "sendout":
        return (f"c.id IN (SELECT case_id FROM lab_orders WHERE kind = 'sendout' AND {_OPEN_ORDER}"
                " AND case_id IS NOT NULL)"), []
    if key == "held":
        return "c.id IN (SELECT case_id FROM case_holds WHERE released_at IS NULL)", []
    if key == "old_drafts":
        before = (datetime.now() - timedelta(days=draft_days(db, user))).isoformat(timespec="seconds")
        return "(c.status <> 'final' AND c.created_at < ?)", [before]
    if key == "mine":
        if user is None:
            return "0", []
        if user.role == "resident":
            return "(c.status <> 'final' AND (c.prepared_by = ? OR c.created_by = ?))", [user.username] * 2
        return ("(c.status <> 'final' AND (c.assigned_to = ? OR (c.assigned_to IS NULL AND c.created_by = ?)))",
                [user.username] * 2)
    raise WorklistError(f"Nepoznata radna lista: {key}")


def scanner_hitno_pairs(conn) -> list[tuple[int, int]]:
    """(year, number) of every PH number an open urgent scanner order points to. An open order (scanner_orders.py)
    is a slide whose label the reading could not file, so its number is not known for sure: the order stores what
    each engine read (readings {"a", "b", "c"}). Bojan, 4 Dec 2026: slides carry the protocol number of their
    cassettes from grossing – so every number read on the label counts (when the readings disagree, the order shows
    on each candidate case: better than missing an urgent slide). An order nobody could read matches no case."""
    from . import casenum
    try:
        found = conn.execute("SELECT readings, case_number FROM scanner_orders WHERE state = 'open' AND hitno = 1"
                             ).fetchall()
    except storage.Errors:                  # the table is made on first use of the Skener board
        return []
    out: set[tuple[int, int]] = set()
    for readings, number in found:
        try:
            texts = list((json.loads(readings or "{}") or {}).values())
        except (TypeError, ValueError, AttributeError):
            texts = []
        for text in [*texts, number]:
            if not isinstance(text, str) or not text.strip():
                continue
            k = casenum.parse(casenum.tidy(text, ocr=True))
            if k is None or k.last < k.first or k.last - k.first + 1 > casenum.MAX_RANGE:
                continue
            out.update((k.year, n) for n in k.numbers())
    return sorted(out)


def _own(db, user) -> tuple[str, list]:
    own, args = db._own(user, "c.", scan=True)      # the list's covering index (see CaseDB._own)
    return (own or "1"), args


def counts(db, user) -> dict[str, int]:
    """{key: number of cases} of every built-in list the user sees – one statement over the user's own cases."""
    keys = visible(user)
    if not keys:
        return {}
    parts, args = [], []
    for k in keys:
        cond, a = condition(k, db, user)
        parts.append(f"COALESCE(SUM(CASE WHEN {cond} THEN 1 ELSE 0 END), 0)")
        args += a
    own, own_args = _own(db, user)
    row = db.conn.execute(f"SELECT {', '.join(parts)} FROM cases c WHERE {own}", (*args, *own_args)).fetchone()
    return {k: int(row[i] or 0) for i, k in enumerate(keys)}


def case_ids(db, user, base: str) -> set[int]:
    cond, args = condition(base, db, user)
    own, own_args = _own(db, user)
    return {r[0] for r in db.conn.execute(f"SELECT c.id FROM cases c WHERE {cond} AND {own}", (*args, *own_args))}


_COLS = ("c.id, c.case_number, c.patient_id, c.protocol_id, c.status, c.updated_at, c.finalized_by,"
         " c.et_stage, c.et_case, e.case_number AS et_number")


def rows(db, user, criteria: dict | None = None, limit: int = 500) -> list[dict]:
    """The case list under the criteria {"base": key, "text": search text}: the rows of CaseDB.quick_search."""
    criteria = criteria or {}
    base = criteria.get("base") or ALL
    text = (criteria.get("text") or "").strip()
    if base not in BUILTINS and base != ALL:
        base = ALL
    if base == ALL:
        return db.quick_search(text, limit=limit, user=user)
    if text:                               # the search's own rules (numbers, ranges, organs, ex tempore pairs)
        ids = case_ids(db, user, base)
        return [r for r in db.quick_search(text, limit=max(limit, 5000), user=user) if r["id"] in ids][:limit]
    cond, args = condition(base, db, user)
    own, own_args = _own(db, user)
    found = db.conn.execute(f"SELECT {_COLS} FROM cases c LEFT JOIN cases e ON e.id = c.et_case"
                            f" WHERE {cond} AND {own} ORDER BY c.updated_at DESC, c.id DESC LIMIT ?",
                            (*args, *own_args, limit))
    return [{**dict(r), "et_hit": False} for r in found]


def count_of(db, user, criteria: dict, builtin_counts: dict | None = None) -> int:
    base = criteria.get("base") or ALL
    if not (criteria.get("text") or "").strip() and builtin_counts is not None and base in builtin_counts:
        return builtin_counts[base]
    return len(rows(db, user, criteria, limit=5000))


# ---------------------------------------------------------------- saved lists (private to the user)
def _criteria(criteria: dict | None) -> dict:
    criteria = criteria or {}
    base = criteria.get("base") or ALL
    return {"base": base if base in BUILTINS else ALL, "text": (criteria.get("text") or "").strip()[:100]}


def _name(name: str) -> str:
    name = " ".join((name or "").split())
    if not name:
        raise WorklistError("Upišite naziv radne liste.")
    if len(name) > MAX_NAME:
        raise WorklistError(f"Naziv radne liste može imati najviše {MAX_NAME} znakova.")
    if name.casefold() in {ALL_LABEL.casefold(), *(label(k).casefold() for k in BUILTINS)}:
        raise WorklistError("Ugrađena radna lista već ima taj naziv.")
    return name


def _need_user(user) -> None:
    if user is None:
        raise WorklistError("Sačuvane radne liste ima samo prijavljeni korisnik.")
    if not uses(user):
        raise WorklistError("Radne liste imaju patolog, lekar na specijalizaciji i administrator.")


def saved(conn, user) -> list[dict]:
    if user is None:
        return []
    out = []
    for r in conn.execute("SELECT id, name, criteria, sort FROM user_worklists WHERE username = ?"
                          " ORDER BY sort, name", (user.username,)):
        try:
            crit = _criteria(json.loads(r["criteria"]))
        except (TypeError, ValueError):
            crit = _criteria(None)
        out.append({"id": r["id"], "name": r["name"], "criteria": crit})
    return out


def _same(conn, user, name: str, but: int | None = None) -> bool:
    return any(s["name"].casefold() == name.casefold() and s["id"] != but for s in saved(conn, user))


def save_list(conn, user, name: str, criteria: dict) -> int:
    _need_user(user)
    name = _name(name)
    mine = saved(conn, user)
    if _same(conn, user, name):
        raise WorklistError(f"Već imate radnu listu „{name}”.")
    if len(mine) >= MAX_LISTS:
        raise WorklistError(f"Može se sačuvati najviše {MAX_LISTS} radnih lista.")
    with conn:
        cur = conn.execute("INSERT INTO user_worklists (username, name, criteria, sort, created_at) VALUES (?,?,?,?,?)",
                           (user.username, name, json.dumps(_criteria(criteria), ensure_ascii=False),
                            max([s.get("sort", 0) for s in mine] + [len(mine)]) + 1, _now()))
    return cur.lastrowid


def _own_list(conn, user, list_id: int) -> dict:
    _need_user(user)
    for s in saved(conn, user):
        if s["id"] == list_id:
            return s
    raise WorklistError("Ta radna lista ne postoji (ili nije vaša).")


def rename_list(conn, user, list_id: int, name: str) -> None:
    _own_list(conn, user, list_id)
    name = _name(name)
    if _same(conn, user, name, but=list_id):
        raise WorklistError(f"Već imate radnu listu „{name}”.")
    with conn:
        conn.execute("UPDATE user_worklists SET name = ? WHERE id = ? AND username = ?", (name, list_id, user.username))


def delete_list(conn, user, list_id: int) -> None:
    _own_list(conn, user, list_id)
    with conn:
        conn.execute("DELETE FROM user_worklists WHERE id = ? AND username = ?", (list_id, user.username))


# ---------------------------------------------------------------- hold „Na čekanju”
def reasons(db) -> list[str]:
    """The Administrator's pick-list; „drugo” is always the last choice."""
    try:
        text = db.setting(REASONS_KEY)
    except storage.Errors:
        text = None
    items = [" ".join(t.split())[:MAX_REASON] for t in (text or "").splitlines()] if text else list(DEFAULT_REASONS)
    out = []
    for t in items:
        if t and t.casefold() not in {o.casefold() for o in out}:
            out.append(t)
    out = [t for t in out if t.casefold() != OTHER]
    return out + [OTHER]


def set_reasons(db, items, user=None) -> list[str]:
    if user is not None and not user.can("manage"):
        raise WorklistError("Razloge za „Na čekanju” podešava administrator.")
    if isinstance(items, str):
        items = items.splitlines()
    clean = [" ".join(str(t).split())[:MAX_REASON] for t in items]
    db.set_setting(REASONS_KEY, "\n".join(t for t in clean if t))
    return reasons(db)


def open_hold(conn, case_id: int | None) -> dict | None:
    if case_id is None:
        return None
    r = conn.execute("SELECT * FROM case_holds WHERE case_id = ? AND released_at IS NULL", (case_id,)).fetchone()
    return dict(r) if r else None


def open_holds(conn) -> dict[int, dict]:
    """{case_id: open hold} – few rows; the case list marks them."""
    return {r["case_id"]: dict(r) for r in conn.execute("SELECT * FROM case_holds WHERE released_at IS NULL")}


def history(conn, case_id: int) -> list[dict]:
    """Every hold of the case, newest first, with the names of who released it."""
    return [dict(r) for r in conn.execute(
        "SELECT h.*, COALESCE(h.released_name, (SELECT TRIM(COALESCE(u.title, '') || ' ' || u.full_name) FROM users u"
        " WHERE u.username = h.released_by)) AS released_display FROM case_holds h WHERE h.case_id = ?"
        " ORDER BY h.held_at DESC, h.id DESC", (case_id,))]


def _check_case(db, case_id, user) -> dict:
    from .auth import sees_case
    if not may_hold(user):
        raise WorklistError("Na čekanju stavljaju patolog, lekar na specijalizaciji i administrator.")
    if case_id is None:
        raise WorklistError("Prvo sačuvajte slučaj.")
    case = db.get(case_id)
    if not case:
        raise WorklistError("Slučaj više ne postoji.")
    if not sees_case(user, case):
        raise WorklistError("Ovaj slučaj je dodeljen drugom korisniku.")
    return case


def hold(db, case_id: int | None, reason: str, note: str = "", user=None) -> int:
    case = _check_case(db, case_id, user)
    if case["status"] == "final":
        raise WorklistError("Potpisan slučaj se ne stavlja na čekanje.")
    reason = " ".join((reason or "").split())
    note = (note or "").strip()
    if not reason:
        raise WorklistError("Izaberite razlog.")
    if len(reason) > MAX_REASON:
        raise WorklistError(f"Razlog može imati najviše {MAX_REASON} znakova.")
    if reason.casefold() == OTHER and not note:
        raise WorklistError("Za razlog „drugo” upišite kratku napomenu.")
    if len(note) > MAX_NOTE:
        raise WorklistError(f"Napomena može imati najviše {MAX_NOTE} znakova.")
    try:
        with db.conn:
            cur = db.conn.execute(
                "INSERT INTO case_holds (case_id, reason, note, held_by, held_name, held_at) VALUES (?,?,?,?,?,?)",
                (case_id, reason, note or None, user.username if user else None, user.display if user else None,
                 _now()))
    except storage.IntegrityErrors:
        raise WorklistError("Slučaj je već na čekanju.") from None
    return cur.lastrowid


def release(db, case_id: int | None, user=None, note: str = "") -> bool:
    """Releases the open hold; False when there was none (e.g. a colleague released it meanwhile)."""
    _check_case(db, case_id, user)
    with db.conn:
        cur = db.conn.execute(
            "UPDATE case_holds SET released_at = ?, released_by = ?, released_name = ?, release_note = ?"
            " WHERE case_id = ? AND released_at IS NULL",
            (_now(), user.username if user else None, user.display if user else None,
             (note or "").strip()[:MAX_NOTE] or None, case_id))
    return cur.rowcount > 0


def hold_text(h: dict | None) -> str:
    """„čeka IHC – napomena” for the badge and the list."""
    if not h:
        return ""
    return h["reason"] + (f" – {h['note']}" if h.get("note") else "")


def fmt_at(iso: str | None) -> str:
    try:
        return datetime.fromisoformat(iso).strftime("%d.%m.%Y. %H:%M")
    except (TypeError, ValueError):
        return iso or ""
