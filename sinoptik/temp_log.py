"""„Temperature” – the laboratory's temperature log (L4, coordinator's design of 4 Dec 2026).

Fridges, freezers, the paraffin oven, the water bath and the rooms of the laboratories are measured every working
day; until now the readings were kept on paper. BRPIS keeps them here.

Measuring points (`temp_points`) are set by the Administrator (permission lab_registry): a name – or a device of
the list „Aparati…” (lab_devices, v0.47), whose name is then read from that list and never typed twice –, a kind
(KINDS), the lab bench the point belongs to (BENCHES), the allowed range in °C (and in % humidity, for a room only,
optional), how often a reading is expected (FREQUENCIES) and whether the point is active or retired.

Readings (`temp_readings`) are entered by the technician at the board („Temperature…”): one number per point, time
and user saved automatically. A reading keeps the limits that were valid when it was taken, so a later change of a
point's range never changes the history. A value out of range needs a short „Preduzeta mera” (a pick-list the
Administrator edits in the settings, plus free text); it never blocks any other work. A reading can be corrected
the same day only: the correction is a new row, the old one stays in the log, marked as superseded.

The monthly sheet (month_sheet, sheet_html, export_xlsx) lists the days of a month for one point or for every point
of a bench, with the out-of-range rows, their actions and corrections, and the Administrator's sign-off
„Pregledao/la” (`temp_signoffs`, permission lab_registry).

Benches: the three laboratories of lab.LABS and „Makroskopija”, which is not a laboratory of the board; its points
are shown to every user who works at the board (permission lab_work), next to the points of his own laboratories.

The tables are made at every start with CREATE TABLE IF NOT EXISTS (no schema number of their own, as
communications.py). No patient data. No Qt here: the windows are in sinoptik/ui/temp_log.py.
"""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta
from html import escape as _esc

from . import lab as L
from . import xlsx_out

KINDS = {"frizider": "Frižider", "zamrzivac": "Zamrzivač", "parafin": "Termostat za parafin",
         "kupatilo": "Vodeno kupatilo", "prostorija": "Prostorija", "drugo": "Drugo"}
ROOM = "prostorija"                       # the only kind that may also have a humidity range
# what the Administrator's window fills in for a new point of the kind (he changes it; nothing checks against it)
DEFAULT_RANGES = {"frizider": (2.0, 8.0), "zamrzivac": (-25.0, -15.0), "parafin": (56.0, 62.0),
                  "kupatilo": (40.0, 47.0), "prostorija": (18.0, 25.0), "drugo": (15.0, 25.0)}
DEFAULT_HUMIDITY = (30.0, 70.0)
GROSS = "gross"
BENCHES = {"histo": "Histolab", "imuno": "Imunolab", "cyto": "Citologija", GROSS: "Makroskopija"}
FREQUENCIES = {"workdays": "Radnim danima", "daily": "Svaki dan", "weekly": "Jednom nedeljno"}
DEFAULT_FREQUENCY = "workdays"

TEMP_LIMITS = (-100.0, 300.0)             # a number outside is a typing error, not a reading
HUMIDITY_LIMITS = (0.0, 100.0)
MAX_NAME = 80
MAX_ACTION = 300
MAX_NOTE = 300

ACTIONS_KEY = "temp_actions"              # settings: the pick-list „Preduzeta mera”, one per line
DEFAULT_ACTIONS = ("Ponovljeno merenje",
                   "Vrata zatvorena / podešen termostat",
                   "Materijal premešten u drugi uređaj",
                   "Prijavljeno servisu")

BUTTON = "Temperature…"
BUTTON_TIP = ("Dnevni upis temperatura frižidera, zamrzivača, termostata za parafin, vodenog kupatila i prostorija; "
              "mesečni list")
ACTION_LABEL = "Preduzeta mera"
SIGN_LABEL = "Pregledao/la"
OUT_TEXT = "van opsega"
MISSING_TEXT = "nije upisano"
WEEKDAYS = ("pon", "uto", "sre", "čet", "pet", "sub", "ned")
MONTHS = ("januar", "februar", "mart", "april", "maj", "jun", "jul", "avgust", "septembar", "oktobar", "novembar",
          "decembar")

SCHEMA = """
CREATE TABLE IF NOT EXISTS temp_points (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT,                          -- NULL when device_id is set: the device's name is used
    kind       TEXT NOT NULL,                 -- KINDS
    bench      TEXT NOT NULL,                 -- histo | imuno | cyto | gross
    device_id  INTEGER,                       -- lab_devices.id („Aparati…”), or NULL
    t_min      REAL NOT NULL,
    t_max      REAL NOT NULL,
    h_min      REAL,                          -- humidity %, a room only, optional
    h_max      REAL,
    frequency  TEXT NOT NULL DEFAULT 'workdays',
    active     INTEGER NOT NULL DEFAULT 1,    -- 0 = retired: no longer expected, its readings stay
    note       TEXT,
    created_at TEXT NOT NULL,
    changed_at TEXT NOT NULL,
    changed_by TEXT
);
CREATE TABLE IF NOT EXISTS temp_readings (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    point_id      INTEGER NOT NULL,
    day           TEXT NOT NULL,              -- YYYY-MM-DD
    at            TEXT NOT NULL,              -- local time, ISO
    value         REAL NOT NULL,              -- °C
    humidity      REAL,                       -- %
    t_min         REAL NOT NULL,              -- the limits valid when the reading was taken
    t_max         REAL NOT NULL,
    h_min         REAL,
    h_max         REAL,
    out_of_range  INTEGER NOT NULL DEFAULT 0,
    action        TEXT,                       -- „Preduzeta mera”, required when out of range
    by_user       TEXT,
    by_name       TEXT,
    host          TEXT,
    corrects      INTEGER,                    -- the id of the reading this one corrects (same day)
    superseded_by INTEGER                     -- set on the old reading when it was corrected
);
CREATE INDEX IF NOT EXISTS idx_temp_readings_point_day ON temp_readings(point_id, day);
CREATE INDEX IF NOT EXISTS idx_temp_readings_day ON temp_readings(day);
CREATE TABLE IF NOT EXISTS temp_signoffs (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    scope   TEXT NOT NULL,                    -- point:<id> | bench:<key>
    month   TEXT NOT NULL,                    -- YYYY-MM
    by_user TEXT,
    by_name TEXT,
    at      TEXT NOT NULL,
    note    TEXT,
    UNIQUE (scope, month)
);
"""


class TempError(L.LabError):
    """A message for the user (Serbian)."""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def create(conn) -> None:
    """The three tables (CaseDB.upgrade, at every start, before live.create)."""
    conn.executescript(SCHEMA)


def stamp(conn) -> tuple:
    """Changes whenever a point, a reading or a sign-off changes – the board reloads its badge only then."""
    r = conn.execute("SELECT (SELECT COALESCE(MAX(id), 0) FROM temp_readings),"
                     " (SELECT COALESCE(MAX(changed_at), '') || COUNT(*) FROM temp_points),"
                     " (SELECT COUNT(*) FROM temp_signoffs)").fetchone()
    return tuple(r)


# ---------------------------------------------------------------- small helpers
def _need(user, action: str = "lab_registry") -> None:
    if user is not None and not user.can(action):
        raise TempError("Ovo nije dozvoljeno za vaš nivo naloga.")


def _clean(text, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def parse_number(text, what: str = "Vrednost") -> float | None:
    """'4,5' / '4.5' / ' -18 ' -> float; '' -> None. Raises TempError for anything else."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    s = str(text).strip().replace("−", "-").replace("°C", "").replace("%", "").strip()
    if not s:
        return None
    if not re.fullmatch(r"[+-]?\d+([.,]\d+)?", s):
        raise TempError(f"{what}: „{text}” nije broj.")
    return float(s.replace(",", "."))


def fmt(value, unit: str = "°C") -> str:
    """4.5 -> '4,5 °C'; whole numbers without a decimal; None -> ''."""
    if value is None:
        return ""
    v = round(float(value), 1)
    text = (f"{v:.0f}" if v == int(v) else f"{v:.1f}").replace(".", ",").replace("-", "−")
    return f"{text} {unit}" if unit else text


def range_text(lo, hi, unit: str = "°C") -> str:
    if lo is None or hi is None:
        return ""
    return f"{fmt(lo, '')} do {fmt(hi, '')} {unit}"


def date_text(iso: str | None) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}." if iso and len(iso) >= 10 else (iso or "")


def time_text(iso: str | None) -> str:
    return iso[11:16] if iso and len(iso) >= 16 else ""


def month_text(month: str) -> str:
    """'2026-12' -> 'decembar 2026.'"""
    y, m = int(month[:4]), int(month[5:7])
    return f"{MONTHS[m - 1]} {y}."


def _day(day) -> date:
    if day is None:
        return date.today()
    if isinstance(day, date):
        return day
    return date.fromisoformat(str(day)[:10])


def user_benches(user) -> tuple[str, ...]:
    """The benches whose points the user enters: his laboratories (lab.user_labs) and Makroskopija for everyone
    who works at the board; the administrator (and user None, in tests) every bench."""
    if user is None or user.role == "admin":
        return tuple(BENCHES)
    if not user.can("lab_work"):
        return ()
    labs = L.user_labs(user)
    return tuple(b for b in BENCHES if b in labs or b == GROSS)


def is_due(point: dict, day=None) -> bool:
    """Is a reading expected for the point on `day`? Weekly points: on every working day of the week until the
    week has a reading (see missing())."""
    d = _day(day)
    if not point.get("active", 1):
        return False
    if point.get("frequency") == "daily":
        return True
    return d.weekday() < 5


# ---------------------------------------------------------------- points
def _devices(conn) -> dict[int, dict]:
    try:
        return {r["id"]: dict(r) for r in conn.execute("SELECT id, name, active FROM lab_devices")}
    except Exception:  # noqa: BLE001 - a database without the lab tables (tests of other parts)
        return {}


def _with_name(p: dict, devices: dict) -> dict:
    dev = devices.get(p.get("device_id")) if p.get("device_id") else None
    p["device_name"] = dev["name"] if dev else None
    p["label"] = (dev["name"] if dev else None) or p.get("name") or f"Merno mesto {p['id']}"
    p["bench_label"] = BENCHES.get(p["bench"], p["bench"])
    p["kind_label"] = KINDS.get(p["kind"], p["kind"])
    p["frequency_label"] = FREQUENCIES.get(p["frequency"], p["frequency"])
    p["range_label"] = range_text(p["t_min"], p["t_max"])
    p["humidity_label"] = range_text(p.get("h_min"), p.get("h_max"), "%")
    return p


def _bench_order(bench: str) -> int:
    keys = list(BENCHES)
    return keys.index(bench) if bench in keys else len(keys)


def points(conn, benches=None, active_only: bool = True) -> list[dict]:
    """The measuring points (of the benches given), sorted by bench, then name."""
    rows = [dict(r) for r in conn.execute("SELECT * FROM temp_points")]
    devices = _devices(conn)
    out = []
    for p in rows:
        if active_only and not p["active"]:
            continue
        if benches is not None and p["bench"] not in benches:
            continue
        out.append(_with_name(p, devices))
    return sorted(out, key=lambda p: (not p["active"], _bench_order(p["bench"]), L.natural_key(p["label"])))


def point(conn, point_id) -> dict | None:
    r = conn.execute("SELECT * FROM temp_points WHERE id=?", (point_id,)).fetchone()
    return _with_name(dict(r), _devices(conn)) if r else None


def _point_fields(conn, *, name, kind, bench, device_id, t_min, t_max, h_min, h_max, frequency, note) -> dict:
    if kind not in KINDS:
        raise TempError("Izaberite vrstu mernog mesta.")
    if bench not in BENCHES:
        raise TempError("Izaberite radno mesto (Histolab, Imunolab, Citologija ili Makroskopija).")
    if frequency not in FREQUENCIES:
        raise TempError("Izaberite koliko često se meri.")
    device_id = int(device_id) if device_id not in (None, "", 0) else None
    if device_id is not None and device_id not in _devices(conn):
        raise TempError("Izabrani aparat više nije na spisku aparata.")
    name = _clean(name, MAX_NAME) or None
    if device_id is None and not name:
        raise TempError("Upišite naziv mernog mesta ili izaberite aparat sa spiska.")
    if device_id is not None:
        name = None                                   # the device's own name is used, never typed twice
    t_min, t_max = parse_number(t_min, "Najniža temperatura"), parse_number(t_max, "Najviša temperatura")
    if t_min is None or t_max is None:
        raise TempError("Upišite dozvoljeni opseg temperature (najnižu i najvišu).")
    if not TEMP_LIMITS[0] <= t_min < t_max <= TEMP_LIMITS[1]:
        raise TempError("Najniža temperatura mora biti manja od najviše.")
    h_min, h_max = parse_number(h_min, "Najniža vlažnost"), parse_number(h_max, "Najviša vlažnost")
    if kind != ROOM:
        h_min = h_max = None                          # humidity only for a room
    if (h_min is None) != (h_max is None):
        raise TempError("Za vlažnost upišite i najnižu i najvišu vrednost, ili nijednu.")
    if h_min is not None and not HUMIDITY_LIMITS[0] <= h_min < h_max <= HUMIDITY_LIMITS[1]:
        raise TempError("Vlažnost: najniža mora biti manja od najviše, između 0 i 100 %.")
    note = _clean(note, MAX_NOTE) or None
    return {"name": name, "kind": kind, "bench": bench, "device_id": device_id, "t_min": t_min, "t_max": t_max,
            "h_min": h_min, "h_max": h_max, "frequency": frequency, "note": note}


def add_point(conn, user=None, *, name: str = "", kind: str, bench: str, device_id=None, t_min, t_max,
              h_min=None, h_max=None, frequency: str = DEFAULT_FREQUENCY, note: str = "") -> int:
    """The Administrator adds a measuring point; returns its id."""
    _need(user)
    f = _point_fields(conn, name=name, kind=kind, bench=bench, device_id=device_id, t_min=t_min, t_max=t_max,
                      h_min=h_min, h_max=h_max, frequency=frequency, note=note)
    now = _now()
    with conn:
        cur = conn.execute(
            "INSERT INTO temp_points (name, kind, bench, device_id, t_min, t_max, h_min, h_max, frequency, note,"
            " created_at, changed_at, changed_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (f["name"], f["kind"], f["bench"], f["device_id"], f["t_min"], f["t_max"], f["h_min"], f["h_max"],
             f["frequency"], f["note"], now, now, user.username if user else None))
    return cur.lastrowid


def edit_point(conn, point_id: int, user=None, *, name: str = "", kind: str, bench: str, device_id=None, t_min,
               t_max, h_min=None, h_max=None, frequency: str = DEFAULT_FREQUENCY, note: str = "") -> None:
    """Changes a point. Readings already taken keep the limits they were taken with."""
    _need(user)
    if point(conn, point_id) is None:
        raise TempError("Merno mesto više ne postoji.")
    f = _point_fields(conn, name=name, kind=kind, bench=bench, device_id=device_id, t_min=t_min, t_max=t_max,
                      h_min=h_min, h_max=h_max, frequency=frequency, note=note)
    with conn:
        conn.execute("UPDATE temp_points SET name=?, kind=?, bench=?, device_id=?, t_min=?, t_max=?, h_min=?, h_max=?,"
                     " frequency=?, note=?, changed_at=?, changed_by=? WHERE id=?",
                     (f["name"], f["kind"], f["bench"], f["device_id"], f["t_min"], f["t_max"], f["h_min"], f["h_max"],
                      f["frequency"], f["note"], _now(), user.username if user else None, point_id))


def set_point_active(conn, point_id: int, active: bool, user=None) -> None:
    """Retired (no longer expected, kept with its readings) or back in use."""
    _need(user)
    if point(conn, point_id) is None:
        raise TempError("Merno mesto više ne postoji.")
    with conn:
        conn.execute("UPDATE temp_points SET active=?, changed_at=?, changed_by=? WHERE id=?",
                     (int(bool(active)), _now(), user.username if user else None, point_id))


def remove_point(conn, point_id: int, user=None) -> str:
    """A point that has no reading is deleted; one with readings is only retired. Returns deleted | retired."""
    _need(user)
    if point(conn, point_id) is None:
        return "deleted"
    if conn.execute("SELECT 1 FROM temp_readings WHERE point_id=? LIMIT 1", (point_id,)).fetchone():
        set_point_active(conn, point_id, False, user)
        return "retired"
    with conn:
        conn.execute("DELETE FROM temp_points WHERE id=?", (point_id,))
    return "deleted"


# ---------------------------------------------------------------- the pick-list „Preduzeta mera”
def actions(conn) -> list[str]:
    r = conn.execute("SELECT value FROM settings WHERE key=?", (ACTIONS_KEY,)).fetchone()
    if r is None or r[0] is None:
        return list(DEFAULT_ACTIONS)
    return [a for a in (_clean(x, MAX_ACTION) for x in str(r[0]).splitlines()) if a]


def set_actions(conn, items, user=None) -> list[str]:
    """The Administrator's list (a list or text with one per line); duplicates and empty lines are dropped."""
    _need(user)
    if isinstance(items, str):
        items = items.splitlines()
    seen, out = set(), []
    for a in (_clean(x, MAX_ACTION) for x in items):
        if a and a.casefold() not in seen:
            seen.add(a.casefold())
            out.append(a)
    with conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (ACTIONS_KEY, "\n".join(out)))
    return out


# ---------------------------------------------------------------- readings
def _current(conn, point_id: int, day: str) -> dict | None:
    r = conn.execute("SELECT * FROM temp_readings WHERE point_id=? AND day=? AND superseded_by IS NULL"
                     " ORDER BY id DESC LIMIT 1", (point_id, day)).fetchone()
    return dict(r) if r else None


def out_of_range(value, lo, hi) -> bool:
    return value is not None and lo is not None and hi is not None and not lo <= value <= hi


def record(conn, user, point_id: int, value, humidity=None, action: str = "", day=None,
           host: str | None = None) -> int | None:
    """Writes today's reading of a point (or corrects today's reading: a new row, the old one kept as superseded).
    Returns the id of the new reading, or None when nothing changed. Raises TempError for what the window must ask
    again: a value that is not a number, a missing „Preduzeta mera” for a value out of range, a point of another
    bench."""
    _need(user, "lab_work")
    p = point(conn, point_id)
    if p is None:
        raise TempError("Merno mesto više ne postoji.")
    if not p["active"]:
        raise TempError(f"Merno mesto „{p['label']}” nije više u upotrebi.")
    if p["bench"] not in user_benches(user):
        raise TempError(f"Merno mesto „{p['label']}” pripada radnom mestu {p['bench_label']}.")
    d = _day(day).isoformat()
    if d != date.today().isoformat():
        raise TempError("Upisuje se i ispravlja samo današnje merenje.")
    v = parse_number(value, p["label"])
    if v is None:
        raise TempError(f"Upišite temperaturu za „{p['label']}”.")
    if not TEMP_LIMITS[0] <= v <= TEMP_LIMITS[1]:
        raise TempError(f"„{p['label']}”: {fmt(v)} nije moguća vrednost. Proverite upis.")
    h = parse_number(humidity, f"{p['label']} – vlažnost")
    has_h = p["h_min"] is not None
    if has_h and h is None:
        raise TempError(f"Upišite vlažnost za „{p['label']}”.")
    if not has_h:
        h = None
    if h is not None and not HUMIDITY_LIMITS[0] <= h <= HUMIDITY_LIMITS[1]:
        raise TempError(f"„{p['label']}”: vlažnost mora biti između 0 i 100 %.")
    out = out_of_range(v, p["t_min"], p["t_max"]) or out_of_range(h, p["h_min"], p["h_max"])
    action = _clean(action, MAX_ACTION)
    if out and not action:
        raise TempError(f"„{p['label']}”: vrednost je van opsega ({p['range_label']}"
                        + (f", vlažnost {p['humidity_label']}" if has_h else "") + f"). Upišite „{ACTION_LABEL}”.")
    if not out:
        action = ""
    old = _current(conn, point_id, d)
    if old is not None and old["value"] == v and old["humidity"] == h and (old["action"] or "") == action:
        return None                                   # nothing changed
    with conn:
        cur = conn.execute(
            "INSERT INTO temp_readings (point_id, day, at, value, humidity, t_min, t_max, h_min, h_max, out_of_range,"
            " action, by_user, by_name, host, corrects) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (point_id, d, _now(), v, h, p["t_min"], p["t_max"], p["h_min"], p["h_max"], int(out), action or None,
             user.username if user else None, user.display if user else None, host, old["id"] if old else None))
        if old is not None:
            conn.execute("UPDATE temp_readings SET superseded_by=? WHERE id=?", (cur.lastrowid, old["id"]))
    return cur.lastrowid


def readings(conn, point_id: int, date_from: str, date_to: str, current_only: bool = False) -> list[dict]:
    """The readings of a point between two days (both included), oldest first."""
    rows = conn.execute("SELECT * FROM temp_readings WHERE point_id=? AND day BETWEEN ? AND ?"
                        + (" AND superseded_by IS NULL" if current_only else "") + " ORDER BY day, id",
                        (point_id, date_from, date_to))
    return [dict(r) for r in rows]


def _week_has_reading(conn, point_id: int, d: date) -> bool:
    monday = d - timedelta(days=d.weekday())
    return bool(conn.execute("SELECT 1 FROM temp_readings WHERE point_id=? AND day BETWEEN ? AND ? LIMIT 1",
                             (point_id, monday.isoformat(), (monday + timedelta(days=6)).isoformat())).fetchone())


def today_list(conn, user, day=None) -> list[dict]:
    """Every active point of the user's benches with today's reading (or None), whether one is due today, and
    whether it is missing. The entry window lists them."""
    d = _day(day)
    out = []
    for p in points(conn, user_benches(user)):
        p["reading"] = _current(conn, p["id"], d.isoformat())
        due = is_due(p, d)
        if p["frequency"] == "weekly" and p["reading"] is None and _week_has_reading(conn, p["id"], d):
            due = False                               # this week's reading was taken on another day
        p["due"] = due
        p["missing"] = due and p["reading"] is None
        out.append(p)
    return out


def missing(conn, user, day=None) -> list[dict]:
    """The points of the user's benches whose reading is expected today and not entered yet (the board's badge)."""
    return [p for p in today_list(conn, user, day) if p["missing"]]


def badge_text(count: int) -> str:
    return "" if not count else f"Temperature: {count} nije upisano"


# ---------------------------------------------------------------- the monthly sheet
def month_days(month: str) -> list[date]:
    y, m = int(month[:4]), int(month[5:7])
    return [date(y, m, n) for n in range(1, calendar.monthrange(y, m)[1] + 1)]


def scope_points(conn, scope: str) -> list[dict]:
    """scope 'point:<id>' -> that point (also retired); 'bench:<key>' -> every point of the bench that is active
    (retired ones too, when they have readings in the sheet's month – month_sheet filters them)."""
    kind, _, key = scope.partition(":")
    if kind == "point":
        p = point(conn, int(key)) if key.isdigit() else None
        return [p] if p else []
    if kind == "bench" and key in BENCHES:
        return points(conn, (key,), active_only=False)
    raise TempError("Nepoznat izbor za mesečni list.")


def scope_label(conn, scope: str) -> str:
    kind, _, key = scope.partition(":")
    if kind == "bench":
        return BENCHES.get(key, key)
    p = point(conn, int(key)) if key.isdigit() else None
    return f"{p['label']} ({p['bench_label']})" if p else scope


def signoff(conn, scope: str, month: str) -> dict | None:
    r = conn.execute("SELECT * FROM temp_signoffs WHERE scope=? AND month=?", (scope, month)).fetchone()
    return dict(r) if r else None


def sign_off(conn, user, scope: str, month: str, note: str = "") -> int:
    """„Pregledao/la”: the Administrator (permission lab_registry) signs the month of a point or of a bench."""
    _need(user)
    if user is None:
        raise TempError("Pregled potpisuje prijavljeni korisnik.")
    if not re.fullmatch(r"\d{4}-\d{2}", month or ""):
        raise TempError("Izaberite mesec.")
    if month > date.today().isoformat()[:7]:
        raise TempError("Mesec koji još nije počeo ne može se pregledati.")
    scope_points(conn, scope)                         # raises for an unknown scope
    if signoff(conn, scope, month):
        raise TempError("Ovaj mesec je već pregledan.")
    with conn:
        cur = conn.execute("INSERT INTO temp_signoffs (scope, month, by_user, by_name, at, note) VALUES (?,?,?,?,?,?)",
                           (scope, month, user.username, user.display, _now(), _clean(note, MAX_NOTE) or None))
    return cur.lastrowid


def _point_month(conn, p: dict, days: list[date], today: date) -> dict:
    """The rows of one point for the days of a month."""
    all_rows = readings(conn, p["id"], days[0].isoformat(), days[-1].isoformat())
    by_day: dict[str, list[dict]] = {}
    for r in all_rows:
        by_day.setdefault(r["day"], []).append(r)
    rows, counts = [], {"readings": 0, "out": 0, "missing": 0}
    weeks_read = {d.isocalendar()[:2] for d in days if by_day.get(d.isoformat())}
    created = (p.get("created_at") or "")[:10]
    for d in days:
        iso = d.isoformat()
        rs = by_day.get(iso, [])
        cur = next((r for r in reversed(rs) if r["superseded_by"] is None), None)
        older = [r for r in rs if r is not cur]
        expected = bool(p["active"]) and iso >= created and d <= today and is_due(p, d)
        if p["frequency"] == "weekly":
            expected = expected and d.isocalendar()[:2] not in weeks_read and \
                (d.weekday() == 4 or d == today or d == days[-1])     # a week without a reading: shown once
        status = "ok"
        if cur is not None:
            counts["readings"] += 1
            if cur["out_of_range"]:
                status = "out"
                counts["out"] += 1
        elif expected and d < today:
            status = "missing"
            counts["missing"] += 1
        elif expected:
            status = "pending"                        # today, not entered yet
        else:
            status = "none"
        rows.append({"day": iso, "weekday": WEEKDAYS[d.weekday()], "reading": cur, "older": older,
                     "status": status})
    return {"point": p, "rows": rows, "counts": counts}


def month_sheet(conn, scope: str, month: str, today=None) -> dict:
    """{scope, label, month, month_label, points: [{point, rows, counts}], signoff}. A retired point is in a bench's
    sheet only when it has readings in the month."""
    if not re.fullmatch(r"\d{4}-\d{2}", month or ""):
        raise TempError("Izaberite mesec.")
    days = month_days(month)
    t = _day(today)
    parts = []
    for p in scope_points(conn, scope):
        part = _point_month(conn, p, days, t)
        if scope.startswith("bench:") and not p["active"] and not part["counts"]["readings"]:
            continue
        parts.append(part)
    return {"scope": scope, "label": scope_label(conn, scope), "month": month, "month_label": month_text(month),
            "points": parts, "signoff": signoff(conn, scope, month)}


def _value_text(r: dict) -> str:
    text = fmt(r["value"])
    if r.get("humidity") is not None:
        text += f" / {fmt(r['humidity'], '%')}"
    return text


def _correction_text(older: list[dict]) -> str:
    """'ispravljeno; ranije 9,1 °C u 08:12 (Mara Marković)'."""
    if not older:
        return ""
    return "ispravljeno; ranije " + "; ".join(
        f"{_value_text(r)} u {time_text(r['at'])} ({r['by_name'] or r['by_user'] or ''})" for r in older)


def row_cells(row: dict) -> dict:
    """The text of one day's row of the sheet: datum, vrednost, status, mera, upisao, ispravke."""
    r = row["reading"]
    return {
        "datum": f"{date_text(row['day'])} {row['weekday']}",
        "vrednost": _value_text(r) if r else ("—" if row["status"] == "none" else ""),
        "status": OUT_TEXT if row["status"] == "out" else MISSING_TEXT if row["status"] == "missing" else
        "još nije upisano" if row["status"] == "pending" else "",
        "mera": (r["action"] or "") if r else "",
        "upisao": f"{r['by_name'] or r['by_user'] or ''}, {time_text(r['at'])}" if r else "",
        "ispravke": _correction_text(row["older"]),
    }


HEADERS = ("Datum", "Vrednost", "Opseg", ACTION_LABEL, "Upisao/la", "Ispravke")


def _signoff_text(s: dict | None) -> str:
    if not s:
        return f"{SIGN_LABEL}: ________________________   Datum: ____________"
    return (f"{SIGN_LABEL}: {s['by_name'] or s['by_user']}, {date_text(s['at'])} {time_text(s['at'])}"
            + (f" – {s['note']}" if s.get("note") else ""))


def sheet_html(sheet: dict) -> str:
    """The printable page (A4): one table per point, out-of-range rows in bold, missing days marked."""
    parts = [f"<h2>Temperature – {_esc(sheet['label'])}, {_esc(sheet['month_label'])}</h2>"]
    if not sheet["points"]:
        parts.append("<p>Nema mernih mesta.</p>")
    for part in sheet["points"]:
        p, c = part["point"], part["counts"]
        head = (f"{_esc(p['label'])} – {_esc(p['kind_label'])}, {_esc(p['bench_label'])}; opseg {_esc(p['range_label'])}"
                + (f", vlažnost {_esc(p['humidity_label'])}" if p["humidity_label"] else "")
                + f"; {_esc(p['frequency_label'].lower())}" + ("" if p["active"] else " (nije više u upotrebi)"))
        parts.append(f"<h3>{head}</h3>")
        parts.append(f"<p>Upisano: {c['readings']} · van opsega: {c['out']} · nije upisano: {c['missing']}</p>")
        parts.append('<table border="1" cellspacing="0" cellpadding="3" width="100%"><tr>'
                     + "".join(f"<th>{_esc(h)}</th>" for h in HEADERS) + "</tr>")
        for row in part["rows"]:
            cells = row_cells(row)
            r = row["reading"]
            lim = range_text(r["t_min"], r["t_max"]) if r else ""
            value = _esc(cells["vrednost"]) + (f" <b>({OUT_TEXT})</b>" if row["status"] == "out" else
                                               f" <i>{_esc(cells['status'])}</i>" if cells["status"] else "")
            cell = (lambda t: f"<b>{t}</b>") if row["status"] == "out" else (lambda t: t)
            parts.append("<tr>" + "".join(f"<td>{x}</td>" for x in (
                cell(_esc(cells["datum"])), cell(value), _esc(lim), cell(_esc(cells["mera"])), _esc(cells["upisao"]),
                _esc(cells["ispravke"]))) + "</tr>")
        parts.append("</table>")
    parts.append(f"<p><br>{_esc(_signoff_text(sheet['signoff']))}</p>")
    return "<html><body>" + "".join(parts) + "</body></html>"


def export_name(sheet: dict) -> str:
    label = re.sub(r'[\\/:*?"<>|]+', "-", sheet["label"])
    return f"Temperature {label} {sheet['month']}.xlsx"


def export_xlsx(sheet: dict, path) -> None:
    """The sheet as an Excel workbook: one worksheet per point."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    wb = Workbook()
    wb.remove(wb.active)
    used: set[str] = set()
    bold = Font(bold=True)
    for part in sheet["points"] or [None]:
        p = part["point"] if part else None
        title = re.sub(r"[\\/*?:\[\]]", "-", p["label"] if p else "Temperature")[:28] or "List"
        base, n = title, 2
        while title.casefold() in used:
            title = f"{base[:25]} {n}"
            n += 1
        used.add(title.casefold())
        ws = wb.create_sheet(title)
        xlsx_out.append(ws, [f"Temperature – {sheet['label']}, {sheet['month_label']}"])
        ws["A1"].font = Font(bold=True, size=13)
        if p:
            xlsx_out.append(ws, [f"{p['label']} – {p['kind_label']}, {p['bench_label']}; opseg {p['range_label']}"
                                 + (f", vlažnost {p['humidity_label']}" if p["humidity_label"] else "")
                                 + f"; {p['frequency_label'].lower()}"])
            c = part["counts"]
            xlsx_out.append(ws, [f"Upisano: {c['readings']} · van opsega: {c['out']} · nije upisano: {c['missing']}"])
        xlsx_out.append(ws)
        xlsx_out.append(ws, ["Datum", "Dan", "Temperatura (°C)", "Vlažnost (%)", "Najniža", "Najviša", "Status",
                             ACTION_LABEL, "Upisao/la", "Vreme", "Ispravke"])
        for cell in ws[ws.max_row]:
            cell.font = bold
        for row in (part["rows"] if part else []):
            r = row["reading"]
            cells = row_cells(row)
            xlsx_out.append(ws, [date_text(row["day"]), row["weekday"], r["value"] if r else None,
                                 r["humidity"] if r else None, r["t_min"] if r else None, r["t_max"] if r else None,
                                 cells["status"], cells["mera"], (r["by_name"] or r["by_user"]) if r else "",
                                 time_text(r["at"]) if r else "", cells["ispravke"]])
            if row["status"] == "out":
                for cell in ws[ws.max_row]:
                    cell.font = bold
        xlsx_out.append(ws)
        xlsx_out.append(ws, [_signoff_text(sheet["signoff"])])
        for col, width in zip("ABCDEFGHIJK", (12, 6, 16, 13, 9, 9, 16, 34, 22, 8, 40)):
            ws.column_dimensions[col].width = width
        for row in ws.iter_rows(min_row=5):
            for cell in row:
                cell.alignment = Alignment(vertical="top", wrap_text=cell.column_letter in ("H", "K"))
    xlsx_out.save(wb, str(path))
