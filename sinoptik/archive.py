"""„Arhiva kalupa i pločica” – where every paraffin block and slide is kept and who borrowed it (coordinator's design
of 10 Dec 2026).

    archive_places      the Administrator's tree of storage places with free names: prostorija › ormar › fioka ›
                        kutija (the level is the depth in the tree, LEVELS). A place is never deleted, only taken out
                        of use, and only when nothing is stored in it or below it.
    archive_items       one block or slide: the PH number it belongs to (one number, also for a case of a range), the
                        kind (kalup | plocica), the block's mark ('000002' / 'EXT1' as on BRPIS labels, or the free mark
                        of old material such as 'A1'), the slide number of that block (0 for a block), the place it is
                        kept at (NULL: not filed yet, e.g. lent straight from the bench), when and by whom it was filed,
                        and whether it comes back at all (status 'ne_vraca': used up or kept by the recipient).
    archive_loans       one issue „Izdavanje”: recipient (an institution or a staff member, free text), reason
                        (REASONS), day out, expected day of return (may be empty when nothing is expected back), note,
                        who issued it. C49 (v0.157.0): for the reason „Zahtev pacijenta” nothing is typed as the
                        recipient: the loan keeps the fixed text PATIENT_RECIPIENT, the hospital patient ID of the case
                        (patient_id) and the required tick „identitet proveren” (identity_checked), and the Revers
                        prints that fixed text with the ID, never a name. Loans saved before stay as they were.
    archive_loan_items  the blocks and slides of a loan; each comes back (or is marked „ne vraća se”) on its own, with
                        the day and the user. A loan is closed once every one of its items has an outcome.
    archive_log         append-only: every action (place added or renamed, filed, moved, removed, issued, returned,
                        marked „ne vraća se”), with the user and the PC. When the PH number is a case in BRPIS, the same
                        line goes into the case's audit trail too.

Filing: the technician picks a place and scans cassette or slide labels (the DataMatrix of labels.py, read by
scan_open.parse – the same decoding as „Skeniraj ili upiši broj”), or types the PH number and the block / slide mark
of old material that has no BRPIS label. Filing an item that is already filed moves it to the new place.

Rights: the laboratory technician and the Administrator file, issue and return (archive_work); pathologists and
residents only look (archive_view); the Administrator alone edits the places (manage). Privacy: only the PH number
and, for a loan to the patient, the hospital patient ID (and nowhere a patient's name or admission number) is stored
or printed.

The tables are made at every start with CREATE TABLE IF NOT EXISTS (no schema number of their own); live.py bumps
the laboratory's counter on every change, so the windows of other PCs refresh. No Qt here: the windows are in
sinoptik/ui/archive.py.
"""
from __future__ import annotations

import html
import re
import socket
from dataclasses import dataclass
from datetime import date, datetime

from . import casenum, imaging, storage

TITLE = "Arhiva kalupa i pločica"
BUTTON = "Arhiva kalupa i pločica…"
BUTTON_TIP = ("Gde se čuva svaki parafinski kalup i pločica, izdavanje (drugo mišljenje, zahtev pacijenta, "
              "istraživanje…) sa rokom povraćaja, povraćaj i revers")

BLOCK, SLIDE = "kalup", "plocica"
KINDS = {BLOCK: "Kalup", SLIDE: "Pločica"}
LEVELS = ("Prostorija", "Ormar", "Fioka", "Kutija")      # depth 0-3 of the tree of places
IN_ARCHIVE, NOT_RETURNING = "arhiva", "ne_vraca"
RETURNED = "vraceno"
REASONS = {"drugo_misljenje": "Drugo mišljenje", "zahtev_pacijenta": "Zahtev pacijenta",
           "istrazivanje": "Istraživanje", "molekularna": "Molekularna analiza", "sudski": "Sudski zahtev",
           "ostalo": "Ostalo"}
# C49 (v0.157.0): a loan to the patient has no free-text recipient (Bojan's rule: no patient names anywhere)
PATIENT_REASON = "zahtev_pacijenta"
PATIENT_RECIPIENT = "Pacijent"
RECIPIENT_HINT = "ustanova ili član osoblja – ne upisujte ime pacijenta"

# what the windows say about an item (state())
S_IN, S_NO_PLACE, S_OUT, S_OVERDUE, S_GONE, S_NOT_FILED = (
    "U arhivi", "Mesto nije upisano", "Izdato", "Izdato – rok je prošao", "Ne vraća se", "Nije u arhivi")

MAX_NAME = 60
MAX_MARK = 12
MAX_TEXT = 500
MAX_SLIDE = 999
MAX_ITEMS = 200

SCHEMA = """
CREATE TABLE IF NOT EXISTS archive_places (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    parent_id  INTEGER,                          -- NULL: a room (prostorija)
    name       TEXT NOT NULL,
    active     INTEGER NOT NULL DEFAULT 1,
    sort       INTEGER NOT NULL DEFAULT 0,
    created_at TEXT,
    created_by TEXT,
    updated_at TEXT,
    updated_by TEXT
);
CREATE INDEX IF NOT EXISTS idx_archive_places_parent ON archive_places(parent_id);
CREATE TABLE IF NOT EXISTS archive_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    case_number TEXT NOT NULL,                   -- one PH number 'n/yy'
    kind        TEXT NOT NULL,                   -- kalup | plocica
    mark        TEXT NOT NULL,                   -- '000002' | 'EXT1' | free mark of old material ('A1')
    slide       INTEGER NOT NULL DEFAULT 0,      -- slide of that block; 0 for a block
    place_id    INTEGER,                         -- NULL: not filed (lent straight from the bench)
    status      TEXT NOT NULL DEFAULT 'arhiva',  -- arhiva | ne_vraca
    filed_at    TEXT,
    filed_by    TEXT,
    filed_name  TEXT,
    note        TEXT,
    UNIQUE (case_number, kind, mark, slide)
);
CREATE INDEX IF NOT EXISTS idx_archive_items_place ON archive_items(place_id);
CREATE TABLE IF NOT EXISTS archive_loans (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    recipient   TEXT NOT NULL,
    reason      TEXT NOT NULL,                   -- REASONS
    out_day     TEXT NOT NULL,                   -- YYYY-MM-DD
    due_day     TEXT,                            -- YYYY-MM-DD; NULL: nothing expected back
    note        TEXT,
    created_at  TEXT NOT NULL,
    created_by  TEXT,
    created_name TEXT,
    closed_at   TEXT,                            -- every item has its outcome
    patient_id  TEXT,                            -- C49: „Zahtev pacijenta” only: the hospital patient ID
    identity_checked INTEGER NOT NULL DEFAULT 0  -- C49: „identitet proveren” ticked at the issue
);
CREATE TABLE IF NOT EXISTS archive_loan_items (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    loan_id       INTEGER NOT NULL,
    item_id       INTEGER NOT NULL,
    outcome       TEXT,                          -- NULL: still out | vraceno | ne_vraca
    outcome_day   TEXT,
    outcome_at    TEXT,
    outcome_by    TEXT,
    outcome_name  TEXT,
    note          TEXT
);
CREATE INDEX IF NOT EXISTS idx_archive_loan_items_loan ON archive_loan_items(loan_id);
CREATE INDEX IF NOT EXISTS idx_archive_loan_items_item ON archive_loan_items(item_id);
CREATE TABLE IF NOT EXISTS archive_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          TEXT NOT NULL,
    username    TEXT,
    user_name   TEXT,
    host        TEXT,
    action      TEXT NOT NULL,
    case_number TEXT,
    item_id     INTEGER,
    loan_id     INTEGER,
    text        TEXT
);
CREATE INDEX IF NOT EXISTS idx_archive_log_case ON archive_log(case_number);
CREATE TRIGGER IF NOT EXISTS archive_log_no_update BEFORE UPDATE ON archive_log
    BEGIN SELECT RAISE(ABORT, 'archive_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS archive_log_no_delete BEFORE DELETE ON archive_log
    BEGIN SELECT RAISE(ABORT, 'archive_log is append-only'); END;
"""
LIVE_TABLES = ("archive_places", "archive_items", "archive_loans", "archive_loan_items")


class ArchiveError(Exception):
    """What the window must tell the user (a field to fill, a right missing, material that is out)."""


# ARCH1: one block or slide is out on at most one loan line at a time (a database that already holds two keeps
# working without the rule; create_loan checks inside its transaction either way)
OPEN_LOAN_RULE = ("CREATE UNIQUE INDEX IF NOT EXISTS uq_archive_loan_items_open ON archive_loan_items(item_id)"
                  " WHERE outcome IS NULL")


def create(conn) -> None:
    """The tables (CaseDB.upgrade, at every start, before live.create)."""
    conn.executescript(SCHEMA)
    # C49: databases made before v0.157.0 get the two columns of a loan to the patient (old loans: NULL / 0)
    storage.add_column(conn, "archive_loans", "patient_id", "TEXT")
    storage.add_column(conn, "archive_loans", "identity_checked", "INTEGER NOT NULL DEFAULT 0")
    conn.commit()
    try:
        with conn:
            conn.execute(OPEN_LOAN_RULE)
    except storage.IntegrityErrors:
        pass                                   # an older double loan: returned by scan line by line (return_scanned)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _host() -> str:
    try:
        return socket.gethostname()
    except OSError:
        return ""


def _uname(user) -> tuple[str | None, str | None]:
    return (user.username, user.display) if user is not None else (None, None)


def _clean(text, limit: int = MAX_TEXT) -> str:
    return " ".join(str(text or "").split())[:limit]


# ---------------------------------------------------------------- rights
def may_view(user) -> bool:
    return user is None or user.can("archive_view")


def may_work(user) -> bool:
    return user is None or user.can("archive_work")


def may_places(user) -> bool:
    return user is None or user.can("manage")


def _need_work(user) -> None:
    if not may_work(user):
        raise ArchiveError("Arhivu vode laboratorijski tehničar i administrator; vi možete samo da pregledate.")


def _need_places(user) -> None:
    if not may_places(user):
        raise ArchiveError("Mesta čuvanja uređuje administrator.")


# ---------------------------------------------------------------- dates
def parse_day(value, field: str = "Datum") -> str | None:
    """date / 'YYYY-MM-DD' / 'dd.mm.yyyy.' -> 'YYYY-MM-DD'; '' / None -> None. Raises ArchiveError."""
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    t = str(value).strip().rstrip(".")
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(t, fmt).date().isoformat()
        except ValueError:
            pass
    raise ArchiveError(f"{field} nije ispravan (dd.mm.gggg.).")


def day_text(iso: str | None) -> str:
    """'2026-12-10' -> '10.12.2026.'"""
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}." if iso and len(iso) >= 10 else ""


def when_text(iso: str | None) -> str:
    return f"{day_text(iso)} {iso[11:16]}" if iso and len(iso) >= 16 else day_text(iso)


# ---------------------------------------------------------------- places
def _place_rows(conn) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT id, parent_id, name, active, sort FROM archive_places ORDER BY sort, name COLLATE NOCASE, id")]


def places(conn, active_only: bool = True) -> list[dict]:
    """Every place in tree order (parent before its children), each with level (0 = room), path and children."""
    rows = _place_rows(conn)
    kids: dict[int | None, list[dict]] = {}
    for r in rows:
        kids.setdefault(r["parent_id"], []).append(r)
    out: list[dict] = []

    def walk(parent, level, path, on):
        for r in kids.get(parent, []):
            active = on and bool(r["active"])
            if active_only and not active:
                continue
            p = path + [r["name"]]
            out.append({**r, "active": active, "level": level, "path": " › ".join(p),
                        "level_name": LEVELS[min(level, len(LEVELS) - 1)]})
            walk(r["id"], level + 1, p, active)
    walk(None, 0, [], True)
    return out


def place(conn, place_id: int | None) -> dict | None:
    if place_id is None:
        return None
    return next((p for p in places(conn, active_only=False) if p["id"] == place_id), None)


def place_path(conn, place_id: int | None) -> str:
    p = place(conn, place_id)
    return p["path"] if p else ""


def _below(conn, place_id: int) -> set[int]:
    """The place and every place below it."""
    rows = _place_rows(conn)
    out, todo = {place_id}, [place_id]
    while todo:
        pid = todo.pop()
        for r in rows:
            if r["parent_id"] == pid and r["id"] not in out:
                out.add(r["id"])
                todo.append(r["id"])
    return out


def _name(name: str) -> str:
    n = _clean(name, MAX_NAME)
    if not n:
        raise ArchiveError("Upišite naziv mesta (npr. Arhiva 1, Ormar A, Fioka 3, Kutija 12).")
    return n


def _sibling_taken(conn, parent_id, name: str, but: int | None = None) -> bool:
    return conn.execute("SELECT 1 FROM archive_places WHERE parent_id IS ? AND name = ? COLLATE NOCASE AND active = 1"
                        " AND id IS NOT ?", (parent_id, name, but)).fetchone() is not None


def add_place(conn, user, name: str, parent_id: int | None = None) -> int:
    _need_places(user)
    name = _name(name)
    level = 0
    if parent_id is not None:
        parent = place(conn, parent_id)
        if parent is None or not parent["active"]:
            raise ArchiveError("Izabrano mesto ne postoji ili nije u upotrebi.")
        level = parent["level"] + 1
        if level >= len(LEVELS):
            raise ArchiveError("Kutija je najmanje mesto: unutar nje se ne dodaju nova mesta.")
    if _sibling_taken(conn, parent_id, name):
        raise ArchiveError(f"Mesto „{name}” već postoji na tom nivou.")
    with conn:
        cur = conn.execute("INSERT INTO archive_places (parent_id, name, created_at, created_by) VALUES (?,?,?,?)",
                           (parent_id, name, _now(), _uname(user)[0]))
        pid = cur.lastrowid
        _log(conn, user, "mesto", text=f"Novo mesto ({LEVELS[level].lower()}): {place_path(conn, pid)}")
    return pid


def rename_place(conn, user, place_id: int, name: str) -> None:
    _need_places(user)
    name = _name(name)
    p = place(conn, place_id)
    if p is None:
        raise ArchiveError("Izabrano mesto ne postoji.")
    if name == p["name"]:
        return
    if _sibling_taken(conn, p["parent_id"], name, but=place_id):
        raise ArchiveError(f"Mesto „{name}” već postoji na tom nivou.")
    with conn:
        conn.execute("UPDATE archive_places SET name=?, updated_at=?, updated_by=? WHERE id=?",
                     (name, _now(), _uname(user)[0], place_id))
        _log(conn, user, "mesto", text=f"Preimenovano: {p['path']} → {place_path(conn, place_id)}")


def set_place_active(conn, user, place_id: int, active: bool) -> None:
    """Takes a place out of use (only when nothing is kept in it or below it) or back into use."""
    _need_places(user)
    p = place(conn, place_id)
    if p is None:
        raise ArchiveError("Izabrano mesto ne postoji.")
    raw = conn.execute("SELECT active, parent_id FROM archive_places WHERE id=?", (place_id,)).fetchone()
    if bool(raw[0]) == active:
        return
    if not active:
        ids = _below(conn, place_id)
        n = conn.execute(f"SELECT COUNT(*) FROM archive_items WHERE place_id IN ({','.join('?' * len(ids))})",
                         tuple(ids)).fetchone()[0]
        if n:
            raise ArchiveError(f"Na mestu „{p['path']}” (ili ispod njega) čuva se materijal ({n}): premestite ga "
                               "pre nego što mesto izbacite iz upotrebe.")
    elif _sibling_taken(conn, raw[1], p["name"], but=place_id):
        raise ArchiveError(f"Mesto „{p['name']}” već postoji na tom nivou.")
    with conn:
        conn.execute("UPDATE archive_places SET active=?, updated_at=?, updated_by=? WHERE id=?",
                     (1 if active else 0, _now(), _uname(user)[0], place_id))
        _log(conn, user, "mesto", text=("Vraćeno u upotrebu: " if active else "Izbačeno iz upotrebe: ") + p["path"])


# ---------------------------------------------------------------- what one item is
@dataclass(frozen=True)
class Entry:
    case: str          # '1234/26'
    kind: str          # BLOCK | SLIDE
    mark: str          # '000002' | 'EXT1' | 'A1'
    slide: int = 0

    def text(self) -> str:
        return f"{self.case} · {material_text(self.kind, self.mark, self.slide)}"


def mark_text(mark: str) -> str:
    """'000002' -> '2', 'EXT1' -> 'EXT1', 'A1' -> 'A1'."""
    return str(int(mark)) if (mark or "").isdigit() else (mark or "")


def material_text(kind: str, mark: str, slide: int = 0) -> str:
    """'Kalup 2' / 'Kalup EXT1' / 'Pločica 1 (kalup 2)'."""
    if kind == SLIDE:
        return f"Pločica {slide} (kalup {mark_text(mark)})" if mark else f"Pločica {slide}"
    return f"Kalup {mark_text(mark)}"


def norm_case(text) -> str:
    """One PH number as 'n/yy'. Raises ArchiveError (a range names several numbers: a block belongs to one)."""
    k, why = casenum.check(str(text or ""))
    if k is None:
        raise ArchiveError(why)
    if k.is_range:
        raise ArchiveError("Upišite jedan broj slučaja (kalup i pločica pripadaju jednom broju, i kada je slučaj "
                           "raspon brojeva).")
    return k.keys()[0]


def norm_mark(text) -> str:
    """'2' / '02' -> '000002' (as on BRPIS labels), 'E1' / 'ext1' -> 'EXT1', the free mark of old material
    ('a1' -> 'A1'). Raises ArchiveError."""
    from .labels import cassette_code
    t = re.sub(r"\s+", "", str(text or "")).upper()
    if not t:
        raise ArchiveError("Upišite oznaku kalupa (npr. 2, EXT1 ili oznaku sa starog kalupa).")
    try:
        return cassette_code(t)
    except ValueError:
        pass
    if not re.fullmatch(r"[0-9A-ZČĆŽŠĐ][0-9A-ZČĆŽŠĐ.\-/]{0,%d}" % (MAX_MARK - 1), t):
        raise ArchiveError(f"Oznaka kalupa „{text}” nije razumljiva (slova, brojevi, najviše {MAX_MARK} znakova).")
    return t


def entry(case, kind: str, mark, slide: int | str = 0) -> Entry:
    """A typed item (old material without a BRPIS label too). Raises ArchiveError."""
    if kind not in KINDS:
        raise ArchiveError("Izaberite kalup ili pločicu.")
    case = norm_case(case)
    mark = norm_mark(mark)
    try:
        n = int(str(slide or 0).strip() or 0)
    except ValueError:
        raise ArchiveError("Broj pločice mora biti broj.") from None
    if kind == SLIDE and not 1 <= n <= MAX_SLIDE:
        raise ArchiveError(f"Upišite broj pločice (1-{MAX_SLIDE}).")
    return Entry(case, kind, mark, n if kind == SLIDE else 0)


def parse_scan(text) -> Entry:
    """A scanned cassette or slide label ('10926/26-000001', '10926/26-000001-2'), or the same typed by hand.
    Raises ArchiveError (a case code or a bare number names no block)."""
    from . import scan_open
    t = (text or "").strip()
    if not t:
        raise ArchiveError("Skenirajte nalepnicu kasetice ili pločice.")
    refused = scan_open.refusal(t)                    # RO5a: not „samo broj slučaja” – an order's code
    if refused:
        raise ArchiveError(refused)
    target = scan_open.parse(t)
    if target is None:
        raise ArchiveError(f"„{t}” nije nalepnica kasetice ili pločice BRPIS-a.")
    if not target.code:
        raise ArchiveError(f"„{t}” je samo broj slučaja: skenirajte nalepnicu kasetice ili pločice, ili upišite "
                           "oznaku kalupa ručno.")
    if target.slide:
        return Entry(target.case, SLIDE, target.code, target.slide)
    return Entry(target.case, BLOCK, target.code, 0)


# ---------------------------------------------------------------- the log and the case audit
def _case_ids(conn, case_number: str | None) -> list[int]:
    k = casenum.parse(case_number or "")
    if k is None:
        return []
    ids = {r[0] for r in conn.execute("SELECT case_id FROM case_nums WHERE year=? AND num=?", (k.year, k.first))}
    ids |= {r[0] for r in conn.execute("SELECT id FROM cases WHERE case_number=?", (case_number,))}
    return sorted(ids)


def _log(conn, user, action: str, *, case_number: str | None = None, item_id: int | None = None,
         loan_id: int | None = None, text: str = "") -> None:
    """One line of archive_log; when the PH number is a case in BRPIS, also one row of the case's audit trail.
    Called inside the caller's transaction."""
    username, name = _uname(user)
    at = _now()
    conn.execute("INSERT INTO archive_log (at, username, user_name, host, action, case_number, item_id, loan_id, text)"
                 " VALUES (?,?,?,?,?,?,?,?,?)", (at, username, name, _host(), action, case_number, item_id, loan_id,
                                                 text))
    if case_number:
        from . import audit_store
        for cid in _case_ids(conn, case_number):
            conn.execute("INSERT INTO audit (case_id, at, action, snapshot, user) VALUES (?,?,?,?,?)",
                         (cid, at, f"arhiva: {action}", audit_store.pack(text), username))


def log_rows(conn, case_number: str | None = None, limit: int = 500) -> list[dict]:
    if case_number:
        rows = conn.execute("SELECT * FROM archive_log WHERE case_number=? ORDER BY id DESC LIMIT ?",
                            (case_number, limit))
    else:
        rows = conn.execute("SELECT * FROM archive_log ORDER BY id DESC LIMIT ?", (limit,))
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- items
def _key(e: Entry) -> tuple:
    return (e.case, e.kind, e.mark, e.slide)


def find_item(conn, e: Entry) -> dict | None:
    r = conn.execute("SELECT * FROM archive_items WHERE case_number=? AND kind=? AND mark=? AND slide=?",
                     _key(e)).fetchone()
    return dict(r) if r else None


def item(conn, item_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM archive_items WHERE id=?", (item_id,)).fetchone()
    return dict(r) if r else None


def _open_loan_item(conn, item_id: int) -> dict | None:
    """The open loan line of the item; 'recipient' is the text to show (recipient_text)."""
    r = conn.execute("SELECT li.*, l.recipient, l.reason, l.out_day, l.due_day, l.patient_id FROM archive_loan_items li"
                     " JOIN archive_loans l ON l.id = li.loan_id WHERE li.item_id=? AND li.outcome IS NULL"
                     " ORDER BY li.id DESC LIMIT 1", (item_id,)).fetchone()
    if r is None:
        return None
    d = dict(r)
    d["recipient"] = recipient_text(d)
    return d


def _entry_of(it: dict) -> Entry:
    return Entry(it["case_number"], it["kind"], it["mark"], it["slide"])


def _insert_item(conn, user, e: Entry, place_id: int | None, note: str = "") -> int:
    username, name = _uname(user)
    at = _now() if place_id is not None else None
    return conn.execute("INSERT INTO archive_items (case_number, kind, mark, slide, place_id, filed_at, filed_by,"
                        " filed_name, note) VALUES (?,?,?,?,?,?,?,?,?)",
                        (*_key(e), place_id, at, username if at else None, name if at else None,
                         _clean(note) or None)).lastrowid


def file_item(conn, user, place_id: int, e: Entry, note: str = "") -> tuple[int, str]:
    """Stores the block or slide at the place: (item id, 'new' | 'moved' | 'same'). Raises ArchiveError when the
    place is not in use or the item is out on loan (its return is recorded first)."""
    _need_work(user)
    p = place(conn, place_id)
    if p is None or not p["active"]:
        raise ArchiveError("Izaberite mesto čuvanja koje je u upotrebi.")
    old = find_item(conn, e)
    if old is not None:
        out = _open_loan_item(conn, old["id"])
        if out is not None:
            raise ArchiveError(f"{e.text()} je izdat(a) ({out['recipient']}, {day_text(out['out_day'])}): prvo "
                               "evidentirajte povraćaj.")
        if old["place_id"] == place_id and old["status"] == IN_ARCHIVE:
            return old["id"], "same"
    username, name = _uname(user)
    with conn:
        if old is None:
            iid = _insert_item(conn, user, e, place_id, note)
            _log(conn, user, "arhivirano", case_number=e.case, item_id=iid, text=f"{e.text()} → {p['path']}")
            return iid, "new"
        before = place_path(conn, old["place_id"]) or "bez mesta"
        conn.execute("UPDATE archive_items SET place_id=?, status=?, filed_at=?, filed_by=?, filed_name=?,"
                     " note=COALESCE(?, note) WHERE id=?",
                     (place_id, IN_ARCHIVE, _now(), username, name, _clean(note) or None, old["id"]))
        back = " (ponovo u arhivi)" if old["status"] == NOT_RETURNING else ""
        _log(conn, user, "premešteno", case_number=e.case, item_id=old["id"],
             text=f"{e.text()}: {before} → {p['path']}{back}")
    return old["id"], "moved"


def remove_item(conn, user, item_id: int, reason: str) -> None:
    """Takes an item entered by mistake out of the archive; refused once it was ever issued (its loans are kept)."""
    _need_work(user)
    it = item(conn, item_id)
    if it is None:
        raise ArchiveError("Stavka ne postoji.")
    reason = _clean(reason)
    if not reason:
        raise ArchiveError("Upišite razlog (npr. pogrešno skenirano).")
    if conn.execute("SELECT 1 FROM archive_loan_items WHERE item_id=?", (item_id,)).fetchone():
        raise ArchiveError("Materijal koji je bio izdat ostaje u evidenciji (zbog reversa); ne može se ukloniti.")
    e = _entry_of(it)
    with conn:
        conn.execute("DELETE FROM archive_items WHERE id=?", (item_id,))
        _log(conn, user, "uklonjeno", case_number=e.case, item_id=item_id,
             text=f"{e.text()} ({place_path(conn, it['place_id']) or 'bez mesta'}) – razlog: {reason}")


def _state(it: dict, out: dict | None, today: str) -> str:
    if out is not None:
        return S_OVERDUE if out.get("due_day") and out["due_day"] < today else S_OUT
    if it["status"] == NOT_RETURNING:
        return S_GONE
    return S_IN if it["place_id"] is not None else S_NO_PLACE


def _enrich(conn, it: dict, today: str, paths: dict[int, str]) -> dict:
    out = _open_loan_item(conn, it["id"])
    return {**it, "entry": _entry_of(it), "material": material_text(it["kind"], it["mark"], it["slide"]),
            "place": paths.get(it["place_id"], "") if it["place_id"] is not None else "",
            "loan": out, "state": _state(it, out, today), "filed": True}


def _sort_key(it: dict):
    m = it["mark"]
    return (it["case_number"], 0 if m.isdigit() else 1 if m.startswith("EXT") else 2,
            int(m) if m.isdigit() else 0, m, 0 if it["kind"] == BLOCK else 1, it["slide"])


def case_items(conn, case_text: str, today: date | None = None) -> list[dict]:
    """Every block and slide of the case (every number of a range): the filed ones with place, state and loan, and
    the ones whose labels were printed in BRPIS but that were never filed (state S_NOT_FILED, filed False)."""
    nums = casenum.case_numbers(case_text)
    if not nums:
        raise ArchiveError(casenum.check(case_text)[1] or "Upišite broj slučaja.")
    t = (today or date.today()).isoformat()
    paths = {p["id"]: p["path"] for p in places(conn, active_only=False)}
    q = ",".join("?" * len(nums))
    rows = [dict(r) for r in conn.execute(f"SELECT * FROM archive_items WHERE case_number IN ({q})", tuple(nums))]
    out = [_enrich(conn, r, t, paths) for r in rows]
    have = {(r["case_number"], r["kind"], r["mark"], r["slide"]) for r in rows}
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='label_prints'").fetchone():
        from .labels import SLIDE as LABEL_SLIDE
        for number, kind, code, slide in conn.execute(
                f"SELECT DISTINCT number, kind, code, slide FROM label_prints WHERE number IN ({q})", tuple(nums)):
            k = SLIDE if kind == LABEL_SLIDE else BLOCK
            s = int(slide or 0) if k == SLIDE else 0
            if k == SLIDE and not s:
                continue
            if (number, k, code, s) in have:
                continue
            have.add((number, k, code, s))
            out.append({"id": None, "case_number": number, "kind": k, "mark": code, "slide": s, "place_id": None,
                        "status": None, "filed_at": None, "filed_by": None, "filed_name": None, "note": None,
                        "entry": Entry(number, k, code, s), "material": material_text(k, code, s), "place": "",
                        "loan": None, "state": S_NOT_FILED, "filed": False})
    return sorted(out, key=_sort_key)


def place_items(conn, place_id: int, today: date | None = None) -> list[dict]:
    """What is kept at the place and below it."""
    ids = _below(conn, place_id)
    t = (today or date.today()).isoformat()
    paths = {p["id"]: p["path"] for p in places(conn, active_only=False)}
    rows = [dict(r) for r in conn.execute(
        f"SELECT * FROM archive_items WHERE place_id IN ({','.join('?' * len(ids))})", tuple(ids))]
    return sorted((_enrich(conn, r, t, paths) for r in rows), key=_sort_key)


# ---------------------------------------------------------------- loans
def recipient_text(loan_row: dict) -> str:
    """What the windows and the log show as the recipient: for a loan to the patient (C49) the fixed text with the
    hospital patient ID; otherwise the stored recipient (also an older „Zahtev pacijenta” loan, as it was saved)."""
    pid = loan_row.get("patient_id")
    if pid:
        return f"{PATIENT_RECIPIENT} (hospitalni ID {pid})"
    return loan_row.get("recipient") or ""


def _norm_pid(text) -> str:
    s = str(text or "").strip()
    return str(int(s)) if s.isdigit() and int(s) else s


def case_patient_ids(conn, entries: list[Entry]) -> list[str]:
    """The hospital patient IDs of the BRPIS cases the blocks and slides belong to (old material that is not a case
    in BRPIS has none), each once, in order."""
    out: list[str] = []
    for case in dict.fromkeys(e.case for e in entries):
        for cid in _case_ids(conn, case):
            r = conn.execute("SELECT patient_id FROM cases WHERE id=?", (cid,)).fetchone()
            pid = _norm_pid(r[0]) if r else ""
            if pid and pid not in out:
                out.append(pid)
    return out


def _patient_of_loan(conn, entries: list[Entry], typed) -> str:
    """C49: the hospital patient ID a loan to the patient is issued to: the one of the cases; typed by hand only for
    old material that is not a case in BRPIS. Raises ArchiveError."""
    known = case_patient_ids(conn, entries)
    if len(known) > 1:
        raise ArchiveError("Materijal pripada različitim pacijentima (hospitalni ID " + ", ".join(known) + "): "
                           "na zahtev pacijenta izdaje se materijal jednog pacijenta po reversu.")
    t = str(typed or "").strip()
    if known:
        if t and _norm_pid(t) != known[0]:
            raise ArchiveError(f"Upisani hospitalni ID ({t}) nije ID pacijenta ovog slučaja ({known[0]}).")
        return known[0]
    if not t:
        raise ArchiveError("Slučaj nije u BRPIS-u: upišite hospitalni ID pacijenta.")
    try:
        return imaging.patient_id(t)
    except imaging.ImagingError as e:
        raise ArchiveError(str(e)) from None


def create_loan(conn, user, entries: list[Entry], recipient: str, reason: str, out_day=None, due_day=None,
                note: str = "", patient_id: str = "", identity_checked: bool = False) -> int:
    """One issue with one or more blocks / slides. An item not filed yet is entered without a place. Refused when
    an item is already out or marked „ne vraća se”.

    C49: for the reason „Zahtev pacijenta” the recipient text is not used: the loan keeps PATIENT_RECIPIENT, the
    hospital patient ID of the case (patient_id: needed only for material that is not a case in BRPIS) and the
    required identity_checked („identitet proveren”)."""
    _need_work(user)
    to_patient = reason == PATIENT_REASON
    if to_patient:
        recipient = PATIENT_RECIPIENT
    else:
        recipient = _clean(recipient, 200)
        if not recipient:
            raise ArchiveError("Upišite primaoca (ustanova ili član osoblja).")
    if reason not in REASONS:
        raise ArchiveError("Izaberite razlog izdavanja.")
    out = parse_day(out_day, "Datum izdavanja") or date.today().isoformat()
    due = parse_day(due_day, "Rok povraćaja")
    if due is not None and due < out:
        raise ArchiveError("Rok povraćaja ne može biti pre datuma izdavanja.")
    uniq: list[Entry] = []
    for e in entries:
        if e not in uniq:
            uniq.append(e)
    if not uniq:
        raise ArchiveError("Dodajte bar jedan kalup ili pločicu.")
    if len(uniq) > MAX_ITEMS:
        raise ArchiveError(f"Jedno izdavanje može imati najviše {MAX_ITEMS} stavki.")
    pid = None
    if to_patient:
        pid = _patient_of_loan(conn, uniq, patient_id)
        if not identity_checked:
            raise ArchiveError("Potvrdite da je identitet pacijenta (ili lica koje je pacijent ovlastio) proveren.")
    shown = recipient_text({"recipient": recipient, "patient_id": pid})
    for e in uniq:
        it = find_item(conn, e)
        if it is None:
            continue
        o = _open_loan_item(conn, it["id"])
        if o is not None:
            raise ArchiveError(f"{e.text()} je već izdat(a) ({o['recipient']}, {day_text(o['out_day'])}).")
        if it["status"] == NOT_RETURNING:
            raise ArchiveError(f"{e.text()} je označen(a) kao „ne vraća se”.")
    username, name = _uname(user)
    try:
        with conn:
            lid = conn.execute("INSERT INTO archive_loans (recipient, reason, out_day, due_day, note, created_at,"
                               " created_by, created_name, patient_id, identity_checked) VALUES (?,?,?,?,?,?,?,?,?,?)",
                               (recipient, reason, out, due, _clean(note) or None, _now(), username, name, pid,
                                1 if to_patient else 0)).lastrowid
            for e in uniq:
                # ARCH1: checked again after the first write, so a second PC issuing the same block waits for this
                # transaction and then sees the loan (the check above only spares the typing)
                it = find_item(conn, e)
                if it is not None and (o := _open_loan_item(conn, it["id"])) is not None:
                    raise ArchiveError(f"{e.text()} je upravo izdat(a) na drugom računaru ({o['recipient']}, "
                                       f"{day_text(o['out_day'])}).")
                iid = it["id"] if it else _insert_item(conn, user, e, None)
                conn.execute("INSERT INTO archive_loan_items (loan_id, item_id) VALUES (?,?)", (lid, iid))
                due_t = f", rok {day_text(due)}" if due else ""
                _log(conn, user, "izdato", case_number=e.case, item_id=iid, loan_id=lid,
                     text=f"{e.text()} → {shown} ({REASONS[reason]}), izdato {day_text(out)}{due_t} – revers {lid}"
                          + (", identitet proveren" if to_patient else ""))
    except storage.IntegrityErrors:
        raise ArchiveError("Neki od izabranih kalupa ili pločica je upravo izdat na drugom računaru – pogledajte "
                           "spisak izdatog i pokušajte ponovo.") from None
    return lid


def loan(conn, loan_id: int, today: date | None = None) -> dict | None:
    r = conn.execute("SELECT * FROM archive_loans WHERE id=?", (loan_id,)).fetchone()
    if r is None:
        return None
    t = (today or date.today()).isoformat()
    d = dict(r)
    d["recipient_text"] = recipient_text(d)
    items = [dict(x) for x in conn.execute(
        "SELECT li.*, i.case_number, i.kind, i.mark, i.slide, i.place_id FROM archive_loan_items li"
        " JOIN archive_items i ON i.id = li.item_id WHERE li.loan_id=? ORDER BY li.id", (loan_id,))]
    for x in items:
        x["material"] = material_text(x["kind"], x["mark"], x["slide"])
        x["entry"] = _entry_of(x)
    d["items"] = sorted(items, key=_sort_key)
    d["open_items"] = sum(1 for x in items if x["outcome"] is None)
    d["overdue"] = bool(d["open_items"] and d["due_day"] and d["due_day"] < t)
    d["cases"] = sorted({x["case_number"] for x in items}, key=_case_sort)
    return d


def _case_sort(n: str):
    k = casenum.parse(n, saved=True)
    return (k.year, k.first) if k else (0, 0)


def loans(conn, open_only: bool = True, today: date | None = None, text: str = "") -> list[dict]:
    """The issues, newest first; open_only: those with something still out. text: a PH number, part of the
    recipient or a hospital patient ID."""
    sql = "SELECT id FROM archive_loans" + (" WHERE closed_at IS NULL" if open_only else "") + " ORDER BY id DESC"
    out = [loan(conn, r[0], today) for r in conn.execute(sql)]
    t = _clean(text).lower()
    if t:
        num = casenum.first_key(t)
        out = [x for x in out if t in x["recipient_text"].lower() or (num and num in x["cases"])]
    return out


def overdue_count(conn, today: date | None = None) -> int:
    t = (today or date.today()).isoformat()
    return conn.execute("SELECT COUNT(*) FROM archive_loans WHERE closed_at IS NULL AND due_day IS NOT NULL"
                        " AND due_day < ?", (t,)).fetchone()[0]


def _close_if_done(conn, loan_id: int) -> None:
    if not conn.execute("SELECT 1 FROM archive_loan_items WHERE loan_id=? AND outcome IS NULL", (loan_id,)).fetchone():
        conn.execute("UPDATE archive_loans SET closed_at=? WHERE id=? AND closed_at IS NULL", (_now(), loan_id))


def _resolve(conn, user, loan_item_ids: list[int], outcome: str, day=None, note: str = "") -> int:
    _need_work(user)
    d = parse_day(day, "Datum") or date.today().isoformat()
    username, name = _uname(user)
    rows = []
    for lid in dict.fromkeys(loan_item_ids):
        r = conn.execute("SELECT li.*, l.recipient, l.out_day, l.patient_id FROM archive_loan_items li"
                         " JOIN archive_loans l ON l.id = li.loan_id WHERE li.id=?", (lid,)).fetchone()
        if r is None:
            raise ArchiveError("Stavka izdavanja ne postoji.")
        if r["outcome"] is not None:
            continue
        if d < r["out_day"]:
            raise ArchiveError("Datum povraćaja ne može biti pre datuma izdavanja.")
        r = dict(r)
        r["recipient"] = recipient_text(r)
        rows.append(r)
    if outcome == NOT_RETURNING and not _clean(note):
        raise ArchiveError("Upišite zašto se materijal ne vraća (npr. potrošen za molekularnu analizu, zadržan).")
    with conn:
        for r in rows:
            it = item(conn, r["item_id"])
            e = _entry_of(it)
            cur = conn.execute("UPDATE archive_loan_items SET outcome=?, outcome_day=?, outcome_at=?, outcome_by=?,"
                               " outcome_name=?, note=? WHERE id=? AND outcome IS NULL",
                               (outcome, d, _now(), username, name, _clean(note) or None, r["id"]))
            if cur.rowcount != 1:
                continue                       # recorded on another PC at the same moment: logged there
            if outcome == NOT_RETURNING:
                conn.execute("UPDATE archive_items SET status=? WHERE id=?", (NOT_RETURNING, it["id"]))
                _log(conn, user, "ne vraća se", case_number=e.case, item_id=it["id"], loan_id=r["loan_id"],
                     text=f"{e.text()} ({r['recipient']}) – {_clean(note)}")
            else:
                where = place_path(conn, it["place_id"])
                back = f", vraćeno na mesto {where}" if where else ", mesto nije upisano – arhivirajte ga"
                _log(conn, user, "vraćeno", case_number=e.case, item_id=it["id"], loan_id=r["loan_id"],
                     text=f"{e.text()} od {r['recipient']} {day_text(d)}{back}"
                          + (f" – {_clean(note)}" if _clean(note) else ""))
            _close_if_done(conn, r["loan_id"])
    return len(rows)


def return_items(conn, user, loan_item_ids: list[int], day=None, note: str = "") -> int:
    """Records the return of the items (each back at its place); returns how many were still out."""
    return _resolve(conn, user, loan_item_ids, RETURNED, day, note)


def mark_not_returning(conn, user, loan_item_ids: list[int], note: str, day=None) -> int:
    """The items stay with the recipient or were used up („ne vraća se”)."""
    return _resolve(conn, user, loan_item_ids, NOT_RETURNING, day, note)


def return_scanned(conn, user, e: Entry, day=None) -> dict:
    """The return of a scanned (or typed) item, whichever loan it is out on: its open loan line (with recipient)."""
    _need_work(user)
    it = find_item(conn, e)
    out = _open_loan_item(conn, it["id"]) if it else None
    if out is None:
        raise ArchiveError(f"{e.text()} nije izdat(a).")
    # ARCH1: a block lent twice before the rule existed comes back on every open line at once
    lines = [r[0] for r in conn.execute("SELECT id FROM archive_loan_items WHERE item_id=? AND outcome IS NULL",
                                        (it["id"],))]
    return_items(conn, user, lines, day)
    return out


# ---------------------------------------------------------------- the receipt („Revers”)
def revers_html(conn, loan_id: int, today: date | None = None) -> str:
    """The receipt of one issue for the printer: PH numbers, items, recipient, reason, dates, signature lines.
    Only PH numbers and, for a loan to the patient (C49), the fixed text with the hospital patient ID: no name."""
    d = loan(conn, loan_id, today)
    if d is None:
        raise ArchiveError("Izdavanje ne postoji.")
    e = html.escape
    if d.get("patient_id"):
        who = (f"<b>{PATIENT_RECIPIENT}</b>, hospitalni ID pacijenta: <b>{e(d['patient_id'])}</b> "
               "(lično ili lice koje je pacijent ovlastio)")
    else:
        who = f"<b>{e(d['recipient'])}</b>"
    rows = [("Broj reversa", f"<b>{d['id']}</b>"),
            ("Primalac", who),
            ("Razlog", e(REASONS.get(d["reason"], d["reason"]))),
            ("Datum izdavanja", f"<b>{day_text(d['out_day'])}</b>"),
            ("Rok povraćaja", f"<b>{day_text(d['due_day'])}</b>" if d["due_day"] else "nije određen"),
            ("Izdao", e(d.get("created_name") or d.get("created_by") or ""))]
    if d.get("patient_id"):
        rows.append(("Identitet", "proveren pri izdavanju" if d.get("identity_checked") else "nije potvrđen"))
    if d.get("note"):
        rows.append(("Napomena", e(d["note"])))
    head = "".join(f"<tr><td width='26%' valign='top'>{k}:</td><td valign='top'>{v}</td></tr>" for k, v in rows)
    lines = []
    for i, x in enumerate(d["items"], 1):
        if x["outcome"] == RETURNED:
            st = f"vraćeno {day_text(x['outcome_day'])}"
        elif x["outcome"] == NOT_RETURNING:
            st = "ne vraća se"
        else:
            st = ""
        lines.append(f"<tr><td>{i}.</td><td><b>{e(x['case_number'])}</b></td><td>{e(x['material'])}</td>"
                     f"<td>{e(st)}</td></tr>")
    blank = "_" * 28
    return ("<html><body>"
            f"<h2 style='margin-bottom:2px'>REVERS – izdavanje parafinskih kalupa i pločica</h2>"
            f"<p style='margin-top:0'>Patološki informacioni sistem BRPIS · {TITLE}</p>"
            f"<table width='100%' cellspacing='0' cellpadding='3'>{head}</table>"
            f"<h3>Materijal ({len(d['items'])})</h3>"
            "<table width='100%' border='1' cellspacing='0' cellpadding='4'>"
            "<tr><th width='6%'>#</th><th width='22%'>PH broj</th><th>Materijal</th><th width='24%'>Povraćaj</th></tr>"
            + "".join(lines) + "</table>"
            "<p>Primalac potvrđuje da je preuzeo navedeni materijal i obavezuje se da ga vrati do roka povraćaja, "
            "osim materijala koji je označen da se ne vraća.</p><br>"
            "<table width='100%' cellspacing='0' cellpadding='10'>"
            f"<tr><td>Izdao: {blank}</td><td>Preuzeo: {blank}</td></tr>"
            f"<tr><td>Datum: {blank}</td><td>Datum: {blank}</td></tr>"
            f"<tr><td>Vratio: {blank}</td><td>Primio u arhivu: {blank}</td></tr>"
            "</table></body></html>")
