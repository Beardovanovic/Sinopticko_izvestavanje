"""„Praćenje uzoraka” – specimen tracking by a label scan at each station (coordinator's design of 10 Dec 2026).

At every station of the laboratory (Prijem, Makroskopija, Kalupljenje, Sečenje, Bojenje, Predato patologu – the
Administrator's ordered list) the technician scans the cassette, slide or case-code label of what passes; each scan
stores the item, the station, the time and the user. Then a lost cassette is found in seconds: the timeline of a case
shows every block and slide with its scans in time order and the last place it was seen.

    track_stations  the Administrator's ordered list of stations (seeded once with STARTER; never deleted, only taken
                    out of use). The LAST active station of the list counts as „handed over” (default Predato patologu).
    track_scans     append-only: one row per scan – PH number (one number), kind (slucaj | kalup | plocica), mark and
                    slide as in archive.py, the station (id and name at the time), when, who, which PC, typed by hand.
    track_log       append-only: changes of the stations and of the settings.

Each PC remembers its station (settings key PC_KEY + host name), chosen in the window. Scanning is optional and
never blocks other work: nothing else in the program waits for a scan. An unreadable label, or a PH number BRPIS
does not know, gives a warning and stores nothing.

The timeline also shows, from the tables where BRPIS already keeps them (never copied, so never twice): labels printed
(label_prints), the case open at a grossing PC (gross_activity) and a technician's save of the grossing (audit), the
laboratory's finished orders (lab_orders), and filing, moving, loans and returns of the archive (archive_log). Filing
in the archive counts as the last station.

„Nije viđeno”: items with at least one scan whose last scan is older than the Administrator's number of hours
(UNSEEN_KEY, default 48), whose last station is not the last one of the list, and that were not filed in the archive
after it. v0.156.0 (TR1): an item also leaves the list when the technician or the Administrator marks it
„Provereno” with a short note (track_checked, append-only, name and time; it shows in the timeline); a new scan puts
it back under the usual rule. The list is read from track_latest (the last scan of each item, kept by a trigger).

Rights: the laboratory technician and the Administrator scan (lab_work); doctors read the timeline in the archive's
lookup; the Administrator edits stations and the number of hours (manage). No patient names: only PH numbers.
The tables are made at every start with CREATE TABLE IF NOT EXISTS (no schema number of their own). No Qt here: the
window is in sinoptik/ui/track.py.
"""
from __future__ import annotations

import socket
from dataclasses import dataclass
from datetime import datetime, timedelta

from . import archive as A
from . import casenum

TITLE = "Praćenje uzoraka"
BUTTON = "Praćenje uzoraka…"
BUTTON_TIP = ("Skeniranje nalepnica na svakom mestu rada (prijem, makroskopija, kalupljenje, sečenje, bojenje, "
              "predato patologu): gde je svaki kalup i pločica viđen poslednji put")

CASE = "slucaj"
KINDS = {CASE: "Slučaj", A.BLOCK: "Kalup", A.SLIDE: "Pločica"}
STARTER = ("Prijem", "Makroskopija", "Kalupljenje", "Sečenje", "Bojenje", "Predato patologu")
SEEDED_KEY = "track_seeded"
LATEST_KEY = "track_latest_filled"  # v0.156.0: track_latest was filled once from the history
PC_KEY = "track_station:"           # + host name: the station of that PC
UNSEEN_KEY = "track_unseen_hours"
MAX_NOTE = 300                      # „Provereno”: the note
DEFAULT_HOURS, MIN_HOURS, MAX_HOURS = 48, 1, 24 * 30
MAX_NAME = 40

# what an event of the timeline is
EV_SCAN, EV_LABEL, EV_GROSS, EV_LAB, EV_ARCHIVE = "scan", "label", "gross", "lab", "archive"
EV_CHECK = "checked"                # v0.156.0: „Provereno” of an item of „Nije viđeno”

SCHEMA = """
CREATE TABLE IF NOT EXISTS track_stations (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    sort       INTEGER NOT NULL DEFAULT 0,
    active     INTEGER NOT NULL DEFAULT 1,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS track_scans (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    case_number  TEXT NOT NULL,                  -- one PH number 'n/yy'
    kind         TEXT NOT NULL,                  -- slucaj | kalup | plocica
    mark         TEXT NOT NULL DEFAULT '',       -- '000002' | 'EXT1' | 'A1'; '' for the whole case
    slide        INTEGER NOT NULL DEFAULT 0,
    station_id   INTEGER,
    station      TEXT NOT NULL,                  -- its name at the time of the scan
    at           TEXT NOT NULL,
    username     TEXT,
    user_name    TEXT,
    host         TEXT,
    manual       INTEGER NOT NULL DEFAULT 0      -- 1: typed by hand
);
CREATE INDEX IF NOT EXISTS idx_track_scans_case ON track_scans(case_number);
CREATE INDEX IF NOT EXISTS idx_track_scans_at ON track_scans(at);
CREATE TRIGGER IF NOT EXISTS track_scans_no_update BEFORE UPDATE ON track_scans
    BEGIN SELECT RAISE(ABORT, 'track_scans is append-only'); END;
CREATE TRIGGER IF NOT EXISTS track_scans_no_delete BEFORE DELETE ON track_scans
    BEGIN SELECT RAISE(ABORT, 'track_scans is append-only'); END;
CREATE TABLE IF NOT EXISTS track_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    at        TEXT NOT NULL,
    username  TEXT,
    user_name TEXT,
    host      TEXT,
    text      TEXT NOT NULL
);
-- the last scan of each item (v0.156.0, TR1): kept by the trigger below at every scan of every PC, filled once from
-- the history; „Nije viđeno” reads this instead of grouping every scan ever
CREATE TABLE IF NOT EXISTS track_latest (
    case_number  TEXT NOT NULL,
    kind         TEXT NOT NULL,
    mark         TEXT NOT NULL DEFAULT '',
    slide        INTEGER NOT NULL DEFAULT 0,
    scan_id      INTEGER NOT NULL,
    station_id   INTEGER,
    at           TEXT NOT NULL,
    PRIMARY KEY (case_number, kind, mark, slide)
);
CREATE INDEX IF NOT EXISTS idx_track_latest_station_at ON track_latest(station_id, at);
CREATE TRIGGER IF NOT EXISTS track_scans_latest AFTER INSERT ON track_scans BEGIN
    INSERT INTO track_latest (case_number, kind, mark, slide, scan_id, station_id, at)
        VALUES (NEW.case_number, NEW.kind, COALESCE(NEW.mark, ''), COALESCE(NEW.slide, 0), NEW.id, NEW.station_id,
                NEW.at)
        ON CONFLICT (case_number, kind, mark, slide) DO UPDATE SET scan_id = excluded.scan_id,
            station_id = excluded.station_id, at = excluded.at WHERE excluded.scan_id > track_latest.scan_id;
END;
-- „Provereno” (v0.156.0, TR1): the technician or the Administrator checked an item of „Nije viđeno” – append-only,
-- with the note, name and time; it takes the item off the list until it is scanned again
CREATE TABLE IF NOT EXISTS track_checked (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    case_number  TEXT NOT NULL,
    kind         TEXT NOT NULL,
    mark         TEXT NOT NULL DEFAULT '',
    slide        INTEGER NOT NULL DEFAULT 0,
    scan_id      INTEGER NOT NULL,               -- the item's last scan when it was checked
    note         TEXT NOT NULL,
    at           TEXT NOT NULL,
    username     TEXT,
    user_name    TEXT,
    host         TEXT
);
CREATE INDEX IF NOT EXISTS idx_track_checked_item ON track_checked(case_number, kind, mark, slide, scan_id);
CREATE TRIGGER IF NOT EXISTS track_checked_no_update BEFORE UPDATE ON track_checked
    BEGIN SELECT RAISE(ABORT, 'track_checked is append-only'); END;
CREATE TRIGGER IF NOT EXISTS track_checked_no_delete BEFORE DELETE ON track_checked
    BEGIN SELECT RAISE(ABORT, 'track_checked is append-only'); END;
CREATE TRIGGER IF NOT EXISTS track_log_no_update BEFORE UPDATE ON track_log
    BEGIN SELECT RAISE(ABORT, 'track_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS track_log_no_delete BEFORE DELETE ON track_log
    BEGIN SELECT RAISE(ABORT, 'track_log is append-only'); END;
"""
LIVE_TABLES = ("track_stations", "track_scans", "track_checked")


class TrackError(Exception):
    """What the window must tell the user."""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def host_name() -> str:
    try:
        return socket.gethostname()
    except OSError:
        return ""


def _uname(user) -> tuple[str | None, str | None]:
    return (user.username, user.display) if user is not None else (None, None)


def create(conn) -> None:
    """The tables and, once, the starter stations (CaseDB.upgrade, at every start, before live.create)."""
    conn.executescript(SCHEMA)
    if _setting(conn, SEEDED_KEY) is None:
        now = _now()
        with conn:
            if not conn.execute("SELECT 1 FROM track_stations").fetchone():
                conn.executemany("INSERT INTO track_stations (name, sort, created_at) VALUES (?,?,?)",
                                 [(n, i, now) for i, n in enumerate(STARTER)])
            _set(conn, SEEDED_KEY, "1")
    if _setting(conn, LATEST_KEY) is None:
        with conn:                                   # once: the last scan of every item scanned before v0.156.0
            conn.execute("INSERT INTO track_latest (case_number, kind, mark, slide, scan_id, station_id, at)"
                         " SELECT s.case_number, s.kind, COALESCE(s.mark, ''), COALESCE(s.slide, 0), s.id,"
                         " s.station_id, s.at FROM track_scans s JOIN (SELECT MAX(id) AS last FROM track_scans"
                         " GROUP BY case_number, kind, COALESCE(mark, ''), COALESCE(slide, 0)) m ON m.last = s.id"
                         " WHERE true ON CONFLICT (case_number, kind, mark, slide) DO UPDATE SET"
                         " scan_id = excluded.scan_id, station_id = excluded.station_id, at = excluded.at"
                         " WHERE excluded.scan_id > track_latest.scan_id")
            _set(conn, LATEST_KEY, "1")


def _setting(conn, key: str) -> str | None:
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r[0] if r else None


def _set(conn, key: str, value: str | None) -> None:
    if value is None:
        conn.execute("DELETE FROM settings WHERE key=?", (key,))
    else:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, value))


# ---------------------------------------------------------------- rights
def may_scan(user) -> bool:
    return user is None or user.can("lab_work")


def may_manage(user) -> bool:
    return user is None or user.can("manage")


def _need_scan(user) -> None:
    if not may_scan(user):
        raise TrackError("Skeniraju laboratorijski tehničar i administrator.")


def _need_manage(user) -> None:
    if not may_manage(user):
        raise TrackError("Mesta rada i podešavanja uređuje administrator.")


def _log(conn, user, text: str) -> None:
    username, name = _uname(user)
    conn.execute("INSERT INTO track_log (at, username, user_name, host, text) VALUES (?,?,?,?,?)",
                 (_now(), username, name, host_name(), text))


# ---------------------------------------------------------------- stations
def stations(conn, active_only: bool = True) -> list[dict]:
    rows = [dict(r) for r in conn.execute("SELECT * FROM track_stations ORDER BY sort, id")]
    return [r for r in rows if r["active"]] if active_only else rows


def station(conn, station_id: int | None) -> dict | None:
    if station_id is None:
        return None
    r = conn.execute("SELECT * FROM track_stations WHERE id=?", (station_id,)).fetchone()
    return dict(r) if r else None


def final_station(conn) -> dict | None:
    """The last active station: reaching it counts as handed over (default „Predato patologu”)."""
    s = stations(conn)
    return s[-1] if s else None


def _station_name(name: str) -> str:
    n = " ".join(str(name or "").split())[:MAX_NAME]
    if not n:
        raise TrackError("Upišite naziv mesta rada.")
    return n


def _taken(conn, name: str, but: int | None = None) -> bool:
    return conn.execute("SELECT 1 FROM track_stations WHERE name = ? COLLATE NOCASE AND active = 1 AND id IS NOT ?",
                        (name, but)).fetchone() is not None


def add_station(conn, user, name: str) -> int:
    _need_manage(user)
    name = _station_name(name)
    if _taken(conn, name):
        raise TrackError(f"Mesto rada „{name}” već postoji.")
    with conn:
        top = conn.execute("SELECT COALESCE(MAX(sort), -1) FROM track_stations").fetchone()[0]
        sid = conn.execute("INSERT INTO track_stations (name, sort, created_at) VALUES (?,?,?)",
                           (name, top + 1, _now())).lastrowid
        _log(conn, user, f"Novo mesto rada: {name}")
    return sid


def rename_station(conn, user, station_id: int, name: str) -> None:
    _need_manage(user)
    s = station(conn, station_id)
    if s is None:
        raise TrackError("Mesto rada ne postoji.")
    name = _station_name(name)
    if name == s["name"]:
        return
    if _taken(conn, name, but=station_id):
        raise TrackError(f"Mesto rada „{name}” već postoji.")
    with conn:
        conn.execute("UPDATE track_stations SET name=? WHERE id=?", (name, station_id))
        _log(conn, user, f"Preimenovano mesto rada: {s['name']} → {name}")


def move_station(conn, user, station_id: int, step: int) -> None:
    """One place up (step -1) or down (+1) in the list."""
    _need_manage(user)
    rows = stations(conn, active_only=False)
    ids = [r["id"] for r in rows]
    if station_id not in ids:
        raise TrackError("Mesto rada ne postoji.")
    i = ids.index(station_id)
    j = i + (1 if step > 0 else -1)
    if not 0 <= j < len(ids):
        return
    ids[i], ids[j] = ids[j], ids[i]
    with conn:
        conn.executemany("UPDATE track_stations SET sort=? WHERE id=?", [(k, sid) for k, sid in enumerate(ids)])
        _log(conn, user, "Redosled mesta rada: " + ", ".join(r["name"] for r in stations(conn)))


def set_station_active(conn, user, station_id: int, active: bool) -> None:
    _need_manage(user)
    s = station(conn, station_id)
    if s is None:
        raise TrackError("Mesto rada ne postoji.")
    if bool(s["active"]) == active:
        return
    if active and _taken(conn, s["name"], but=station_id):
        raise TrackError(f"Mesto rada „{s['name']}” već postoji.")
    if not active and len(stations(conn)) <= 1:
        raise TrackError("Mora ostati bar jedno mesto rada.")
    with conn:
        conn.execute("UPDATE track_stations SET active=? WHERE id=?", (1 if active else 0, station_id))
        _log(conn, user, ("Vraćeno u upotrebu: " if active else "Izbačeno iz upotrebe: ") + s["name"])


def unseen_hours(conn) -> int:
    try:
        n = int(_setting(conn, UNSEEN_KEY) or DEFAULT_HOURS)
    except ValueError:
        n = DEFAULT_HOURS
    return max(MIN_HOURS, min(MAX_HOURS, n))


def set_unseen_hours(conn, user, hours: int) -> None:
    _need_manage(user)
    if not MIN_HOURS <= int(hours) <= MAX_HOURS:
        raise TrackError(f"Broj sati mora biti od {MIN_HOURS} do {MAX_HOURS}.")
    with conn:
        _set(conn, UNSEEN_KEY, str(int(hours)))
        _log(conn, user, f"„Nije viđeno” posle {int(hours)} h")


def pc_station(conn, host: str | None = None) -> dict | None:
    """The station of this PC (an active one), or None."""
    v = _setting(conn, PC_KEY + (host or host_name()))
    s = station(conn, int(v)) if v and v.isdigit() else None
    return s if s and s["active"] else None


def set_pc_station(conn, user, station_id: int | None, host: str | None = None) -> None:
    _need_scan(user)
    host = host or host_name()
    if station_id is not None:
        s = station(conn, station_id)
        if s is None or not s["active"]:
            raise TrackError("Izaberite mesto rada koje je u upotrebi.")
    with conn:
        _set(conn, PC_KEY + host, str(station_id) if station_id is not None else None)


# ---------------------------------------------------------------- what was scanned
@dataclass(frozen=True)
class Item:
    case: str
    kind: str              # CASE | archive.BLOCK | archive.SLIDE
    mark: str = ""
    slide: int = 0

    def material(self) -> str:
        return "Slučaj (ceo)" if self.kind == CASE else A.material_text(self.kind, self.mark, self.slide)

    def text(self) -> str:
        return f"{self.case} · {self.material()}"


def parse(text) -> Item:
    """A scanned cassette, slide or case-code label (or the same typed). Raises TrackError."""
    from . import scan_open
    t = (text or "").strip()
    if not t:
        raise TrackError("Skenirajte nalepnicu.")
    refused = scan_open.refusal(t)                    # RO5a: an order's code is never a tracking scan
    if refused:
        raise TrackError(refused + " Ništa nije zapisano.")
    target = scan_open.parse(t)
    if target is None:
        raise TrackError(f"Nalepnica „{t}” nije pročitana: ništa nije zapisano.")
    k = casenum.parse(target.case)
    if k is None or k.is_range:
        raise TrackError(f"„{t}” nije jedan broj slučaja: ništa nije zapisano.")
    if not target.code:
        return Item(target.case, CASE)
    if target.slide:
        return Item(target.case, A.SLIDE, target.code, target.slide)
    return Item(target.case, A.BLOCK, target.code, 0)


def typed(case, kind: str, mark="", slide=0) -> Item:
    """A typed item: the whole case, or a block / slide (archive.entry rules). Raises TrackError."""
    try:
        if kind == CASE:
            return Item(A.norm_case(case), CASE)
        e = A.entry(case, kind, mark, slide)
    except A.ArchiveError as err:
        raise TrackError(str(err)) from None
    return Item(e.case, e.kind, e.mark, e.slide)


def known_case(conn, number: str) -> bool:
    """Whether BRPIS knows the PH number: a case (also a number of a range), a printed label, an archived item."""
    k = casenum.parse(number)
    if k is None:
        return False
    if conn.execute("SELECT 1 FROM case_nums WHERE year=? AND num=? LIMIT 1", (k.year, k.first)).fetchone():
        return True
    if conn.execute("SELECT 1 FROM cases WHERE case_number=? LIMIT 1", (number,)).fetchone():
        return True
    for table, col in (("label_prints", "number"), ("archive_items", "case_number")):
        if _has_table(conn, table) and conn.execute(f"SELECT 1 FROM {table} WHERE {col}=? LIMIT 1",
                                                    (number,)).fetchone():
            return True
    return False


def _has_table(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def record(conn, user, station_id: int | None, it: Item, manual: bool = False, host: str | None = None) -> dict:
    """Stores one scan; returns the stored row. Raises TrackError (no station, unknown PH number) – nothing stored."""
    _need_scan(user)
    s = station(conn, station_id)
    if s is None or not s["active"]:
        raise TrackError("Prvo izaberite mesto rada ovog računara.")
    if not known_case(conn, it.case):
        raise TrackError(f"Broj {it.case} nije poznat u BRPIS-u: ništa nije zapisano.")
    username, name = _uname(user)
    with conn:
        rid = conn.execute("INSERT INTO track_scans (case_number, kind, mark, slide, station_id, station, at, username,"
                           " user_name, host, manual) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                           (it.case, it.kind, it.mark, it.slide, s["id"], s["name"], _now(), username, name,
                            host or host_name(), 1 if manual else 0)).lastrowid
    return dict(conn.execute("SELECT * FROM track_scans WHERE id=?", (rid,)).fetchone())


def _item_of(r) -> Item:
    return Item(r["case_number"], r["kind"], r["mark"] or "", r["slide"] or 0)


# ---------------------------------------------------------------- the timeline
def _iso_epoch(value) -> str:
    try:
        return datetime.fromtimestamp(float(value)).isoformat(timespec="seconds")
    except (TypeError, ValueError, OSError):
        return ""


def _events(conn, nums: list[str]) -> list[tuple[Item, dict]]:
    """(item, event) of every source for the PH numbers."""
    q = ",".join("?" * len(nums))
    out: list[tuple[Item, dict]] = []
    for r in conn.execute(f"SELECT * FROM track_scans WHERE case_number IN ({q}) ORDER BY id", tuple(nums)):
        out.append((_item_of(r), {"at": r["at"], "kind": EV_SCAN, "where": r["station"],
                                  "text": "Skenirano" + (" (upisano ručno)" if r["manual"] else ""),
                                  "who": r["user_name"] or r["username"] or ""}))
    for r in conn.execute(f"SELECT * FROM track_checked WHERE case_number IN ({q}) ORDER BY id", tuple(nums)):
        out.append((_item_of(r), {"at": r["at"], "kind": EV_CHECK, "where": "Provereno",
                                  "text": f"Provereno (nije viđeno): {r['note']}",
                                  "who": r["user_name"] or r["username"] or ""}))
    if _has_table(conn, "label_prints"):
        from .labels import SLIDE as LABEL_SLIDE
        for r in conn.execute(f"SELECT * FROM label_prints WHERE number IN ({q})", tuple(nums)):
            slide = r["kind"] == LABEL_SLIDE and int(r["slide"] or 0)
            it = Item(r["number"], A.SLIDE if slide else A.BLOCK, r["code"], int(r["slide"] or 0) if slide else 0)
            what = "Nalepnica pločice odštampana" if slide else "Nalepnica kasetice odštampana"
            out.append((it, {"at": r["at"], "kind": EV_LABEL, "where": "",
                             "text": what + (f" ({r['stain']})" if r["stain"] else ""), "who": r["by_user"] or ""}))
    ids: dict[int, str] = {}
    for n in nums:
        k = casenum.parse(n)
        for (cid,) in conn.execute("SELECT case_id FROM case_nums WHERE year=? AND num=?", (k.year, k.first)):
            ids.setdefault(cid, n)
    if _has_table(conn, "gross_activity"):
        for r in conn.execute(f"SELECT * FROM gross_activity WHERE case_number IN ({q}) OR num IN ({q})",
                              (*nums, *nums)):
            n = r["num"] if r["num"] in nums else (r["case_number"] if r["case_number"] in nums else nums[0])
            out.append((Item(n, CASE), {"at": _iso_epoch(r["started_at"]), "kind": EV_GROSS, "where": "Makroskopija",
                                        "text": f"Slučaj otvoren na računaru za makroskopiju ({r['host']})",
                                        "who": r["user"] or ""}))
    if ids:
        qi = ",".join("?" * len(ids))
        for r in conn.execute(f"SELECT a.case_id, a.at, a.user FROM audit a JOIN users u ON u.username = a.user"
                              f" WHERE a.case_id IN ({qi}) AND a.action = 'save' AND u.role = 'technician'",
                              tuple(ids)):
            out.append((Item(ids[r["case_id"]], CASE), {"at": r["at"], "kind": EV_GROSS, "where": "Makroskopija",
                                                        "text": "Makroskopija sačuvana", "who": r["user"] or ""}))
    if _has_table(conn, "lab_orders"):
        qi = ",".join("?" * len(ids)) or "NULL"
        for r in conn.execute(f"SELECT * FROM lab_orders WHERE status='done' AND done_at IS NOT NULL AND"
                              f" (num IN ({q}) OR case_number IN ({q}) OR case_id IN ({qi}))",
                              (*nums, *nums, *ids)):
            n = r["num"] if r["num"] in nums else (r["case_number"] if r["case_number"] in nums
                                                   else ids.get(r["case_id"], nums[0]))
            block = f", kalup {r['block']}" if r["block"] else ""
            out.append((Item(n, CASE), {"at": r["done_at"], "kind": EV_LAB, "where": "Laboratorija",
                                        "text": f"Završeno i predato: {r['service']}{block}",
                                        "who": r["done_name"] or r["done_by"] or ""}))
    if _has_table(conn, "archive_log"):
        for r in conn.execute(f"SELECT l.*, i.kind AS ikind, i.mark, i.slide FROM archive_log l JOIN archive_items i"
                              f" ON i.id = l.item_id WHERE l.case_number IN ({q})", tuple(nums)):
            it = Item(r["case_number"], r["ikind"], r["mark"], r["slide"])
            out.append((it, {"at": r["at"], "kind": EV_ARCHIVE, "where": "Arhiva", "action": r["action"],
                             "text": f"Arhiva – {r['action']}: {r['text']}", "who": r["user_name"] or ""}))
    return out


def _last_place(conn, it: Item, ev: dict) -> str:
    if ev["kind"] == EV_SCAN:
        return ev["where"]
    if ev["kind"] == EV_ARCHIVE:
        row = A.find_item(conn, A.Entry(it.case, it.kind, it.mark, it.slide)) if it.kind != CASE else None
        if row is not None:
            out = A._open_loan_item(conn, row["id"])
            if out is not None:
                return f"Izdato: {out['recipient']}"
            if row["status"] == A.NOT_RETURNING:
                return "Ne vraća se"
            path = A.place_path(conn, row["place_id"])
            return f"Arhiva: {path}" if path else "Arhiva (mesto nije upisano)"
        return "Arhiva"
    return ev["where"] or ev["text"]


def _sort_item(it: Item):
    m = it.mark
    return (it.case, 0 if it.kind == CASE else 1, 0 if m.isdigit() else 1 if m.startswith("EXT") else 2,
            int(m) if m.isdigit() else 0, m, 0 if it.kind == A.BLOCK else 1, it.slide)


def timeline(conn, case_text: str) -> list[dict]:
    """Every block and slide of the case (and the case as a whole) with its events in time order and the last place
    it was seen: [{item, material, events, last_at, last_place}]."""
    nums = casenum.case_numbers(case_text)
    if not nums:
        raise TrackError(casenum.check(case_text)[1] or "Upišite broj slučaja.")
    groups: dict[Item, list[dict]] = {}
    for it, ev in _events(conn, nums):
        if ev["at"]:
            groups.setdefault(it, []).append(ev)
    out = []
    for it in sorted(groups, key=_sort_item):
        evs = sorted(groups[it], key=lambda e: e["at"])
        last = next((e for e in reversed(evs) if e["kind"] in (EV_SCAN, EV_ARCHIVE)), evs[-1])
        out.append({"item": it, "material": it.material(), "events": evs, "last_at": last["at"],
                    "last_place": _last_place(conn, it, last)})
    return out


# ---------------------------------------------------------------- „Nije viđeno”
# v0.156.0 (TR1): one statement over track_latest (the last scan of each item, kept by a trigger) instead of grouping
# every scan ever and two look-ups per row; only items whose last scan is at a station other than the last one are
# read (index on station and time), and an item leaves the list when it is scanned again, filed in or lent from the
# archive since, or checked („Provereno”, with a note) by the technician or the Administrator.
_OPEN_SQL = """
FROM track_latest l
WHERE (l.station_id IS NULL OR l.station_id IN (SELECT id FROM track_stations WHERE id IS NOT :final))
  AND l.at {cmp} :limit
  AND NOT EXISTS (SELECT 1 FROM track_checked c WHERE c.case_number = l.case_number AND c.kind = l.kind
                  AND c.mark = l.mark AND c.slide = l.slide AND c.scan_id >= l.scan_id)
  AND (l.kind = 'slucaj' OR NOT EXISTS (
        SELECT 1 FROM archive_items ai WHERE ai.case_number = l.case_number AND ai.kind = l.kind
          AND ai.mark = l.mark AND ai.slide = l.slide
          AND (COALESCE(ai.filed_at, '') >= l.at
               OR EXISTS (SELECT 1 FROM archive_loan_items li JOIN archive_loans lo ON lo.id = li.loan_id
                          WHERE li.item_id = ai.id AND li.outcome IS NULL))))
"""


def _open_args(conn, now: datetime, hours: int) -> dict:
    final = final_station(conn)
    return {"final": final["id"] if final else None,
            "limit": (now - timedelta(hours=hours)).isoformat(timespec="seconds")}


def unseen(conn, now: datetime | None = None, hours: int | None = None) -> list[dict]:
    """Scanned items whose last scan is older than `hours`, not at the last station, not filed in the archive since,
    not checked since: [{item, station, at, hours, who}] oldest first."""
    now = now or datetime.now()
    hours = hours or unseen_hours(conn)
    rows = conn.execute("SELECT s.*, l.mark AS lmark, l.slide AS lslide FROM (SELECT l.scan_id "
                        + _OPEN_SQL.format(cmp="<") + ") o JOIN track_latest l ON l.scan_id = o.scan_id"
                        " JOIN track_scans s ON s.id = o.scan_id ORDER BY s.at, s.id", _open_args(conn, now, hours))
    out = []
    for r in rows:
        it = Item(r["case_number"], r["kind"], r["lmark"], r["lslide"])
        age = (now - datetime.fromisoformat(r["at"])).total_seconds() / 3600
        out.append({"item": it, "station": r["station"], "at": r["at"], "hours": int(age),
                    "who": r["user_name"] or r["username"] or ""})
    return out


def unseen_count(conn, now: datetime | None = None, hours: int | None = None) -> int:
    """len(unseen(...)) in one short statement (the board's counter)."""
    now = now or datetime.now()
    hours = hours or unseen_hours(conn)
    return conn.execute("SELECT COUNT(*) " + _OPEN_SQL.format(cmp="<"), _open_args(conn, now, hours)).fetchone()[0]


def next_due(conn, now: datetime | None = None, hours: int | None = None) -> datetime | None:
    """When the next item not yet on the list would reach it if nothing happens to it (None: no such item)."""
    now = now or datetime.now()
    hours = hours or unseen_hours(conn)
    r = conn.execute("SELECT MIN(l.at) " + _OPEN_SQL.format(cmp=">="), _open_args(conn, now, hours)).fetchone()
    if not r or not r[0]:
        return None
    try:
        return datetime.fromisoformat(r[0]) + timedelta(hours=hours)
    except ValueError:
        return None


def unseen_state(conn) -> tuple:
    """A cheap fingerprint of everything that can change the list besides the time (one statement, read by
    the board instead of counting every minute): the last scan, check and archive change, the hours, the stations."""
    return tuple(conn.execute(
        "SELECT (SELECT MAX(id) FROM track_scans), (SELECT MAX(id) FROM track_checked),"
        " (SELECT MAX(id) FROM archive_log), (SELECT COUNT(*) || ':' || COALESCE(MAX(id), 0) FROM archive_items),"
        " (SELECT group_concat(id || '.' || active || '.' || sort) FROM track_stations),"
        " (SELECT value FROM settings WHERE key = ?)", (UNSEEN_KEY,)).fetchone())


def mark_checked(conn, user, it: Item, note: str, host: str | None = None) -> dict:
    """„Provereno”: the technician or the Administrator checked an item of „Nije viđeno” (a short note is required);
    stored with name and time, append-only. The item leaves the list until it is scanned again. Raises TrackError."""
    _need_scan(user)
    note = " ".join(str(note or "").split())[:MAX_NOTE]
    if not note:
        raise TrackError("Upišite kratku napomenu: šta je provereno.")
    last = conn.execute("SELECT scan_id FROM track_latest WHERE case_number=? AND kind=? AND mark=? AND slide=?",
                        (it.case, it.kind, it.mark or "", it.slide or 0)).fetchone()
    if last is None:
        raise TrackError(f"{it.text()} nije skenirano: nema šta da se proveri.")
    username, name = _uname(user)
    with conn:
        rid = conn.execute("INSERT INTO track_checked (case_number, kind, mark, slide, scan_id, note, at, username,"
                           " user_name, host) VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (it.case, it.kind, it.mark or "", it.slide or 0, last[0], note, _now(), username, name,
                            host or host_name())).lastrowid
    return dict(conn.execute("SELECT * FROM track_checked WHERE id=?", (rid,)).fetchone())
