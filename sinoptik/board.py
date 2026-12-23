"""„Oglasna tabla” – department notices with read receipts (L14, coordinator's design of 4 Dec 2026).

A notice has a title, a text, its author, the time, an audience, an optional „važi do” date and the flag „obavezno
pročitati”. The audience is everyone, or chosen account levels (auth.ROLES) and/or chosen workplaces
(workplace.ROLES): a user is in it when his level is chosen or the PC he signed in on has a chosen workplace role.

Who writes: the permission „board_post” (auth.py; the Administrator). Everyone in the audience reads. Opening a
notice changes nothing; „Pročitao/la sam” stores the user and the time (`board_reads`, one row per user). The author
and the Administrator see per notice who read and who did not (readers), with Excel export (to_xlsx).

Notices are append-only: the text of a notice is never changed. The author (or the Administrator) withdraws a notice
(it stays in the archive, marked withdrawn, with the reason) or posts a corrected one, which withdraws the old one
(`replaces`). A withdrawn or expired notice is never counted as unread and never asks to be read.

No patient data: the editor says that names and admission numbers are not written (PH number only); the text is not
parsed. Nothing here ever blocks work or sign-out.

The tables are made at every start with CREATE TABLE IF NOT EXISTS (no schema number of their own, as
communications.py); live.py counts their changes in the area „board”, so the counters update on the other PCs.
No Qt here: the windows are in sinoptik/ui/board.py.
"""
from __future__ import annotations

from datetime import date, datetime

from . import storage
from . import xlsx_out

PERM = "board_post"
TITLE = "Oglasna tabla"
MENU_TEXT = "Oglasna tabla…"
READ_BUTTON = "Pročitao/la sam"
MUST_READ_LABEL = "Obavezno pročitati"
PRIVACY_HINT = ("Ne upisujte ime i prezime pacijenta ni broj istorije bolesti – samo PH broj slučaja, "
                "ako je potreban.")
REPLACED_REASON = "Zamenjeno ispravljenim obaveštenjem"
MAX_TITLE = 120
MAX_BODY = 8000
MAX_REASON = 300

SCHEMA = """
CREATE TABLE IF NOT EXISTS board_notices (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    title           TEXT NOT NULL,
    body            TEXT NOT NULL,
    author          TEXT,                    -- username
    author_name     TEXT,                    -- the name as it was when the notice was posted
    created_at      TEXT NOT NULL,           -- local time, ISO
    valid_until     TEXT,                    -- date (ISO) through which it is shown as current; NULL: no end
    must_read       INTEGER NOT NULL DEFAULT 0,
    audience_levels TEXT NOT NULL DEFAULT '',   -- auth.ROLES keys, comma separated; both empty: everyone
    audience_places TEXT NOT NULL DEFAULT '',   -- workplace.ROLES keys, comma separated
    replaces        INTEGER,                 -- the notice this one corrects (that one is withdrawn)
    withdrawn_at    TEXT,
    withdrawn_by    TEXT,
    withdrawn_reason TEXT,
    host            TEXT
);
CREATE INDEX IF NOT EXISTS idx_board_created ON board_notices(created_at);
CREATE TABLE IF NOT EXISTS board_reads (
    notice_id  INTEGER NOT NULL,
    username   TEXT NOT NULL,
    user_name  TEXT,
    read_at    TEXT NOT NULL,
    host       TEXT,
    PRIMARY KEY (notice_id, username)
);
"""


def create(conn) -> None:
    """The two tables (CaseDB.upgrade, at every start, before live.create)."""
    conn.executescript(SCHEMA)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _today() -> str:
    return date.today().isoformat()


def when_text(iso: str | None) -> str:
    """'2026-12-04T14:20:00' -> '04.12.2026. 14:20'; a date alone -> '04.12.2026.'."""
    if not iso:
        return ""
    if len(iso) >= 16:
        return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}. {iso[11:16]}"
    if len(iso) == 10:
        return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}."
    return iso


def _keys(text: str | None) -> list[str]:
    return [k for k in (text or "").split(",") if k]


def _join(keys, allowed: dict) -> str:
    out = []
    for k in keys or ():
        if k not in allowed:
            raise ValueError(f"Nepoznat izbor publike: {k}")
        if k not in out:
            out.append(k)
    return ",".join(out)


def may_post(user) -> bool:
    """No users at all (tests, single-user use): allowed, as every other action."""
    return user is None or user.can(PERM)


def _is_admin(user) -> bool:
    return user is not None and user.can("manage")


def may_manage(user, notice: dict) -> bool:
    """Withdraw, correct, see who read: the author (while he may post) and the Administrator."""
    if user is None or _is_admin(user):
        return True
    return user.can(PERM) and notice.get("author") == user.username


# ---------------------------------------------------------------- audience
def audience_text(notice: dict) -> str:
    from . import auth, workplace
    levels = [auth.ROLES.get(k, k) for k in _keys(notice.get("audience_levels"))]
    places = [workplace.ROLES.get(k, k).split(" (")[0] for k in _keys(notice.get("audience_places"))]
    if not levels and not places:
        return "Svi"
    parts = []
    if levels:
        parts.append("nivoi: " + ", ".join(levels))
    if places:
        parts.append("radna mesta: " + ", ".join(places))
    return "; ".join(parts)


def in_audience(notice: dict, user, place: str | None = ...) -> bool:
    """Whether the notice is meant for the user signed in on a PC of the workplace role `place` (default: this PC).
    No users at all: yes."""
    if user is None:
        return True
    levels, places = _keys(notice.get("audience_levels")), _keys(notice.get("audience_places"))
    if not levels and not places:
        return True
    if user.role in levels:
        return True
    if places:
        if place is ...:
            from . import workplace
            place = workplace.current_role()
        return place in places
    return False


def visible(notice: dict, user, place: str | None = ...) -> bool:
    """In the archive: the audience, the author, and whoever may post (they look after the board)."""
    return user is None or may_post(user) or notice.get("author") == user.username or in_audience(notice, user, place)


def is_current(notice: dict, today: str | None = None) -> bool:
    """Not withdrawn and not past its „važi do” date."""
    if notice.get("withdrawn_at"):
        return False
    until = notice.get("valid_until")
    return not until or until >= (today or _today())


def state_text(notice: dict, today: str | None = None) -> str:
    if notice.get("withdrawn_at"):
        return "povučeno"
    if not is_current(notice, today):
        return "isteklo"
    return "važeće"


# ---------------------------------------------------------------- notices
def _clean_title(text) -> str:
    return " ".join(str(text or "").split())[:MAX_TITLE]


def post(conn, *, title: str, body: str, user=None, must_read: bool = False, valid_until: str | None = None,
         levels=(), places=(), replaces: int | None = None, host: str | None = None) -> int:
    """Writes one notice; returns its id. A correction (replaces) withdraws the old notice in the same transaction.
    Raises PermissionError / ValueError with a message for the user."""
    from . import auth, workplace
    if not may_post(user):
        raise PermissionError("Obaveštenja na oglasnoj tabli piše administrator.")
    title = _clean_title(title)
    body = str(body or "").strip()
    if not title:
        raise ValueError("Upišite naslov obaveštenja.")
    if not body:
        raise ValueError("Upišite tekst obaveštenja.")
    if len(body) > MAX_BODY:
        raise ValueError(f"Tekst je predug (najviše {MAX_BODY} znakova).")
    if valid_until:
        try:
            valid_until = date.fromisoformat(valid_until[:10]).isoformat()
        except ValueError:
            raise ValueError("Datum „važi do” nije ispravan.") from None
        if valid_until < _today():
            raise ValueError("Datum „važi do” ne može biti u prošlosti.")
    lv = _join(levels, auth.ROLES)
    pl = _join(places, workplace.ROLES)
    now = _now()
    with conn:
        if replaces is not None:
            old = get(conn, replaces)
            if old is None:
                raise ValueError("Obaveštenje koje se ispravlja ne postoji.")
            if not may_manage(user, old):
                raise PermissionError("Obaveštenje ispravlja njegov autor ili administrator.")
            if old.get("withdrawn_at"):
                raise ValueError("Ovo obaveštenje je već povučeno – napišite novo.")
        cur = conn.execute(
            "INSERT INTO board_notices (title, body, author, author_name, created_at, valid_until, must_read,"
            " audience_levels, audience_places, replaces, host) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (title, body, user.username if user else None, user.display if user else None, now, valid_until or None,
             int(bool(must_read)), lv, pl, replaces, host if host is not None else storage.hostname()))
        if replaces is not None:
            conn.execute("UPDATE board_notices SET withdrawn_at=?, withdrawn_by=?, withdrawn_reason=? WHERE id=?"
                         " AND withdrawn_at IS NULL",
                         (now, user.username if user else None, f"{REPLACED_REASON} (br. {cur.lastrowid})",
                          replaces))
    return cur.lastrowid


def withdraw(conn, notice_id: int, user=None, reason: str = "") -> None:
    """Marks the notice withdrawn (once); it stays in the archive."""
    n = get(conn, notice_id)
    if n is None:
        raise ValueError("Obaveštenje ne postoji.")
    if not may_manage(user, n):
        raise PermissionError("Obaveštenje povlači njegov autor ili administrator.")
    if n.get("withdrawn_at"):
        raise ValueError("Obaveštenje je već povučeno.")
    reason = " ".join(str(reason or "").split())[:MAX_REASON]
    if not reason:
        raise ValueError("Upišite razlog povlačenja.")
    with conn:
        conn.execute("UPDATE board_notices SET withdrawn_at=?, withdrawn_by=?, withdrawn_reason=? WHERE id=?"
                     " AND withdrawn_at IS NULL", (_now(), user.username if user else None, reason, notice_id))


def get(conn, notice_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM board_notices WHERE id=?", (notice_id,)).fetchone()
    return dict(r) if r else None


def notices(conn, user=None, *, place: str | None = ..., text: str = "", unread_only: bool = False,
            must_read_only: bool = False, mine_only: bool = False, today: str | None = None) -> list[dict]:
    """The archive as the user sees it, newest first; each row also has „read_at” (the user's own receipt, or None)
    and „unread” (current, in his audience and not read)."""
    rows = [dict(r) for r in conn.execute("SELECT * FROM board_notices ORDER BY created_at DESC, id DESC")]
    mine = {}
    if user is not None:
        mine = {r[0]: r[1] for r in conn.execute("SELECT notice_id, read_at FROM board_reads WHERE username=?",
                                                 (user.username,))}
    words = [w.casefold() for w in str(text or "").split()]
    out = []
    for n in rows:
        if not visible(n, user, place):
            continue
        n["read_at"] = mine.get(n["id"])
        n["unread"] = (user is not None and n["read_at"] is None and is_current(n, today)
                       and in_audience(n, user, place))
        if unread_only and not n["unread"]:
            continue
        if must_read_only and not n["must_read"]:
            continue
        if mine_only and (user is None or n.get("author") != user.username):
            continue
        if words:
            hay = f"{n['title']} {n['body']} {n.get('author_name') or ''}".casefold()
            if not all(w in hay for w in words):
                continue
        out.append(n)
    return out


def unread(conn, user, place: str | None = ..., today: str | None = None) -> list[dict]:
    return notices(conn, user, place=place, unread_only=True, today=today)


def unread_count(conn, user, place: str | None = ..., today: str | None = None) -> tuple[int, int]:
    """(unread, of which must-read)."""
    rows = unread(conn, user, place, today)
    return len(rows), sum(1 for n in rows if n["must_read"])


def must_read_unread(conn, user, place: str | None = ..., today: str | None = None) -> list[dict]:
    """What the box after the sign-in lists."""
    return [n for n in unread(conn, user, place, today) if n["must_read"]]


def mark_read(conn, notice_id: int, user, host: str | None = None) -> bool:
    """„Pročitao/la sam”: stores the user and the time once; False if it was stored before."""
    if user is None:
        return False
    n = get(conn, notice_id)
    if n is None:
        raise ValueError("Obaveštenje ne postoji.")
    if n.get("withdrawn_at"):
        raise ValueError("Obaveštenje je povučeno.")
    with conn:
        cur = conn.execute("INSERT OR IGNORE INTO board_reads (notice_id, username, user_name, read_at, host)"
                           " VALUES (?,?,?,?,?)", (notice_id, user.username, user.display, _now(),
                                                   host if host is not None else storage.hostname()))
    return cur.rowcount > 0


def read_at(conn, notice_id: int, username: str) -> str | None:
    r = conn.execute("SELECT read_at FROM board_reads WHERE notice_id=? AND username=?",
                     (notice_id, username)).fetchone()
    return r[0] if r else None


# ---------------------------------------------------------------- who read
def _expected(users, notice: dict) -> list:
    """The active users the notice is meant for. A workplace in the audience: the levels that work there
    (workplace._WORKS_HERE); everyone: every active user."""
    from . import workplace
    levels = set(_keys(notice.get("audience_levels")))
    places = _keys(notice.get("audience_places"))
    for p in places:
        levels |= set(workplace._WORKS_HERE.get(p, ()))
    everyone = not _keys(notice.get("audience_levels")) and not places
    return [u for u in users if u.active and (everyone or u.role in levels)]


def readers(conn, notice_id: int, user=None, users=None) -> list[dict]:
    """Who read and who did not: one row per user (expected users, and anyone else who read it), read first in the
    order of reading, then the rest by name. Only for the author and the Administrator."""
    n = get(conn, notice_id)
    if n is None:
        raise ValueError("Obaveštenje ne postoji.")
    if not may_manage(user, n):
        raise PermissionError("Ko je pročitao vidi autor obaveštenja ili administrator.")
    if users is None:
        from .auth import Users
        users = Users(conn).all()
    by_name = {u.username.casefold(): u for u in users}
    got = {r["username"].casefold(): dict(r) for r in conn.execute(
        "SELECT username, user_name, read_at FROM board_reads WHERE notice_id=? ORDER BY read_at", (notice_id,))}
    out = []
    for key, r in got.items():
        u = by_name.get(key)
        out.append({"username": r["username"], "name": u.display if u else (r["user_name"] or r["username"]),
                    "level": u.level_label if u else "", "read_at": r["read_at"]})
    rest = [u for u in _expected(users, n) if u.username.casefold() not in got]
    for u in sorted(rest, key=lambda u: u.full_name.casefold()):
        out.append({"username": u.username, "name": u.display, "level": u.level_label, "read_at": None})
    return out


HEADER = ["Ime i prezime", "Nivo naloga", "Pročitao/la", "Vreme"]


def reader_rows(rows: list[dict]) -> list[list[str]]:
    return [[r["name"], r["level"], "Da" if r["read_at"] else "Ne", when_text(r["read_at"])] for r in rows]


def to_xlsx(path, notice: dict, rows: list[dict]) -> None:
    """Who read the notice, and on a second sheet the notice itself."""
    from openpyxl import load_workbook
    from .search_export import to_xlsx as write
    write(path, HEADER, reader_rows(rows), title="Pročitali")
    wb = load_workbook(path)
    ws = wb.create_sheet("Obaveštenje")
    for k, v in (("Naslov", notice["title"]), ("Autor", notice.get("author_name") or notice.get("author") or ""),
                 ("Objavljeno", when_text(notice["created_at"])), ("Publika", audience_text(notice)),
                 ("Važi do", when_text(notice.get("valid_until")) or "bez roka"),
                 (MUST_READ_LABEL, "Da" if notice["must_read"] else "Ne"), ("Stanje", state_text(notice)),
                 ("Pročitalo", sum(1 for r in rows if r["read_at"])), ("Nije pročitalo",
                                                                      sum(1 for r in rows if not r["read_at"])),
                 ("Tekst", notice["body"])):
        xlsx_out.append(ws, [k, v])
    ws.column_dimensions["A"].width = 20
    ws.column_dimensions["B"].width = 80
    xlsx_out.save(wb, path)
