"""„Hemikalije” – the laboratory's register of hazardous chemicals (L13, coordinator's design of 4 Dec 2026).

Formalin, xylene, alcohols, acids, stains: what the laboratory keeps, how dangerous it is, where it stands, whether
its safety data sheet (bezbednosni list, BL) is there and current, how much came in and went out, and how much was
handed over as hazardous waste. This register is about hazard, the safety data sheet and waste; the quantities of
consumables in general are another register („Zalihe…”, draft PR 112), and nothing here depends on it.

    chem_items     a chemical: name, CAS number, signal word, GHS pictograms and H / P statements (codes from the
                   fixed list in data/hemikalije.json), storage place and conditions, the largest quantity kept and
                   its unit, the responsible person, notes, in use or not. A small starter list of common laboratory
                   chemicals ships with the program, inserted once and none of them in use.
    chem_sds       the safety data sheets of a chemical: PDF files kept as blobs in the database (the database is on
                   the share every PC reaches), each with its issue date. The newest issue date is the current one.
    chem_moves     append-only movements: received (quantity, lot, expiry, supplier), opened, used up, handed over as
                   waste (quantity, waste category, who took it, document number), each with the day, the place, who
                   booked it and when. A mistake is never changed or deleted: a cancelling row (storno, with a
                   reason) points at it, and every view leaves both out.
    chem_item_log  append-only: who changed which field of the register, and safety data sheets added or removed.

Quantities: per chemical and place = received − used up − waste taken from stock (a waste row says whether it came
from stock, e.g. an expired unopened bottle, or is used material such as spent formalin). Per lot the same, with
the lot's expiry; a lot with something left and an expiry within the Administrator's number of days (WARN_KEY) or
past counts in the quiet counter, as do chemicals in use without a safety data sheet or with one older than the
Administrator's number of years (SDS_YEARS_KEY), and chemicals above their largest quantity.

Rights: everyone at the laboratory board reads and books movements (lab_work); the Administrator edits the register
(permission chem_manage), and so do the laboratory users the Administrator names (MANAGERS_KEY). Nothing here
blocks laboratory work: a quantity below zero is shown for checking, never refused.

The tables are made at every start with CREATE TABLE IF NOT EXISTS (no schema number of their own). No Qt here: the
windows are in sinoptik/ui/chemicals.py.
"""
from __future__ import annotations

import json
import re
import socket
from datetime import date, datetime, timedelta
from pathlib import Path
from . import documents as doc_kinds
from . import numbering, xlsx_out

ONE = "Hemikalije – registar opasnih hemikalija"
BUTTON = "Hemikalije…"
BUTTON_TIP = ("Registar opasnih hemikalija: GHS oznake, bezbednosni listovi, mesto čuvanja, prijem, utrošak, "
              "rok trajanja i predaja otpada, izvoz u Excel")

DATA = Path(__file__).resolve().parent / "data" / "hemikalije.json"

KINDS = {"prijem": "Primljeno", "otvoreno": "Otvoreno", "utroseno": "Utrošeno", "otpad": "Predato kao otpad",
         "storno": "Poništen unos"}
BOOKABLE = ("prijem", "otvoreno", "utroseno", "otpad")
SIGNALS = ("Opasnost", "Pažnja")
SDS_RULES = "Merodavan je bezbednosni list dobavljača: piktograme, reč upozorenja i H/P oznake upišite prema njemu."
OTHER_WASTE = "Drugo (upisati u napomenu)"

WARN_KEY = "chem_warn_days"          # settings: days before a lot's expiry from which it counts (default 30)
DEFAULT_WARN_DAYS = 30
MIN_WARN_DAYS, MAX_WARN_DAYS = 0, 365
SDS_YEARS_KEY = "chem_sds_years"     # settings: a safety data sheet older than this many years counts (default 3)
DEFAULT_SDS_YEARS = 3
MIN_SDS_YEARS, MAX_SDS_YEARS = 1, 10
MANAGERS_KEY = "chem_managers"       # settings: usernames (one per line) who edit the register besides the Admin
SEEDED_KEY = "chem_seeded"           # settings: "1" once the starter list was inserted (never again)
PERMISSION = "chem_manage"
NC_PLACE = "other"                   # nonconformance.PLACES (draft PR 106): a spill is not a bench's work
NC_SOURCE = "chem"

MAX_SHORT = 120
MAX_TEXT = 2000
MAX_DOC_BYTES = 25 * 1024 * 1024
MAX_QTY = 1_000_000

ITEM_FIELDS = ("name", "cas", "signal", "pictograms", "hazard", "precaution", "storage_place",
               "storage_conditions", "max_qty", "unit", "responsible", "notes")
LIST_FIELDS = ("pictograms", "hazard", "precaution")
FIELD_LABELS = {"name": "Naziv", "cas": "CAS broj", "signal": "Reč upozorenja", "pictograms": "Piktogrami",
                "hazard": "H oznake", "precaution": "P oznake", "storage_place": "Mesto čuvanja",
                "storage_conditions": "Uslovi čuvanja", "max_qty": "Najveća količina", "unit": "Jedinica",
                "responsible": "Odgovorna osoba", "notes": "Napomena", "active": "U upotrebi",
                "sds": "Bezbednosni list"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS chem_items (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    name               TEXT NOT NULL UNIQUE COLLATE NOCASE,
    cas                TEXT,
    signal             TEXT,                     -- Opasnost | Pažnja | NULL
    pictograms         TEXT,                     -- GHS codes, space separated
    hazard             TEXT,                     -- H codes, space separated
    precaution         TEXT,                     -- P codes, space separated
    storage_place      TEXT,
    storage_conditions TEXT,
    max_qty            REAL,
    unit               TEXT NOT NULL DEFAULT 'L',
    responsible        TEXT,
    notes              TEXT,
    active             INTEGER NOT NULL DEFAULT 1,
    sort               INTEGER NOT NULL DEFAULT 0,
    created_at         TEXT,
    updated_by         TEXT,
    updated_at         TEXT
);
CREATE TABLE IF NOT EXISTS chem_sds (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id  INTEGER NOT NULL,
    name     TEXT NOT NULL,
    size     INTEGER NOT NULL,
    data     BLOB NOT NULL,
    issued   TEXT,                               -- YYYY-MM-DD: the issue (revision) date printed on the sheet
    added_by TEXT,
    added_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chem_sds_item ON chem_sds(item_id);
CREATE TABLE IF NOT EXISTS chem_moves (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id     INTEGER NOT NULL,
    kind        TEXT NOT NULL,                   -- KINDS
    day         TEXT NOT NULL,                   -- YYYY-MM-DD: when it happened
    qty         REAL,
    lot         TEXT,
    expiry      TEXT,                            -- prijem: the lot's expiry
    supplier    TEXT,
    place       TEXT,
    waste_code  TEXT,                            -- otpad: data/hemikalije.json "waste"
    from_stock  INTEGER NOT NULL DEFAULT 0,      -- otpad: also taken off the stock (unused chemical)
    taken_by    TEXT,                            -- otpad: who took it (company, person)
    document_no TEXT,                            -- otpad: the hand-over document
    note        TEXT,
    cancels     INTEGER,                         -- storno: the movement it cancels
    at          TEXT NOT NULL,
    username    TEXT,
    user_name   TEXT,
    host        TEXT
);
CREATE INDEX IF NOT EXISTS idx_chem_moves_item ON chem_moves(item_id);
CREATE TRIGGER IF NOT EXISTS chem_moves_no_update BEFORE UPDATE ON chem_moves
    BEGIN SELECT RAISE(ABORT, 'chem_moves is append-only'); END;
CREATE TRIGGER IF NOT EXISTS chem_moves_no_delete BEFORE DELETE ON chem_moves
    BEGIN SELECT RAISE(ABORT, 'chem_moves is append-only'); END;
CREATE TABLE IF NOT EXISTS chem_item_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id   INTEGER NOT NULL,
    at        TEXT NOT NULL,
    username  TEXT,
    user_name TEXT,
    field     TEXT NOT NULL,
    old       TEXT,
    new       TEXT,
    host      TEXT
);
CREATE INDEX IF NOT EXISTS idx_chem_item_log_item ON chem_item_log(item_id);
CREATE TRIGGER IF NOT EXISTS chem_item_log_no_update BEFORE UPDATE ON chem_item_log
    BEGIN SELECT RAISE(ABORT, 'chem_item_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS chem_item_log_no_delete BEFORE DELETE ON chem_item_log
    BEGIN SELECT RAISE(ABORT, 'chem_item_log is append-only'); END;
"""


class ChemError(Exception):
    """What the window must tell the user (a field to fill, a right missing)."""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _host() -> str:
    try:
        return socket.gethostname()
    except OSError:
        return ""


# ---------------------------------------------------------------- the fixed lists
_LISTS: dict | None = None


def lists() -> dict:
    """data/hemikalije.json: pictograms, hazard (H), precaution (P), waste categories, units, starter. The texts are
    the official wording of the Serbian rulebooks (GHS rulebook, Prilog 3-5; waste catalogue, Prilog 1), copied from
    the sources listed in the file; a combined code is written without spaces (P301+P310)."""
    global _LISTS
    if _LISTS is None:
        try:
            _LISTS = json.loads(DATA.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _LISTS = {}
    return _LISTS


def pictograms() -> dict[str, str]:
    return {p["code"]: p["name"] for p in lists().get("pictograms", [])}


def hazards() -> dict[str, str]:
    return {h["code"]: h["text"] for h in lists().get("hazard", [])}


def precautions() -> dict[str, str]:
    return {p["code"]: p["text"] for p in lists().get("precaution", [])}


def waste_codes() -> dict[str, str]:
    """Code -> the catalogue name ("drugo": the register's own choice, no catalogue name)."""
    return {w["code"]: w.get("name") or "" for w in lists().get("waste", [])}


def waste_label(code: str | None) -> str:
    if code == "drugo":
        return OTHER_WASTE
    name = waste_codes().get(code or "", "")
    return f"{code} – {name}" if name else (code or "")


def units() -> list[str]:
    return list(lists().get("units", ["L", "mL", "kg", "g", "kom"]))


def starter() -> list[dict]:
    return [s for s in lists().get("starter", []) if s.get("name")]


def create(conn) -> None:
    """The four tables (CaseDB.upgrade, at every start, before live.create) and, once, the starter list."""
    conn.executescript(SCHEMA)
    r = conn.execute("SELECT value FROM settings WHERE key=?", (SEEDED_KEY,)).fetchone()
    if r is None:
        with conn:
            for i, s in enumerate(starter()):       # name and CAS only: the hazard comes from the supplier's SDS
                conn.execute("INSERT OR IGNORE INTO chem_items (name, cas, unit, active, sort, created_at) "
                             "VALUES (?,?,?,0,?,?)",
                             (s["name"], s.get("cas"), s.get("unit") if s.get("unit") in units() else "L", i,
                              _now()))
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, '1')", (SEEDED_KEY,))


def _clean_codes(fields: dict) -> dict:
    """The three code lists as space-separated text, only codes of the fixed list, in its order."""
    out = {}
    for key, known in (("pictograms", pictograms()), ("hazard", hazards()), ("precaution", precautions())):
        val = fields.get(key) or []
        if isinstance(val, str):
            val = val.split()
        chosen = {str(c).strip() for c in val}
        out[key] = " ".join(c for c in known if c in chosen) or None
    return out


def codes(text: str | None) -> list[str]:
    return (text or "").split()


# ---------------------------------------------------------------- settings and rights
def _setting(conn, key: str) -> str | None:
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r[0] if r else None


def _set(conn, key: str, value: str | None) -> None:
    with conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, value))


def _int_setting(conn, key: str, default: int, low: int, high: int) -> int:
    try:
        n = int(_setting(conn, key) or default)
    except ValueError:
        return default
    return max(low, min(high, n))


def warn_days(conn) -> int:
    return _int_setting(conn, WARN_KEY, DEFAULT_WARN_DAYS, MIN_WARN_DAYS, MAX_WARN_DAYS)


def sds_years(conn) -> int:
    return _int_setting(conn, SDS_YEARS_KEY, DEFAULT_SDS_YEARS, MIN_SDS_YEARS, MAX_SDS_YEARS)


def managers(conn) -> list[str]:
    return [u for u in (_setting(conn, MANAGERS_KEY) or "").splitlines() if u.strip()]


def is_admin(user) -> bool:
    return user is None or user.can(PERMISSION)


def may_read(user) -> bool:
    return user is None or user.can("lab_work") or user.can(PERMISSION)


may_book = may_read                 # technicians (lab_work) and the Administrator book movements


def may_manage(conn, user) -> bool:
    if is_admin(user):
        return True
    return user.can("lab_work") and user.username in managers(conn)


def _need_manage(conn, user) -> None:
    if not may_manage(conn, user):
        raise ChemError("Registar hemikalija menjaju administrator i osobe koje on odredi.")


def _need_book(user) -> None:
    if not may_book(user):
        raise ChemError("Kretanja hemikalija upisuju laboratorija i administrator.")


def _need_admin(user) -> None:
    if not is_admin(user):
        raise ChemError("Ovo radi administrator.")


def set_settings(conn, user, days: int | None = None, years: int | None = None,
                 manager_names: list[str] | None = None) -> None:
    _need_admin(user)
    if days is not None:
        _set(conn, WARN_KEY, str(max(MIN_WARN_DAYS, min(MAX_WARN_DAYS, int(days)))))
    if years is not None:
        _set(conn, SDS_YEARS_KEY, str(max(MIN_SDS_YEARS, min(MAX_SDS_YEARS, int(years)))))
    if manager_names is not None:
        names = sorted({n.strip() for n in manager_names if n and n.strip()})
        _set(conn, MANAGERS_KEY, "\n".join(names) or None)


# ---------------------------------------------------------------- small helpers
def _short(value, limit: int = MAX_SHORT) -> str:
    return " ".join(str(value or "").split())[:limit]


def _long(value, limit: int = MAX_TEXT) -> str:
    return str(value or "").strip()[:limit]


_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CAS = re.compile(r"^(\d{2,7})-(\d{2})-(\d)$")


def parse_date(value) -> str | None:
    """'' / None -> None; 'YYYY-MM-DD' or 'DD.MM.YYYY.' -> 'YYYY-MM-DD'; anything else -> ChemError."""
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip().rstrip(".")
    if not text:
        return None
    m = re.match(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})$", text)
    if m:
        text = f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    if not _ISO.match(text):
        raise ChemError(f"Datum „{value}” nije ispravan (dd.mm.gggg.).")
    try:
        date.fromisoformat(text)
    except ValueError:
        raise ChemError(f"Datum „{value}” nije ispravan (dd.mm.gggg.).") from None
    return text


def date_text(iso: str | None) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}." if iso and len(iso) >= 10 else ""


def when_text(iso: str | None) -> str:
    return f"{date_text(iso)} {iso[11:16]}" if iso and len(iso) >= 16 else date_text(iso)


def cas_ok(cas: str) -> bool:
    """A CAS number with a right check digit (e.g. 50-00-0)."""
    m = _CAS.match(cas or "")
    if not m:
        return False
    digits = (m.group(1) + m.group(2))[::-1]
    return sum(int(d) * (i + 1) for i, d in enumerate(digits)) % 10 == int(m.group(3))


def parse_qty(value, allow_zero: bool = False) -> float | None:
    """'1,5' / 1.5 -> 1.5; '' -> None; below zero, zero (unless allowed), too large or not a number -> ChemError."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        q = float(str(value).replace(",", ".").strip())
    except ValueError:
        raise ChemError(f"Količina „{value}” nije broj.") from None
    if q != q or q < 0 or q > MAX_QTY or (q == 0 and not allow_zero):
        raise ChemError("Količina mora biti veća od nule." if q == 0 or q < 0 else "Količina nije ispravna.")
    return round(q, 3)


def qty_text(q: float | None, unit: str = "") -> str:
    if q is None:
        return ""
    text = (f"{q:.3f}".rstrip("0").rstrip(".") or "0").replace(".", ",")
    return f"{text} {unit}".strip()


def _uname(user) -> tuple[str | None, str | None]:
    return (user.username, user.display) if user is not None else (None, None)


def _log(conn, item_id: int, user, field: str, old, new) -> None:
    username, name = _uname(user)
    conn.execute("INSERT INTO chem_item_log (item_id, at, username, user_name, field, old, new, host) "
                 "VALUES (?,?,?,?,?,?,?,?)",
                 (item_id, _now(), username, name, field, None if old in (None, "") else str(old),
                  None if new in (None, "") else str(new), _host()))


# ---------------------------------------------------------------- the register
def items(conn, active_only: bool = False, text: str = "") -> list[dict]:
    rows = [dict(r) for r in conn.execute("SELECT * FROM chem_items" + (" WHERE active=1" if active_only else "")
                                          + " ORDER BY active DESC, name COLLATE NOCASE")]
    needle = (text or "").strip().casefold()
    if needle:
        keys = ("name", "cas", "storage_place", "responsible", "hazard", "notes")
        rows = [r for r in rows if any(needle in str(r.get(k) or "").casefold() for k in keys)]
    return rows


def item(conn, item_id: int | None) -> dict | None:
    r = conn.execute("SELECT * FROM chem_items WHERE id=?", (item_id,)).fetchone()
    return dict(r) if r else None


def _item_values(fields: dict, old: dict | None) -> dict:
    v = {k: (old or {}).get(k) for k in ITEM_FIELDS}
    for k, val in fields.items():
        if k not in ITEM_FIELDS:
            raise ChemError(f"Nepoznato polje: {k}")
        if k in LIST_FIELDS:
            v[k] = _clean_codes({k: val})[k]
        elif k == "max_qty":
            v[k] = parse_qty(val)
        elif k == "signal":
            v[k] = val if val in SIGNALS else None
        elif k == "unit":
            v[k] = val if val in units() else None
        elif k in ("storage_conditions", "notes"):
            v[k] = _long(val, 1000) or None
        else:
            v[k] = _short(val) or None
    if not v["name"]:
        raise ChemError("Upišite naziv hemikalije.")
    if not v["unit"]:
        raise ChemError("Izaberite jedinicu mere.")
    if v["cas"] and not cas_ok(v["cas"]):
        raise ChemError(f"CAS broj „{v['cas']}” nije ispravan (oblik 50-00-0, sa kontrolnom cifrom).")
    return v


def _unique(conn, name: str, but: int | None = None) -> None:
    for r in conn.execute("SELECT id, name FROM chem_items"):
        if r["name"].casefold() == name.casefold() and r["id"] != but:
            raise ChemError(f"Hemikalija „{name}” već postoji u registru.")


_STAMP = (*ITEM_FIELDS, "active", "updated_by", "updated_at")


def _changed_since(old: dict, opened: dict | None) -> bool:
    """C42S (fix group 6): the row is no longer as the user opened it (another PC saved it in between)."""
    return opened is not None and any(old.get(k) != opened.get(k) for k in _STAMP)


def _conflict(old: dict) -> ChemError:
    return ChemError(f"Hemikaliju je u međuvremenu izmenio {old.get('updated_by') or 'drugi korisnik'} "
                     f"({(old.get('updated_at') or '').replace('T', ' ')}) – vaše izmene nisu sačuvane. Zatvorite je i "
                     "otvorite ponovo.")


def save_item(conn, user, item_id: int | None = None, active: bool | None = None, opened: dict | None = None,
              **fields) -> int:
    """Adds a chemical (item_id None; in use at once) or changes one; every changed field writes chem_item_log.
    opened: the row as the user opened it (item()); a change saved on another PC since then is refused with a
    message, never overwritten silently (C42S)."""
    _need_manage(conn, user)
    old = item(conn, item_id) if item_id else None
    if item_id and old is None:
        raise ChemError("Hemikalija više ne postoji.")
    if old is not None and _changed_since(old, opened):
        raise _conflict(old)
    v = _item_values(fields, old)
    username, _ = _uname(user)
    with numbering.write_lock(conn):           # fix group 7: name check and place in the list under the lock
        _unique(conn, v["name"], but=item_id)
        if old is None:
            sort = conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM chem_items").fetchone()[0]
            act = 1 if active is None else int(bool(active))
            cur = conn.execute(f"INSERT INTO chem_items ({', '.join(ITEM_FIELDS)}, active, sort, created_at, "
                               f"updated_by, updated_at) VALUES ({', '.join('?' * (len(ITEM_FIELDS) + 5))})",
                               (*(v[k] for k in ITEM_FIELDS), act, sort, _now(), username, _now()))
            _log(conn, cur.lastrowid, user, "name", None, v["name"])
            return cur.lastrowid
        changed = [k for k in ITEM_FIELDS if (old.get(k) or None) != (v[k] or None)]
        new_active = old["active"] if active is None else int(bool(active))
        if not changed and new_active == old["active"]:
            return item_id
        cur = conn.execute(f"UPDATE chem_items SET {', '.join(f'{k}=?' for k in ITEM_FIELDS)}, active=?, "
                           "updated_by=?, updated_at=? WHERE id=? AND updated_at IS ? AND updated_by IS ?",
                           (*(v[k] for k in ITEM_FIELDS), new_active, username, _now(), item_id,
                            old.get("updated_at"), old.get("updated_by")))
        if cur.rowcount != 1:                         # saved on another PC between the read and this write
            raise _conflict(item(conn, item_id) or old)
        for k in changed:
            _log(conn, item_id, user, k, old.get(k), v[k])
        if new_active != old["active"]:
            _log(conn, item_id, user, "active", "da" if old["active"] else "ne", "da" if new_active else "ne")
    return item_id


def item_log(conn, item_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM chem_item_log WHERE item_id=? ORDER BY id", (item_id,))]


def log_line(h: dict) -> str:
    field = FIELD_LABELS.get(h["field"], h["field"])
    old, new = h.get("old"), h.get("new")
    who = h.get("user_name") or h.get("username") or ""
    if h["field"] == "sds":
        what = f"dodat „{new}”" if new else f"uklonjen „{old}”"
    elif old and new:
        what = f"„{old}” → „{new}”"
    elif new:
        what = f"„{new}”"
    else:
        what = f"obrisano (bilo „{old}”)"
    return f"{when_text(h['at'])} · {who} · {field}: {what}"


def places(conn) -> list[str]:
    """Storage places written before (register and movements), for the place fields."""
    found = {r[0] for r in conn.execute("SELECT storage_place FROM chem_items WHERE storage_place IS NOT NULL")}
    found |= {r[0] for r in conn.execute("SELECT DISTINCT place FROM chem_moves WHERE place IS NOT NULL")}
    return sorted({p for p in found if p}, key=str.casefold)


def used_values(conn, column: str) -> list[str]:
    if column not in ("supplier", "taken_by", "responsible"):
        return []
    table = "chem_items" if column == "responsible" else "chem_moves"
    rows = conn.execute(f"SELECT DISTINCT {column} FROM {table} WHERE {column} IS NOT NULL AND {column}<>''")
    return sorted({r[0] for r in rows}, key=str.casefold)


# ---------------------------------------------------------------- safety data sheets
def sds_list(conn, item_id: int) -> list[dict]:
    rows = conn.execute("SELECT id, item_id, name, size, issued, added_by, added_at FROM chem_sds WHERE item_id=? "
                        "ORDER BY COALESCE(issued, '') DESC, id DESC", (item_id,))
    return [dict(r) for r in rows]


def sds_data(conn, sds_id: int) -> tuple[str, bytes] | None:
    r = conn.execute("SELECT name, data FROM chem_sds WHERE id=?", (sds_id,)).fetchone()
    return (r["name"], bytes(r["data"])) if r else None


def add_sds(conn, user, item_id: int, name: str, data: bytes, issued) -> int:
    _need_manage(conn, user)
    if item(conn, item_id) is None:
        raise ChemError("Hemikalija više ne postoji.")
    name = _short(re.split(r"[\\/]", str(name))[-1], 200)
    if not name:
        raise ChemError("Datoteka nema naziv.")
    if not data:
        raise ChemError("Datoteka je prazna.")
    if len(data) > MAX_DOC_BYTES:
        raise ChemError(f"Datoteka je veća od {MAX_DOC_BYTES // (1024 * 1024)} MB.")
    try:
        doc_kinds.check(name, data)                       # E1: PDF, DOCX, XLSX, PNG, JPG, TIFF or TXT only
    except doc_kinds.DocumentError as e:
        raise ChemError(str(e)) from None
    issued = parse_date(issued)
    if not issued:
        raise ChemError("Upišite datum izdanja (revizije) bezbednosnog lista.")
    if issued > date.today().isoformat():
        raise ChemError("Datum izdanja bezbednosnog lista je u budućnosti.")
    username, _ = _uname(user)
    with conn:
        cur = conn.execute("INSERT INTO chem_sds (item_id, name, size, data, issued, added_by, added_at) "
                           "VALUES (?,?,?,?,?,?,?)", (item_id, name, len(data), data, issued, username, _now()))
        _log(conn, item_id, user, "sds", None, f"{name} ({date_text(issued)})")
    return cur.lastrowid


def remove_sds(conn, user, sds_id: int) -> None:
    _need_manage(conn, user)
    r = conn.execute("SELECT item_id, name, issued FROM chem_sds WHERE id=?", (sds_id,)).fetchone()
    if r is None:
        return
    with conn:
        conn.execute("DELETE FROM chem_sds WHERE id=?", (sds_id,))
        _log(conn, r["item_id"], user, "sds", f"{r['name']} ({date_text(r['issued'])})", None)


def sds_state(conn, item_id: int, today: date | None = None, years: int | None = None) -> tuple[str, str | None]:
    """('nema' | 'star' | 'ok', the newest issue date)."""
    r = conn.execute("SELECT MAX(issued) FROM chem_sds WHERE item_id=?", (item_id,)).fetchone()
    issued = r[0] if r else None
    if not issued:
        return "nema", None
    years = sds_years(conn) if years is None else years
    today = today or date.today()
    try:
        limit = today.replace(year=today.year - years)
    except ValueError:                      # 29 February
        limit = today.replace(year=today.year - years, day=28)
    return ("star" if issued < limit.isoformat() else "ok"), issued


SDS_TEXT = {"nema": "nema bezbednosnog lista", "star": "bezbednosni list je star", "ok": ""}


def size_text(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} MB".replace(".", ",")
    return f"{max(1, round(n / 1024))} KB"


# ---------------------------------------------------------------- movements
def book(conn, user, item_id: int, kind: str, day=None, qty=None, lot: str = "", expiry=None, supplier: str = "",
         place: str = "", waste_code: str = "", from_stock: bool = False, taken_by: str = "", document_no: str = "",
         note: str = "") -> int:
    """Appends one movement and returns its id. Nothing is ever changed afterwards (see `cancel`)."""
    _need_book(user)
    it = item(conn, item_id)
    if it is None:
        raise ChemError("Hemikalija više ne postoji.")
    if not it["active"]:
        raise ChemError(f"„{it['name']}” nije u upotrebi – administrator je prvo uključuje u registru.")
    if kind not in BOOKABLE:
        raise ChemError("Nepoznata vrsta kretanja.")
    day = parse_date(day) or date.today().isoformat()
    if day > date.today().isoformat():
        raise ChemError("Datum je u budućnosti.")
    q = parse_qty(qty, allow_zero=(kind == "otvoreno"))
    if kind in ("prijem", "utroseno", "otpad") and not q:
        raise ChemError("Upišite količinu.")
    expiry = parse_date(expiry) if kind == "prijem" else None
    if kind == "otpad":
        if waste_code not in waste_codes():
            raise ChemError("Izaberite kategoriju otpada.")
        if not _short(taken_by):
            raise ChemError("Upišite ko je preuzeo otpad (firma ili osoba).")
        if waste_code == "drugo" and not _long(note):
            raise ChemError("Za kategoriju „Drugo” upišite napomenu.")
    else:
        waste_code, from_stock, taken_by, document_no = "", False, "", ""
    if kind != "prijem":
        supplier = ""
    username, name = _uname(user)
    with conn:
        cur = conn.execute(
            "INSERT INTO chem_moves (item_id, kind, day, qty, lot, expiry, supplier, place, waste_code, from_stock, "
            "taken_by, document_no, note, at, username, user_name, host) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (item_id, kind, day, q, _short(lot) or None, expiry, _short(supplier) or None,
             _short(place) or it["storage_place"] or None, waste_code or None, 1 if from_stock else 0,
             _short(taken_by) or None, _short(document_no) or None, _long(note, 500) or None, _now(), username,
             name, _host()))
    return cur.lastrowid


def move(conn, move_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM chem_moves WHERE id=?", (move_id,)).fetchone()
    return dict(r) if r else None


def cancelled_ids(conn) -> set[int]:
    return {r[0] for r in conn.execute("SELECT cancels FROM chem_moves WHERE kind='storno' AND cancels IS NOT NULL")}


def cancel(conn, user, move_id: int, reason: str) -> int:
    """A cancelling row for a mistaken movement (with a reason). The Administrator, a manager, or whoever booked
    it. The movement itself stays in the table."""
    _need_book(user)
    m = move(conn, move_id)
    if m is None or m["kind"] == "storno":
        raise ChemError("Taj unos se ne može poništiti.")
    if move_id in cancelled_ids(conn):
        raise ChemError("Unos je već poništen.")
    username, name = _uname(user)
    if not may_manage(conn, user) and m["username"] != username:
        raise ChemError("Unos poništava osoba koja ga je upisala, administrator ili osoba koju on odredi.")
    reason = _long(reason, 500)
    if not reason:
        raise ChemError("Upišite razlog poništavanja.")
    with conn:
        cur = conn.execute("INSERT INTO chem_moves (item_id, kind, day, note, cancels, at, username, user_name, host)"
                           " VALUES (?,?,?,?,?,?,?,?,?)",
                           (m["item_id"], "storno", date.today().isoformat(), reason, move_id, _now(), username,
                            name, _host()))
    return cur.lastrowid


_MOVE_SELECT = ("SELECT m.*, i.name AS item_name, i.unit AS unit, i.active AS item_active "
                "FROM chem_moves m LEFT JOIN chem_items i ON i.id = m.item_id")


def moves(conn, item_id: int | None = None, kind: str | None = None, start=None, end=None,
          include_cancelled: bool = True) -> list[dict]:
    """Movements, newest first; each carries 'cancelled' (True when a storno row points at it)."""
    where, args = [], []
    if item_id:
        where.append("m.item_id=?")
        args.append(item_id)
    if kind:
        where.append("m.kind=?")
        args.append(kind)
    if start:
        where.append("m.day>=?")
        args.append(parse_date(start))
    if end:
        where.append("m.day<=?")
        args.append(parse_date(end))
    rows = [dict(r) for r in conn.execute(_MOVE_SELECT + (" WHERE " + " AND ".join(where) if where else "")
                                          + " ORDER BY m.day DESC, m.id DESC", args)]
    gone = cancelled_ids(conn)
    for r in rows:
        r["cancelled"] = r["id"] in gone
    if not include_cancelled:
        rows = [r for r in rows if not r["cancelled"] and r["kind"] != "storno"]
    return rows


def _live_moves(conn, item_id: int | None = None) -> list[dict]:
    return [m for m in moves(conn, item_id=item_id, include_cancelled=False)]


def _sign(m: dict) -> float:
    q = m.get("qty") or 0
    if m["kind"] == "prijem":
        return q
    if m["kind"] == "utroseno" or (m["kind"] == "otpad" and m.get("from_stock")):
        return -q
    return 0.0


def stock(conn, item_id: int | None = None, live: list[dict] | None = None) -> list[dict]:
    """Per chemical and place: the quantity now (may be below zero: shown for checking). live: the movements
    already read (_live_moves), so that problems() reads them once (v0.156.0, C46)."""
    out: dict[tuple[int, str], dict] = {}
    for m in (_live_moves(conn, item_id) if live is None else live):
        key = (m["item_id"], m.get("place") or "")
        g = out.setdefault(key, {"item_id": m["item_id"], "item_name": m["item_name"], "unit": m["unit"],
                                 "place": key[1], "qty": 0.0})
        g["qty"] = round(g["qty"] + _sign(m), 3)
    return sorted(out.values(), key=lambda g: (str(g["item_name"] or "").casefold(), g["place"].casefold()))


def total(conn, item_id: int) -> float:
    return round(sum(g["qty"] for g in stock(conn, item_id)), 3)


def lots(conn, item_id: int | None = None, live: list[dict] | None = None) -> list[dict]:
    """Per chemical and lot (no lot number = one lot ""): received, left, expiry, opened, places."""
    out: dict[tuple[int, str], dict] = {}
    for m in sorted(_live_moves(conn, item_id) if live is None else live, key=lambda m: (m["day"], m["id"])):
        key = (m["item_id"], m.get("lot") or "")
        g = out.setdefault(key, {"item_id": m["item_id"], "item_name": m["item_name"], "unit": m["unit"],
                                 "lot": key[1], "received": 0.0, "left": 0.0, "expiry": None, "opened": None,
                                 "places": set()})
        if m["kind"] == "prijem":
            g["received"] = round(g["received"] + (m.get("qty") or 0), 3)
            if m.get("expiry") and (g["expiry"] is None or m["expiry"] < g["expiry"]):
                g["expiry"] = m["expiry"]
            if m.get("place"):
                g["places"].add(m["place"])
        if m["kind"] == "otvoreno" and not g["opened"]:
            g["opened"] = m["day"]
        g["left"] = round(g["left"] + _sign(m), 3)
    rows = []
    for g in out.values():
        g["places"] = ", ".join(sorted(g["places"], key=str.casefold))
        rows.append(g)
    return sorted(rows, key=lambda g: (str(g["item_name"] or "").casefold(), g["expiry"] or "9999", g["lot"]))


def lots_with_stock(conn, item_id: int) -> list[dict]:
    return [g for g in lots(conn, item_id) if g["left"] > 0]


def expiry_state(g: dict, days: int, today: date | None = None) -> str:
    """'istekao' | 'uskoro' | '' for a lot with something left."""
    if not g.get("expiry") or g.get("left", 0) <= 0:
        return ""
    today = today or date.today()
    if g["expiry"] < today.isoformat():
        return "istekao"
    if g["expiry"] <= (today + timedelta(days=days)).isoformat():
        return "uskoro"
    return ""


def expiry_text(g: dict, today: date | None = None) -> str:
    if not g.get("expiry"):
        return ""
    n = (date.fromisoformat(g["expiry"]) - (today or date.today())).days
    if n == 0:
        return "ističe danas"
    word = lambda k: "dan" if k % 10 == 1 and k % 100 != 11 else "dana"  # noqa: E731
    return f"ističe za {n} {word(n)}" if n > 0 else f"istekao pre {-n} {word(-n)}"


# ---------------------------------------------------------------- the quiet counter
def problems(conn, today: date | None = None) -> dict[str, list]:
    """For chemicals in use: lots expired or expiring, safety data sheets missing or old, above the largest
    quantity, and below zero (a booking to check)."""
    today = today or date.today()
    days, years = warn_days(conn), sds_years(conn)
    active = {r["id"]: r for r in items(conn, active_only=True)}
    live = _live_moves(conn)                          # v0.156.0 (C46): the movements are read once, not twice
    expiring = [g for g in lots(conn, live=live) if g["item_id"] in active and expiry_state(g, days, today)]
    sds = []
    for it in active.values():
        state, issued = sds_state(conn, it["id"], today, years)
        if state != "ok":
            sds.append({**it, "sds_state": state, "sds_issued": issued})
    totals: dict[int, float] = {}
    below = []
    for g in stock(conn, live=live):
        totals[g["item_id"]] = round(totals.get(g["item_id"], 0.0) + g["qty"], 3)
        if g["qty"] < 0 and g["item_id"] in active:
            below.append(g)
    over = [{**active[i], "qty": q} for i, q in totals.items()
            if i in active and active[i]["max_qty"] is not None and q > active[i]["max_qty"]]
    return {"expiring": expiring, "sds": sds, "over": over, "below": below}


def count_problems(conn, today: date | None = None) -> int:
    return sum(len(v) for v in problems(conn, today).values())


def problems_text(p: dict) -> str:
    parts = []
    gone = sum(1 for g in p["expiring"] if g.get("expiry", "") < date.today().isoformat())
    if gone:
        parts.append(f"isteklo lotova: {gone}")
    if len(p["expiring"]) - gone:
        parts.append(f"uskoro ističe: {len(p['expiring']) - gone}")
    missing = sum(1 for s in p["sds"] if s["sds_state"] == "nema")
    if missing:
        parts.append(f"bez bezbednosnog lista: {missing}")
    if len(p["sds"]) - missing:
        parts.append(f"star bezbednosni list: {len(p['sds']) - missing}")
    if p["over"]:
        parts.append(f"iznad najveće količine: {len(p['over'])}")
    if p["below"]:
        parts.append(f"količina ispod nule (proverite unos): {len(p['below'])}")
    return "; ".join(parts)


# ---------------------------------------------------------------- waste and the non-conformance entry
def waste(conn, start=None, end=None) -> list[dict]:
    return moves(conn, kind="otpad", start=start, end=end, include_cancelled=False)


def waste_totals(rows: list[dict]) -> list[dict]:
    """Per chemical, unit and waste category: the quantity handed over in the rows."""
    out: dict[tuple, dict] = {}
    for r in rows:
        key = (r["item_name"], r["unit"], r["waste_code"])
        g = out.setdefault(key, {"item_name": r["item_name"], "unit": r["unit"], "waste_code": r["waste_code"],
                                 "qty": 0.0, "count": 0})
        g["qty"] = round(g["qty"] + (r.get("qty") or 0), 3)
        g["count"] += 1
    return sorted(out.values(), key=lambda g: (str(g["item_name"] or "").casefold(), g["waste_code"] or ""))


def nc_description(it: dict) -> str:
    parts = [f"Prosipanje / izlaganje hemikaliji: {it.get('name') or ''}".strip()]
    if it.get("cas"):
        parts.append(f"CAS {it['cas']}")
    if it.get("storage_place"):
        parts.append(f"mesto čuvanja: {it['storage_place']}")
    if it.get("hazard"):
        parts.append(f"H: {', '.join(codes(it['hazard']))}")
    parts.append("opišite šta se desilo, ko je bio izložen i šta je urađeno (videti bezbednosni list, odeljak 4–6)")
    return "; ".join(parts)


# ---------------------------------------------------------------- Excel
def export_name(what: str = "registar", today: date | None = None) -> str:
    return f"Hemikalije {what} {(today or date.today()):%Y-%m-%d}.xlsx"


def _sheet(wb, title: str, head: list[str], rows: list[list], widths: dict[int, int] | None = None, first=False):
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter
    ws = wb.active if first else wb.create_sheet(title)
    ws.title = title
    xlsx_out.append(ws, head)
    for r in rows:
        xlsx_out.append(ws, r)
    for i, h in enumerate(head, start=1):
        ws.cell(row=1, column=i).font = Font(bold=True)
        ws.column_dimensions[get_column_letter(i)].width = (widths or {}).get(i, max(12, len(h) + 2))
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(vertical="top", wrap_text=True)
    ws.freeze_panes = "A2"
    return ws


def _waste_rows(rows: list[dict]) -> list[list]:
    names = waste_codes()
    return [[date_text(r["day"]), r["item_name"], qty_text(r["qty"]), r["unit"], r["waste_code"],
             names.get(r["waste_code"] or "", ""), "da" if r["from_stock"] else "ne", r["taken_by"] or "",
             r["document_no"] or "", r["user_name"] or r["username"] or "", r["note"] or ""] for r in rows]


WASTE_HEAD = ["Datum", "Hemikalija", "Količina", "Jedinica", "Indeksni broj otpada", "Kategorija otpada",
              "Sa zalihe", "Preuzeo", "Broj dokumenta", "Upisao", "Napomena"]


def export_register(conn, path, today: date | None = None) -> None:
    """Sheets: the register, quantities per place, lots and expiry, every movement."""
    from openpyxl import Workbook
    wb = Workbook()
    years = sds_years(conn)
    h_names = hazards()
    rows = []
    for it in items(conn):
        state, issued = sds_state(conn, it["id"], today, years)
        rows.append([it["name"], it["cas"] or "", it["signal"] or "", ", ".join(codes(it["pictograms"])),
                     "; ".join(f"{c} {h_names.get(c, '')}" for c in codes(it["hazard"])),
                     ", ".join(codes(it["precaution"])), it["storage_place"] or "", it["storage_conditions"] or "",
                     qty_text(it["max_qty"]), it["unit"], qty_text(total(conn, it["id"])), it["responsible"] or "",
                     date_text(issued), SDS_TEXT[state], "da" if it["active"] else "ne", it["notes"] or ""])
    _sheet(wb, "Registar", ["Naziv", "CAS", "Reč upozorenja", "Piktogrami", "H oznake", "P oznake", "Mesto čuvanja",
                            "Uslovi čuvanja", "Najveća količina", "Jedinica", "Količina sada", "Odgovorna osoba",
                            "Bezbednosni list (izdanje)", "Napomena o BL", "U upotrebi", "Napomena"],
           rows, {1: 34, 5: 60, 6: 30, 7: 22, 8: 26}, first=True)
    _sheet(wb, "Količine po mestu", ["Hemikalija", "Mesto", "Količina", "Jedinica"],
           [[g["item_name"], g["place"], qty_text(g["qty"]), g["unit"]] for g in stock(conn)], {1: 34, 2: 24})
    days = warn_days(conn)
    _sheet(wb, "Lotovi i rok", ["Hemikalija", "Lot", "Primljeno", "Preostalo", "Jedinica", "Rok trajanja",
                                "Otvoreno", "Mesto", "Stanje"],
           [[g["item_name"], g["lot"], qty_text(g["received"]), qty_text(g["left"]), g["unit"],
             date_text(g["expiry"]), date_text(g["opened"]), g["places"],
             {"istekao": "istekao", "uskoro": "uskoro ističe"}.get(expiry_state(g, days, today), "")]
            for g in lots(conn)], {1: 34})
    _sheet(wb, "Kretanja", ["Datum", "Hemikalija", "Vrsta", "Količina", "Jedinica", "Lot", "Rok", "Dobavljač",
                            "Mesto", "Upisao", "Upisano", "Napomena", "Poništeno"],
           [[date_text(m["day"]), m["item_name"], KINDS.get(m["kind"], m["kind"]), qty_text(m["qty"]), m["unit"],
             m["lot"] or "", date_text(m["expiry"]), m["supplier"] or "", m["place"] or "",
             m["user_name"] or m["username"] or "", when_text(m["at"]),
             (f"poništava unos {m['cancels']}: " if m["kind"] == "storno" else "") + (m["note"] or ""),
             "da" if m["cancelled"] else ""] for m in moves(conn)], {2: 34, 12: 40})
    _sheet(wb, "Otpad", WASTE_HEAD, _waste_rows(waste(conn)), {2: 34, 6: 40, 8: 24})
    xlsx_out.save(wb, str(path))


def export_waste(conn, path, start=None, end=None) -> None:
    """The waste handed over in a period, and the totals per chemical and category."""
    from openpyxl import Workbook
    wb = Workbook()
    rows = waste(conn, start, end)
    _sheet(wb, "Predat otpad", WASTE_HEAD, _waste_rows(rows), {2: 34, 6: 40, 8: 24}, first=True)
    names = waste_codes()
    _sheet(wb, "Ukupno", ["Hemikalija", "Indeksni broj otpada", "Kategorija otpada", "Količina", "Jedinica",
                          "Predaja"],
           [[g["item_name"], g["waste_code"], names.get(g["waste_code"] or "", ""), qty_text(g["qty"]), g["unit"],
             g["count"]] for g in waste_totals(rows)], {1: 34, 3: 40})
    xlsx_out.save(wb, str(path))
