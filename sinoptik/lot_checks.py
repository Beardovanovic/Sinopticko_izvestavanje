"""Verification of a new antibody lot (L2, coordinator's plan from the market research, 4 Dec 2026).

No Qt here, so it can be tested on its own. No schema bump: the table is made with CREATE TABLE IF NOT EXISTS at
every start (CaseDB.upgrade), like ab_usage and ihc_runs.

- The lot of an antibody lives in lab_antibodies.lot (one per antibody; a new one replaces the old one) and is copied
  to lab_order_antibodies.lot at „Završeno i predato”. When a lot is written that this antibody never had before
  (Podaci antitela, the import of a file, a receipt in Potrošnja with its lot), it starts as „Nije verifikovan”
  (seen(), called from Lab._write_details).
- Lots that were already in use on the day this table came (the lots on the list and on finished lines) are
  „Ranije u upotrebi”: no warning, but listed for the inspector.
- The record of a verification: date, control tissue or block, compared with the previous lot (da/ne), result
  (zadovoljava / ne zadovoljava), dilution and protocol (optional), done by (Imunolab technician or Administrator),
  confirmed by (a pathologist or the Administrator – never the one who entered it), comment. Entered → „Čeka
  potvrdu”; confirmed → „Verifikovan”. „Ne zadovoljava” marks the lot „Ne koristiti” at once.
- Which antibodies need it: all, unless the Administrator switched one off (settings key OFF_KEY, a JSON list of
  antibody ids – no schema change).
- Warnings, never blocks: where a lot is shown for staining („Na bojenju…”, the finished IHC card), on the
  Imunolab board (a count of the lots waiting) and under the pathologist's IHC row.
- „Verifikacija lotova” for a period, with an Excel export: one row per lot – the validation file an inspector asks
  for.
No patient data here.
"""
from __future__ import annotations

import json
from datetime import datetime
from . import xlsx_out

PENDING = "pending"     # Nije verifikovan
WAITING = "waiting"     # the record is in, a pathologist or the Administrator has not confirmed it yet
OK = "ok"               # Verifikovan
BAD = "bad"             # Ne koristiti: the verification did not pass
OLD = "old"             # Ranije u upotrebi: in use before lot verification came to BRPIS
STATUS_TEXT = {PENDING: "Nije verifikovan", WAITING: "Čeka potvrdu", OK: "Verifikovan", BAD: "Ne koristiti",
               OLD: "Ranije u upotrebi"}
WARN = (PENDING, WAITING)            # a warning while the antibody needs verification
RESULTS = {"pass": "zadovoljava", "fail": "ne zadovoljava"}
CONFIRM_ROLES = ("admin", "pathologist")
OFF_KEY = "lot_check_off"            # settings: [antibody id, …] that do not need lot verification
ACTION = "verifikacija lota"         # lab_log: a record entered, changed or confirmed
OFF_ACTION = "verifikacija lota: pravilo"
MAX_TEXT = 200                       # control tissue, dilution and protocol
MAX_COMMENT = 1000

SCHEMA = """
CREATE TABLE IF NOT EXISTS ab_lot_checks (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    antibody_id    INTEGER NOT NULL,
    lot            TEXT NOT NULL COLLATE NOCASE,
    status         TEXT NOT NULL,              -- pending | waiting | ok | bad | old
    seen_at        TEXT NOT NULL,              -- when BRPIS first saw this lot of this antibody
    checked_on     TEXT,                       -- the day of the verification (YYYY-MM-DD)
    tissue         TEXT,                       -- control tissue or block
    compared       INTEGER,                    -- 1 = compared with the previous lot, 0 = not
    previous_lot   TEXT,
    result         TEXT,                       -- pass | fail
    protocol       TEXT,                       -- dilution and protocol (optional)
    comment        TEXT,
    done_by        TEXT, done_name TEXT, done_at TEXT,
    confirmed_by   TEXT, confirmed_name TEXT, confirmed_at TEXT,
    UNIQUE (antibody_id, lot)
);
CREATE INDEX IF NOT EXISTS idx_ab_lot_checks_status ON ab_lot_checks(status);
"""


class LotError(Exception):
    """A message for the user (Serbian)."""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _tables(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def create(conn) -> None:
    """The table (CaseDB.upgrade, at every start, before live.create). The first time: the lots in use until now
    are „Ranije u upotrebi”."""
    tables = _tables(conn)
    first = "ab_lot_checks" not in tables
    conn.executescript(SCHEMA)
    if not first:
        return
    now = _now()
    with conn:
        if "lab_antibodies" in tables:
            conn.execute("INSERT OR IGNORE INTO ab_lot_checks (antibody_id, lot, status, seen_at)"
                         " SELECT id, TRIM(lot), ?, ? FROM lab_antibodies WHERE TRIM(COALESCE(lot, ''))!=''",
                         (OLD, now))
        if "lab_order_antibodies" in tables:
            conn.execute("INSERT OR IGNORE INTO ab_lot_checks (antibody_id, lot, status, seen_at)"
                         " SELECT DISTINCT antibody_id, TRIM(lot), ?, ? FROM lab_order_antibodies"
                         " WHERE antibody_id IS NOT NULL AND TRIM(COALESCE(lot, ''))!=''", (OLD, now))


def _lot(lot) -> str:
    return " ".join(str(lot or "").split())


def seen(conn, antibody_id: int, lot) -> bool:
    """Inside the caller's transaction: a lot written for this antibody. One it never had starts as „Nije
    verifikovan”; True when it is new."""
    lot = _lot(lot)
    if not lot or antibody_id is None:
        return False
    return conn.execute("INSERT OR IGNORE INTO ab_lot_checks (antibody_id, lot, status, seen_at) VALUES (?,?,?,?)",
                        (antibody_id, lot, PENDING, _now())).rowcount > 0


# ---------------------------------------------------------------- which antibodies need it
def _setting(conn, key: str) -> str | None:
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r[0] if r else None


def switched_off(conn) -> set[int]:
    """Antibodies (ids) the Administrator switched off: their new lots need no verification."""
    try:
        return {int(x) for x in json.loads(_setting(conn, OFF_KEY) or "[]")}
    except (ValueError, TypeError):
        return set()


def required(conn, antibody_id: int) -> bool:
    return antibody_id not in switched_off(conn)


def set_required(lab, antibody_id: int, on: bool, user=None) -> None:
    """„Zahteva verifikaciju lota”: the Administrator alone; on for every antibody until switched off."""
    if user is not None and user.role != "admin":
        raise LotError("Ovo podešava samo administrator.")
    conn = lab.conn
    with conn:
        name = conn.execute("SELECT name FROM lab_antibodies WHERE id=?", (antibody_id,)).fetchone()
        if name is None:
            raise LotError("Antitelo više ne postoji.")
        off = switched_off(conn)
        if (antibody_id not in off) == bool(on):
            return
        off = (off - {antibody_id}) if on else (off | {antibody_id})
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)",
                     (OFF_KEY, json.dumps(sorted(off))))
        lab._log(None, OFF_ACTION, user, f"{name[0]}: " + ("zahteva verifikaciju lota" if on
                                                           else "ne zahteva verifikaciju lota"))


# ---------------------------------------------------------------- reading
def check(conn, antibody_id: int, lot) -> dict | None:
    r = conn.execute("SELECT * FROM ab_lot_checks WHERE antibody_id=? AND lot=?", (antibody_id, _lot(lot))).fetchone()
    return dict(r) if r else None


def status_of(conn, antibody_id, lot, off: set[int] | None = None) -> str | None:
    """The state of this lot that calls for a warning: pending · waiting (only when the antibody needs verification)
    · bad (always); None = nothing to say (verified, in use before, no lot, verification switched off)."""
    lot = _lot(lot)
    if antibody_id is None or not lot:
        return None
    r = conn.execute("SELECT status FROM ab_lot_checks WHERE antibody_id=? AND lot=?", (antibody_id, lot)).fetchone()
    st = r[0] if r else PENDING                   # written past the hook (by hand in the file): not verified
    if st == BAD:
        return BAD
    if st in WARN:
        off = switched_off(conn) if off is None else off
        return None if antibody_id in off else st
    return None


def warning_text(status: str | None, lot: str = "") -> str:
    """One line for a warning colour: „lot 123 nije verifikovan” and the like; "" = nothing to say."""
    what = f"lot {lot}" if lot else "lot"
    return {PENDING: f"{what} nije verifikovan", WAITING: f"{what} – verifikacija čeka potvrdu",
            BAD: f"{what}: ne koristiti (verifikacija nije prošla)"}.get(status or "", "")


def current_lots(conn) -> dict[int, str]:
    """{antibody id: the lot in use now}."""
    return {r[0]: _lot(r[1]) for r in conn.execute("SELECT id, lot FROM lab_antibodies") if _lot(r[1])}


def line_states(conn, orders) -> dict[tuple[int, int], tuple[str, str]]:
    """{(order id, n): (status, lot)} of the antibody lines of these orders that call for a warning. A finished line
    has its lot; a line still in work is stained with the lot in use now."""
    now = current_lots(conn)
    off = switched_off(conn)
    out = {}
    for o in orders or ():
        for a in o.get("antibodies") or ():
            lot = _lot(a.get("lot")) or now.get(a.get("antibody_id"), "")
            st = status_of(conn, a.get("antibody_id"), lot, off)
            if st:
                out[(o["id"], a["n"])] = (st, lot)
    return out


def waiting_count(conn) -> int:
    """Lots in use now (one per antibody on the list) that wait for verification or its confirmation."""
    off = switched_off(conn)
    n = 0
    for r in conn.execute("SELECT a.id, c.status FROM lab_antibodies a JOIN ab_lot_checks c"
                          " ON c.antibody_id=a.id AND c.lot=TRIM(a.lot) WHERE a.active=1 AND c.status IN (?,?)",
                          WARN):
        if r[0] not in off:
            n += 1
    return n


def to_confirm(conn, user=None) -> int:
    """Records waiting for confirmation that this user may confirm (not those he entered himself)."""
    sql = "SELECT COUNT(*) FROM ab_lot_checks WHERE done_at IS NOT NULL AND confirmed_at IS NULL"
    args = []
    if user is not None:
        sql += " AND COALESCE(done_by, '')!=?"
        args.append(user.username)
    return conn.execute(sql, args).fetchone()[0]


def board_text(n: int) -> str:
    if not n:
        return ""
    word = "lot čeka" if n % 10 == 1 and n % 100 != 11 else "lota čekaju" if 2 <= n % 10 <= 4 and not \
        12 <= n % 100 <= 14 else "lotova čeka"
    return f"Verifikacija lotova: {n} {word}"


def lots(conn, date_from: str | None = None, date_to: str | None = None, only_open: bool = False) -> list[dict]:
    """One row per lot with the antibody's name, klon, proizvođač and – for the lot in use – rok trajanja, newest
    first. A period (YYYY-MM-DD, both ends included) takes the lots first seen or verified in it. only_open: the lots
    that wait for verification or its confirmation (of antibodies that need it)."""
    where, args = [], []
    if date_from:
        where.append("(substr(c.seen_at, 1, 10)>=? OR c.checked_on>=?)")
        args += [date_from, date_from]
    if date_to:
        where.append("(substr(c.seen_at, 1, 10)<=? OR (c.checked_on IS NOT NULL AND c.checked_on<=?))")
        args += [date_to, date_to]
    if date_from and date_to:                      # both ends: seen in the period, or verified in it
        where = ["((substr(c.seen_at, 1, 10) BETWEEN ? AND ?) OR (c.checked_on BETWEEN ? AND ?))"]
        args = [date_from, date_to, date_from, date_to]
    sql = ("SELECT c.*, a.name, a.clone, a.maker, a.active, CASE WHEN TRIM(a.lot)=c.lot THEN 1 ELSE 0 END AS current,"
           " CASE WHEN TRIM(a.lot)=c.lot THEN a.expires END AS expires FROM ab_lot_checks c"
           " LEFT JOIN lab_antibodies a ON a.id=c.antibody_id"
           + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY c.seen_at DESC, c.id DESC")
    off = switched_off(conn)
    out = []
    for r in conn.execute(sql, args):
        d = dict(r)
        d["name"] = d.get("name") or "?"
        d["required"] = d["antibody_id"] not in off
        if only_open and not (d["status"] in WARN and d["required"]):
            continue
        out.append(d)
    return out


def previous_lot(conn, antibody_id: int, lot) -> str:
    """The lot of this antibody seen just before this one – what a new lot is compared with."""
    r = conn.execute("SELECT lot FROM ab_lot_checks WHERE antibody_id=? AND lot!=? AND (seen_at, id) <"
                     " (SELECT seen_at, id FROM ab_lot_checks WHERE antibody_id=? AND lot=?)"
                     " ORDER BY seen_at DESC, id DESC LIMIT 1", (antibody_id, _lot(lot), antibody_id, _lot(lot))
                     ).fetchone()
    return r[0] if r else ""


def slides(conn, antibody_id: int, lot, before: str | None = None) -> int:
    """Finished antibody lines (slides) stained with this lot; before: only those finished before that moment."""
    sql = ("SELECT COUNT(*) FROM lab_order_antibodies x JOIN lab_orders o ON o.id=x.order_id"
           " WHERE x.antibody_id=? AND TRIM(x.lot)=? AND o.status='done'")
    args = [antibody_id, _lot(lot)]
    if before:
        sql += " AND o.done_at<?"
        args.append(before)
    return conn.execute(sql, args).fetchone()[0]


# ---------------------------------------------------------------- writing
def _need_lab(lab, user) -> None:
    """The record is entered by Imunolab (its technician) or the Administrator – those who keep the antibodies."""
    from .lab import LabError
    try:
        lab._need_antibodies(user)
    except LabError as e:
        raise LotError(str(e)) from None


def _clean(text, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def record(lab, antibody_id: int, lot, user, *, checked_on, tissue: str, compared: bool, result: str,
           previous: str = "", protocol: str = "", comment: str = "", seen_status: str | None = None) -> str:
    """The verification of one lot, entered or changed while nobody has confirmed it. Returns the new status:
    waiting (zadovoljava) or bad (ne zadovoljava – „Ne koristiti” at once). seen_status: the status the window
    showed; if a colleague changed the record meanwhile, nothing is written."""
    from .lab import LabError, parse_date, today
    _need_lab(lab, user)
    lot = _lot(lot)
    if not lot:
        raise LotError("Antitelo nema upisan lot.")
    if result not in RESULTS:
        raise LotError("Izaberite rezultat: zadovoljava ili ne zadovoljava.")
    try:
        day = parse_date(checked_on)
    except LabError as e:
        raise LotError(str(e)) from None
    if not day:
        raise LotError("Upišite datum verifikacije.")
    if day > today():
        raise LotError("Datum verifikacije ne može biti u budućnosti.")
    tissue = _clean(tissue, MAX_TEXT)
    if not tissue:
        raise LotError("Upišite kontrolno tkivo ili kalup.")
    previous = _clean(previous, 60) if compared else ""
    protocol = _clean(protocol, MAX_TEXT)
    comment = str(comment or "").strip()[:MAX_COMMENT]
    status = WAITING if result == "pass" else BAD
    conn = lab.conn
    with conn:
        name = conn.execute("SELECT name FROM lab_antibodies WHERE id=?", (antibody_id,)).fetchone()
        if name is None:
            raise LotError("Antitelo više ne postoji.")
        seen(conn, antibody_id, lot)
        old = check(conn, antibody_id, lot)
        if seen_status is not None and old["status"] != seen_status:
            raise LotError(f"Verifikaciju lota {lot} je u međuvremenu izmenio neko drugi – sada je: "
                           f"{STATUS_TEXT.get(old['status'], old['status'])}. Pogledajte je ponovo.")
        if old.get("confirmed_at"):
            raise LotError(f"Verifikacija lota {lot} je već potvrđena i ne menja se.")
        conn.execute("UPDATE ab_lot_checks SET status=?, checked_on=?, tissue=?, compared=?, previous_lot=?,"
                     " result=?, protocol=?, comment=?, done_by=?, done_name=?, done_at=? WHERE id=?",
                     (status, day, tissue, int(bool(compared)), previous or None, result, protocol or None,
                      comment or None, user.username if user else None, user.display if user else None, _now(),
                      old["id"]))
        changed = " (izmena)" if old.get("done_at") else ""
        lab._log(None, ACTION, user, f"{name[0]}, lot {lot}: {RESULTS[result]}{changed} – "
                                     f"{STATUS_TEXT[status].lower()}")
    return status


def confirm(lab, antibody_id: int, lot, user, seen_status: str | None = None) -> str:
    """A pathologist or the Administrator – not the one who entered it – confirms the record. zadovoljava →
    Verifikovan; ne zadovoljava stays „Ne koristiti”. Returns the new status."""
    if user is not None and user.role not in CONFIRM_ROLES:
        raise LotError("Verifikaciju lota potvrđuje patolog ili administrator.")
    lot = _lot(lot)
    conn = lab.conn
    with conn:
        old = check(conn, antibody_id, lot)
        if old is None or not old.get("done_at"):
            raise LotError("Za ovaj lot verifikacija još nije upisana.")
        if seen_status is not None and old["status"] != seen_status:
            raise LotError(f"Verifikaciju lota {lot} je u međuvremenu izmenio neko drugi. Pogledajte je ponovo.")
        if old.get("confirmed_at"):
            raise LotError(f"Verifikacija lota {lot} je već potvrđena.")
        if user is not None and old.get("done_by") == user.username:
            raise LotError("Verifikaciju potvrđuje druga osoba, ne ona koja ju je upisala.")
        status = OK if old["result"] == "pass" else BAD
        conn.execute("UPDATE ab_lot_checks SET status=?, confirmed_by=?, confirmed_name=?, confirmed_at=? WHERE id=?",
                     (status, user.username if user else None, user.display if user else None, _now(), old["id"]))
        name = conn.execute("SELECT name FROM lab_antibodies WHERE id=?", (antibody_id,)).fetchone()
        lab._log(None, ACTION, user, f"{name[0] if name else '?'}, lot {lot}: potvrđeno – "
                                     f"{STATUS_TEXT[status].lower()}")
    return status


def may_enter(user) -> bool:
    from .lab import user_labs
    return user is None or (user.can("lab_catalog") and "imuno" in user_labs(user))


def may_confirm(user, row: dict | None = None) -> bool:
    if user is not None and user.role not in CONFIRM_ROLES:
        return False
    if row is None:
        return True
    return bool(row.get("done_at")) and not row.get("confirmed_at") and (
        user is None or row.get("done_by") != user.username)


# ---------------------------------------------------------------- the inspector's file
HEADER = ["Antitelo", "Klon", "Proizvođač", "Lot", "Rok trajanja", "Prvi put upisan", "Status",
          "Datum verifikacije", "Kontrolno tkivo / kalup", "Upoređeno sa prethodnim lotom", "Prethodni lot",
          "Rezultat", "Razblaženje i protokol", "Uradio", "Potvrdio", "Potvrđeno", "Komentar",
          "Pločice obojene ovim lotom", "Od toga pre potvrde verifikacije", "Zahteva verifikaciju"]


def _d(iso: str | None) -> str:
    from .lab import fmt_date
    return fmt_date(iso[:10]) if iso else ""


def export_rows(conn, date_from: str | None, date_to: str | None) -> list[list]:
    out = []
    for r in lots(conn, date_from, date_to):
        stained = slides(conn, r["antibody_id"], r["lot"])
        early = (slides(conn, r["antibody_id"], r["lot"], r["confirmed_at"]) if r.get("confirmed_at")
                 else stained) if r["status"] != OLD else ""
        out.append([r["name"], r.get("clone") or "", r.get("maker") or "", r["lot"], _d(r.get("expires")),
                    _d(r["seen_at"]), STATUS_TEXT.get(r["status"], r["status"]), _d(r.get("checked_on")),
                    r.get("tissue") or "", "" if r.get("compared") is None else ("da" if r["compared"] else "ne"),
                    r.get("previous_lot") or "", RESULTS.get(r.get("result") or "", ""), r.get("protocol") or "",
                    r.get("done_name") or "", r.get("confirmed_name") or "", _d(r.get("confirmed_at")),
                    r.get("comment") or "", stained, early, "da" if r["required"] else "ne"])
    return out


def export_name(date_from: str | None, date_to: str | None) -> str:
    def d(iso):
        return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}" if iso else ""
    return f"Verifikacija lotova {d(date_from)}-{d(date_to)}.xlsx" if date_from or date_to else \
        "Verifikacija lotova.xlsx"


def export_xlsx(conn, path, date_from: str | None = None, date_to: str | None = None) -> int:
    """„Verifikacija lotova” of a period as an Excel workbook; returns the number of lots."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter
    rows = export_rows(conn, date_from, date_to)
    wb = Workbook()
    ws = wb.active
    ws.title = "Verifikacija lotova"
    period = (f"Period: {_d(date_from) or '…'} – {_d(date_to) or '…'}" if date_from or date_to else "Svi lotovi")
    xlsx_out.append(ws, [f"Verifikacija lotova antitela · {period}"])
    ws.cell(1, 1).font = Font(bold=True, size=12)
    xlsx_out.append(ws, HEADER)
    for c in range(1, len(HEADER) + 1):
        cell = ws.cell(2, c)
        cell.font = Font(bold=True)
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for row in rows:
        n = xlsx_out.append(ws, row)
        ws.cell(n, 4).number_format = "@"      # a lot keeps its leading zeros
    widths = [18, 14, 16, 14, 12, 12, 16, 12, 24, 12, 14, 14, 24, 20, 20, 12, 30, 10, 12, 10]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "B3"
    xlsx_out.save(wb, path)
    return len(rows)
