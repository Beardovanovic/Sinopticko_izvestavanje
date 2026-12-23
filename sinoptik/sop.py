"""„Procedure (SOP)” – the department's standard operating procedures, their versions and read-and-sign (L10,
coordinator's design of 4 Dec 2026).

A procedure has a code (unique), a title and an area (AREAS). It has versions: a number, a „važi od” date, the
document (PDF or DOCX, kept in the shared database itself, table `sop_files` – there is no folder shared by every PC,
and an encrypted database keeps the document encrypted too), an optional short „šta je novo” and the audience that
must read it: chosen account levels (auth.ROLES) and/or chosen workplaces (workplace.ROLES); none chosen = everyone.

Only the permission „sop_manage” (auth.py; the Administrator) adds procedures and versions. A new version makes the
previous one „zamenjena” at once (its „važi od” may lie ahead, so people can read before it applies). Old versions
stay in the archive and can always be opened; nothing is ever edited or deleted – the database itself refuses it
(triggers below).

A user in the audience of the current version who has not signed it sees it as outstanding: the counter
„Procedure (N)” and the box after the sign-in. He opens the document (a read-only temporary copy, the PC's default
viewer) and presses „Pročitao/la sam i razumeo/la” after re-entering his own BRPIS password; that stores the user,
the version and the time (`sop_signs`, append-only, one row per user and version).

The Administrator sees per version who signed and who has not, per user what is outstanding, and exports both to
Excel. Nothing here ever blocks work or sign-out, and no patient data is ever stored here.

The tables are made at every start with CREATE TABLE IF NOT EXISTS (no schema number of their own, as
communications.py); live.py counts their changes in the area „sop”. No Qt here: the windows are in
sinoptik/ui/sop.py.
"""
from __future__ import annotations

import hashlib
import os
import re
import stat
import tempfile
from datetime import date, datetime
from pathlib import Path

from . import storage
from . import xlsx_out

PERM = "sop_manage"
TITLE = "Procedure"
MENU_TEXT = "Procedure (SOP)…"
SIGN_BUTTON = "Pročitao/la sam i razumeo/la"
SUPERSEDED = "zamenjena"
CURRENT = "važeća"
AREAS = {
    "prijem": "Prijem materijala",
    "makroskopija": "Makroskopija",
    "histologija": "Histologija",
    "ihh": "Imunohistohemija (IHH)",
    "citologija": "Citologija",
    "ex_tempore": "Ex tempore",
    "bezbednost": "Bezbednost i zaštita na radu",
    "opste": "Opšte",
}
FILE_KINDS = {".pdf": b"%PDF", ".docx": b"PK\x03\x04"}     # extension -> how the file starts
MAX_BYTES = 25 * 1024 * 1024
MAX_CODE = 30
MAX_TITLE = 160
MAX_NUMBER = 20
MAX_NEWS = 2000
TEMP_DIR = "BRPIS-SOP"

SCHEMA = """
CREATE TABLE IF NOT EXISTS sop_procedures (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    code        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    title       TEXT NOT NULL,
    area        TEXT NOT NULL,              -- AREAS key
    created_by  TEXT,
    created_at  TEXT NOT NULL,
    host        TEXT
);
CREATE TABLE IF NOT EXISTS sop_files (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    data    BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS sop_versions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    procedure_id    INTEGER NOT NULL,
    number          TEXT NOT NULL,
    valid_from      TEXT NOT NULL,          -- date, ISO
    file_id         INTEGER NOT NULL,       -- sop_files.id
    file_name       TEXT NOT NULL,          -- the name the document had when it was added
    file_ext        TEXT NOT NULL,          -- .pdf | .docx
    file_size       INTEGER NOT NULL,
    sha256          TEXT NOT NULL,
    whats_new       TEXT NOT NULL DEFAULT '',
    audience_levels TEXT NOT NULL DEFAULT '',   -- auth.ROLES keys, comma separated; both empty: everyone
    audience_places TEXT NOT NULL DEFAULT '',   -- workplace.ROLES keys, comma separated
    created_by      TEXT,
    created_by_name TEXT,
    created_at      TEXT NOT NULL,
    host            TEXT,
    superseded_at   TEXT,                   -- set once, when the next version is added
    superseded_by   INTEGER,
    UNIQUE (procedure_id, number)
);
CREATE INDEX IF NOT EXISTS idx_sop_versions_proc ON sop_versions(procedure_id);
CREATE TABLE IF NOT EXISTS sop_signs (
    version_id  INTEGER NOT NULL,
    username    TEXT NOT NULL,
    user_name   TEXT,                       -- the name as it was when signed
    level       TEXT,                       -- the account level as it was when signed
    signed_at   TEXT NOT NULL,
    host        TEXT,
    PRIMARY KEY (version_id, username)
);
CREATE TRIGGER IF NOT EXISTS sop_signs_no_update BEFORE UPDATE ON sop_signs
    BEGIN SELECT RAISE(ABORT, 'sop_signs: potpisi se ne menjaju'); END;
CREATE TRIGGER IF NOT EXISTS sop_signs_no_delete BEFORE DELETE ON sop_signs
    BEGIN SELECT RAISE(ABORT, 'sop_signs: potpisi se ne brišu'); END;
CREATE TRIGGER IF NOT EXISTS sop_versions_no_delete BEFORE DELETE ON sop_versions
    BEGIN SELECT RAISE(ABORT, 'sop_versions: verzije se ne brišu'); END;
CREATE TRIGGER IF NOT EXISTS sop_versions_no_edit BEFORE UPDATE ON sop_versions
    WHEN OLD.superseded_at IS NOT NULL
      OR NEW.procedure_id IS NOT OLD.procedure_id OR NEW.number IS NOT OLD.number
      OR NEW.valid_from IS NOT OLD.valid_from OR NEW.file_id IS NOT OLD.file_id
      OR NEW.sha256 IS NOT OLD.sha256 OR NEW.whats_new IS NOT OLD.whats_new
      OR NEW.audience_levels IS NOT OLD.audience_levels OR NEW.audience_places IS NOT OLD.audience_places
    BEGIN SELECT RAISE(ABORT, 'sop_versions: verzija se ne menja'); END;
CREATE TRIGGER IF NOT EXISTS sop_files_no_change BEFORE UPDATE ON sop_files
    BEGIN SELECT RAISE(ABORT, 'sop_files: dokument se ne menja'); END;
CREATE TRIGGER IF NOT EXISTS sop_files_no_delete BEFORE DELETE ON sop_files
    BEGIN SELECT RAISE(ABORT, 'sop_files: dokument se ne briše'); END;
"""


def create(conn) -> None:
    """The tables and their guards (CaseDB.upgrade, at every start, before live.create)."""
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


def size_text(n: int) -> str:
    return f"{n / 1024 / 1024:.1f} MB" if n >= 1024 * 1024 else f"{max(1, round(n / 1024))} KB"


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


def _clean(text, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def may_manage(user) -> bool:
    """No users at all (tests, single-user use): allowed, as every other action."""
    return user is None or user.can(PERM)


def _need_manage(user) -> None:
    if not may_manage(user):
        raise PermissionError("Procedure i njihove verzije dodaje administrator.")


# ---------------------------------------------------------------- audience
def audience_text(version: dict) -> str:
    from . import auth, workplace
    levels = [auth.ROLES.get(k, k) for k in _keys(version.get("audience_levels"))]
    places = [workplace.ROLES.get(k, k).split(" (")[0] for k in _keys(version.get("audience_places"))]
    if not levels and not places:
        return "Svi"
    parts = []
    if levels:
        parts.append("nivoi: " + ", ".join(levels))
    if places:
        parts.append("radna mesta: " + ", ".join(places))
    return "; ".join(parts)


def _expected_levels(version: dict) -> set[str] | None:
    """The account levels that must read the version; None = everyone. A workplace in the audience: the levels
    that work there (workplace._WORKS_HERE)."""
    from . import workplace
    levels, places = set(_keys(version.get("audience_levels"))), _keys(version.get("audience_places"))
    if not levels and not places:
        return None
    for p in places:
        levels |= set(workplace._WORKS_HERE.get(p, ()))
    return levels


def in_audience(version: dict, user, place: str | None = ...) -> bool:
    """Whether the version must be read by the user signed in on a PC of the workplace role `place` (default: this
    PC): his level is chosen, his level works at a chosen workplace, or this PC has a chosen workplace role."""
    if user is None:
        return True
    levels = _expected_levels(version)
    if levels is None or user.role in levels:
        return True
    places = _keys(version.get("audience_places"))
    if places:
        if place is ...:
            from . import workplace
            place = workplace.current_role()
        return place in places
    return False


# ---------------------------------------------------------------- procedures and versions
def add_procedure(conn, *, code: str, title: str, area: str, user=None, host: str | None = None) -> int:
    _need_manage(user)
    code = _clean(code, MAX_CODE)
    title = _clean(title, MAX_TITLE)
    if not code:
        raise ValueError("Upišite šifru procedure.")
    if not title:
        raise ValueError("Upišite naziv procedure.")
    if area not in AREAS:
        raise ValueError("Izaberite oblast procedure.")
    if conn.execute("SELECT 1 FROM sop_procedures WHERE code=? COLLATE NOCASE", (code,)).fetchone():
        raise ValueError(f"Procedura sa šifrom „{code}” već postoji.")
    with conn:
        cur = conn.execute("INSERT INTO sop_procedures (code, title, area, created_by, created_at, host)"
                           " VALUES (?,?,?,?,?,?)", (code, title, area, user.username if user else None, _now(),
                                                     host if host is not None else storage.hostname()))
    return cur.lastrowid


def procedure(conn, procedure_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM sop_procedures WHERE id=?", (procedure_id,)).fetchone()
    return dict(r) if r else None


def check_document(name: str, data: bytes) -> str:
    """The file's extension when it is a PDF or DOCX the window may store; ValueError otherwise."""
    ext = Path(name or "").suffix.lower()
    if ext not in FILE_KINDS:
        raise ValueError("Dokument mora biti PDF ili DOCX.")
    if not data:
        raise ValueError("Dokument je prazan.")
    if len(data) > MAX_BYTES:
        raise ValueError(f"Dokument je prevelik (najviše {MAX_BYTES // 1024 // 1024} MB).")
    if not data.startswith(FILE_KINDS[ext]):
        raise ValueError(f"Datoteka nije ispravan {ext[1:].upper()} dokument.")
    return ext


def add_version(conn, procedure_id: int, *, number: str, valid_from: str, file_name: str, data: bytes,
                whats_new: str = "", levels=(), places=(), user=None, host: str | None = None) -> int:
    """Stores the document and the version; the version that was current becomes „zamenjena” in the same
    transaction. Raises PermissionError / ValueError with a message for the user."""
    from . import auth, workplace
    _need_manage(user)
    p = procedure(conn, procedure_id)
    if p is None:
        raise ValueError("Procedura ne postoji.")
    number = _clean(number, MAX_NUMBER)
    if not number:
        raise ValueError("Upišite broj verzije.")
    try:
        valid_from = date.fromisoformat(str(valid_from or "")[:10]).isoformat()
    except ValueError:
        raise ValueError("Datum „važi od” nije ispravan.") from None
    ext = check_document(file_name, data)
    news = str(whats_new or "").strip()
    if len(news) > MAX_NEWS:
        raise ValueError(f"„Šta je novo” je predugo (najviše {MAX_NEWS} znakova).")
    lv, pl = _join(levels, auth.ROLES), _join(places, workplace.ROLES)
    if conn.execute("SELECT 1 FROM sop_versions WHERE procedure_id=? AND number=?", (procedure_id, number)).fetchone():
        raise ValueError(f"Verzija {number} ove procedure već postoji.")
    now = _now()
    with conn:
        fid = conn.execute("INSERT INTO sop_files (data) VALUES (?)", (bytes(data),)).lastrowid
        old = conn.execute("SELECT id FROM sop_versions WHERE procedure_id=? AND superseded_at IS NULL",
                           (procedure_id,)).fetchall()
        vid = conn.execute(
            "INSERT INTO sop_versions (procedure_id, number, valid_from, file_id, file_name, file_ext, file_size,"
            " sha256, whats_new, audience_levels, audience_places, created_by, created_by_name, created_at, host)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (procedure_id, number, valid_from, fid, Path(file_name).name, ext, len(data),
             hashlib.sha256(data).hexdigest(), news, lv, pl, user.username if user else None,
             user.display if user else None, now, host if host is not None else storage.hostname())).lastrowid
        for (oid,) in old:
            conn.execute("UPDATE sop_versions SET superseded_at=?, superseded_by=? WHERE id=?", (now, vid, oid))
    return vid


def version(conn, version_id: int) -> dict | None:
    r = conn.execute("SELECT v.*, p.code, p.title, p.area FROM sop_versions v JOIN sop_procedures p"
                     " ON p.id = v.procedure_id WHERE v.id=?", (version_id,)).fetchone()
    return dict(r) if r else None


def versions(conn, procedure_id: int) -> list[dict]:
    """Every version of a procedure, newest first (the archive)."""
    return [dict(r) for r in conn.execute(
        "SELECT v.*, p.code, p.title, p.area FROM sop_versions v JOIN sop_procedures p ON p.id = v.procedure_id"
        " WHERE v.procedure_id=? ORDER BY v.id DESC", (procedure_id,))]


def state_text(v: dict) -> str:
    return SUPERSEDED if v.get("superseded_at") else CURRENT


def document(conn, version_id: int) -> bytes:
    r = conn.execute("SELECT f.data FROM sop_versions v JOIN sop_files f ON f.id = v.file_id WHERE v.id=?",
                     (version_id,)).fetchone()
    if r is None:
        raise ValueError("Dokument ne postoji.")
    return bytes(r[0])


def _safe(text: str) -> str:
    return re.sub(r"[^\w.-]+", "_", text, flags=re.UNICODE).strip("._") or "dokument"


def temp_root() -> Path:
    """Where the temporary copies go: %TEMP%\\BRPIS-SOP (tests replace it)."""
    return Path(tempfile.gettempdir()) / TEMP_DIR


def temp_copy(conn, version_id: int, folder: Path | None = None) -> Path:
    """Writes the document to a read-only temporary file and returns its path (the viewer opens it). A copy that
    is still open in a viewer (locked on Windows) is left alone and a new name is used."""
    v = version(conn, version_id)
    if v is None:
        raise ValueError("Verzija ne postoji.")
    data = document(conn, version_id)
    folder = Path(folder) if folder else temp_root()
    folder.mkdir(parents=True, exist_ok=True)
    base = _safe(f"{v['code']}_v{v['number']}")
    for i in range(50):
        path = folder / f"{base}{'' if i == 0 else f'_{i}'}{v['file_ext']}"
        if path.exists():
            try:
                if hashlib.sha256(path.read_bytes()).hexdigest() == v["sha256"]:
                    return path
                os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
                path.unlink()
            except OSError:
                continue
        try:
            path.write_bytes(data)
            os.chmod(path, stat.S_IREAD)
            return path
        except OSError:
            continue
    raise OSError("Privremena kopija dokumenta nije napravljena.")


# ---------------------------------------------------------------- the list and the signatures
def procedures(conn, user=None, *, place: str | None = ..., text: str = "", area: str = "",
               outstanding_only: bool = False, today: str | None = None) -> list[dict]:
    """The procedures as the user sees them, by area and code. Each row has the current version's fields under
    „version” (None while it has none), „signed_at” (the user's own signature of it) and „outstanding" (in his
    audience and not signed). The Administrator sees every procedure; others those whose current version is meant
    for them."""
    cur = {r["procedure_id"]: dict(r) for r in conn.execute(
        "SELECT * FROM sop_versions WHERE superseded_at IS NULL")}
    mine = {}
    if user is not None:
        mine = {r[0]: r[1] for r in conn.execute("SELECT version_id, signed_at FROM sop_signs WHERE username=?",
                                                 (user.username,))}
    words = [w.casefold() for w in str(text or "").split()]
    order = {k: i for i, k in enumerate(AREAS)}
    rows = sorted((dict(r) for r in conn.execute("SELECT * FROM sop_procedures")),
                  key=lambda p: (order.get(p["area"], 99), p["code"].casefold()))
    out = []
    for p in rows:
        v = cur.get(p["id"])
        meant = v is not None and in_audience(v, user, place)
        if not (may_manage(user) or meant):
            continue
        if area and p["area"] != area:
            continue
        p["version"] = v
        p["signed_at"] = mine.get(v["id"]) if v else None
        p["outstanding"] = bool(user is not None and meant and p["signed_at"] is None)
        if outstanding_only and not p["outstanding"]:
            continue
        if words:
            hay = f"{p['code']} {p['title']} {AREAS.get(p['area'], '')}".casefold()
            if not all(w in hay for w in words):
                continue
        out.append(p)
    return out


def outstanding(conn, user, place: str | None = ...) -> list[dict]:
    return procedures(conn, user, place=place, outstanding_only=True)


def outstanding_count(conn, user, place: str | None = ...) -> int:
    return len(outstanding(conn, user, place))


def sign(conn, version_id: int, user, password: str, host: str | None = None) -> str:
    """„Pročitao/la sam i razumeo/la”: the user's own BRPIS password again, then one row; returns the time.
    Only the current version can be signed, once per user. Raises ValueError / auth.AuthError for the window."""
    from .auth import AuthError, Users
    if user is None:
        raise ValueError("Potpis traži prijavljenog korisnika.")
    v = version(conn, version_id)
    if v is None:
        raise ValueError("Verzija ne postoji.")
    if v.get("superseded_at"):
        raise ValueError("Ova verzija je zamenjena – potpisuje se važeća verzija.")
    if signed_at(conn, version_id, user.username):
        raise ValueError("Ovu verziju ste već potpisali.")
    if not password:
        raise AuthError("Unesite svoju BRPIS lozinku.")
    Users(conn).authenticate(user.username, password)
    at = _now()
    with conn:
        conn.execute("INSERT INTO sop_signs (version_id, username, user_name, level, signed_at, host)"
                     " VALUES (?,?,?,?,?,?)", (version_id, user.username, user.display, user.level_label, at,
                                               host if host is not None else storage.hostname()))
    return at


def signed_at(conn, version_id: int, username: str) -> str | None:
    r = conn.execute("SELECT signed_at FROM sop_signs WHERE version_id=? AND username=?",
                     (version_id, username)).fetchone()
    return r[0] if r else None


def _users(conn, users):
    if users is None:
        from .auth import Users
        users = Users(conn).all()
    return users


def _expected(users, v: dict) -> list:
    levels = _expected_levels(v)
    return [u for u in users if u.active and (levels is None or u.role in levels)]


def signers(conn, version_id: int, user=None, users=None) -> list[dict]:
    """Who signed and who has not: signed first in the order of signing, then the expected users who have not, by
    name. Only for the Administrator."""
    _need_manage(user)
    v = version(conn, version_id)
    if v is None:
        raise ValueError("Verzija ne postoji.")
    users = _users(conn, users)
    by_name = {u.username.casefold(): u for u in users}
    got = {r["username"].casefold(): dict(r) for r in conn.execute(
        "SELECT * FROM sop_signs WHERE version_id=? ORDER BY signed_at, rowid", (version_id,))}
    out = []
    for key, r in got.items():
        u = by_name.get(key)
        out.append({"username": r["username"], "name": u.display if u else (r["user_name"] or r["username"]),
                    "level": u.level_label if u else (r["level"] or ""), "signed_at": r["signed_at"]})
    for u in sorted((u for u in _expected(users, v) if u.username.casefold() not in got),
                    key=lambda u: u.full_name.casefold()):
        out.append({"username": u.username, "name": u.display, "level": u.level_label, "signed_at": None})
    return out


def by_user(conn, user=None, users=None) -> list[dict]:
    """Per active user, the current versions meant for him (by level) that he has not signed. Only for the
    Administrator. Rows: {"username", "name", "level", "missing": [version dicts], "signed": n}."""
    _need_manage(user)
    users = _users(conn, users)
    cur = [dict(r) for r in conn.execute(
        "SELECT v.*, p.code, p.title, p.area FROM sop_versions v JOIN sop_procedures p ON p.id = v.procedure_id"
        " WHERE v.superseded_at IS NULL ORDER BY p.code COLLATE NOCASE")]
    signs = {(r[0], r[1].casefold()) for r in conn.execute("SELECT version_id, username FROM sop_signs")}
    out = []
    for u in sorted((u for u in users if u.active), key=lambda u: u.full_name.casefold()):
        meant = [v for v in cur if u in _expected([u], v)]
        missing = [v for v in meant if (v["id"], u.username.casefold()) not in signs]
        out.append({"username": u.username, "name": u.display, "level": u.level_label, "missing": missing,
                    "signed": len(meant) - len(missing)})
    return out


def overview(conn, user=None, users=None) -> list[dict]:
    """One row per current version: the procedure, the version and how many signed / have not."""
    _need_manage(user)
    users = _users(conn, users)
    out = []
    for p in procedures(conn, user):
        v = p["version"]
        if v is None:
            out.append({**p, "n_signed": 0, "n_missing": 0})
            continue
        rows = signers(conn, v["id"], user, users)
        n = sum(1 for r in rows if r["signed_at"])
        out.append({**p, "n_signed": n, "n_missing": len(rows) - n})
    return out


# ---------------------------------------------------------------- Excel
SIGN_HEADER = ["Ime i prezime", "Nivo naloga", "Potpisao/la", "Vreme"]
OVERVIEW_HEADER = ["Šifra", "Naziv", "Oblast", "Verzija", "Važi od", "Publika", "Potpisalo", "Nije potpisalo"]
MISSING_HEADER = ["Ime i prezime", "Nivo naloga", "Šifra", "Naziv", "Verzija", "Važi od"]


def sign_rows(rows: list[dict]) -> list[list[str]]:
    return [[r["name"], r["level"], "Da" if r["signed_at"] else "Ne", when_text(r["signed_at"])] for r in rows]


def overview_rows(rows: list[dict]) -> list[list]:
    out = []
    for p in rows:
        v = p["version"] or {}
        out.append([p["code"], p["title"], AREAS.get(p["area"], p["area"]), v.get("number", ""),
                    when_text(v.get("valid_from")), audience_text(v) if v else "", p["n_signed"], p["n_missing"]])
    return out


def missing_rows(rows: list[dict]) -> list[list[str]]:
    return [[r["name"], r["level"], v["code"], v["title"], v["number"], when_text(v["valid_from"])]
            for r in rows for v in r["missing"]]


def _sheet(wb, title: str, header: list[str], rows: list[list]) -> None:
    from openpyxl.styles import Font
    ws = wb.create_sheet(title[:31])
    xlsx_out.append(ws, header)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        xlsx_out.append(ws, r)
    ws.freeze_panes = "A2"
    for i, h in enumerate(header):
        width = max([len(str(h))] + [len(str(r[i])) for r in rows if i < len(r)]) + 2
        ws.column_dimensions[ws.cell(1, i + 1).column_letter].width = min(60, width)


def version_to_xlsx(path, v: dict, rows: list[dict]) -> None:
    """Who signed the version, and on a second sheet the version itself."""
    from openpyxl import Workbook
    wb = Workbook()
    wb.remove(wb.active)
    _sheet(wb, "Potpisi", SIGN_HEADER, sign_rows(rows))
    _sheet(wb, "Verzija", ["Polje", "Vrednost"], [
        ["Šifra", v["code"]], ["Naziv", v["title"]], ["Oblast", AREAS.get(v["area"], v["area"])],
        ["Verzija", v["number"]], ["Važi od", when_text(v["valid_from"])], ["Stanje", state_text(v)],
        ["Publika", audience_text(v)], ["Dokument", v["file_name"]], ["SHA-256", v["sha256"]],
        ["Dodao/la", v.get("created_by_name") or v.get("created_by") or ""],
        ["Dodato", when_text(v["created_at"])], ["Šta je novo", v.get("whats_new") or ""],
        ["Potpisalo", sum(1 for r in rows if r["signed_at"])],
        ["Nije potpisalo", sum(1 for r in rows if not r["signed_at"])]])
    xlsx_out.save(wb, path)


def all_to_xlsx(path, conn, user=None, users=None) -> None:
    """The whole picture: the current versions with their counts, and per user what is outstanding."""
    from openpyxl import Workbook
    users = _users(conn, users)
    wb = Workbook()
    wb.remove(wb.active)
    _sheet(wb, "Pregled", OVERVIEW_HEADER, overview_rows(overview(conn, user, users)))
    _sheet(wb, "Nepotpisano", MISSING_HEADER, missing_rows(by_user(conn, user, users)))
    xlsx_out.save(wb, path)
