"""„Prijavi grešku…” – a bug report written inside the program (Bojan's list of 4 Dec 2026, number 1; coordinator's
design of the same day).

Every user, in every window, opens the report with Pomoć ▾ → „Prijavi grešku…” or Ctrl+Shift+G. The report holds
what happened (required), what the user was doing (optional) and, when the user leaves the tick on, a picture of the
BRPIS window taken the moment the report was opened. The program adds by itself: program version, workplace role
of the PC and the user's level, the user, the PC name, date and time (local time of the PC, Belgrade), the name of
the open window and the last lines of the program log. The program writes no patient name or admission number into
these fields; the picture may show patient data, so it stays in the department database like everything else:
nothing is sent by e-mail or to any cloud.

bug_reports       one row per report (no picture, so lists stay light)
bug_report_shots  the picture of a report, JPEG, as a BLOB – the pattern of scanner_orders.label: a picture the
                  program makes lives in the shared database, so an encrypted database keeps it encrypted and
                  nothing extra is written to the share

The Administrator (Podešavanja is not needed: Pomoć ▾ → „Prijave grešaka…”) sets the status nova / u radu /
rešeno / odbijeno and a note, and exports the chosen reports for the developer to a folder or a zip (text, and the
pictures only when he asks for them: by default without them, because they can show patient data). The reporting
user sees the status of his own reports and the Administrator's note.

The tables are made at every start with CREATE TABLE IF NOT EXISTS (no schema number of their own, as
communications.py); a trigger counts every change in the live-refresh area "bugs" (live.py), which keeps the
Administrator's count of new reports up to date on every PC. No Qt here: the windows are in sinoptik/ui/bugreport.py.
"""
from __future__ import annotations

import zipfile
from datetime import datetime
from pathlib import Path

from . import storage

NEW, IN_WORK, SOLVED, REJECTED = "nova", "u_radu", "reseno", "odbijeno"
STATUSES = {NEW: "Nova", IN_WORK: "U radu", SOLVED: "Rešeno", REJECTED: "Odbijeno"}

MENU_TEXT = "Prijavi grešku…"
SHORTCUT = "Ctrl+Shift+G"
MINE_TEXT = "Moje prijave grešaka…"
ADMIN_TEXT = "Prijave grešaka…"
HELP_BUTTON = "Pomoć"

MAX_WHAT = 4000
MAX_DOING = 4000
MAX_NOTE = 2000
MAX_WINDOW = 200
MAX_SHOT_BYTES = 4_000_000          # a picture larger than this is not kept (the dialog scales it far below)
LOG_LINES = 40                      # the last lines of the program log kept with a report
LOG_MAX_CHARS = 8000

SCHEMA = """
CREATE TABLE IF NOT EXISTS bug_reports (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  TEXT NOT NULL,              -- local time of the PC, ISO
    username    TEXT,
    user_name   TEXT,                       -- the name as it was when the report was written
    level       TEXT,                       -- the account level as shown („Patolog”)
    workplace   TEXT,                       -- the workplace role of the PC as shown, or empty
    host        TEXT,
    version     TEXT,
    window      TEXT,                       -- the window open when the report was started
    what        TEXT NOT NULL,              -- what happened
    doing       TEXT,                       -- what the user was doing
    log_tail    TEXT,                       -- the last lines of the program log
    has_shot    INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'nova',
    admin_note  TEXT,
    status_by   TEXT,
    status_at   TEXT
);
CREATE INDEX IF NOT EXISTS idx_bug_reports_status ON bug_reports(status, created_at);
CREATE INDEX IF NOT EXISTS idx_bug_reports_user ON bug_reports(username, created_at);
CREATE TABLE IF NOT EXISTS bug_report_shots (
    report_id   INTEGER PRIMARY KEY,
    image       BLOB NOT NULL,
    fmt         TEXT NOT NULL DEFAULT 'jpg'
);
"""
_COLUMNS = ("id, created_at, username, user_name, level, workplace, host, version, window, what, doing, log_tail,"
            " has_shot, status, admin_note, status_by, status_at")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def create(conn) -> None:
    """The two tables (CaseDB.upgrade, at every start, before live.create)."""
    conn.executescript(SCHEMA)


def when_text(iso: str | None) -> str:
    """'2026-12-04T18:20:05' -> '04.12.2026. 18:20'."""
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}. {iso[11:16]}" if iso and len(iso) >= 16 else (iso or "")


def is_admin(user) -> bool:
    """Who manages the reports: the Administrator (no users at all – tests, single use – counts as him)."""
    return user is None or user.can("manage")


def _need_admin(user) -> None:
    if not is_admin(user):
        from .auth import AuthError
        raise AuthError("Prijave grešaka vodi administrator.")


def _text(value, limit: int) -> str:
    return str(value or "").replace("\r\n", "\n").strip()[:limit]


# ---------------------------------------------------------------- the program log
def log_path() -> Path:
    """C:\\ProgramData\\Sinoptik\\sinoptik.log – where the program writes its errors (main._log)."""
    return storage.machine_dir() / "sinoptik.log"


def log_tail(path: Path | None = None, lines: int = LOG_LINES) -> str:
    """The last lines of the program log ('' when there is none). Reads only the end of a large file."""
    p = Path(path) if path is not None else log_path()
    try:
        size = p.stat().st_size
        with p.open("rb") as fh:
            fh.seek(max(0, size - 64_000))
            data = fh.read()
    except OSError:
        return ""
    text = data.decode("utf-8", errors="replace").replace("\r\n", "\n")
    tail = "\n".join(text.rstrip("\n").split("\n")[-lines:]) if text.strip() else ""
    return tail[-LOG_MAX_CHARS:]


# ---------------------------------------------------------------- writing a report
def context(user=None, window: str = "") -> dict:
    """What the program adds by itself (the dialog shows it before sending)."""
    from . import __version__, workplace
    return {
        "version": __version__,
        "username": user.username if user else None,
        "user_name": user.display if user else "",
        "level": user.role_label if user else "",
        "workplace": workplace.current_label() if workplace.current_role() else "",
        "host": storage.hostname(),
        "window": _text(window, MAX_WINDOW),
    }


def add(conn, *, what: str, doing: str = "", user=None, window: str = "", shot: bytes | None = None,
        log: str | None = None, ctx: dict | None = None) -> int:
    """Writes one report (and its picture); returns its id. Raises ValueError for what the dialog must ask again."""
    what = _text(what, MAX_WHAT)
    if not what:
        raise ValueError("Opišite šta se dogodilo.")
    doing = _text(doing, MAX_DOING)
    if shot is not None and (not shot or len(shot) > MAX_SHOT_BYTES):
        shot = None
    c = dict(context(user, window))
    c.update(ctx or {})
    log = log_tail() if log is None else str(log)[-LOG_MAX_CHARS:]
    with conn:
        cur = conn.execute(
            "INSERT INTO bug_reports (created_at, username, user_name, level, workplace, host, version, window,"
            " what, doing, log_tail, has_shot, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (_now(), c.get("username"), c.get("user_name") or None, c.get("level") or None,
             c.get("workplace") or None, c.get("host"), c.get("version"), _text(c.get("window"), MAX_WINDOW) or None,
             what, doing or None, log or None, int(shot is not None), NEW))
        rid = cur.lastrowid
        if shot is not None:
            conn.execute("INSERT INTO bug_report_shots (report_id, image, fmt) VALUES (?,?,?)",
                         (rid, shot, "jpg"))
    return rid


# ---------------------------------------------------------------- reading
def reports(conn, status: str | None = None, username: str | None = None) -> list[dict]:
    """Reports, the newest first, without pictures; status / username narrow the list."""
    sql, args = f"SELECT {_COLUMNS} FROM bug_reports", []
    where = []
    if status:
        where.append("status=?")
        args.append(status)
    if username is not None:
        where.append("username=?")
        args.append(username)
    if where:
        sql += " WHERE " + " AND ".join(where)
    return [dict(r) for r in conn.execute(sql + " ORDER BY created_at DESC, id DESC", args)]


def mine(conn, user) -> list[dict]:
    """The reports a user wrote (none without a user)."""
    if user is None:
        return []
    return reports(conn, username=user.username)


def get(conn, report_id: int) -> dict | None:
    r = conn.execute(f"SELECT {_COLUMNS} FROM bug_reports WHERE id=?", (report_id,)).fetchone()
    return dict(r) if r else None


def shot(conn, report_id: int) -> bytes | None:
    r = conn.execute("SELECT image FROM bug_report_shots WHERE report_id=?", (report_id,)).fetchone()
    return bytes(r[0]) if r and r[0] is not None else None


def new_count(conn) -> int:
    """The Administrator's badge: reports nobody has looked at yet."""
    return conn.execute("SELECT COUNT(*) FROM bug_reports WHERE status=?", (NEW,)).fetchone()[0]


# ---------------------------------------------------------------- the Administrator
def set_status(conn, report_id: int, status: str, note: str | None = None, user=None) -> bool:
    """Status and (when given) the note of one report; True when something changed."""
    _need_admin(user)
    if status not in STATUSES:
        raise ValueError("Nepoznat status prijave.")
    rec = get(conn, report_id)
    if rec is None:
        raise ValueError("Prijava ne postoji.")
    note = rec.get("admin_note") if note is None else (_text(note, MAX_NOTE) or None)
    if rec["status"] == status and (rec.get("admin_note") or None) == note:
        return False
    with conn:
        conn.execute("UPDATE bug_reports SET status=?, admin_note=?, status_by=?, status_at=? WHERE id=?",
                     (status, note, user.username if user else None, _now(), report_id))
    return True


def describe(rec: dict) -> str:
    """One report as readable text (the export, the detail pane)."""
    lines = [
        f"Prijava greške br. {rec['id']}",
        f"Status: {STATUSES.get(rec.get('status'), rec.get('status') or '')}",
        f"Datum i vreme: {when_text(rec.get('created_at'))}",
        f"Korisnik: {rec.get('user_name') or rec.get('username') or '—'}"
        + (f" ({rec['level']})" if rec.get("level") else ""),
        f"Radno mesto računara: {rec.get('workplace') or '—'}",
        f"Računar: {rec.get('host') or '—'}",
        f"Verzija programa: {rec.get('version') or '—'}",
        f"Otvoren prozor: {rec.get('window') or '—'}",
        f"Slika ekrana: {'da' if rec.get('has_shot') else 'ne'}",
        "",
        "Šta se dogodilo:",
        rec.get("what") or "",
        "",
        "Šta je korisnik radio:",
        rec.get("doing") or "—",
    ]
    if rec.get("admin_note") or rec.get("status_at"):
        lines += ["", "Napomena administratora:", rec.get("admin_note") or "—"]
        if rec.get("status_at"):
            lines.append(f"(status promenjen {when_text(rec['status_at'])})")
    lines += ["", "Poslednji redovi dnevnika programa:", rec.get("log_tail") or "—", ""]
    return "\n".join(lines)


SHOTS_WARNING = ("Slike ekrana mogu da sadrže podatke o pacijentima (PH broj, ID pacijenta, tekst izveštaja). "
                 "Izvezite ih samo ako ostaju u bolničkoj mreži; ne šaljite ih elektronskom poštom ni u oblak.")


def export(conn, report_ids: list[int], target: Path, with_shots: bool = False, user=None) -> Path:
    """The chosen reports for the developer: a .zip file (target ends with .zip) or a folder. One text file per
    report, a short overview and – only with with_shots – the pictures. Returns the path written."""
    _need_admin(user)
    recs = [r for r in (get(conn, i) for i in report_ids) if r is not None]
    if not recs:
        raise ValueError("Izaberite bar jednu prijavu.")
    files: list[tuple[str, bytes]] = []
    overview = [f"BRPIS – prijave grešaka ({len(recs)}), izvezeno {when_text(_now())}",
                "Slike ekrana: " + ("priložene" if with_shots else "nisu priložene"), ""]
    for r in sorted(recs, key=lambda x: x["id"]):
        name = f"prijava-{r['id']:04d}"
        files.append((f"{name}.txt", describe(r).encode("utf-8")))
        first = (r.get("what") or "").split("\n", 1)[0][:100]
        overview.append(f"{r['id']:>5}  {when_text(r.get('created_at'))}  "
                        f"{STATUSES.get(r.get('status'), r.get('status')):<9} {r.get('version') or '':<8} {first}")
        if with_shots and r.get("has_shot"):
            img = shot(conn, r["id"])
            if img:
                files.append((f"{name}.jpg", img))
    files.insert(0, ("pregled.txt", ("\n".join(overview) + "\n").encode("utf-8")))
    target = Path(target)
    if target.suffix.lower() == ".zip":
        target.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
            for fname, data in files:
                z.writestr(fname, data)
    else:
        target.mkdir(parents=True, exist_ok=True)
        for fname, data in files:
            (target / fname).write_bytes(data)
    return target
