"""Spoljašnji materijal: FFPE material (paraffin blocks and slides) that comes from outside the Institute.

The workplace „Spoljašnji materijal” (workplace.EXTERNAL) receives it one case at a time, in a fixed order:
1. the protocol number, given by hand (casenum rules: nnnn/yy or a range nnnn-nnnn/yy);
2. only after the number, the kind of request (KINDS: Konsultacija, Revizija, Drugo mišljenje, Imunohistohemija);
3. the slide and cassette numbers as the sending laboratory marked them, and how many slides and blocks came;
4. who sent it: a laboratory, hospital or clinic from the list of senders (external_senders);
5. „Predato Histolabu”: the receipt is written with who and when, and Histolab gets a card on its board
   (a lab_orders row of the analysis SERVICE, kind "external"), which it takes and finishes like any other.

No patient names or admission numbers are kept (v0.32): only the protocol number and, when there is one, the
hospital patient ID. The receipt is written in one transaction together with its card, or not at all.

The list of senders is seeded once from sinoptik/data/spoljasnje_ustanove.json (official public registers of health
institutions in AP Vojvodina, each entry with its source; the file says which registers and when). After that it
lives in the shared database: the Administrator adds, renames and switches entries off, and a sender typed at the
reception that is not on the list is added to it (kept for next time). A newer data file adds only the names the
database does not have yet; it never brings back an entry the Administrator switched off.

Tables are made when first needed (CREATE IF NOT EXISTS at every start), like ocr3_queue: no schema bump.
No Qt here, so it can be tested on its own.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

from . import casenum, storage

KINDS = {"konsultacija": "Konsultacija", "revizija": "Revizija", "drugo_misljenje": "Drugo mišljenje",
         "ihc": "Imunohistohemija"}
SERVICE = "Spoljašnji materijal"     # the analysis as the Histolab card names it
ORDER_KIND = "external"              # lab_orders.kind of such a card
LAB = "histo"                        # everything received goes to Histolab first
MAX_TEXT = 200                       # a sender's name, the marks of the slides or of the blocks
MAX_COUNT = 500                      # slides or blocks in one receipt
MAX_PATIENT_ID = 40
DATA_FILE = Path(__file__).resolve().parent / "data" / "spoljasnje_ustanove.json"
SEED_KEY = "external_senders_seed"   # settings: the version of the data file that was seeded last
TYPED_SOURCE = "upisano"             # external_senders.source of a sender typed at the reception
ADDED_SOURCE = "administrator"       # ... and of one the Administrator added in the dialog
SENDER_KINDS = {"klinicki_centar": "klinički centar", "institut": "institut", "opsta_bolnica": "opšta bolnica",
                "specijalna_bolnica": "specijalna bolnica", "zavod": "zavod", "dom_zdravlja": "dom zdravlja",
                "privatna_laboratorija": "privatna laboratorija", "drugo": "drugo"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS external_senders (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    name      TEXT NOT NULL UNIQUE COLLATE NOCASE,   -- the official full name
    short     TEXT,                                  -- a common short name (UKCV)
    place     TEXT,                                  -- town
    district  TEXT,                                  -- okrug
    kind      TEXT,                                  -- SENDER_KINDS
    source    TEXT,                                  -- id of a source of the data file | upisano | administrator
    active    INTEGER NOT NULL DEFAULT 1,            -- 0 = off the list (kept for the old receipts)
    added_by  TEXT,
    added_at  TEXT
);
CREATE TABLE IF NOT EXISTS external_cases (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    case_number  TEXT NOT NULL,          -- the protocol number as written (110/26 or 110-114/26)
    year         INTEGER NOT NULL,       -- four digits
    first        INTEGER NOT NULL,       -- the first and the last number of a range (the same for one number)
    last         INTEGER NOT NULL,
    kind         TEXT NOT NULL,          -- KINDS
    patient_id   TEXT,                   -- hospital patient ID, when there is one (never a name)
    slide_marks  TEXT,                   -- slide numbers as the sending laboratory marked them
    block_marks  TEXT,                   -- cassette (block) numbers as marked
    slides       INTEGER NOT NULL DEFAULT 0,   -- how many slides came
    blocks       INTEGER NOT NULL DEFAULT 0,   -- how many blocks came
    sender_id    INTEGER,
    sender       TEXT NOT NULL,          -- the sender's name as it stood (the list may change later)
    handed_by    TEXT,                   -- „Predato Histolabu”: who …
    handed_name  TEXT,
    handed_at    TEXT,                   -- … and when (local time)
    order_id     INTEGER,                -- the Histolab card (lab_orders.id)
    hitno        INTEGER NOT NULL DEFAULT 0    -- schema 21; unused: the mark lives on the Histolab card (of_day)
);
CREATE INDEX IF NOT EXISTS idx_external_cases_number ON external_cases(year, first, last);
CREATE INDEX IF NOT EXISTS idx_external_cases_day ON external_cases(handed_at);
CREATE INDEX IF NOT EXISTS idx_external_cases_order ON external_cases(order_id);
"""


class ExternalError(Exception):
    """A message for the user (Serbian)."""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _line(text) -> str:
    return " ".join(str(text or "").split())


def _need(user, what: str = "Prijem spoljašnjeg materijala radi laboratorijski tehničar (ili administrator).") -> None:
    if user is not None and not user.can("external"):
        from .auth import AuthError
        raise AuthError(what)


def _no_table(e: BaseException) -> bool:
    """EXT1: only "this table is not in this database" (an old copy of the database) is answered quietly; a busy or
    unreachable database, or a fault of the program, is raised to the window, which says so."""
    return isinstance(e, storage.OperationalErrors) and "no such table" in str(e).lower()


def _admin(user) -> None:
    if user is not None and not user.can("manage"):
        from .auth import AuthError
        raise AuthError("Spisak ustanova uređuje administrator.")


# ---------------------------------------------------------------- set-up
def create(conn, seed: bool = True) -> None:
    conn.executescript(SCHEMA)
    if seed:
        seed_senders(conn)


def load_data(path: Path | None = None) -> dict:
    """The shipped list of senders: {"verzija", "izvori": [...], "ustanove": [...]} ({} when it is missing)."""
    try:
        return json.loads(Path(path or DATA_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _setting(conn, key: str) -> str | None:
    try:
        r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    except storage.OperationalErrors as e:
        if not _no_table(e):               # EXT1: a busy or unreachable database is not "no settings"
            raise
        return None
    return r[0] if r else None


def seed_senders(conn, path: Path | None = None, force: bool = False) -> int:
    """Adds the names of the data file that the database does not have yet, once per version of the file
    (force: again, e.g. the Administrator's „Dopuni sa spiska”). Returns how many were added."""
    data = load_data(path)
    version = str(data.get("verzija") or "")
    if not data.get("ustanove") or (not force and version and _setting(conn, SEED_KEY) == version):
        return 0
    now = _now()
    added = 0
    with conn:
        for u in data["ustanove"]:
            name = _line(u.get("naziv"))[:MAX_TEXT]
            if not name:
                continue
            cur = conn.execute(
                "INSERT OR IGNORE INTO external_senders (name, short, place, district, kind, source, added_by,"
                " added_at) VALUES (?,?,?,?,?,?,?,?)",
                (name, _line(u.get("kratko")) or None, _line(u.get("mesto")) or None, _line(u.get("okrug")) or None,
                 u.get("vrsta") if u.get("vrsta") in SENDER_KINDS else None, _line(u.get("izvor")) or None,
                 None, now))
            added += cur.rowcount
        try:
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (SEED_KEY, version))
        except storage.OperationalErrors as e:   # no settings table (an old copy): seeded every time, harmless
            if not _no_table(e):
                raise
    return added


def sources(path: Path | None = None) -> list[dict]:
    """The registers the shipped list comes from, for the Administrator's dialog."""
    return list(load_data(path).get("izvori") or [])


# ---------------------------------------------------------------- senders
def senders(conn, active_only: bool = True) -> list[dict]:
    rows = conn.execute("SELECT * FROM external_senders" + (" WHERE active=1" if active_only else "")
                        + " ORDER BY name COLLATE NOCASE").fetchall()
    return [dict(r) for r in rows]


def sender_label(s: dict) -> str:
    """What the drop-down shows: „Opšta bolnica Subotica – Subotica” (the town only when the name lacks it)."""
    name = s["name"]
    place = s.get("place") or ""
    if s.get("short") and s["short"].casefold() not in name.casefold():
        name = f"{name} ({s['short']})"
    return f"{name} – {place}" if place and place.casefold() not in name.casefold() else name


def find_sender(conn, text: str) -> dict | None:
    """A sender by its name or by the label the drop-down showed (case does not matter)."""
    t = _line(text)
    if not t:
        return None
    r = conn.execute("SELECT * FROM external_senders WHERE name=? COLLATE NOCASE", (t,)).fetchone()
    if r:
        return dict(r)
    for s in senders(conn, active_only=False):
        if sender_label(s).casefold() == t.casefold():
            return s
    return None


def add_sender(conn, name: str, user=None, *, place: str = "", short: str = "", kind: str = "",
               source: str = ADDED_SOURCE) -> int:
    """A new sender (the Administrator, or – source TYPED_SOURCE – the reception for a name not on the list).
    A name already on the list returns its id (and puts it back on the list when it was off)."""
    if source == TYPED_SOURCE:             # EXT1: the reception adds a typed name, the Administrator anything else
        _need(user)
    else:
        _admin(user)
    name = _line(name)
    if not name:
        raise ExternalError("Upišite naziv ustanove.")
    if len(name) > MAX_TEXT:
        raise ExternalError(f"Naziv ustanove može imati najviše {MAX_TEXT} znakova.")
    have = find_sender(conn, name)
    if have is not None:
        if not have["active"]:
            with conn:
                conn.execute("UPDATE external_senders SET active=1 WHERE id=?", (have["id"],))
        return have["id"]
    with conn:
        cur = conn.execute(
            "INSERT INTO external_senders (name, short, place, kind, source, added_by, added_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (name, _line(short)[:MAX_TEXT] or None, _line(place)[:MAX_TEXT] or None,
             kind if kind in SENDER_KINDS else None, source, user.username if user else None, _now()))
    return cur.lastrowid


def edit_sender(conn, sender_id: int, user=None, *, name: str, place: str = "", short: str = "") -> None:
    """Administrator: corrects the name, the town or the short name. Old receipts keep the name they had."""
    _admin(user)
    name = _line(name)
    if not name:
        raise ExternalError("Upišite naziv ustanove.")
    if len(name) > MAX_TEXT:
        raise ExternalError(f"Naziv ustanove može imati najviše {MAX_TEXT} znakova.")
    other = find_sender(conn, name)
    if other is not None and other["id"] != sender_id:
        raise ExternalError(f"Ustanova „{other['name']}” je već na spisku.")
    with conn:
        conn.execute("UPDATE external_senders SET name=?, place=?, short=? WHERE id=?",
                     (name, _line(place)[:MAX_TEXT] or None, _line(short)[:MAX_TEXT] or None, sender_id))


def set_sender_active(conn, sender_id: int, active: bool, user=None) -> None:
    """Administrator: takes a sender off the drop-down (or puts it back). Nothing is ever deleted."""
    _admin(user)
    with conn:
        conn.execute("UPDATE external_senders SET active=? WHERE id=?", (1 if active else 0, sender_id))


# ---------------------------------------------------------------- the protocol number
def received_with(conn, k: casenum.CaseNo) -> list[dict]:
    """Receipts that share at least one number with k."""
    return [dict(r) for r in conn.execute(
        "SELECT * FROM external_cases WHERE year=? AND first<=? AND last>=? ORDER BY id", (k.year, k.last, k.first))]


def _cases_with(conn, k: casenum.CaseNo) -> list[str]:
    try:
        return [r[0] for r in conn.execute(
            "SELECT DISTINCT c.case_number FROM cases c JOIN case_nums n ON n.case_id=c.id"
            " WHERE n.year=? AND n.num BETWEEN ? AND ? ORDER BY c.id", (k.year, k.first, k.last))]
    except storage.OperationalErrors as e:   # an old copy of the database without the cases tables
        if not _no_table(e):
            raise
        return []


def check_number(conn, text: str) -> tuple[casenum.CaseNo | None, str, str]:
    """(number, error, warning). error: the number cannot be used (wrong form, or that number was already
    received as external material). warning: a Sinoptik case already has that number – the user decides."""
    k, why = casenum.check(text)
    if k is None:
        return None, why, ""
    before = received_with(conn, k)
    if before:
        b = before[0]
        return None, (f"Broj {b['case_number']} je već dat spoljašnjem materijalu ({KINDS.get(b['kind'], b['kind'])}, "
                      f"{b['sender']}, predato {fmt_dt(b['handed_at'])}). Proverite broj."), ""
    cases = _cases_with(conn, k)
    warn = (f"U BRPIS-u već postoji slučaj sa brojem {', '.join(cases)}. Da li je broj dobar?" if cases else "")
    return k, "", warn


def fmt_dt(iso: str | None) -> str:
    if not iso or len(iso) < 16:
        return ""
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}. {iso[11:16]}"


def _count(value, what: str) -> int:
    try:
        n = int(value or 0)
    except (TypeError, ValueError):
        raise ExternalError(f"Broj primljenih {what} nije ispravan.") from None
    if not 0 <= n <= MAX_COUNT:
        raise ExternalError(f"Broj primljenih {what} mora biti od 0 do {MAX_COUNT}.")
    return n


# ---------------------------------------------------------------- „Predato Histolabu”
def hand_over(conn, user, *, number: str, kind: str, sender: str, slide_marks: str = "", block_marks: str = "",
              slides: int = 0, blocks: int = 0, patient_id: str = "", existing_case_ok: bool = False) -> dict:
    """Writes the receipt and Histolab's card together. existing_case_ok: the user confirmed a number that a
    Sinoptik case already has (check_number's warning). Returns the receipt (with order_id)."""
    _need(user)
    k, error, warning = check_number(conn, number)
    if k is None:
        raise ExternalError(error)
    if warning and not existing_case_ok:
        raise ExternalError(warning)
    if kind not in KINDS:
        raise ExternalError("Izaberite vrstu: " + ", ".join(KINDS.values()) + ".")
    slide_marks, block_marks = _line(slide_marks), _line(block_marks)
    for text, what in ((slide_marks, "pločica"), (block_marks, "kalupa")):
        if len(text) > MAX_TEXT:
            raise ExternalError(f"Oznake {what} mogu imati najviše {MAX_TEXT} znakova.")
    slides, blocks = _count(slides, "pločica"), _count(blocks, "kalupa")
    if not slides and not blocks:
        raise ExternalError("Upišite koliko je pločica i/ili kalupa primljeno.")
    if not slide_marks and not block_marks:
        raise ExternalError("Upišite broj pločice ili kalupa kako ga je označila ustanova koja šalje.")
    patient_id = _line(patient_id)
    if len(patient_id) > MAX_PATIENT_ID:
        raise ExternalError(f"ID pacijenta može imati najviše {MAX_PATIENT_ID} znakova.")
    sender = _line(sender)
    if not sender:
        raise ExternalError("Izaberite ili upišite ustanovu koja šalje materijal.")
    s = find_sender(conn, sender)
    sender_id = s["id"] if s else add_sender(conn, sender, user, source=TYPED_SOURCE)
    s = s or find_sender(conn, sender)
    if s and not s["active"]:
        with conn:
            conn.execute("UPDATE external_senders SET active=1 WHERE id=?", (sender_id,))
    name = s["name"] if s else sender
    now = _now()
    who = (user.username if user else None, user.display if user else None)
    block_line = block_marks or (f"{blocks} kom." if blocks else "")
    with conn:
        cur = conn.execute(
            "INSERT INTO lab_orders (case_id, patient_id, case_number, pathologist, pathologist_user, organ, block,"
            " service_id, service, kind, lab, status, ordered_by, ordered_name, ordered_at, request)"
            " VALUES (NULL,?,?,NULL,NULL,NULL,?,NULL,?,?,?,'ordered',?,?,?,?)",
            (patient_id, k.text(), block_line or None, SERVICE, ORDER_KIND, LAB, *who, now, KINDS[kind]))
        order_id = cur.lastrowid
        cur = conn.execute(
            "INSERT INTO external_cases (case_number, year, first, last, kind, patient_id, slide_marks, block_marks,"
            " slides, blocks, sender_id, sender, handed_by, handed_name, handed_at, order_id)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (k.text(), k.year, k.first, k.last, kind, patient_id or None, slide_marks or None, block_marks or None,
             slides, blocks, sender_id, name, *who, now, order_id))
        receipt_id = cur.lastrowid
        # the board refreshes on a new lab_log row (live.LAB)
        conn.execute("INSERT INTO lab_log (order_id, at, action, user, name, detail) VALUES (?,?,?,?,?,?)",
                     (order_id, now, "spoljašnji materijal predat", *who,
                      f"{KINDS[kind]} · {name} · {received_text({'slides': slides, 'blocks': blocks})}"))
    return get(conn, receipt_id)


# ---------------------------------------------------------------- reading
def get(conn, receipt_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM external_cases WHERE id=?", (receipt_id,)).fetchone()
    return dict(r) if r else None


URGENT = "urgent"    # of_day: the receipt's Histolab card is open and marked „Hitno” (lab_orders.hitno)


def of_day(conn, day: str | None = None) -> list[dict]:
    """The receipts handed over on that day (today when None), newest first – those whose Histolab card is open and
    marked „Hitno” (Hitno part B) on top, with r[URGENT] true. The mark is read from the card every time, never
    copied, so the two cannot drift apart."""
    day = day or date.today().isoformat()
    try:
        rows = conn.execute(
            "SELECT e.*, COALESCE(o.hitno = 1 AND o.status IN ('proposed', 'ordered', 'working'), 0) AS urgent "
            "FROM external_cases e LEFT JOIN lab_orders o ON o.id = e.order_id "
            "WHERE substr(e.handed_at, 1, 10)=? ORDER BY urgent DESC, e.handed_at DESC, e.id DESC", (day,)).fetchall()
    except storage.OperationalErrors as e:   # no lab_orders table (an old copy of the database)
        if not _no_table(e):               # EXT1: a busy database must not drop the Hitno mark silently
            raise
        rows = conn.execute("SELECT *, 0 AS urgent FROM external_cases WHERE substr(handed_at, 1, 10)=? "
                            "ORDER BY handed_at DESC, id DESC", (day,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d[URGENT] = bool(d.get(URGENT))
        out.append(d)
    return out


def for_orders(conn, order_ids) -> dict[int, dict]:
    """The receipt of each Histolab card (lab.Lab._rows adds it to the order as order["external"])."""
    ids = [i for i in order_ids if i is not None]
    out: dict[int, dict] = {}
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        try:
            rows = conn.execute(f"SELECT * FROM external_cases WHERE order_id IN ({','.join('?' * len(part))})", part)
        except storage.OperationalErrors as e:   # the table is not there (an old copy of the database)
            if not _no_table(e):           # EXT1: a busy database must not drop the receipt from the cards
                raise
            return out
        for r in rows:
            out[r["order_id"]] = dict(r)
    return out


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def received_text(r: dict) -> str:
    """„3 pločice, 2 kalupa”."""
    parts = []
    if r.get("slides"):
        parts.append(f"{r['slides']} {_plural(r['slides'], 'pločica', 'pločice', 'pločica')}")
    if r.get("blocks"):
        parts.append(f"{r['blocks']} {_plural(r['blocks'], 'kalup', 'kalupa', 'kalupa')}")
    return ", ".join(parts) or "–"


def marks_text(r: dict) -> str:
    """„pločice: A1, A2 · kalupi: A1, A2” (one line when both are the same)."""
    s, b = r.get("slide_marks") or "", r.get("block_marks") or ""
    if s and s == b:
        return f"pločica i kalup: {s}"
    return " · ".join(p for p in (f"pločice: {s}" if s else "", f"kalupi: {b}" if b else "") if p)
