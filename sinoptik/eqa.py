"""„Spoljašnja kontrola kvaliteta (EQA)” – the register of the laboratory's external quality assessment rounds (L9,
coordinator's design of 4 Dec 2026).

The laboratory takes part in schemes such as NordiQC, UK NEQAS or a national scheme: the provider sends material
(a round), the laboratory stains or reads it and sends it back before a deadline, and some weeks later a result
comes with an assessment. Until now this lived in folders and e-mails; the register keeps it in one place.

    eqa_schemes    a scheme: name, provider, area (AREAS), contact and notes; the Administrator's list. A few common
                   providers ship as a starter list (data/eqa_sheme.json), inserted once and none of them active.
                   A scheme is never deleted, only taken out of use (its rounds stay).
    eqa_rounds     a round: scheme, round code, marker / stain or topic, dates (received, deadline, sent, result
                   arrived), the provider's wording of the result and a normalised class (CLASSES), the assessor's
                   comment, the protocol used (antibody, clone, dilution, platform – free text), the responsible
                   person, cause and corrective action, status (STATUSES) and the id of a non-conformance entry.
    eqa_documents  files of a round (the result report PDF, a photo, ...) kept as blobs in the database: the program
                   has no shared file place of its own, and the database is already on the share every PC reaches.
    eqa_history    append-only: who changed which result field of a round (TRACKED), when, from what to what; also
                   closing, reopening and documents added or removed. Nothing ever updates or deletes a row here.

Rules
- The status follows the dates by itself (primljeno → poslato → rezultat stigao); only `close` sets zatvoreno, and
  only once a result class is entered. A round judged granično or nezadovoljavajuće (NEEDS_ACTION) is closed only
  with a cause and a corrective action. A closed round is changed only after `reopen`.
- The quiet counter: rounds not yet sent whose deadline is within the Administrator's number of days (WARN_KEY,
  default 14) or has passed (`due`).
- Rights: everyone at the laboratory board reads (lab_work); the Administrator manages (permission eqa_manage) and so
  do the laboratory users the Administrator names (MANAGERS_KEY: usernames, e.g. the head of the laboratory).
- No patient data: a round is about the provider's material, never about a case.

The tables are made at every start with CREATE TABLE IF NOT EXISTS (no schema number of their own, like
communications.py). No Qt here: the windows are in sinoptik/ui/eqa.py.
"""
from __future__ import annotations

import json
import re
import socket
from datetime import date, datetime, timedelta
from pathlib import Path
from . import documents as doc_kinds
from . import numbering, xlsx_out

ONE = "Spoljašnja kontrola kvaliteta (EQA)"
BUTTON = "EQA…"
BUTTON_TIP = ("Spoljašnja kontrola kvaliteta (EQA): šeme i kola (NordiQC, UK NEQAS, nacionalne šeme), rokovi, "
              "rezultati, uzroci i korektivne mere, izvoz u Excel")

AREAS = {"ihh": "Imunohistohemija (IHH)", "he": "HE i specijalna bojenja", "cyto": "Citologija",
         "mol": "Molekularna patologija", "other": "Drugo"}
CLASSES = {"optimalno": "Optimalno", "dobro": "Dobro", "granicno": "Granično",
           "nezadovoljavajuce": "Nezadovoljavajuće", "bez_ocene": "Bez ocene"}
NEEDS_ACTION = ("granicno", "nezadovoljavajuce")
STATUSES = {"primljeno": "Primljeno", "poslato": "Poslato", "rezultat": "Rezultat stigao", "zatvoreno": "Zatvoreno"}
# the place of a non-conformance entry (nonconformance.PLACES, draft PR 106) for a round of each area
NC_PLACE = {"ihh": "imuno", "he": "histo", "cyto": "cyto"}
NC_SOURCE = "eqa"

WARN_KEY = "eqa_warn_days"           # settings: days before the deadline from which a round counts (default 14)
DEFAULT_WARN_DAYS = 14
MIN_WARN_DAYS, MAX_WARN_DAYS = 0, 90
MANAGERS_KEY = "eqa_managers"        # settings: usernames (one per line) who manage the register besides the Admin
SEEDED_KEY = "eqa_seeded"            # settings: "1" once the starter list was inserted (never again)
PERMISSION = "eqa_manage"

MAX_SHORT = 120
MAX_TEXT = 2000
MAX_DOC_BYTES = 25 * 1024 * 1024

ROUND_FIELDS = ("scheme_id", "round_code", "topic", "received", "deadline", "sent", "result_at", "result_text",
                "result_class", "comment", "antibody", "clone", "dilution", "platform", "responsible", "cause",
                "corrective_action")
DATE_FIELDS = ("received", "deadline", "sent", "result_at")
LONG_FIELDS = ("result_text", "comment", "cause", "corrective_action")
# the fields whose every change is written to eqa_history
TRACKED = {"result_at": "Rezultat stigao", "result_text": "Rezultat (tekst šeme)", "result_class": "Ocena",
           "comment": "Komentar ocenjivača", "cause": "Uzrok", "corrective_action": "Korektivna mera"}
FIELD_LABELS = {**TRACKED, "status": "Status", "document": "Dokument", "nc_id": "Neusaglašenost"}

STARTER = Path(__file__).resolve().parent / "data" / "eqa_sheme.json"

SCHEMA = """
CREATE TABLE IF NOT EXISTS eqa_schemes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    provider   TEXT,
    area       TEXT NOT NULL DEFAULT 'other',   -- ihh | he | cyto | mol | other
    contact    TEXT,
    notes      TEXT,
    active     INTEGER NOT NULL DEFAULT 1,
    sort       INTEGER NOT NULL DEFAULT 0,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS eqa_rounds (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    scheme_id         INTEGER NOT NULL,
    round_code        TEXT NOT NULL,
    topic             TEXT,                     -- marker, stain or topic
    received          TEXT,                     -- YYYY-MM-DD
    deadline          TEXT,
    sent              TEXT,
    result_at         TEXT,
    result_text       TEXT,                     -- the provider's own wording
    result_class      TEXT,                     -- CLASSES
    comment           TEXT,
    antibody          TEXT,                     -- protocol used: free text
    clone             TEXT,
    dilution          TEXT,
    platform          TEXT,
    responsible       TEXT,
    cause             TEXT,
    corrective_action TEXT,
    status            TEXT NOT NULL DEFAULT 'primljeno',
    nc_id             INTEGER,                  -- the non-conformance entry made from this round
    created_by        TEXT,
    created_at        TEXT NOT NULL,
    updated_by        TEXT,
    updated_at        TEXT
);
CREATE INDEX IF NOT EXISTS idx_eqa_rounds_scheme ON eqa_rounds(scheme_id);
CREATE TABLE IF NOT EXISTS eqa_documents (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    round_id INTEGER NOT NULL,
    name     TEXT NOT NULL,
    size     INTEGER NOT NULL,
    data     BLOB NOT NULL,
    added_by TEXT,
    added_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_eqa_documents_round ON eqa_documents(round_id);
CREATE TABLE IF NOT EXISTS eqa_history (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    round_id  INTEGER NOT NULL,
    at        TEXT NOT NULL,
    username  TEXT,
    user_name TEXT,                             -- the name as it was then
    field     TEXT NOT NULL,
    old       TEXT,
    new       TEXT,
    host      TEXT
);
CREATE INDEX IF NOT EXISTS idx_eqa_history_round ON eqa_history(round_id);
CREATE TRIGGER IF NOT EXISTS eqa_history_no_update BEFORE UPDATE ON eqa_history
    BEGIN SELECT RAISE(ABORT, 'eqa_history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS eqa_history_no_delete BEFORE DELETE ON eqa_history
    BEGIN SELECT RAISE(ABORT, 'eqa_history is append-only'); END;
"""


class EqaError(Exception):
    """What the window must tell the user (a field to fill, a right missing)."""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _host() -> str:
    try:
        return socket.gethostname()
    except OSError:
        return ""


def create(conn) -> None:
    """The four tables (CaseDB.upgrade, at every start, before live.create) and, once, the starter schemes."""
    conn.executescript(SCHEMA)
    r = conn.execute("SELECT value FROM settings WHERE key=?", (SEEDED_KEY,)).fetchone()
    if r is None:
        with conn:
            for i, s in enumerate(starter()):
                conn.execute("INSERT OR IGNORE INTO eqa_schemes (name, provider, area, contact, notes, active, sort,"
                             " created_at) VALUES (?,?,?,?,?,0,?,?)",
                             (s["name"], s.get("provider"), s.get("area", "other"), s.get("contact"), s.get("notes"),
                              i, _now()))
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, '1')", (SEEDED_KEY,))


def starter() -> list[dict]:
    """The common providers shipped with the program (data/eqa_sheme.json)."""
    try:
        data = json.loads(STARTER.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [s for s in data.get("schemes", []) if s.get("name") and s.get("area", "other") in AREAS]


# ---------------------------------------------------------------- settings and rights
def _setting(conn, key: str) -> str | None:
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r[0] if r else None


def _set(conn, key: str, value: str | None) -> None:
    with conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, value))


def warn_days(conn) -> int:
    try:
        n = int(_setting(conn, WARN_KEY) or DEFAULT_WARN_DAYS)
    except ValueError:
        return DEFAULT_WARN_DAYS
    return max(MIN_WARN_DAYS, min(MAX_WARN_DAYS, n))


def managers(conn) -> list[str]:
    return [u for u in (_setting(conn, MANAGERS_KEY) or "").splitlines() if u.strip()]


def is_admin(user) -> bool:
    return user is None or user.can(PERMISSION)


def may_read(user) -> bool:
    return user is None or user.can("lab_work") or user.can(PERMISSION)


def may_manage(conn, user) -> bool:
    if is_admin(user):
        return True
    return user.can("lab_work") and user.username in managers(conn)


def _need_manage(conn, user) -> None:
    if not may_manage(conn, user):
        raise EqaError("Registar EQA vode administrator i osobe koje on odredi (npr. šef laboratorije).")


def _need_admin(user) -> None:
    if not is_admin(user):
        raise EqaError("Ovo radi administrator.")


def set_settings(conn, user, days: int | None = None, manager_names: list[str] | None = None) -> None:
    """The Administrator: the number of days of the counter and who else manages the register."""
    _need_admin(user)
    if days is not None:
        _set(conn, WARN_KEY, str(max(MIN_WARN_DAYS, min(MAX_WARN_DAYS, int(days)))))
    if manager_names is not None:
        names = sorted({n.strip() for n in manager_names if n and n.strip()})
        _set(conn, MANAGERS_KEY, "\n".join(names) or None)


# ---------------------------------------------------------------- small helpers
def _short(value, limit: int = MAX_SHORT) -> str:
    return " ".join(str(value or "").split())[:limit]


def _long(value, limit: int = MAX_TEXT) -> str:
    return str(value or "").strip()[:limit]


_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_date(value) -> str | None:
    """'' / None -> None; 'YYYY-MM-DD' or 'DD.MM.YYYY.' -> 'YYYY-MM-DD'; anything else -> EqaError."""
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
        raise EqaError(f"Datum „{value}” nije ispravan (dd.mm.gggg.).")
    try:
        date.fromisoformat(text)
    except ValueError:
        raise EqaError(f"Datum „{value}” nije ispravan (dd.mm.gggg.).") from None
    return text


def date_text(iso: str | None) -> str:
    """'2026-12-04' -> '04.12.2026.'."""
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}." if iso and len(iso) >= 10 else ""


def when_text(iso: str | None) -> str:
    return f"{date_text(iso)} {iso[11:16]}" if iso and len(iso) >= 16 else date_text(iso)


def _uname(user) -> tuple[str | None, str | None]:
    return (user.username, user.display) if user is not None else (None, None)


def _log(conn, round_id: int, user, field: str, old, new) -> None:
    username, name = _uname(user)
    conn.execute("INSERT INTO eqa_history (round_id, at, username, user_name, field, old, new, host) "
                 "VALUES (?,?,?,?,?,?,?,?)",
                 (round_id, _now(), username, name, field, None if old in (None, "") else str(old),
                  None if new in (None, "") else str(new), _host()))


# ---------------------------------------------------------------- schemes
def schemes(conn, active_only: bool = False) -> list[dict]:
    rows = conn.execute("SELECT * FROM eqa_schemes" + (" WHERE active=1" if active_only else "")
                        + " ORDER BY active DESC, sort, name COLLATE NOCASE")
    return [dict(r) for r in rows]


def scheme(conn, scheme_id: int | None) -> dict | None:
    r = conn.execute("SELECT * FROM eqa_schemes WHERE id=?", (scheme_id,)).fetchone()
    return dict(r) if r else None


def _scheme_values(fields: dict) -> dict:
    name = _short(fields.get("name"))
    if not name:
        raise EqaError("Upišite naziv šeme.")
    area = fields.get("area") or "other"
    if area not in AREAS:
        raise EqaError("Izaberite oblast šeme.")
    return {"name": name, "provider": _short(fields.get("provider")) or None, "area": area,
            "contact": _long(fields.get("contact"), 500) or None, "notes": _long(fields.get("notes"), 1000) or None}


def _unique_scheme(conn, name: str, but: int | None = None) -> None:
    for r in conn.execute("SELECT id, name FROM eqa_schemes"):
        if r["name"].casefold() == name.casefold() and r["id"] != but:
            raise EqaError(f"Šema „{name}” već postoji.")


def add_scheme(conn, user, **fields) -> int:
    """The Administrator (or a manager) adds a scheme; it is active at once."""
    _need_manage(conn, user)
    v = _scheme_values(fields)
    with numbering.write_lock(conn):           # fix group 7: name check and place in the list under the lock
        _unique_scheme(conn, v["name"])
        sort = conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM eqa_schemes").fetchone()[0]
        cur = conn.execute("INSERT INTO eqa_schemes (name, provider, area, contact, notes, active, sort, created_at) "
                           "VALUES (?,?,?,?,?,1,?,?)",
                           (v["name"], v["provider"], v["area"], v["contact"], v["notes"], sort, _now()))
    return cur.lastrowid


def update_scheme(conn, user, scheme_id: int, active: bool | None = None, **fields) -> None:
    _need_manage(conn, user)
    old = scheme(conn, scheme_id)
    if old is None:
        raise EqaError("Šema više ne postoji.")
    sets: dict = {}
    if fields:
        v = _scheme_values({**old, **fields})
        _unique_scheme(conn, v["name"], but=scheme_id)
        sets.update(v)
    if active is not None:
        sets["active"] = 1 if active else 0
    if not sets:
        return
    with conn:
        conn.execute(f"UPDATE eqa_schemes SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?",
                     (*sets.values(), scheme_id))


# ---------------------------------------------------------------- rounds
_ROUND_SELECT = ("SELECT r.*, s.name AS scheme_name, s.provider AS provider, s.area AS area, "
                 "(SELECT COUNT(*) FROM eqa_documents d WHERE d.round_id = r.id) AS documents "
                 "FROM eqa_rounds r LEFT JOIN eqa_schemes s ON s.id = r.scheme_id")


def get_round(conn, round_id: int) -> dict | None:
    r = conn.execute(_ROUND_SELECT + " WHERE r.id=?", (round_id,)).fetchone()
    return dict(r) if r else None


def year_of(r: dict) -> str:
    """The year a round belongs to: the year it was received, else of its deadline, else of its entry."""
    for key in ("received", "deadline", "created_at"):
        if r.get(key):
            return str(r[key])[:4]
    return ""


def rounds(conn, scheme_id: int | None = None, area: str | None = None, year: str | int | None = None,
           status: str | None = None, result_class: str | None = None, text: str = "") -> list[dict]:
    """The rounds for the list, newest first. status "otvoreno" = every status but zatvoreno; result_class "-" =
    no class yet."""
    where, args = [], []
    if scheme_id:
        where.append("r.scheme_id=?")
        args.append(scheme_id)
    if area:
        where.append("s.area=?")
        args.append(area)
    if status == "otvoreno":
        where.append("r.status<>'zatvoreno'")
    elif status:
        where.append("r.status=?")
        args.append(status)
    if result_class == "-":
        where.append("(r.result_class IS NULL OR r.result_class='')")
    elif result_class:
        where.append("r.result_class=?")
        args.append(result_class)
    sql = _ROUND_SELECT + (" WHERE " + " AND ".join(where) if where else "")
    out = [dict(r) for r in conn.execute(sql, args)]
    if year:
        out = [r for r in out if year_of(r) == str(year)]
    needle = (text or "").strip().casefold()
    if needle:
        keys = ("round_code", "topic", "scheme_name", "provider", "antibody", "clone", "responsible", "result_text")
        out = [r for r in out if any(needle in str(r.get(k) or "").casefold() for k in keys)]
    out.sort(key=lambda r: (r.get("received") or r.get("deadline") or r.get("created_at") or "", r["id"]),
             reverse=True)
    return out


def years(conn) -> list[str]:
    return sorted({year_of(dict(r)) for r in conn.execute("SELECT received, deadline, created_at FROM eqa_rounds")}
                  - {""}, reverse=True)


def auto_status(r: dict) -> str:
    """The status the dates give (zatvoreno is set only by close)."""
    if r.get("result_class") or r.get("result_at") or r.get("result_text"):
        return "rezultat"
    if r.get("sent"):
        return "poslato"
    return "primljeno"


def _round_values(conn, fields: dict, old: dict | None) -> dict:
    v = {k: (old or {}).get(k) for k in ROUND_FIELDS}
    for k, val in fields.items():
        if k not in ROUND_FIELDS:
            raise EqaError(f"Nepoznato polje: {k}")
        if k == "scheme_id":
            v[k] = int(val) if val else None
        elif k in DATE_FIELDS:
            v[k] = parse_date(val)
        elif k == "result_class":
            v[k] = val or None
        elif k in LONG_FIELDS:
            v[k] = _long(val) or None
        else:
            v[k] = _short(val) or None
    if not v["scheme_id"] or scheme(conn, v["scheme_id"]) is None:
        raise EqaError("Izaberite šemu.")
    if not v["round_code"]:
        raise EqaError("Upišite oznaku kola (npr. „Run 72” ili „2026/2”).")
    if v["result_class"] and v["result_class"] not in CLASSES:
        raise EqaError("Izaberite ocenu.")
    if v["received"] and v["sent"] and v["sent"] < v["received"]:
        raise EqaError("Datum slanja je pre datuma prijema.")
    if v["sent"] and v["result_at"] and v["result_at"] < v["sent"]:
        raise EqaError("Rezultat je stigao pre slanja – proverite datume.")
    return v


_STAMP = (*ROUND_FIELDS, "status", "updated_by", "updated_at")


def _conflict(old: dict) -> EqaError:
    return EqaError(f"Kolo je u međuvremenu izmenio {old.get('updated_by') or 'drugi korisnik'} "
                    f"({(old.get('updated_at') or '').replace('T', ' ')}) – vaše izmene nisu sačuvane. Zatvorite ga i "
                    "otvorite ponovo.")


def save_round(conn, user, round_id: int | None = None, opened: dict | None = None, **fields) -> int:
    """Adds a round (round_id None) or changes one; returns its id. Every change of a TRACKED field writes a row of
    eqa_history. A closed round must be reopened first. opened: the round as the user opened it (get_round); a
    change saved on another PC since then is refused with a message, never overwritten silently (C42S)."""
    _need_manage(conn, user)
    old = get_round(conn, round_id) if round_id else None
    if round_id and old is None:
        raise EqaError("Kolo više ne postoji (obrisano na drugom računaru).")
    if old is not None and opened is not None and any(old.get(k) != opened.get(k) for k in _STAMP):
        raise _conflict(old)
    if old and old["status"] == "zatvoreno":
        raise EqaError("Kolo je zatvoreno – za izmenu ga prvo ponovo otvorite.")
    v = _round_values(conn, fields, old)
    status = auto_status(v)
    username, _name = _uname(user)
    with conn:
        if old is None:
            cols = (*ROUND_FIELDS, "status", "created_by", "created_at")
            cur = conn.execute(f"INSERT INTO eqa_rounds ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                               (*(v[k] for k in ROUND_FIELDS), status, username, _now()))
            round_id = cur.lastrowid
            for k in TRACKED:
                if v[k]:
                    _log(conn, round_id, user, k, None, v[k])
            _log(conn, round_id, user, "status", None, status)
            return round_id
        changed = [k for k in ROUND_FIELDS if (old.get(k) or None) != (v[k] or None)]
        if not changed and status == old["status"]:
            return round_id
        cur = conn.execute(f"UPDATE eqa_rounds SET {', '.join(f'{k}=?' for k in ROUND_FIELDS)}, status=?, "
                           "updated_by=?, updated_at=? WHERE id=? AND updated_at IS ? AND updated_by IS ?",
                           (*(v[k] for k in ROUND_FIELDS), status, username, _now(), round_id,
                            old.get("updated_at"), old.get("updated_by")))
        if cur.rowcount != 1:                         # saved on another PC between the read and this write
            raise _conflict(get_round(conn, round_id) or old)
        for k in changed:
            if k in TRACKED:
                _log(conn, round_id, user, k, old.get(k), v[k])
        if status != old["status"]:
            _log(conn, round_id, user, "status", old["status"], status)
    return round_id


def close_problems(r: dict) -> list[str]:
    """What is missing before the round can be closed (empty: it can)."""
    missing = []
    if not r.get("result_class"):
        missing.append("ocena rezultata")
    if r.get("result_class") in NEEDS_ACTION:
        if not (r.get("cause") or "").strip():
            missing.append("uzrok")
        if not (r.get("corrective_action") or "").strip():
            missing.append("korektivna mera")
    return missing


def close_round(conn, user, round_id: int) -> None:
    _need_manage(conn, user)
    r = get_round(conn, round_id)
    if r is None:
        raise EqaError("Kolo više ne postoji.")
    if r["status"] == "zatvoreno":
        return
    missing = close_problems(r)
    if missing:
        raise EqaError("Kolo se ne može zatvoriti – nedostaje: " + ", ".join(missing) + ".")
    username, _ = _uname(user)
    with conn:
        conn.execute("UPDATE eqa_rounds SET status='zatvoreno', updated_by=?, updated_at=? WHERE id=?",
                     (username, _now(), round_id))
        _log(conn, round_id, user, "status", r["status"], "zatvoreno")


def reopen_round(conn, user, round_id: int) -> None:
    _need_manage(conn, user)
    r = get_round(conn, round_id)
    if r is None:
        raise EqaError("Kolo više ne postoji.")
    if r["status"] != "zatvoreno":
        return
    status = auto_status(r)
    username, _ = _uname(user)
    with conn:
        conn.execute("UPDATE eqa_rounds SET status=?, updated_by=?, updated_at=? WHERE id=?",
                     (status, username, _now(), round_id))
        _log(conn, round_id, user, "status", "zatvoreno", status)


def delete_round(conn, user, round_id: int) -> None:
    """Only the Administrator, and only a round without a result (one entered by mistake)."""
    _need_admin(user)
    r = get_round(conn, round_id)
    if r is None:
        return
    if r["result_class"] or r["result_text"] or r["result_at"] or r["status"] == "zatvoreno":
        raise EqaError("Kolo sa rezultatom se ne briše (istorija rezultata se čuva).")
    with conn:
        conn.execute("DELETE FROM eqa_documents WHERE round_id=?", (round_id,))
        conn.execute("DELETE FROM eqa_rounds WHERE id=?", (round_id,))
        _log(conn, round_id, user, "status", r["status"], "obrisano")


def set_nc(conn, user, round_id: int, nc_id: int) -> None:
    """The non-conformance entry made from this round (ui.nonconformance.open_entry, when that module is present)."""
    _need_manage(conn, user)
    with conn:
        conn.execute("UPDATE eqa_rounds SET nc_id=? WHERE id=?", (nc_id, round_id))
        _log(conn, round_id, user, "nc_id", None, nc_id)


def nc_place(r: dict) -> str:
    return NC_PLACE.get(r.get("area") or "", "other")


def nc_description(r: dict) -> str:
    parts = [f"EQA {r.get('scheme_name') or ''}, kolo {r.get('round_code') or ''}".strip()]
    if r.get("topic"):
        parts.append(f"marker/tema: {r['topic']}")
    if r.get("result_class"):
        parts.append(f"ocena: {CLASSES.get(r['result_class'], r['result_class'])}")
    if r.get("result_text"):
        parts.append(f"rezultat: {r['result_text']}")
    if r.get("comment"):
        parts.append(f"komentar ocenjivača: {r['comment']}")
    return "; ".join(parts)


def history(conn, round_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM eqa_history WHERE round_id=? ORDER BY id", (round_id,))]


def history_line(h: dict) -> str:
    field = FIELD_LABELS.get(h["field"], h["field"])
    old, new = h.get("old"), h.get("new")
    if h["field"] == "status":
        old, new = STATUSES.get(old or "", old), STATUSES.get(new or "", new)
    elif h["field"] == "result_class":
        old, new = CLASSES.get(old or "", old), CLASSES.get(new or "", new)
    elif h["field"] in DATE_FIELDS:
        old, new = date_text(old), date_text(new)
    who = h.get("user_name") or h.get("username") or ""
    if h["field"] == "document":
        what = f"dodat „{new}”" if new else f"uklonjen „{old}”"
    elif old and new:
        what = f"„{old}” → „{new}”"
    elif new:
        what = f"„{new}”"
    else:
        what = f"obrisano (bilo „{old}”)"
    return f"{when_text(h['at'])} · {who} · {field}: {what}"


# ---------------------------------------------------------------- documents
def documents(conn, round_id: int) -> list[dict]:
    rows = conn.execute("SELECT id, round_id, name, size, added_by, added_at FROM eqa_documents WHERE round_id=? "
                        "ORDER BY id", (round_id,))
    return [dict(r) for r in rows]


def document_data(conn, doc_id: int) -> tuple[str, bytes] | None:
    r = conn.execute("SELECT name, data FROM eqa_documents WHERE id=?", (doc_id,)).fetchone()
    return (r["name"], bytes(r["data"])) if r else None


def add_document(conn, user, round_id: int, name: str, data: bytes) -> int:
    _need_manage(conn, user)
    if get_round(conn, round_id) is None:
        raise EqaError("Kolo više ne postoji.")
    name = _short(re.split(r"[\\/]", str(name))[-1], 200)     # a full Windows or POSIX path: its last part
    if not name:
        raise EqaError("Dokument nema naziv.")
    if len(data) > MAX_DOC_BYTES:
        raise EqaError(f"Dokument je veći od {MAX_DOC_BYTES // (1024 * 1024)} MB.")
    try:
        doc_kinds.check(name, data)                       # E1: PDF, DOCX, XLSX, PNG, JPG, TIFF or TXT only
    except doc_kinds.DocumentError as e:
        raise EqaError(str(e)) from None
    username, _ = _uname(user)
    with conn:
        cur = conn.execute("INSERT INTO eqa_documents (round_id, name, size, data, added_by, added_at) "
                           "VALUES (?,?,?,?,?,?)", (round_id, name, len(data), data, username, _now()))
        _log(conn, round_id, user, "document", None, name)
    return cur.lastrowid


def remove_document(conn, user, doc_id: int) -> None:
    _need_manage(conn, user)
    r = conn.execute("SELECT round_id, name FROM eqa_documents WHERE id=?", (doc_id,)).fetchone()
    if r is None:
        return
    with conn:
        conn.execute("DELETE FROM eqa_documents WHERE id=?", (doc_id,))
        _log(conn, r["round_id"], user, "document", r["name"], None)


def size_text(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} MB".replace(".", ",")
    return f"{max(1, round(n / 1024))} KB"


# ---------------------------------------------------------------- the counter
def due(conn, today: date | None = None) -> list[dict]:
    """Rounds not yet sent (and not closed) whose deadline is within warn_days or has passed, the nearest first."""
    today = today or date.today()
    limit = (today + timedelta(days=warn_days(conn))).isoformat()
    rows = conn.execute(_ROUND_SELECT + " WHERE r.status='primljeno' AND (r.sent IS NULL OR r.sent='') "
                        "AND r.deadline IS NOT NULL AND r.deadline<>'' AND r.deadline<=? ORDER BY r.deadline",
                        (limit,))
    return [dict(r) for r in rows]


def count_due(conn, today: date | None = None) -> int:
    return len(due(conn, today))


def deadline_text(r: dict, today: date | None = None) -> str:
    """'za 3 dana' / 'danas' / 'prošao pre 2 dana' for a round's deadline ('' without one)."""
    if not r.get("deadline"):
        return ""
    days = (date.fromisoformat(r["deadline"]) - (today or date.today())).days
    if days == 0:
        return "danas"
    if days > 0:
        return f"za {days} {'dan' if days % 10 == 1 and days % 100 != 11 else 'dana'}"
    n = -days
    return f"prošao pre {n} {'dan' if n % 10 == 1 and n % 100 != 11 else 'dana'}"


def due_text(n: int) -> str:
    if not n:
        return ""
    return f"Rok za slanje: {n} {'kolo' if n % 10 == 1 and n % 100 != 11 else 'kola'}"


# ---------------------------------------------------------------- summary and export
def summary(conn, year: str | int | None = None) -> list[dict]:
    """Per year and marker/topic: the number of rounds and of each class (and without one)."""
    groups: dict[tuple[str, str], dict] = {}
    for r in rounds(conn, year=year):
        key = (year_of(r), r.get("topic") or "—")
        g = groups.setdefault(key, {"year": key[0], "topic": key[1], "total": 0, "none": 0,
                                    **{c: 0 for c in CLASSES}})
        g["total"] += 1
        if r.get("result_class") in CLASSES:
            g[r["result_class"]] += 1
        else:
            g["none"] += 1
    return sorted(groups.values(), key=lambda g: (-int(g["year"] or 0), g["topic"].casefold()))


EXPORT_COLUMNS = (("scheme_name", "Šema"), ("provider", "Organizator"), ("area", "Oblast"),
                  ("round_code", "Kolo"), ("topic", "Marker / bojenje / tema"), ("received", "Primljeno"),
                  ("deadline", "Rok za slanje"), ("sent", "Poslato"), ("result_at", "Rezultat stigao"),
                  ("result_text", "Rezultat (tekst šeme)"), ("result_class", "Ocena"),
                  ("comment", "Komentar ocenjivača"), ("antibody", "Antitelo"), ("clone", "Klon"),
                  ("dilution", "Razblaženje"), ("platform", "Platforma"), ("responsible", "Odgovorna osoba"),
                  ("cause", "Uzrok"), ("corrective_action", "Korektivna mera"), ("status", "Status"),
                  ("documents", "Dokumenata"))


def export_value(r: dict, key: str):
    v = r.get(key)
    if key == "area":
        return AREAS.get(v or "", v or "")
    if key == "result_class":
        return CLASSES.get(v or "", v or "")
    if key == "status":
        return STATUSES.get(v or "", v or "")
    if key in DATE_FIELDS:
        return date_text(v)
    return "" if v is None else v


def export_xlsx(conn, path, rows: list[dict] | None = None, year: str | int | None = None) -> None:
    """Three sheets: the rounds (the list as filtered, or all), the summary per year and marker, the schemes."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter

    rows = rounds(conn) if rows is None else rows
    wb = Workbook()
    ws = wb.active
    ws.title = "Kola EQA"
    xlsx_out.append(ws, [h for _k, h in EXPORT_COLUMNS])
    for r in rows:
        xlsx_out.append(ws, [export_value(r, k) for k, _h in EXPORT_COLUMNS])
    widths = {"result_text": 40, "comment": 40, "cause": 40, "corrective_action": 40, "scheme_name": 28}
    for i, (k, h) in enumerate(EXPORT_COLUMNS, start=1):
        ws.column_dimensions[get_column_letter(i)].width = widths.get(k, max(12, len(h) + 2))
        ws.cell(row=1, column=i).font = Font(bold=True)
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(vertical="top", wrap_text=True)
    ws.freeze_panes = "A2"

    ws2 = wb.create_sheet("Pregled po godini")
    head = ["Godina", "Marker / tema", "Kola", *CLASSES.values(), "Bez upisane ocene"]
    xlsx_out.append(ws2, head)
    for g in summary(conn, year):
        xlsx_out.append(ws2, [g["year"], g["topic"], g["total"], *(g[c] for c in CLASSES), g["none"]])
    for i, h in enumerate(head, start=1):
        ws2.cell(row=1, column=i).font = Font(bold=True)
        ws2.column_dimensions[get_column_letter(i)].width = 30 if i == 2 else max(10, len(h) + 2)
    ws2.freeze_panes = "A2"

    ws3 = wb.create_sheet("Šeme")
    xlsx_out.append(ws3, ["Šema", "Organizator", "Oblast", "Kontakt", "Napomena", "U upotrebi"])
    for s in schemes(conn):
        xlsx_out.append(ws3, [s["name"], s["provider"] or "", AREAS.get(s["area"], s["area"]), s["contact"] or "",
                              s["notes"] or "", "da" if s["active"] else "ne"])
    for i in range(1, 7):
        ws3.cell(row=1, column=i).font = Font(bold=True)
        ws3.column_dimensions[get_column_letter(i)].width = 30
    xlsx_out.save(wb, str(path))


def export_name(today: date | None = None) -> str:
    return f"EQA kola {(today or date.today()):%Y-%m-%d}.xlsx"


# ---------------------------------------------------------------- suggestions
def antibody_suggestions(conn) -> list[dict]:
    """The laboratory's antibody list (name, clone, maker) for the protocol fields, when there is one."""
    try:
        rows = conn.execute("SELECT name, clone, maker FROM lab_antibodies WHERE active=1")
    except Exception:  # noqa: BLE001 - no laboratory tables in this database
        return []
    return sorted((dict(r) for r in rows), key=lambda a: a["name"].casefold())


def used_values(conn, column: str) -> list[str]:
    """What was written in a free-text column before (topic, platform, responsible, dilution)."""
    if column not in ("topic", "platform", "responsible", "dilution", "clone", "antibody"):
        return []
    rows = conn.execute(f"SELECT DISTINCT {column} FROM eqa_rounds WHERE {column} IS NOT NULL AND {column}<>''")
    return sorted({r[0] for r in rows}, key=str.casefold)
