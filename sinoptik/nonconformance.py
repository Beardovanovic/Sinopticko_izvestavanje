"""Neusaglašenosti: the laboratory's log of process errors (L5, coordinator's design of 4 Dec 2026).

A record of something that went wrong in the work of the laboratory – a recut, a floater on a slide, a label that
does not match the Uputnica, a failed stain, a rejected sample, ... – with what was done at once and, later, its
cause and the corrective action. It is a log of process errors for the department's quality record, not peer
review and not a rating of people: every record keeps who entered it, but no count is ever made per person.

    nc_kinds          the kinds (Administrator's list): name, reason_required, active, position. A retired kind
                      stays in its old records and in the statistics of their period.
    nonconformances   kind_id, place (PLACES), case_number / block / slide (optional – never a patient's name or
                      admission number), description, immediate_action; later cause, corrective_action (cause_*:
                      who wrote them last, when); status open | closed (closed_*); by_user / by_name / at / host:
                      who recorded it and when; order_id / source: where it was entered from.

Who: every laboratory user (permission lab_work) records, and writes the cause and the corrective action of an open
record he sees; only the Administrator (manage) closes, reopens, corrects a record and keeps the list of kinds.
A technician sees the records of his own benches, of the places outside the benches (PLACES_SHARED) and his own
entries; the Administrator sees all.

Recording never blocks any work. The table is made at every start with CREATE TABLE IF NOT EXISTS (no schema
number of its own); live.py counts its changes in the area LAB. No Qt here.
"""
from __future__ import annotations

from datetime import date, datetime

from . import casenum, numbering, storage
from .lab import LABS, user_labs
from . import xlsx_out

TITLE = "Neusaglašenosti"
ONE = "Neusaglašenost"
# where it happened: the three benches (lab.LABS) and the places outside them
PLACES = {**LABS, "gross": "Makroskopija", "intake": "Prijem materijala", "external": "Spoljašnji materijal",
          "other": "Drugo"}
PLACES_SHARED = ("gross", "intake", "external", "other")     # seen by every laboratory user
STATUS = {"open": "otvoreno", "closed": "zatvoreno"}
SOURCES = {"general": "Laboratorija", "card": "kartica na tabli", "impossible": "„Nije moguće” na kartici",
           "run_control": "kontrola bojenja", "gross": "Makroskopija", "external": "Spoljašnji materijal",
           "eqa": "EQA",
           "processor": "Procesor tkiva", "chem": "Hemikalije"}     # L8 rotation log, L13 chemicals register
# the kinds the list starts with: (name, reason required)
SEED_KINDS = (
    ("Ponovno sečenje", True),
    ("Strano tkivo na preparatu (floater)", False),
    ("Neslaganje nalepnice i uputnice", False),
    ("Neuspelo bojenje", False),
    ("Odbijen ili neadekvatan uzorak", False),
    ("Neadekvatna fiksacija", False),
    ("Oštećen ili izgubljen blok ili preparat", False),
    ("Greška pri prijemu", False),
    ("Drugo", True),
)
MAX_TEXT = 1000            # description, immediate action, cause, corrective action
MAX_MARK = 40              # block, slide
MAX_NUMBER = 30            # PH number
MAX_KIND = 80

SCHEMA = """
CREATE TABLE IF NOT EXISTS nc_kinds (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL UNIQUE,
    reason_required INTEGER NOT NULL DEFAULT 0,
    active          INTEGER NOT NULL DEFAULT 1,
    position        INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS nonconformances (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    kind_id           INTEGER NOT NULL,
    place             TEXT NOT NULL,
    case_number       TEXT,
    block             TEXT,
    slide             TEXT,
    description       TEXT,
    immediate_action  TEXT,
    cause             TEXT,
    corrective_action TEXT,
    cause_by          TEXT, cause_name  TEXT, cause_at  TEXT,
    status            TEXT NOT NULL DEFAULT 'open',      -- open | closed
    closed_by         TEXT, closed_name TEXT, closed_at TEXT,
    order_id          INTEGER,
    source            TEXT,
    by_user           TEXT,
    by_name           TEXT,
    at                TEXT NOT NULL,                     -- local time, ISO
    host              TEXT
);
CREATE INDEX IF NOT EXISTS idx_nc_at ON nonconformances(at);
CREATE INDEX IF NOT EXISTS idx_nc_status ON nonconformances(status);
"""


class NcError(ValueError):
    """What the dialog tells the user; nothing was written."""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def create(conn) -> None:
    """The tables (CaseDB.upgrade, at every start, before live.create); the kinds are seeded once."""
    conn.executescript(SCHEMA)
    if conn.execute("SELECT COUNT(*) FROM nc_kinds").fetchone()[0] == 0:          # C3: once, under the write lock
        storage.seed_once(conn, "SELECT 1 FROM nc_kinds LIMIT 1", lambda c: c.executemany(
            "INSERT OR IGNORE INTO nc_kinds (name, reason_required, position) VALUES (?,?,?)",
            [(n, int(r), i) for i, (n, r) in enumerate(SEED_KINDS)]))


# ---------------------------------------------------------------- who
def may_record(user) -> bool:
    return user is None or user.can("lab_work")


def is_admin(user) -> bool:
    return user is None or user.can("manage")


def _need_record(user) -> None:
    if not may_record(user):
        raise NcError("Neusaglašenost upisuju laboratorija i administrator.")


def _need_admin(user, what: str = "Ovo radi administrator.") -> None:
    if not is_admin(user):
        raise NcError(what)


def places_seen(user) -> tuple[str, ...]:
    """The places whose records the user sees: the Administrator all; a technician his benches and the shared
    places; anyone else none."""
    if is_admin(user):
        return tuple(PLACES)
    if not may_record(user):
        return ()
    return tuple(k for k in user_labs(user) if k in LABS) + PLACES_SHARED


def sees(user, rec: dict) -> bool:
    if is_admin(user):
        return True
    if not may_record(user):
        return False
    return rec.get("place") in places_seen(user) or (rec.get("by_user") or "") == user.username


# ---------------------------------------------------------------- kinds
def kinds(conn, active_only: bool = True) -> list[dict]:
    sql = "SELECT * FROM nc_kinds" + (" WHERE active=1" if active_only else "") + " ORDER BY position, id"
    return [dict(r) for r in conn.execute(sql)]


def kind(conn, kind_id: int | None) -> dict | None:
    if kind_id is None:
        return None
    r = conn.execute("SELECT * FROM nc_kinds WHERE id=?", (kind_id,)).fetchone()
    return dict(r) if r else None


def _kind_name(name: str) -> str:
    name = " ".join(str(name or "").split())[:MAX_KIND]
    if not name:
        raise NcError("Upišite naziv vrste neusaglašenosti.")
    return name


def _unique(conn, name: str, but: int | None = None) -> None:
    r = conn.execute("SELECT id FROM nc_kinds WHERE lower(name)=lower(?)", (name,)).fetchone()
    if r is not None and r[0] != but:
        raise NcError(f"Vrsta „{name}” već postoji.")


def add_kind(conn, name: str, reason_required: bool = False, user=None) -> int:
    _need_admin(user, "Vrste neusaglašenosti uređuje administrator.")
    name = _kind_name(name)
    with numbering.write_lock(conn):           # fix group 7: name check and position under the write lock
        _unique(conn, name)
        pos = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM nc_kinds").fetchone()[0]
        cur = conn.execute("INSERT INTO nc_kinds (name, reason_required, position) VALUES (?,?,?)",
                           (name, int(bool(reason_required)), pos))
        return cur.lastrowid


def update_kind(conn, kind_id: int, user=None, name: str | None = None, reason_required: bool | None = None,
                active: bool | None = None) -> None:
    """Renames (old records show the new name), sets „razlog obavezan”, retires or brings back a kind."""
    _need_admin(user, "Vrste neusaglašenosti uređuje administrator.")
    with conn:
        if kind(conn, kind_id) is None:
            raise NcError("Ta vrsta više ne postoji.")
        if name is not None:
            name = _kind_name(name)
            _unique(conn, name, but=kind_id)
            conn.execute("UPDATE nc_kinds SET name=? WHERE id=?", (name, kind_id))
        if reason_required is not None:
            conn.execute("UPDATE nc_kinds SET reason_required=? WHERE id=?", (int(bool(reason_required)), kind_id))
        if active is not None:
            if not active and conn.execute("SELECT COUNT(*) FROM nc_kinds WHERE active=1 AND id<>?",
                                           (kind_id,)).fetchone()[0] == 0:
                raise NcError("Bar jedna vrsta mora ostati u upotrebi.")
            conn.execute("UPDATE nc_kinds SET active=? WHERE id=?", (int(bool(active)), kind_id))


def move_kind(conn, kind_id: int, step: int, user=None) -> None:
    """Up (-1) or down (+1) in the list: the order of the buttons of the entry dialog."""
    _need_admin(user, "Vrste neusaglašenosti uređuje administrator.")
    with conn:
        ids = [k["id"] for k in kinds(conn, active_only=False)]
        if kind_id not in ids:
            return
        i = ids.index(kind_id)
        j = max(0, min(len(ids) - 1, i + step))
        ids.insert(j, ids.pop(i))
        conn.executemany("UPDATE nc_kinds SET position=? WHERE id=?", [(p, k) for p, k in enumerate(ids)])


# ---------------------------------------------------------------- records
def _text(value, limit: int = MAX_TEXT) -> str:
    return "\n".join(" ".join(line.split()) for line in str(value or "").strip().splitlines()).strip()[:limit]


def _mark(value, limit: int = MAX_MARK) -> str:
    return " ".join(str(value or "").split())[:limit]


def get(conn, nc_id: int) -> dict | None:
    r = conn.execute("SELECT n.*, k.name AS kind_name, k.active AS kind_active FROM nonconformances n"
                     " LEFT JOIN nc_kinds k ON k.id = n.kind_id WHERE n.id=?", (nc_id,)).fetchone()
    return dict(r) if r else None


def record(conn, user, kind_id: int, place: str, case_number: str = "", block: str = "", slide: str = "",
           description: str = "", immediate_action: str = "", order_id: int | None = None, source: str = "general",
           host: str | None = None) -> int:
    """A new record (status open). Raises NcError for what the dialog must ask again."""
    _need_record(user)
    k = kind(conn, kind_id)
    if k is None or not k["active"]:
        raise NcError("Izaberite vrstu neusaglašenosti.")
    if place not in PLACES:
        raise NcError("Izaberite gde se desilo.")
    description, immediate_action = _text(description), _text(immediate_action)
    if k["reason_required"] and not description:
        raise NcError(f"Za „{k['name']}” upišite razlog (kratak opis).")
    number = casenum.tidy(_mark(case_number, MAX_NUMBER))
    with conn:
        cur = conn.execute(
            "INSERT INTO nonconformances (kind_id, place, case_number, block, slide, description, immediate_action,"
            " status, order_id, source, by_user, by_name, at, host) VALUES (?,?,?,?,?,?,?,'open',?,?,?,?,?,?)",
            (kind_id, place, number or None, _mark(block) or None, _mark(slide) or None, description or None,
             immediate_action or None, order_id, source if source in SOURCES else "general",
             user.username if user else None, user.display if user else None, _now(),
             host if host is not None else storage.hostname()))
        return cur.lastrowid


def _seen_or_refuse(conn, user, nc_id: int) -> dict:
    rec = get(conn, nc_id)
    if rec is None:
        raise NcError("Ta neusaglašenost više ne postoji.")
    if not sees(user, rec):
        raise NcError("Ova neusaglašenost nije sa vašeg radnog mesta.")
    return rec


def follow_up(conn, user, nc_id: int, cause: str, corrective_action: str) -> None:
    """The cause and the corrective action of an open record (every laboratory user who sees it)."""
    _need_record(user)
    with conn:
        rec = _seen_or_refuse(conn, user, nc_id)
        if rec["status"] != "open" and not is_admin(user):
            raise NcError("Neusaglašenost je zatvorena; menja je administrator.")
        cause, corrective_action = _text(cause), _text(corrective_action)
        if (cause or None) == rec["cause"] and (corrective_action or None) == rec["corrective_action"]:
            return
        conn.execute("UPDATE nonconformances SET cause=?, corrective_action=?, cause_by=?, cause_name=?, cause_at=?"
                     " WHERE id=?", (cause or None, corrective_action or None, user.username if user else None,
                                     user.display if user else None, _now(), nc_id))


def correct(conn, user, nc_id: int, **fields) -> None:
    """The Administrator corrects what was entered: kind_id, place, case_number, block, slide, description,
    immediate_action."""
    _need_admin(user, "Upisanu neusaglašenost ispravlja administrator.")
    with conn:
        rec = _seen_or_refuse(conn, user, nc_id)
        new = {}
        if "kind_id" in fields and fields["kind_id"] != rec["kind_id"]:
            if kind(conn, fields["kind_id"]) is None:
                raise NcError("Izaberite vrstu neusaglašenosti.")
            new["kind_id"] = fields["kind_id"]
        if "place" in fields:
            if fields["place"] not in PLACES:
                raise NcError("Izaberite gde se desilo.")
            new["place"] = fields["place"]
        if "case_number" in fields:
            new["case_number"] = casenum.tidy(_mark(fields["case_number"], MAX_NUMBER)) or None
        for key in ("block", "slide"):
            if key in fields:
                new[key] = _mark(fields[key]) or None
        for key in ("description", "immediate_action"):
            if key in fields:
                new[key] = _text(fields[key]) or None
        k = kind(conn, new.get("kind_id", rec["kind_id"]))
        if k and k["reason_required"] and not new.get("description", rec["description"]):
            raise NcError(f"Za „{k['name']}” upišite razlog (kratak opis).")
        if new:
            conn.execute(f"UPDATE nonconformances SET {', '.join(f'{c}=?' for c in new)} WHERE id=?",
                         (*new.values(), nc_id))


def close(conn, user, nc_id: int) -> None:
    _need_admin(user, "Neusaglašenost zatvara administrator.")
    with conn:
        rec = _seen_or_refuse(conn, user, nc_id)
        if rec["status"] == "closed":
            raise NcError("Neusaglašenost je već zatvorena.")
        conn.execute("UPDATE nonconformances SET status='closed', closed_by=?, closed_name=?, closed_at=? WHERE id=?",
                     (user.username if user else None, user.display if user else None, _now(), nc_id))


def reopen(conn, user, nc_id: int) -> None:
    _need_admin(user, "Zatvorenu neusaglašenost ponovo otvara administrator.")
    with conn:
        rec = _seen_or_refuse(conn, user, nc_id)
        if rec["status"] == "open":
            return
        conn.execute("UPDATE nonconformances SET status='open', closed_by=NULL, closed_name=NULL, closed_at=NULL"
                     " WHERE id=?", (nc_id,))


# ---------------------------------------------------------------- the list
def _day_after(day: str) -> str:
    """'2026-12-31' -> '2027-01-01' (a time before it is on that day or earlier); text that is no date stays."""
    from datetime import date, timedelta
    try:
        return (date.fromisoformat(day[:10]) + timedelta(days=1)).isoformat()
    except ValueError:
        return day[:10] + "\uffff"


def query(conn, user, date_from: str | None = None, date_to: str | None = None, kind_id: int | None = None,
          place: str | None = None, status: str | None = None, source: str | None = None) -> list[dict]:
    """The records the user sees, recorded between the two dates (inclusive, 'YYYY-MM-DD'; None = no limit):
    open ones first, then the newest."""
    where, args = [], []
    if date_from:                       # v0.156.0 (C46): on the time itself, so the index on it is used
        where.append("n.at >= ?")
        args.append(date_from)
    if date_to:
        where.append("n.at < ?")
        args.append(_day_after(date_to))
    if kind_id is not None:
        where.append("n.kind_id = ?")
        args.append(kind_id)
    if place:
        where.append("n.place = ?")
        args.append(place)
    if status in STATUS:
        where.append("n.status = ?")
        args.append(status)
    if source in SOURCES:
        where.append("COALESCE(n.source, 'general') = ?")
        args.append(source)
    if not is_admin(user):
        seen = places_seen(user)
        if not seen:
            return []
        where.append(f"(n.place IN ({','.join('?' * len(seen))}) OR n.by_user = ?)")
        args.extend([*seen, user.username])
    sql = ("SELECT n.*, k.name AS kind_name, k.active AS kind_active FROM nonconformances n"
           " LEFT JOIN nc_kinds k ON k.id = n.kind_id" + (" WHERE " + " AND ".join(where) if where else "")
           + " ORDER BY n.status = 'closed', n.at DESC, n.id DESC")
    return [dict(r) for r in conn.execute(sql, args)]


def open_count(conn, user=None) -> int:
    """Open records the user sees (the Administrator's count on the board)."""
    if is_admin(user):
        return conn.execute("SELECT COUNT(*) FROM nonconformances WHERE status='open'").fetchone()[0]
    return len(query(conn, user, status="open"))


def fmt_dt(iso: str | None) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}. {iso[11:16]}" if iso and len(iso) >= 16 else (iso or "")


def where_text(rec: dict) -> str:
    """„1234/26 · blok A2 · pločica 3”: what the record is about (may be empty)."""
    parts = [rec.get("case_number") or ""]
    if rec.get("block"):
        parts.append(f"blok {rec['block']}")
    if rec.get("slide"):
        parts.append(f"pločica {rec['slide']}")
    return " · ".join(p for p in parts if p)


HEADER = ["Datum", "Vrsta", "Mesto", "PH broj", "Blok", "Pločica", "Opis", "Preduzeto odmah", "Uzrok",
          "Korektivna mera", "Status", "Upisao/la", "Zatvorio/la", "Zatvoreno"]


def table_rows(recs: list[dict]) -> list[list[str]]:
    return [[fmt_dt(r["at"]), r.get("kind_name") or "", PLACES.get(r["place"], r["place"]), r.get("case_number") or "",
             r.get("block") or "", r.get("slide") or "", r.get("description") or "", r.get("immediate_action") or "",
             r.get("cause") or "", r.get("corrective_action") or "", STATUS.get(r["status"], r["status"]),
             r.get("by_name") or r.get("by_user") or "", r.get("closed_name") or r.get("closed_by") or "",
             fmt_dt(r.get("closed_at"))] for r in recs]


# ---------------------------------------------------------------- statistics (never per person)
def by_kind(conn, recs: list[dict]) -> list[tuple[str, int, int]]:
    """[(kind, all, open)] in the order of the list of kinds; a retired kind only when the period has it."""
    out = []
    for k in kinds(conn, active_only=False):
        mine = [r for r in recs if r["kind_id"] == k["id"]]
        if mine or k["active"]:
            out.append((k["name"] + ("" if k["active"] else " (van upotrebe)"), len(mine),
                        sum(r["status"] == "open" for r in mine)))
    return out


def by_place(recs: list[dict]) -> list[tuple[str, int, int]]:
    """[(place, all, open)] for every place."""
    return [(name, sum(r["place"] == key for r in recs), sum(r["place"] == key and r["status"] == "open"
                                                             for r in recs)) for key, name in PLACES.items()]


def months(date_from: str, date_to: str) -> list[str]:
    """'YYYY-MM' of every month of the period."""
    y, m = int(date_from[:4]), int(date_from[5:7])
    end = (int(date_to[:4]), int(date_to[5:7]))
    out = []
    while (y, m) <= end and len(out) < 240:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def by_month(recs: list[dict], date_from: str, date_to: str, kind_id: int | None = None) -> list[tuple[str, int]]:
    """[('MM.YYYY.', n)] for every month of the period, of one kind (None = every kind)."""
    counted = {}
    for r in recs:
        if kind_id is None or r["kind_id"] == kind_id:
            counted[r["at"][:7]] = counted.get(r["at"][:7], 0) + 1
    return [(f"{ym[5:7]}.{ym[:4]}.", counted.get(ym, 0)) for ym in months(date_from, date_to)]


def to_xlsx(path, conn, recs: list[dict], date_from: str, date_to: str, kind_id: int | None = None) -> None:
    """The list and, on their own sheets, the counts per kind, per place and per month (of the chosen kind)."""
    from openpyxl import load_workbook
    from .search_export import to_xlsx as write
    write(path, HEADER, table_rows(recs), title=TITLE)
    wb = load_workbook(path)
    ws = wb.create_sheet("Po vrsti")
    xlsx_out.append(ws, ["Vrsta", "Ukupno", "Otvoreno"])
    for row in by_kind(conn, recs):
        xlsx_out.append(ws, list(row))
    xlsx_out.append(ws, ["Ukupno", len(recs), sum(r["status"] == "open" for r in recs)])
    ws = wb.create_sheet("Po mestu")
    xlsx_out.append(ws, ["Mesto", "Ukupno", "Otvoreno"])
    for row in by_place(recs):
        xlsx_out.append(ws, list(row))
    k = kind(conn, kind_id)
    ws = wb.create_sheet("Po mesecima")
    xlsx_out.append(ws, ["Mesec", k["name"] if k else "Sve vrste"])
    for row in by_month(recs, date_from, date_to, kind_id):
        xlsx_out.append(ws, list(row))
    xlsx_out.save(wb, path)


def default_period() -> tuple[str, str]:
    """From the first day of the month three months ago to today."""
    t = date.today()
    y, m = (t.year, t.month - 3) if t.month > 3 else (t.year - 1, t.month + 9)
    return f"{y:04d}-{m:02d}-01", t.isoformat()
