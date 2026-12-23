"""Tissue processor reagent rotation log (L8, coordinator's design of 4 Dec 2026).

A tissue processor is a device of „Aparati…” (lab_devices, v0.47) for which the Administrator defined stations: number,
reagent (formalin, alcohols by grade, xylene, paraffin …), an optional rotation group and the limits before a rotation
or change – maximum runs and/or cassettes and/or days. No new device kind: the stations make a device a processor.

Technicians and the Administrator book (rot_log, append-only, who / when / which computer):
    run      a run of the processor: date, program, number of cassettes (every active station counts it)
    change   fresh reagent in one station (optional lot and expiry): its counters start again
    rotate   one rotation group: stations of the group in order of their number; the reagent of the first is discarded,
             every later bottle moves one station forward with its counts, the last station gets fresh reagent
    topup    reagent added to a station (counters unchanged)
    cancel   a run booked by mistake is cancelled with a reason (ref_id); nothing is deleted or changed
The Administrator's edits of stations and limits are in the same log (station_add / station_edit / station_off /
station_on), so the history shows them too.

The counters of each station (runs, cassettes, days since its reagent was fresh) are replayed from the log in booking
order (state). Stations at or over a limit are marked; the lab window shows how many in its entry point. Nothing here
ever blocks lab work.

The cassettes of the day are only a suggestion (cassettes_suggestion): labels first printed that day, read from
label_prints (RFZO 4b) if that table exists; otherwise the program does not know and suggests nothing.

Tables are made at every start with CREATE TABLE IF NOT EXISTS (no schema number of their own). No Qt here.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from . import xlsx_out

SCHEMA = """
CREATE TABLE IF NOT EXISTS rot_stations (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id     INTEGER NOT NULL,              -- lab_devices.id
    number        INTEGER NOT NULL,              -- station number on the processor
    reagent       TEXT NOT NULL,
    grp           TEXT,                          -- rotation group (stations rotated together), NULL = only changed
    max_runs      INTEGER,
    max_cassettes INTEGER,
    max_days      INTEGER,
    active        INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rot_stations_device ON rot_stations(device_id, number);
CREATE TABLE IF NOT EXISTS rot_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id  INTEGER NOT NULL,
    station_id INTEGER,                          -- change / topup / station_*: the station
    kind       TEXT NOT NULL,                    -- run | change | rotate | topup | cancel | station_add | station_edit
                                                 -- | station_off | station_on
    grp        TEXT,                             -- rotate: the group
    run_date   TEXT,                             -- run: the day of the run (ISO date)
    program    TEXT,
    cassettes  INTEGER,
    lot        TEXT,
    expiry     TEXT,                             -- ISO date
    note       TEXT,                             -- cancel: the reason; station_*: what changed
    ref_id     INTEGER,                          -- cancel: the run cancelled
    by_user    TEXT,
    by_name    TEXT,
    host       TEXT,
    at         TEXT NOT NULL                     -- local time, ISO
);
CREATE INDEX IF NOT EXISTS idx_rot_log_device ON rot_log(device_id, id);
"""

TITLE = "Rotacija reagenasa procesora"
KINDS = {"run": "Ciklus", "change": "Zamenjen reagens", "rotate": "Rotacija", "topup": "Dopunjeno",
         "cancel": "Storno ciklusa", "station_add": "Stanica dodata", "station_edit": "Stanica izmenjena",
         "station_off": "Stanica uklonjena", "station_on": "Stanica vraćena"}
OK, NEAR, OVER = "ok", "near", "over"
NEAR_SHARE = 0.9                     # at 90 % of a limit the station is „blizu granice”
MAX_TEXT = 120
MAX_NOTE = 500
MAX_CASSETTES = 5000
MAX_LIMIT = 100000
REAGENT_HINTS = ("Formalin 10%", "Alkohol 70%", "Alkohol 80%", "Alkohol 96%", "Alkohol 100%", "Ksilol",
                 "Parafin")


class RotationError(ValueError):
    """What the user asked for cannot be booked; the text says why (Serbian)."""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def create(conn) -> None:
    """Both tables (CaseDB.upgrade, at every start)."""
    conn.executescript(SCHEMA)


def _host() -> str:
    from .storage import hostname
    return hostname()


def _text(v, what: str, limit: int = MAX_TEXT, required: bool = False) -> str | None:
    t = " ".join(str(v or "").split())
    if required and not t:
        raise RotationError(f"Upišite {what}.")
    if len(t) > limit:
        raise RotationError(f"{what[:1].upper() + what[1:]}: najviše {limit} znakova.")
    return t or None


def _limit(v, what: str) -> int | None:
    if v in (None, ""):
        return None
    try:
        n = int(str(v).strip())
    except ValueError:
        raise RotationError(f"Granica „{what}” mora biti ceo broj.") from None
    if n <= 0 or n > MAX_LIMIT:
        raise RotationError(f"Granica „{what}” mora biti između 1 i {MAX_LIMIT}.")
    return n


def _iso_date(v, what: str, required: bool = False) -> str | None:
    if v in (None, ""):
        if required:
            raise RotationError(f"Upišite {what}.")
        return None
    if isinstance(v, (date, datetime)):
        return v.isoformat()[:10]
    try:
        return date.fromisoformat(str(v)[:10]).isoformat()
    except ValueError:
        raise RotationError(f"Neispravan datum ({what}).") from None


def may_book(user) -> bool:
    """Technicians and the Administrator book runs and actions."""
    return user is None or user.can("lab_work")


def may_edit(user) -> bool:
    """Only the Administrator edits stations and limits."""
    return user is None or user.can("settings")


def _need(user, edit: bool = False) -> None:
    if not (may_edit(user) if edit else may_book(user)):
        raise RotationError("Stanice i granice podešava administrator." if edit else
                            "Cikluse i rad sa reagensima upisuju laboratorijski tehničari i administrator.")


def _log(conn, device_id: int, kind: str, user, station_id: int | None = None, **f) -> int:
    cur = conn.execute(
        "INSERT INTO rot_log (device_id, station_id, kind, grp, run_date, program, cassettes, lot, expiry, note,"
        " ref_id, by_user, by_name, host, at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (device_id, station_id, kind, f.get("grp"), f.get("run_date"), f.get("program"), f.get("cassettes"),
         f.get("lot"), f.get("expiry"), f.get("note"), f.get("ref_id"), user.username if user else None,
         user.display if user else None, f.get("host") or _host(), f.get("at") or _now()))
    return cur.lastrowid


# ---------------------------------------------------------------- processors and stations
def _device(conn, device_id: int) -> dict:
    r = conn.execute("SELECT * FROM lab_devices WHERE id=?", (device_id,)).fetchone()
    if r is None:
        raise RotationError("Aparat više ne postoji.")
    return dict(r)


def processors(conn, include_inactive_devices: bool = False) -> list[dict]:
    """The devices that have stations (each with name, model, active), in name order."""
    rows = conn.execute(
        "SELECT d.* FROM lab_devices d WHERE EXISTS (SELECT 1 FROM rot_stations s WHERE s.device_id=d.id AND"
        " s.active=1)" + ("" if include_inactive_devices else " AND d.active=1")).fetchall()
    return sorted((dict(r) for r in rows), key=lambda d: d["name"].lower())


def candidates(conn) -> list[dict]:
    """Devices of „Aparati…” that are not processors yet (the Administrator's „Dodaj procesor”); stainers left out."""
    rows = conn.execute(
        "SELECT d.* FROM lab_devices d WHERE d.active=1 AND d.kind != 'stainer' AND NOT EXISTS (SELECT 1 FROM"
        " rot_stations s WHERE s.device_id=d.id AND s.active=1)").fetchall()
    return sorted((dict(r) for r in rows), key=lambda d: d["name"].lower())


def stations(conn, device_id: int, active_only: bool = True) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM rot_stations WHERE device_id=?" + (" AND active=1" if active_only else "")
        + " ORDER BY number, id", (device_id,))]


def _station(conn, station_id: int) -> dict:
    r = conn.execute("SELECT * FROM rot_stations WHERE id=?", (station_id,)).fetchone()
    if r is None:
        raise RotationError("Stanica više ne postoji.")
    return dict(r)


def _describe_station(s: dict) -> str:
    lim = limits_text(s)
    return (f"{s['number']}. {s['reagent']}" + (f" (grupa {s['grp']})" if s.get("grp") else "")
            + (f", granice: {lim}" if lim else ""))


def _clean_station(conn, device_id: int, number, reagent, grp, max_runs, max_cassettes, max_days,
                   exclude: int | None = None) -> dict:
    try:
        n = int(str(number).strip())
    except (TypeError, ValueError):
        raise RotationError("Broj stanice mora biti ceo broj.") from None
    if n <= 0 or n > 99:
        raise RotationError("Broj stanice mora biti između 1 i 99.")
    same = conn.execute("SELECT 1 FROM rot_stations WHERE device_id=? AND number=? AND active=1 AND id IS NOT ?",
                        (device_id, n, exclude)).fetchone()
    if same:
        raise RotationError(f"Stanica {n} već postoji na ovom procesoru.")
    out = {"number": n, "reagent": _text(reagent, "reagens", required=True), "grp": _text(grp, "grupu rotacije"),
           "max_runs": _limit(max_runs, "ciklusa"), "max_cassettes": _limit(max_cassettes, "kasetica"),
           "max_days": _limit(max_days, "dana")}
    return out


def add_station(conn, device_id: int, user, number, reagent, grp=None, max_runs=None, max_cassettes=None,
                max_days=None) -> int:
    """The Administrator adds a station (its reagent counts as fresh from now)."""
    _need(user, edit=True)
    d = _device(conn, device_id)
    if d["kind"] == "stainer":
        raise RotationError("Stainer nije procesor tkiva.")
    s = _clean_station(conn, device_id, number, reagent, grp, max_runs, max_cassettes, max_days)
    now = _now()
    with conn:
        cur = conn.execute(
            "INSERT INTO rot_stations (device_id, number, reagent, grp, max_runs, max_cassettes, max_days, active,"
            " created_at) VALUES (?,?,?,?,?,?,?,1,?)",
            (device_id, s["number"], s["reagent"], s["grp"], s["max_runs"], s["max_cassettes"], s["max_days"], now))
        _log(conn, device_id, "station_add", user, cur.lastrowid, note=_describe_station(s), at=now)
    return cur.lastrowid


def edit_station(conn, station_id: int, user, number, reagent, grp=None, max_runs=None, max_cassettes=None,
                 max_days=None) -> None:
    """The Administrator changes a station's number, reagent, group or limits (its counters stay)."""
    _need(user, edit=True)
    old = _station(conn, station_id)
    s = _clean_station(conn, old["device_id"], number, reagent, grp, max_runs, max_cassettes, max_days,
                       exclude=station_id)
    if all(old[k] == s[k] for k in s):
        return
    with conn:
        conn.execute("UPDATE rot_stations SET number=?, reagent=?, grp=?, max_runs=?, max_cassettes=?, max_days=?"
                     " WHERE id=?", (s["number"], s["reagent"], s["grp"], s["max_runs"], s["max_cassettes"],
                                     s["max_days"], station_id))
        _log(conn, old["device_id"], "station_edit", user, station_id,
             note=f"{_describe_station(old)} → {_describe_station(s)}")


def set_station_active(conn, station_id: int, user, active: bool) -> None:
    """The Administrator takes a station off the processor (its history stays) or back."""
    _need(user, edit=True)
    s = _station(conn, station_id)
    if bool(s["active"]) == bool(active):
        return
    if active and conn.execute("SELECT 1 FROM rot_stations WHERE device_id=? AND number=? AND active=1",
                               (s["device_id"], s["number"])).fetchone():
        raise RotationError(f"Stanica {s['number']} već postoji na ovom procesoru.")
    with conn:
        conn.execute("UPDATE rot_stations SET active=? WHERE id=?", (1 if active else 0, station_id))
        _log(conn, s["device_id"], "station_on" if active else "station_off", user, station_id,
             note=_describe_station(s))


# ---------------------------------------------------------------- bookings
def book_run(conn, device_id: int, user, run_date=None, program="", cassettes=0, at: str | None = None) -> int:
    """A run of the processor: every active station counts it and its cassettes."""
    _need(user)
    _device(conn, device_id)
    if not stations(conn, device_id):
        raise RotationError("Procesor nema podešene stanice.")
    try:
        n = int(str(cassettes).strip() or 0)
    except ValueError:
        raise RotationError("Broj kasetica mora biti ceo broj.") from None
    if n < 0 or n > MAX_CASSETTES:
        raise RotationError(f"Broj kasetica mora biti između 0 i {MAX_CASSETTES}.")
    day = _iso_date(run_date or date.today(), "datum ciklusa", required=True)
    with conn:
        return _log(conn, device_id, "run", user, run_date=day, program=_text(program, "program"), cassettes=n,
                    at=at)


def change(conn, station_id: int, user, lot="", expiry=None, at: str | None = None) -> int:
    """Fresh reagent in a station: its counters start again."""
    _need(user)
    s = _station(conn, station_id)
    if not s["active"]:
        raise RotationError("Stanica je uklonjena sa procesora.")
    with conn:
        return _log(conn, s["device_id"], "change", user, station_id, lot=_text(lot, "lot"),
                    expiry=_iso_date(expiry, "rok trajanja"), at=at)


def topup(conn, station_id: int, user, note="", at: str | None = None) -> int:
    _need(user)
    s = _station(conn, station_id)
    if not s["active"]:
        raise RotationError("Stanica je uklonjena sa procesora.")
    with conn:
        return _log(conn, s["device_id"], "topup", user, station_id, note=_text(note, "napomenu", MAX_NOTE), at=at)


def groups(conn, device_id: int) -> list[str]:
    """Rotation groups of a processor with at least two active stations, in order of their first station."""
    seen: dict[str, int] = {}
    for s in stations(conn, device_id):
        if s["grp"]:
            seen[s["grp"]] = seen.get(s["grp"], 0) + 1
    return [g for g, n in seen.items() if n >= 2]


def rotate(conn, device_id: int, group: str, user, lot="", expiry=None, at: str | None = None) -> int:
    """One rotation of a group (see the module text); lot and expiry are of the fresh reagent in its last station."""
    _need(user)
    if group not in groups(conn, device_id):
        raise RotationError("Za rotaciju grupa mora imati bar dve stanice.")
    with conn:
        return _log(conn, device_id, "rotate", user, grp=group, lot=_text(lot, "lot"),
                    expiry=_iso_date(expiry, "rok trajanja"), at=at)


def cancel_run(conn, run_id: int, user, reason: str) -> int:
    """A run booked by mistake: cancelled with a reason, nothing is deleted."""
    _need(user)
    r = conn.execute("SELECT * FROM rot_log WHERE id=?", (run_id,)).fetchone()
    if r is None or r["kind"] != "run":
        raise RotationError("Stornirati se može samo upisan ciklus.")
    if conn.execute("SELECT 1 FROM rot_log WHERE kind='cancel' AND ref_id=?", (run_id,)).fetchone():
        raise RotationError("Ovaj ciklus je već storniran.")
    why = _text(reason, "razlog storna", MAX_NOTE, required=True)
    with conn:
        return _log(conn, r["device_id"], "cancel", user, ref_id=run_id, note=why)


# ---------------------------------------------------------------- the state of the stations
def _fresh(at: str, lot=None, expiry=None) -> dict:
    return {"since": at, "runs": 0, "cassettes": 0, "lot": lot, "expiry": expiry, "topups": 0}


def state(conn, device_id: int, today: date | None = None) -> list[dict]:
    """Every active station with its counters since its reagent was fresh, replayed from the log in booking order:
    runs, cassettes, days, lot, expiry, topups, and status ok / near / over with the reasons."""
    today = today or date.today()
    all_st = {s["id"]: s for s in stations(conn, device_id, active_only=False)}
    cur: dict[int, dict] = {}
    log = [dict(r) for r in conn.execute("SELECT * FROM rot_log WHERE device_id=? ORDER BY id", (device_id,))]
    cancelled = {r["ref_id"] for r in log if r["kind"] == "cancel"}
    active: set[int] = set()
    for r in log:
        k, sid = r["kind"], r["station_id"]
        if k in ("station_add", "station_on") and sid in all_st:
            active.add(sid)
            cur.setdefault(sid, _fresh(r["at"]))
            if k == "station_add":
                cur[sid] = _fresh(r["at"])
        elif k == "station_off":
            active.discard(sid)
        elif k == "run" and r["id"] not in cancelled:
            for s in active:
                cur[s]["runs"] += 1
                cur[s]["cassettes"] += r["cassettes"] or 0
        elif k == "change" and sid in cur:
            cur[sid] = _fresh(r["at"], r["lot"], r["expiry"])
        elif k == "topup" and sid in cur:
            cur[sid]["topups"] += 1
        elif k == "rotate":
            # the group as it was then: its active stations ordered by number (numbers as they are now)
            members = sorted((s for s in active if all_st[s]["grp"] == r["grp"]),
                             key=lambda s: (all_st[s]["number"], s))
            for a, b in zip(members, members[1:]):
                cur[a] = dict(cur[b])
            if members:
                cur[members[-1]] = _fresh(r["at"], r["lot"], r["expiry"])
    out = []
    for s in stations(conn, device_id):
        c = cur.get(s["id"]) or _fresh(s["created_at"])
        days = max(0, (today - date.fromisoformat(c["since"][:10])).days)
        row = {**s, **c, "days": days}
        row["status"], row["reasons"] = status(row, today)
        out.append(row)
    return out


def status(row: dict, today: date | None = None) -> tuple[str, list[str]]:
    """ok / near / over of one station and why: the limits reached and an expired reagent."""
    today = today or date.today()
    over, near = [], []
    for key, lim, name in (("runs", "max_runs", "ciklusa"), ("cassettes", "max_cassettes", "kasetica"),
                           ("days", "max_days", "dana")):
        limit = row.get(lim)
        if not limit:
            continue
        if row[key] >= limit:
            over.append(f"{name} {row[key]}/{limit}")
        elif row[key] >= NEAR_SHARE * limit:
            near.append(f"{name} {row[key]}/{limit}")
    if row.get("expiry") and row["expiry"] < today.isoformat():
        over.append(f"rok trajanja {_date(row['expiry'])} je istekao")
    if over:
        return OVER, over
    return (NEAR, near) if near else (OK, [])


def limits_text(s: dict) -> str:
    parts = [f"{s[k]} {name}" for k, name in (("max_runs", "ciklusa"), ("max_cassettes", "kasetica"),
                                              ("max_days", "dana")) if s.get(k)]
    return ", ".join(parts)


def over_count(conn, today: date | None = None) -> int:
    """Stations at or over a limit on every processor (the counter on the entry point)."""
    return sum(1 for p in processors(conn) for s in state(conn, p["id"], today) if s["status"] == OVER)


def stamp(conn) -> int:
    """Changes whenever something is booked or a station changes: the counter rereads only then."""
    return conn.execute("SELECT COALESCE(MAX(id), 0) FROM rot_log").fetchone()[0]


def programs(conn, device_id: int, limit: int = 20) -> list[str]:
    """Programs booked on the processor, the most recent first (the choices of „Program”)."""
    out: list[str] = []
    for r in conn.execute("SELECT program FROM rot_log WHERE device_id=? AND kind='run' AND program IS NOT NULL"
                          " ORDER BY id DESC LIMIT 300", (device_id,)):
        if r[0] not in out:
            out.append(r[0])
        if len(out) >= limit:
            break
    return out


def cassettes_suggestion(conn, day=None) -> int | None:
    """Cassettes whose labels were first printed that day, if the program records printed labels (RFZO 4b,
    table label_prints); None when it does not know. Only a suggestion: never booked by itself."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='label_prints'").fetchone():
        return None
    d = _iso_date(day or date.today(), "datum", required=True)
    from .labels import CASSETTE
    nxt = (date.fromisoformat(d) + timedelta(days=1)).isoformat()     # v0.156.0 (C46): through the index on at
    n = conn.execute("SELECT COUNT(*) FROM label_prints WHERE kind=? AND at >= ? AND at < ?",
                     (CASSETTE, d, nxt)).fetchone()[0]
    return n or None


# ---------------------------------------------------------------- history and Excel
def _date(iso: str | None) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}." if iso and len(iso) >= 10 else (iso or "")


def _time(iso: str | None) -> str:
    return f"{_date(iso)} {iso[11:16]}" if iso and len(iso) >= 16 else _date(iso)


def history(conn, device_id: int) -> list[dict]:
    """Every movement of a processor, newest first, with the station as it is named now."""
    names = {s["id"]: f"{s['number']}. {s['reagent']}" for s in stations(conn, device_id, active_only=False)}
    rows = [dict(r) for r in conn.execute("SELECT * FROM rot_log WHERE device_id=? ORDER BY id DESC",
                                          (device_id,))]
    cancelled = {r["ref_id"] for r in rows if r["kind"] == "cancel"}
    for r in rows:
        r["station"] = names.get(r["station_id"], "")
        r["cancelled"] = r["kind"] == "run" and r["id"] in cancelled
    return rows


HISTORY_HEADER = ["Vreme", "Radnja", "Stanica / grupa", "Datum ciklusa", "Program", "Kasetica", "Lot",
                  "Rok trajanja", "Napomena", "Upisao/la", "Računar"]


def history_rows(rows: list[dict]) -> list[list]:
    out = []
    for r in rows:
        what = KINDS.get(r["kind"], r["kind"]) + (" (stornirano)" if r.get("cancelled") else "")
        note = r["note"] or ""
        if r["kind"] == "cancel":
            note = f"ciklus br. {r['ref_id']}: {note}"
        out.append([_time(r["at"]), what, r["station"] or (f"grupa {r['grp']}" if r["grp"] else ""),
                    _date(r["run_date"]), r["program"] or "", r["cassettes"] if r["kind"] == "run" else "",
                    r["lot"] or "", _date(r["expiry"]), note, r["by_name"] or r["by_user"] or "", r["host"] or ""])
    return out


STATE_HEADER = ["Stanica", "Reagens", "Grupa", "Ciklusa", "Kasetica", "Dana", "Granice", "Svež od", "Lot",
                "Rok trajanja", "Dopuna", "Stanje"]
STATUS_TEXT = {OK: "u redu", NEAR: "blizu granice", OVER: "na granici ili preko"}


def state_rows(rows: list[dict]) -> list[list]:
    return [[s["number"], s["reagent"], s["grp"] or "",
             f"{s['runs']}/{s['max_runs']}" if s["max_runs"] else s["runs"],
             f"{s['cassettes']}/{s['max_cassettes']}" if s["max_cassettes"] else s["cassettes"],
             f"{s['days']}/{s['max_days']}" if s["max_days"] else s["days"],
             limits_text(s), _date(s["since"]), s["lot"] or "", _date(s["expiry"]), s["topups"],
             STATUS_TEXT[s["status"]] + (": " + "; ".join(s["reasons"]) if s["reasons"] else "")] for s in rows]


def to_xlsx(path, conn, device_id: int) -> None:
    """The history of one processor and, on a second sheet, the state of its stations now."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    d = _device(conn, device_id)
    wb = Workbook()
    sheets = ((wb.active, "Istorija", HISTORY_HEADER, history_rows(history(conn, device_id))),
              (wb.create_sheet(), "Stanje stanica", STATE_HEADER, state_rows(state(conn, device_id))))
    for ws, title, header, rows in sheets:
        ws.title = title
        xlsx_out.append(ws, [f"{TITLE}: {d['name']}"])
        ws["A1"].font = Font(bold=True)
        xlsx_out.append(ws, header)
        for c in ws[2]:
            c.font = Font(bold=True)
        for r in rows:
            xlsx_out.append(ws, r)
        ws.freeze_panes = "A3"
        for i, h in enumerate(header, 1):
            width = max([len(h)] + [len(str(r[i - 1])) for r in rows[:300]]) + 2
            ws.column_dimensions[get_column_letter(i)].width = min(width, 60)
    xlsx_out.save(wb, path)
