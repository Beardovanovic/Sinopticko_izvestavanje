"""„Saopšteno” – a record of who was told a result, when, how and by whom (1a, coordinator's design of 2 Dec 2026).

The department phones or tells in person an urgent result, a significant unexpected finding or the result of an ex
tempore analysis; until now nothing in BRPIS recorded it. Each such telling is one row of `case_communications`:

    kind        hitan | neocekivan | ex_tempore | drugo        (KINDS)
    told_by     the user who told it (username; told_by_name keeps the name as it was then)
    told_to     to whom, free text – a ward, a doctor; the window offers the names used before (told_to_choices)
    channel     telefon | licno | drugo                        (CHANNELS)
    told_at     date and time of the telling (now by default, the user may correct it)
    read_back   the listener repeated the finding („ponovio/la nalaz”)
    reached     0 = an attempt only: the person was not reached („nije dobijen”), told_at is the time of the attempt
    note        a short note of what was said

A record lives outside the case's answers, like an addendum, so it may be added before or after signing and a
signed case is never re-signed or reopened for it. Records are kept as written: there is no edit and no delete, and
every record also writes a row of the case's audit log. Adding one never changes cases.rev, so a colleague editing
the draft gets no conflict.

The case flag „Hitan ili neočekivan nalaz” (`case_comm_flags`, one row per flagged case, ticked by whoever writes
the report) is separate from the red Hitno of orders. When a flagged case is signed and has no record of a reached
person, the sign-out shows a reminder (needs_reminder); it reminds, never blocks.

The released report (preview and copied text) ends with one line „Nalaz saopšten: <kome>, <datum i vreme>, <način>”
for the reached records of the kinds REPORT_KINDS (report_line); the Administrator can switch the line off. The line
is never part of the stored signed text, because a record may come after the signature.

The tables are made at every start with CREATE TABLE IF NOT EXISTS (no schema number of their own, as external.py).
No Qt here: the windows are in sinoptik/ui/communications.py.
"""
from __future__ import annotations

from datetime import datetime

from . import audit_store, storage

KINDS = {"hitan": "Hitan nalaz", "neocekivan": "Značajan neočekivan nalaz", "ex_tempore": "Ex tempore rezultat",
         "drugo": "Drugo"}
CHANNELS = {"telefon": "Telefon", "licno": "Lično", "drugo": "Drugo"}
REPORT_KINDS = ("hitan", "neocekivan", "ex_tempore")     # the kinds the report line names
ET_KIND = "ex_tempore"

FLAG_LABEL = "Hitan ili neočekivan nalaz"
FLAG_TIP = ("Nalaz koji treba odmah saopštiti lekaru (spisak odeljenja je ispod). Pri finalizaciji BRPIS podseća "
            "ako saopštenje nije upisano; ne sprečava potpis. Nije isto što i crvena oznaka Hitno na narudžbenicama.")
BUTTON = "Saopšteno…"
BUTTON_TIP = "Upiši kome je, kada i kako saopšten nalaz (može i posle potpisa, izveštaj se ne otvara)"
TAB = "Saopšteno"
LINE_PREFIX = "Nalaz saopšten: "
ATTEMPT_TEXT = "nije dobijen"

REPORT_LINE_KEY = "comm_report_line"        # settings: "0" switches the report line off (on by default)
URGENT_LIST_KEY = "comm_urgent_list"        # settings: the department's list of urgent and unexpected diagnoses
DEFAULT_URGENT_LIST = "\n".join((
    "Neočekivani malignitet (npr. u materijalu uzetom kao benigan)",
    "Mikroorganizmi kod imunokompromitovanog pacijenta (npr. gljivice, CMV, Pneumocystis)",
    "Akutno odbacivanje transplantata",
    "Vaskulitis",
    "Neslaganje ex tempore i definitivne dijagnoze",
))
MAX_TOLD_TO = 120
MAX_NOTE = 500

SCHEMA = """
CREATE TABLE IF NOT EXISTS case_communications (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id      INTEGER NOT NULL,
    kind         TEXT NOT NULL,                 -- hitan | neocekivan | ex_tempore | drugo
    told_by      TEXT,                          -- username
    told_by_name TEXT,                          -- the name as it was when the record was written
    told_to      TEXT NOT NULL,
    channel      TEXT NOT NULL,                 -- telefon | licno | drugo
    told_at      TEXT NOT NULL,                 -- local time, ISO
    read_back    INTEGER NOT NULL DEFAULT 0,
    reached      INTEGER NOT NULL DEFAULT 1,    -- 0: an attempt, the person was not reached
    note         TEXT,
    created_at   TEXT NOT NULL,
    host         TEXT
);
CREATE INDEX IF NOT EXISTS idx_comm_case ON case_communications(case_id);
CREATE INDEX IF NOT EXISTS idx_comm_at ON case_communications(told_at);
CREATE TABLE IF NOT EXISTS case_comm_flags (
    case_id INTEGER PRIMARY KEY,
    set_by  TEXT,
    set_at  TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def create(conn) -> None:
    """The two tables (CaseDB.upgrade, at every start, before live.create)."""
    conn.executescript(SCHEMA)


def when_text(iso: str | None) -> str:
    """'2026-12-03T14:20:00' -> '03.12.2026. 14:20'."""
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}. {iso[11:16]}" if iso and len(iso) >= 16 else (iso or "")


def _clean(text, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def _audit(conn, case_id: int, action: str, text: str, user) -> None:
    conn.execute("INSERT INTO audit (case_id, at, action, snapshot, user) VALUES (?,?,?,?,?)",
                 (case_id, _now(), action, audit_store.pack(text), user.username if user else None))


# ---------------------------------------------------------------- records
def add(conn, case_id: int, *, kind: str, told_to: str, channel: str, user=None, told_at: str | None = None,
        read_back: bool = False, reached: bool = True, note: str = "", host: str | None = None) -> int:
    """Writes one record and its audit row; returns its id. Raises ValueError for what the window must ask again,
    auth.AuthError for a user who does not write reports (C24: the store checks it as the window does)."""
    from .auth import require
    require(user, "edit", what="upis saopštenja nalaza")
    if kind not in KINDS:
        raise ValueError("Izaberite vrstu nalaza.")
    if channel not in CHANNELS:
        raise ValueError("Izaberite način saopštavanja.")
    told_to = _clean(told_to, MAX_TOLD_TO)
    if not told_to:
        raise ValueError("Upišite kome je nalaz saopšten (odeljenje ili ime lekara).")
    told_at = told_at or _now()
    try:
        datetime.fromisoformat(told_at)
    except ValueError:
        raise ValueError("Datum i vreme nisu ispravni.") from None
    if told_at[:16] > _now()[:16]:
        raise ValueError("Datum i vreme saopštenja ne mogu biti u budućnosti.")
    note = str(note or "").strip()[:MAX_NOTE]
    with conn:
        if conn.execute("SELECT 1 FROM cases WHERE id=?", (case_id,)).fetchone() is None:
            raise ValueError("Slučaj ne postoji (sačuvajte ga pre upisa saopštenja).")
        cur = conn.execute(
            "INSERT INTO case_communications (case_id, kind, told_by, told_by_name, told_to, channel, told_at,"
            " read_back, reached, note, created_at, host) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (case_id, kind, user.username if user else None, user.display if user else None, told_to, channel,
             told_at, int(bool(read_back)), int(bool(reached)), note or None, _now(),
             host if host is not None else storage.hostname()))
        rec = {"kind": kind, "told_to": told_to, "channel": channel, "told_at": told_at, "reached": reached,
               "read_back": read_back, "note": note}
        _audit(conn, case_id, "saopšteno" if reached else "saopštenje – nije dobijen", describe(rec), user)
    return cur.lastrowid


def records(conn, case_id: int | None) -> list[dict]:
    """The records of a case, in the order they happened."""
    if case_id is None:
        return []
    return [dict(r) for r in conn.execute(
        "SELECT * FROM case_communications WHERE case_id=? ORDER BY told_at, id", (case_id,))]


def count(conn, case_id: int | None) -> int:
    if case_id is None:
        return 0
    return conn.execute("SELECT COUNT(*) FROM case_communications WHERE case_id=?", (case_id,)).fetchone()[0]


def describe(rec: dict) -> str:
    """One record as one line of the case's list and the audit log."""
    who = rec.get("told_by_name") or rec.get("told_by") or ""
    parts = [when_text(rec.get("told_at")), KINDS.get(rec.get("kind"), rec.get("kind") or "")]
    if rec.get("reached", 1):
        parts.append(f"{rec.get('told_to')} ({CHANNELS.get(rec.get('channel'), rec.get('channel'))})")
        if rec.get("read_back"):
            parts.append("ponovio/la nalaz")
    else:
        parts.append(f"{rec.get('told_to')} – {ATTEMPT_TEXT} ({CHANNELS.get(rec.get('channel'), rec.get('channel'))})")
    if who:
        parts.append(f"saopštio/la {who}")
    line = " · ".join(p for p in parts if p)
    note = (rec.get("note") or "").strip()
    return f"{line}\n    {note}" if note else line


def told_to_choices(conn, limit: int = 200) -> list[str]:
    """The names written before, the most used first (the pick list grows from use)."""
    return [r[0] for r in conn.execute(
        "SELECT told_to FROM case_communications GROUP BY told_to ORDER BY COUNT(*) DESC, MAX(told_at) DESC LIMIT ?",
        (limit,))]


# ---------------------------------------------------------------- the case flag
def flagged(conn, case_id: int | None) -> bool:
    if case_id is None:
        return False
    return conn.execute("SELECT 1 FROM case_comm_flags WHERE case_id=?", (case_id,)).fetchone() is not None


def set_flag(conn, case_id: int, on: bool, user=None) -> bool:
    """Ticks or unticks „Hitan ili neočekivan nalaz” on a saved case; True when something changed."""
    with conn:
        if conn.execute("SELECT 1 FROM cases WHERE id=?", (case_id,)).fetchone() is None:
            raise ValueError("Slučaj ne postoji (sačuvajte ga pre označavanja).")
        if on == flagged(conn, case_id):
            return False
        if on:
            conn.execute("INSERT INTO case_comm_flags (case_id, set_by, set_at) VALUES (?,?,?)",
                         (case_id, user.username if user else None, _now()))
        else:
            conn.execute("DELETE FROM case_comm_flags WHERE case_id=?", (case_id,))
        _audit(conn, case_id, "hitan/neočekivan nalaz: " + ("označeno" if on else "skinuto"), FLAG_LABEL, user)
    return True


def needs_reminder(conn, case_id: int | None) -> bool:
    """The flag is ticked and nobody was reached yet (an attempt alone does not count)."""
    if not flagged(conn, case_id):
        return False
    return conn.execute("SELECT 1 FROM case_communications WHERE case_id=? AND reached=1",
                        (case_id,)).fetchone() is None


# ---------------------------------------------------------------- the report line
def _setting(conn, key: str) -> str | None:
    try:
        r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    except storage.Errors:
        return None
    return r[0] if r else None


def report_line_on(conn) -> bool:
    return (_setting(conn, REPORT_LINE_KEY) or "1") != "0"


def urgent_list(conn) -> str:
    """The department's list of urgent and unexpected diagnoses (help next to the flag)."""
    value = _setting(conn, URGENT_LIST_KEY)
    return DEFAULT_URGENT_LIST if value is None else value


def report_line(recs: list[dict]) -> str:
    """„Nalaz saopšten: …” for the reached records of the kinds REPORT_KINDS, joined in one line; "" if none."""
    parts = [f"{r['told_to']}, {when_text(r['told_at'])}, {CHANNELS.get(r['channel'], r['channel']).lower()}"
             for r in recs if r.get("reached") and r.get("kind") in REPORT_KINDS]
    return LINE_PREFIX + "; ".join(parts) + "." if parts else ""


def with_report_line(text: str, conn, case_id: int | None) -> str:
    """The released report with the line at its end (when the Administrator left it on)."""
    if case_id is None or not report_line_on(conn):
        return text
    line = report_line(records(conn, case_id))
    if not line:
        return text
    return (text or "").rstrip("\n") + "\n\n" + line + "\n"


# ---------------------------------------------------------------- the Administrator's list
HEADER = ["Datum i vreme", "Broj slučaja", "ID pacijenta", "Vrsta", "Kome", "Način", "Ponovio/la nalaz", "Dobijen",
          "Saopštio/la", "Napomena", "Upisano"]


def period(conn, date_from: str, date_to: str) -> list[dict]:
    """Every record told between the two dates (inclusive, 'YYYY-MM-DD'), newest first, with its case."""
    return [dict(r) for r in conn.execute(
        "SELECT m.*, c.case_number, c.patient_id FROM case_communications m LEFT JOIN cases c ON c.id = m.case_id"
        " WHERE substr(m.told_at, 1, 10) BETWEEN ? AND ? ORDER BY m.told_at DESC, m.id DESC",
        (date_from, date_to))]


def table_rows(recs: list[dict]) -> list[list[str]]:
    yes = lambda v: "da" if v else "ne"
    return [[when_text(r["told_at"]), r.get("case_number") or "", r.get("patient_id") or "",
             KINDS.get(r["kind"], r["kind"]), r["told_to"], CHANNELS.get(r["channel"], r["channel"]),
             yes(r["read_back"]), yes(r["reached"]), r.get("told_by_name") or r.get("told_by") or "",
             r.get("note") or "", when_text(r.get("created_at"))] for r in recs]


def to_xlsx(path, recs: list[dict]) -> None:
    from .search_export import to_xlsx as write
    write(path, HEADER, table_rows(recs), title="Saopštenja")
