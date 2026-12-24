"""RFZO service codes, part 4a-1: the code sheet from what BRPIS already records (no schema bump).

BRPIS makes no invoice and holds no insurance data on purpose. It makes a sheet of RFZO L-codes per PH number and
hospital patient ID that the laboratory technician enters into BIRPIS (the hospital system). No prices anywhere.

The codes are the laboratory price list of RFZO, oblast X (data/rfzo_sifre.json, without the prices). Where they
come from today (the coordinator's design of 2 Dec 2026, all of it editable by the Administrator):
  - every antibody line of a finished IHC order: the antibody's code (ER, PR, HER2, PD-L1, Ki-67, ALK, ROS1 and the
    four MMR antibodies L025179 „od posebnog značaja za terapiju”, every other antibody L029587), one per line;
  - a finished laboratory analysis: Prekalupljivanje L025620 per block, „n nivoa” n x L026534, „nastaviti niz”
    1 x L026534 (until part 4b stores the number of slides); the other analyses only once the Administrator gives
    them a code (one per order);
  - an ex tempore case: L026542 once;
  - Spoljašnji materijal: Revizija L010888, Konsultacija and Drugo mišljenje L026567 with blocks, L026559 with
    slides only; Imunohistohemija nothing (its antibody lines count).
Part 4b (v0.96): blocks and slides are counted from the labels printed in BRPIS (label_prints, written when
„Štampaj” in the label window succeeds; a reprint of the same label counts once): every cassette L025555
(Makroskopija; EXT cassettes no code, the ex tempore case has its own), every HE slide L026534 and every special
stain its code (Histolab; Giemsa, Gomori and Retikulin only once the Administrator gives them one; a slide named after
an antibody counts through its IHC line). The labels are the only source of HE and stain slides, so the „n nivoa”
and „nastaviti niz” orders have no code of their own unless the Administrator gives them one. Labels printed before
4b was installed are not counted; the sheet says from which day the counts are complete.
Part 4c (v0.102): the „Pregled” code of every PH number, picked from all codes with suggestions
(rfzo_pregled.py); they go to the RFZO workplace „Patohistološki pregled”, the cytology ones to Citologija.

RFZO workplaces are where the work is done (Makroskopija, Histolab, Imunolab, …), an Administrator's list, not the
workplace roles of the PCs. Each workplace ticks the codes it uses; a line goes to the workplace of its event when
that workplace ticks the code, else to the first workplace that ticks it, and a code no workplace ticks is left out.

„Uneto u BIRPIS” is kept per (workplace, PH number) with who, when and the codes as they stood; a later change of
that case (a new antibody, a cancelled order) shows as a correction list until it is entered too.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from html import escape as _esc
from pathlib import Path
from . import storage, xlsx_out

DATA_FILE = Path(__file__).resolve().parent / "data" / "rfzo_sifre.json"
SEED_KEY = "rfzo_codes_seed"          # settings: the version of the data file loaded last
TICKS_KEY = "rfzo_ticks_seeded"       # settings: the starting ticks were made once (the Administrator's after that)
TICKS_4C_KEY = "rfzo_ticks_4c"        # settings: 4c – the Pregled codes ticked for „Patohistološki pregled” once
TITLE = "RFZO usluge"

WORKPLACES = (("makroskopija", "Makroskopija"), ("histolab", "Histolab"), ("imunolab", "Imunolab"),
              ("citologija", "Citologija"), ("ex_tempore", "Ex tempore"), ("spoljasnji", "Spoljašnji materijal"),
              ("obdukcije", "Obdukcije"), ("pregled", "Patohistološki pregled"))
LAB_WORKPLACE = {"imuno": "imunolab", "histo": "histolab", "cyto": "citologija"}
UNITS = {"order": "jednom po narudžbenici", "block": "po kalupu", "level": "po nivou"}

IHC_CODE = "L029587"                  # standardna metoda detekcije, jedno antitelo
THERAPY_CODE = "L025179"              # imunohistohemijsko bojenje od posebnog značaja za terapiju
THERAPY = frozenset({"er", "pr", "her2", "pd-l1", "pdl1", "ki-67", "ki67", "alk", "ros1",
                     "mlh1", "pms2", "msh2", "msh6"})
RECUT_CODE = "L025620"                # prekalupljivanje fiksiranog tkiva iz gotovog kalupa
HE_CODE = "L026534"                   # bojenje jednog serijskog preparata HE metodom
ET_CODE = "L026542"
EXTERNAL = {"ext:revizija": ("Spoljašnji materijal: Revizija", "L010888"),
            "ext:konsultacija:kalupi": ("Spoljašnji materijal: Konsultacija (kalupi)", "L026567"),
            "ext:konsultacija:plocice": ("Spoljašnji materijal: Konsultacija (samo pločice)", "L026559"),
            "ext:drugo_misljenje:kalupi": ("Spoljašnji materijal: Drugo mišljenje (kalupi)", "L026567"),
            "ext:drugo_misljenje:plocice": ("Spoljašnji materijal: Drugo mišljenje (samo pločice)", "L026559"),
            "ext:ihc": ("Spoljašnji materijal: Imunohistohemija", "")}
ET_KEY = "et"
# 4b: printed labels
BLOCK_KEY, EXT_BLOCK_KEY, HE_KEY = "blk", "blk:ext", "slide:he"
BLOCK_CODE = "L025555"                # podela biopsijskog materijala i izrada parafinskog kalupa
STAIN_CODES = {"kongo": "L029660", "ziehl-neelsen": "L029710", "elastika": "L029728", "pas": "L029744",
               "grocott": "L029751", "alcian": "L029785", "pas-d": "L029785", "perls": "L029793",
               "masson": "L029827", "vangieson": "L029827"}     # Giemsa, Gomori, Retikulin: the Administrator
NO_CODE_KINDS = ("reserve", "sendout", "external", "cytology", "antibodies")   # services without a code of their own
# the starting ticks of each workplace (code prefixes or single codes; the Administrator changes them freely)
START_TICKS = {
    "makroskopija": ("L025555", "L025559"),
    "histolab": ("L026526", "L026534", "L025620", "L025355", "L029660", "L029678", "L029686", "L029694", "L029702",
                 "L029710", "L029728", "L029736", "L029744", "L029751", "L029769", "L029777", "L029785", "L029793",
                 "L029801", "L029819", "L029827"),
    "imunolab": ("L029553", "L029561", "L029579", "L029587", "L029595", "L029603", "L025179", "L025180",
                 "L029611", "L029637", "L029645"),
    "ex_tempore": ("L026542",),
    "spoljasnji": ("L010888", "L026559", "L026567", "L026575"),
    "obdukcije": ("L029843", "L029850", "L029868", "L029876", "L029884"),
}
START_GROUPS = {"citologija": "citološke analize"}       # the whole group of the price list

SCHEMA = """
CREATE TABLE IF NOT EXISTS rfzo_codes (
    code       TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    grp        TEXT NOT NULL,            -- the part of oblast X it is listed in
    valid_from TEXT,
    sort       INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS rfzo_workplaces (
    key    TEXT PRIMARY KEY,
    name   TEXT NOT NULL,
    sort   INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS rfzo_workplace_codes (     -- the codes a workplace uses (the Administrator's ticks)
    workplace TEXT NOT NULL,
    code      TEXT NOT NULL,
    PRIMARY KEY (workplace, code)
);
CREATE TABLE IF NOT EXISTS rfzo_map (                 -- a BRPIS event -> its code; '' = no code
    key    TEXT PRIMARY KEY,                          -- ab:<antibody> | svc:<lab>:<analysis> | et | ext:…
    code   TEXT NOT NULL DEFAULT '',
    unit   TEXT NOT NULL DEFAULT 'order',             -- UNITS (analyses only)
    set_by TEXT,
    set_at TEXT
);
CREATE TABLE IF NOT EXISTS label_prints (             -- 4b: every label printed in BRPIS, once
    number  TEXT NOT NULL,                            -- the PH number on the label (one number of a range)
    kind    TEXT NOT NULL,                            -- kasetica | plocica (labels.CASSETTE / SLIDE)
    code    TEXT NOT NULL,                            -- 000001 | EXT1
    slide   INTEGER NOT NULL DEFAULT 0,               -- slide number of that cassette; 0 = cassette label
    stain   TEXT NOT NULL DEFAULT '',
    by_user TEXT,
    host    TEXT,
    at      TEXT NOT NULL,                            -- the first print
    UNIQUE (number, kind, code, slide, stain)
);
CREATE INDEX IF NOT EXISTS idx_label_prints_at ON label_prints(at);
-- v0.156.0 (RF3): the orders of a PH number written on the order as one number of a range (lab_orders.num)
CREATE INDEX IF NOT EXISTS idx_lab_orders_num ON lab_orders(num);
CREATE TABLE IF NOT EXISTS rfzo_entered (             -- „uneto u BIRPIS”
    workplace   TEXT NOT NULL,
    case_number TEXT NOT NULL,
    patient_id  TEXT,
    codes       TEXT NOT NULL,                        -- {code: count} as entered
    by_user     TEXT,
    by_name     TEXT,
    at          TEXT NOT NULL,
    PRIMARY KEY (workplace, case_number)
);
"""


class RfzoError(Exception):
    pass


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _norm(name: str) -> str:
    return re.sub(r"\s+", "", (name or "").strip().lower())


def _require(user, action: str, what: str) -> None:
    if user is not None and not user.can(action):
        from .auth import AuthError
        raise AuthError(what)


# ---------------------------------------------------------------- tables and data
def load_data() -> dict:
    return json.loads(DATA_FILE.read_text(encoding="utf-8"))


def create(conn) -> None:
    """Tables, the code list from the data file (again when the file changed) and the starting ticks (once)."""
    from . import rfzo_pregled as P
    conn.executescript(SCHEMA)
    conn.executescript(P.SCHEMA)
    data = load_data()
    version = data.get("verzija", "")
    seen = conn.execute("SELECT value FROM settings WHERE key=?", (SEED_KEY,)).fetchone()
    with conn:
        if seen is None or seen[0] != version:
            n = 0
            for g in data["grupe"]:
                for code, name in g["sifre"]:
                    n += 1
                    conn.execute("INSERT INTO rfzo_codes (code, name, grp, valid_from, sort) VALUES (?,?,?,?,?)"
                                 " ON CONFLICT(code) DO UPDATE SET name=excluded.name, grp=excluded.grp,"
                                 " valid_from=excluded.valid_from, sort=excluded.sort",
                                 (code, name, g["naziv"], data.get("vazi_od"), n))
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (SEED_KEY, version))
        for i, (key, name) in enumerate(WORKPLACES):
            conn.execute("INSERT OR IGNORE INTO rfzo_workplaces (key, name, sort) VALUES (?,?,?)", (key, name, i))
        if conn.execute("SELECT 1 FROM settings WHERE key=?", (TICKS_KEY,)).fetchone() is None:
            known = {r[0] for r in conn.execute("SELECT code FROM rfzo_codes")}
            for wp, codes in START_TICKS.items():
                conn.executemany("INSERT OR IGNORE INTO rfzo_workplace_codes VALUES (?,?)",
                                 [(wp, c) for c in codes if c in known])
            for wp, grp in START_GROUPS.items():
                conn.execute("INSERT OR IGNORE INTO rfzo_workplace_codes SELECT ?, code FROM rfzo_codes WHERE grp=?",
                             (wp, grp))
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, '1')", (TICKS_KEY,))
        if conn.execute("SELECT 1 FROM settings WHERE key=?", (TICKS_4C_KEY,)).fetchone() is None:
            conn.execute("INSERT OR IGNORE INTO rfzo_workplace_codes SELECT ?, code FROM rfzo_codes WHERE grp LIKE ?",
                         (P.WORKPLACE, P.HISTO_GROUP + "%"))
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, '1')", (TICKS_4C_KEY,))


def codes(conn) -> list[dict]:
    return [dict(code=r[0], name=r[1], grp=r[2]) for r in
            conn.execute("SELECT code, name, grp FROM rfzo_codes ORDER BY sort, code")]


def code_names(conn) -> dict:
    return {r[0]: r[1] for r in conn.execute("SELECT code, name FROM rfzo_codes")}


def workplaces(conn, active_only: bool = True) -> list[dict]:
    sql = "SELECT key, name, active FROM rfzo_workplaces" + (" WHERE active=1" if active_only else "")
    return [dict(key=r[0], name=r[1], active=bool(r[2])) for r in conn.execute(sql + " ORDER BY sort, name")]


def add_workplace(conn, user, name: str) -> str:
    _require(user, "manage", "Radna mesta za RFZO šifre uređuje administrator.")
    name = " ".join((name or "").split())
    if not name or len(name) > 60:
        raise RfzoError("Upišite naziv radnog mesta (do 60 znakova).")
    from . import numbering
    with numbering.write_lock(conn):           # fix group 7: name check, key and place in the list under the lock
        if any(w["name"].lower() == name.lower() for w in workplaces(conn, False)):
            raise RfzoError(f"Radno mesto „{name}” već postoji.")
        key = "wp_" + re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
        while conn.execute("SELECT 1 FROM rfzo_workplaces WHERE key=?", (key,)).fetchone():
            key += "_"
        sort = conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM rfzo_workplaces").fetchone()[0]
        conn.execute("INSERT INTO rfzo_workplaces (key, name, sort) VALUES (?,?,?)", (key, name, sort))
    return key


def ticks(conn, workplace: str) -> set[str]:
    return {r[0] for r in conn.execute("SELECT code FROM rfzo_workplace_codes WHERE workplace=?", (workplace,))}


def set_ticks(conn, user, workplace: str, chosen) -> None:
    _require(user, "manage", "Šifre radnih mesta uređuje administrator.")
    known = {r[0] for r in conn.execute("SELECT code FROM rfzo_codes")}
    with conn:
        conn.execute("DELETE FROM rfzo_workplace_codes WHERE workplace=?", (workplace,))
        conn.executemany("INSERT INTO rfzo_workplace_codes VALUES (?,?)",
                         [(workplace, c) for c in sorted(set(chosen)) if c in known])


# ---------------------------------------------------------------- printed labels (4b)
def record_labels(conn, user, labels, host: str | None = None) -> int:
    """Each label once (a cassette printed again changes nothing). Returns how many were new. Slide labels with a
    slide number already printed for that block are NOT renumbered here: the label window reserves new slide numbers
    with reserve_labels before printing (F6); this stays for labels whose numbers are fixed already."""
    from . import labels as LB
    from . import numbering
    from .storage import hostname
    host = host or hostname()
    now, before = _now(), conn.total_changes
    with numbering.write_lock(conn):
        conn.executemany(
            "INSERT OR IGNORE INTO label_prints (number, kind, code, slide, stain, by_user, host, at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            [(lb.case_number, lb.kind, lb.code, lb.slide if lb.kind == LB.SLIDE else 0,
              (lb.stain or "").strip() if lb.kind == LB.SLIDE else "", user.username if user else None, host, now)
             for lb in labels])
    return conn.total_changes - before


def reserve_labels(conn, user, labels, host: str | None = None) -> tuple[list, list[int]]:
    """F6 (fix group 7): BEFORE the labels go to the printer, under the database's write lock: every new slide of a
    block gets the next free slide number of that block (the highest ever printed + 1, read inside the lock, so two
    lab PCs printing slides of the same block at the same moment get different numbers) and every label is written
    to label_prints (the RFZO count). Cassette labels are written once (printed again: nothing new). Returns
    (the labels as they are to be printed – slide numbers may be higher than in the preview, when another PC printed
    meanwhile – and the rowids written, for release_labels when the print fails). Raises a storage error when the
    database is away: then nothing is printed (a slide number that is not reserved could be printed twice)."""
    from dataclasses import replace
    from . import labels as LB
    from . import numbering
    from .storage import hostname
    host = host or hostname()
    now, uname = _now(), (user.username if user else None)
    out, rows = [], []
    with numbering.write_lock(conn):
        nxt: dict[tuple[str, str], int] = {}
        for lb in labels:
            if lb.kind == LB.SLIDE:
                key = (lb.case_number, lb.code)
                if key not in nxt:
                    top = conn.execute("SELECT COALESCE(MAX(slide), 0) FROM label_prints WHERE number=? AND kind=?"
                                       " AND code=?", (lb.case_number, LB.SLIDE, lb.code)).fetchone()[0]
                    nxt[key] = int(top) + 1
                lb = replace(lb, slide=max(int(lb.slide or 0), nxt[key]))
                nxt[key] = lb.slide + 1
                cur = conn.execute(
                    "INSERT INTO label_prints (number, kind, code, slide, stain, by_user, host, at)"
                    " VALUES (?,?,?,?,?,?,?,?)",
                    (lb.case_number, lb.kind, lb.code, lb.slide, (lb.stain or "").strip(), uname, host, now))
                rows.append(cur.lastrowid)
            else:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO label_prints (number, kind, code, slide, stain, by_user, host, at)"
                    " VALUES (?,?,?,0,'',?,?,?)", (lb.case_number, lb.kind, lb.code, uname, host, now))
                if cur.rowcount:
                    rows.append(cur.lastrowid)
            out.append(lb)
    return out, rows


def release_labels(conn, rowids: list[int]) -> None:
    """The print of reserved labels failed: their rows go away again (nothing was printed, nothing is counted).
    A slide number given meanwhile to another PC stays as it is (a gap in the numbers, never a double)."""
    if not rowids:
        return
    with conn:
        conn.executemany("DELETE FROM label_prints WHERE rowid=?", [(r,) for r in rowids])


def labels_since(conn) -> str | None:
    """The day of the first label recorded on this database (YYYY-MM-DD): counts of blocks and slides are complete
    from that day on."""
    r = conn.execute("SELECT MIN(at) FROM label_prints").fetchone()
    return r[0][:10] if r and r[0] else None


def since_text(conn) -> str:
    day = labels_since(conn)
    if day is None:
        return "Kalupi i pločice se broje od prve nalepnice odštampane u BRPIS-u (do sada nijedna)."
    return f"Kalupi i pločice su potpuni od {_d(day)} (prva nalepnica odštampana u BRPIS-u)."


# ---------------------------------------------------------------- the mapping
def default_for(key: str, kind: str = "plain") -> tuple[str, str]:
    """(code, unit) a BRPIS event has until the Administrator changes it."""
    if key.startswith("ab:"):
        return (THERAPY_CODE if key[3:] in THERAPY else IHC_CODE), "order"
    if key == ET_KEY:
        return ET_CODE, "order"
    if key in EXTERNAL:
        return EXTERNAL[key][1], "order"
    if key.startswith("svc:"):
        name = key.split(":", 2)[2]
        if kind in NO_CODE_KINDS:
            return "", "order"
        if "prekalup" in name:
            return RECUT_CODE, "block"
        return "", ("level" if kind == "levels" else "order")      # 4b: their slides count through the labels
    if key == BLOCK_KEY:
        return BLOCK_CODE, "order"
    if key == HE_KEY:
        return HE_CODE, "order"
    if key.startswith("stain:"):
        return STAIN_CODES.get(key[6:], ""), "order"
    return "", "order"


def mapping(conn) -> dict:
    return {r[0]: (r[1], r[2]) for r in conn.execute("SELECT key, code, unit FROM rfzo_map")}


def code_for(conn, key: str, kind: str = "plain", stored: dict | None = None) -> tuple[str, str]:
    stored = mapping(conn) if stored is None else stored
    return stored.get(key) or default_for(key, kind)


def set_code(conn, user, key: str, code: str, unit: str = "order") -> None:
    _require(user, "manage", "Povezivanje sa RFZO šiframa uređuje administrator.")
    code = (code or "").strip().upper()
    if code and not conn.execute("SELECT 1 FROM rfzo_codes WHERE code=?", (code,)).fetchone():
        raise RfzoError(f"Šifra {code} nije u spisku RFZO šifara.")
    if unit not in UNITS:
        raise RfzoError("Nepoznata jedinica.")
    with conn:
        conn.execute("INSERT OR REPLACE INTO rfzo_map (key, code, unit, set_by, set_at) VALUES (?,?,?,?,?)",
                     (key, code, unit, user.username if user else None, _now()))


def event_rows(conn) -> list[dict]:
    """Every event kind the Administrator can give a code: [{key, label, kind, workplace, code, unit, unit_free}]."""
    stored = mapping(conn)
    out = [dict(key=ET_KEY, label="Ex tempore (slučaj)", kind="plain", workplace="ex_tempore", unit_free=False)]
    out += [dict(key=k, label=lbl, kind="plain", workplace="spoljasnji", unit_free=False)
            for k, (lbl, _c) in EXTERNAL.items()]
    from .lab import LABS
    for lab, name, kind in conn.execute("SELECT lab, name, kind FROM lab_services WHERE active=1 ORDER BY lab, sort,"
                                        " name"):
        if kind in ("external", "cytology", "antibodies"):
            continue
        out.append(dict(key=f"svc:{lab}:{_norm(name)}", label=f"{LABS.get(lab, lab)}: {name}", kind=kind,
                        workplace=LAB_WORKPLACE.get(lab, "histolab"), unit_free=kind in ("plain", "levels")))
    out += [dict(key=BLOCK_KEY, label="Kalup (odštampana nalepnica kasetice)", kind="plain",
                 workplace="makroskopija", unit_free=False),
            dict(key=EXT_BLOCK_KEY, label="Ex tempore kalup (EXT)", kind="plain", workplace="makroskopija",
                 unit_free=False),
            dict(key=HE_KEY, label="Pločica HE", kind="plain", workplace="histolab", unit_free=False)]
    from .labels import DEFAULT_STAINS
    stains = {_norm(s): s for s in DEFAULT_STAINS if s != "HE"}
    abs_ = {_norm(r[0]) for r in conn.execute("SELECT name FROM lab_antibodies")}
    for (st,) in conn.execute("SELECT DISTINCT stain FROM label_prints WHERE stain != ''"):
        if _norm(st) not in abs_ and _norm(st) != "he":
            stains.setdefault(_norm(st), st)
    out += [dict(key=f"stain:{k}", label=f"Pločica: {v}", kind="plain", workplace="histolab", unit_free=False)
            for k, v in sorted(stains.items(), key=lambda kv: kv[1].lower())]
    for (name,) in conn.execute("SELECT name FROM lab_antibodies WHERE active=1 ORDER BY name COLLATE NOCASE"):
        out.append(dict(key=f"ab:{_norm(name)}", label=f"Antitelo: {name}", kind="plain", workplace="imunolab",
                        unit_free=False))
    for r in out:
        r["code"], r["unit"] = code_for(conn, r["key"], r["kind"], stored)
    return out


# ---------------------------------------------------------------- events -> code lines
def blocks_in(text: str | None) -> int:
    """'A1, A2; B3' -> 3; an empty block field counts as one."""
    return max(1, len([p for p in re.split(r"[,;]", text or "") if p.strip()]))


CHUNK = 500                           # numbers per IN (...) – well under SQLite's limit of variables


def _chunks(values) -> list[list]:
    v = sorted(values)
    return [v[i:i + CHUNK] for i in range(0, len(v), CHUNK)]


def _next_day(day: str) -> str:
    try:
        return (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    except (TypeError, ValueError):
        return "9999-12-31"


def numbers_on(conn, date_from: str, date_to: str) -> set[str]:
    """v0.156.0 (RF3): the PH numbers that have any coded event on the days date_from..date_to (a superset is
    harmless: the sheet still keeps only the lines of those days). Each source is read through an index on its day."""
    nxt = _next_day(date_to)
    out = set()
    sql = ("SELECT COALESCE(num, case_number) FROM lab_orders {} WHERE status IN ('done', 'impossible')"
           " AND substr(COALESCE(done_at, closed_at), 1, 10) BETWEEN ? AND ? AND status = 'done'"
           " AND done_at IS NOT NULL")
    try:                                  # the board's index of finished cards by day (lab.SCHEMA_INDEXES)
        rows = conn.execute(sql.format("INDEXED BY idx_lab_orders_closed"), (date_from, date_to)).fetchall()
    except storage.OperationalErrors:     # an old copy without that index: the same rows, read the long way
        rows = conn.execute(sql.format(""), (date_from, date_to)).fetchall()
    out.update(r[0] for r in rows)
    out.update(r[0] for r in conn.execute("SELECT number FROM label_prints WHERE at >= ? AND at < ?",
                                          (date_from, nxt)))
    out.update(r[0] for r in conn.execute("SELECT num FROM rfzo_pregled WHERE at >= ? AND at < ?"
                                          " AND removed_at IS NULL", (date_from, nxt)))
    out.update(r[0] for r in conn.execute("SELECT case_number FROM cases WHERE et_stage IS NOT NULL"
                                          " AND substr(created_at, 1, 10) BETWEEN ? AND ?", (date_from, date_to)))
    out.update(r[0] for r in conn.execute("SELECT case_number FROM external_cases WHERE handed_at >= ?"
                                          " AND handed_at < ?", (date_from, nxt)))
    out.discard(None)
    return out


def events(conn, numbers=None) -> list[dict]:
    """Every coded event BRPIS holds: [{day, case_number, patient_id, key, kind, units, workplace, what}].
    v0.156.0 (RF3): with `numbers` only the events of those PH numbers (each source read through an index on the
    number), in the same order as the whole list would give them."""
    want = None if numbers is None else set(numbers)
    out = []
    if want is None:
        rows = conn.execute(
            "SELECT o.id, substr(o.done_at, 1, 10), COALESCE(o.num, o.case_number), o.patient_id, o.lab, o.service,"
            " o.kind, o.levels, o.block FROM lab_orders o WHERE o.status='done' AND o.done_at IS NOT NULL").fetchall()
    else:
        found = {}
        for part in _chunks(want):
            q = ",".join("?" * len(part))
            for cond in (f"o.num IN ({q})", f"o.case_number IN ({q}) AND +o.num IS NULL"):   # each by its index
                for r in conn.execute(
                        "SELECT o.id, substr(o.done_at, 1, 10), COALESCE(o.num, o.case_number), o.patient_id, o.lab,"
                        " o.service, o.kind, o.levels, o.block FROM lab_orders o WHERE +o.status='done' AND"
                        f" o.done_at IS NOT NULL AND {cond}", tuple(part)):     # +: by number, not by status
                    found[r[0]] = r
        rows = [found[k] for k in sorted(found)]
    ab = {}
    if want is None:
        for oid, name in conn.execute("SELECT a.order_id, a.name FROM lab_order_antibodies a JOIN lab_orders o"
                                      " ON o.id = a.order_id WHERE o.status='done' ORDER BY a.order_id, a.n"):
            ab.setdefault(oid, []).append(name)
    else:
        ids = [r[0] for r in rows if r[6] == "antibodies"]
        for part in _chunks(ids):
            q = ",".join("?" * len(part))
            for oid, name in conn.execute(f"SELECT order_id, name FROM lab_order_antibodies WHERE order_id IN ({q})"
                                          " ORDER BY order_id, n", tuple(part)):
                ab.setdefault(oid, []).append(name)
    for oid, day, number, pid, lab, service, kind, levels, block in rows:
        base = dict(day=day, case_number=number, patient_id=pid or "", order_id=oid)
        if kind == "antibodies":
            for name in ab.get(oid, []):
                out.append(dict(base, key=f"ab:{_norm(name)}", kind="plain", units=dict(order=1, block=1, level=1),
                                workplace="imunolab", what=f"IHC {name}"))
            continue
        out.append(dict(base, key=f"svc:{lab}:{_norm(service)}", kind=kind, workplace=LAB_WORKPLACE.get(lab, "histolab"),
                        units=dict(order=1, block=blocks_in(block), level=max(1, levels or 1)), what=service))
    out += _label_events(conn, want)
    from . import rfzo_pregled
    if conn.execute("SELECT 1 FROM rfzo_pregled WHERE removed_at IS NULL LIMIT 1").fetchone():
        out += rfzo_pregled.events(conn, _patient_ids(conn, want), want)
    for number, pid, day in _et_rows(conn, want):
        out.append(dict(day=day, case_number=number, patient_id=pid or "", key=ET_KEY, kind="plain",
                        units=dict(order=1, block=1, level=1), workplace="ex_tempore", what="Ex tempore"))
    for number, pid, day, kind, blocks in _external_rows(conn, want):
        key = f"ext:{kind}" if kind in ("revizija", "ihc") else f"ext:{kind}:{'kalupi' if blocks else 'plocice'}"
        out.append(dict(day=day, case_number=number, patient_id=pid or "", key=key, kind="plain",
                        units=dict(order=1, block=1, level=1), workplace="spoljasnji",
                        what=EXTERNAL.get(key, (key, ""))[0]))
    return out


def _et_rows(conn, want) -> list:
    sql = "SELECT case_number, patient_id, substr(created_at, 1, 10) FROM cases WHERE et_stage IS NOT NULL"
    if want is None:
        return conn.execute(sql).fetchall()
    found = {}
    for part in _chunks(want):
        q = ",".join("?" * len(part))
        for r in conn.execute("SELECT id, case_number, patient_id, substr(created_at, 1, 10) FROM cases"
                              f" WHERE et_stage IS NOT NULL AND case_number IN ({q})", tuple(part)):
            found[r[0]] = tuple(r)[1:]
    return [found[k] for k in sorted(found)]


def _external_rows(conn, want) -> list:
    sql = ("SELECT case_number, patient_id, substr(handed_at, 1, 10), kind, blocks FROM external_cases"
           " WHERE handed_at IS NOT NULL")
    if want is None:
        return conn.execute(sql).fetchall()
    from .casenum import parse
    keys = set()
    for n in want:
        k = parse(n or "")
        if k is not None:
            keys.add((k.year, k.first))
    found = {}
    for part in _chunks(keys):
        q = " OR ".join("(year=? AND first=?)" for _ in part)
        for r in conn.execute("SELECT id, case_number, patient_id, substr(handed_at, 1, 10), kind, blocks"
                              f" FROM external_cases WHERE handed_at IS NOT NULL AND ({q})",
                              tuple(x for yf in part for x in yf)):
            if r[1] in want:
                found[r[0]] = tuple(r)[1:]
    return [found[k] for k in sorted(found)]


def _patient_ids(conn, numbers=None) -> dict:
    """PH number (each number of a range too) -> hospital patient ID of its case (v0.156.0: only of `numbers`)."""
    out = {}
    if numbers is None:
        for year, num, pid in conn.execute("SELECT n.year, n.num, c.patient_id FROM case_nums n JOIN cases c"
                                           " ON c.id = n.case_id"):
            out[f"{num}/{year % 100:02d}"] = pid or ""
        return out
    from .casenum import parse
    keys = set()
    for n in numbers:
        k = parse(n or "")
        if k is not None and not k.is_range:
            keys.add((k.year, k.first))
    for part in _chunks(keys):
        q = " OR ".join("(n.year=? AND n.num=?)" for _ in part)
        for year, num, pid in conn.execute("SELECT n.year, n.num, c.patient_id FROM case_nums n JOIN cases c"
                                           f" ON c.id = n.case_id WHERE {q} ORDER BY n.rowid",
                                           tuple(x for yn in part for x in yn)):
            out[f"{num}/{year % 100:02d}"] = pid or ""
    return out


def _label_events(conn, numbers=None) -> list[dict]:
    from . import labels as LB
    abs_ = {_norm(r[0]) for r in conn.execute("SELECT name FROM lab_antibodies")}
    pids = None
    out = []
    if numbers is None:
        rows = conn.execute("SELECT number, kind, code, stain, substr(at, 1, 10) FROM label_prints").fetchall()
    else:
        found = {}
        for part in _chunks(numbers):
            q = ",".join("?" * len(part))
            for r in conn.execute("SELECT rowid, number, kind, code, stain, substr(at, 1, 10) FROM label_prints"
                                  f" WHERE number IN ({q})", tuple(part)):
                found[r[0]] = tuple(r)[1:]
        rows = [found[k] for k in sorted(found)]
    for number, kind, code, stain, day in rows:
        if kind == LB.CASSETTE:
            key, wp, what = (EXT_BLOCK_KEY if code.upper().startswith("EXT") else BLOCK_KEY), "makroskopija", "Kalup"
        else:
            n = _norm(stain)
            if not n or n in abs_:
                continue                                  # an antibody: its IHC line counts
            key, wp, what = (HE_KEY if n == "he" else f"stain:{n}"), "histolab", f"Pločica {stain}"
        if pids is None:
            pids = _patient_ids(conn, numbers)
        out.append(dict(day=day, case_number=number, patient_id=pids.get(number, ""), key=key, kind="plain",
                        units=dict(order=1, block=1, level=1), workplace=wp, what=what))
    return out


def lines(conn, events_list: list[dict] | None = None) -> list[dict]:
    """Code lines: each event with its code, count and the workplace that enters it (codes nobody ticks left out)."""
    events_list = events(conn) if events_list is None else events_list
    stored = mapping(conn)
    order = [w["key"] for w in workplaces(conn)]
    ticked: dict[str, list[str]] = {}
    for wp, code in conn.execute("SELECT workplace, code FROM rfzo_workplace_codes"):
        if wp in order:
            ticked.setdefault(code, []).append(wp)
    for wps in ticked.values():
        wps.sort(key=order.index)
    out = []
    for e in events_list:
        code, unit = (e["code"], "order") if e.get("code") else code_for(conn, e["key"], e["kind"], stored)
        wps = ticked.get(code) if code else None
        if not wps:
            continue
        wp = e["workplace"] if e["workplace"] in wps else wps[0]
        out.append(dict(e, code=code, count=e["units"].get(unit, 1), workplace=wp))
    return out


def number_key(case_number: str) -> tuple:
    """77/26 before 701/26: by year and number, text that is no case number last."""
    from .casenum import parse
    k = parse(case_number or "")
    return (0, k.year, k.first, k.last, "") if k else (1, 0, 0, 0, case_number or "")


def _totals(items) -> dict:
    t: dict[str, int] = {}
    for x in items:
        t[x["code"]] = t.get(x["code"], 0) + x["count"]
    return t


def entered(conn, workplace: str) -> dict:
    return {r[0]: dict(case_number=r[0], patient_id=r[1], codes=json.loads(r[2]), by_name=r[3], at=r[4])
            for r in conn.execute("SELECT case_number, patient_id, codes, by_name, at FROM rfzo_entered"
                                  " WHERE workplace=?", (workplace,))}


def sheet(conn, workplace: str, date_from: str, date_to: str) -> list[dict]:
    """The sheet of one workplace for the days date_from..date_to (YYYY-MM-DD): one row per PH number with its
    codes [{case_number, patient_id, day, codes: [{code, name, count}], entered: {...} | None, changed: bool,
    seen: {code: count}}] – seen: every code of the case at the workplace when the sheet was read (RF1)."""
    nums = numbers_on(conn, date_from, date_to)          # v0.156.0 (RF3): only the cases of these days
    all_lines = [x for x in lines(conn, events(conn, nums)) if x["workplace"] == workplace] if nums else []
    names = code_names(conn)
    done = entered(conn, workplace)
    cases: dict[str, dict] = {}
    for x in all_lines:
        if date_from <= (x["day"] or "") <= date_to:
            c = cases.setdefault(x["case_number"], dict(case_number=x["case_number"], patient_id=x["patient_id"],
                                                        day=x["day"], items=[], range=""))
            c["day"] = min(c["day"], x["day"])
            c["range"] = c["range"] or x.get("range", "")
            c["items"].append(x)
    totals_all: dict[str, list] = {}
    for x in all_lines:
        totals_all.setdefault(x["case_number"], []).append(x)
    out = []
    for c in sorted(cases.values(), key=lambda c: (c["day"], number_key(c["case_number"]))):
        t = _totals(c["items"])
        e = done.get(c["case_number"])
        out.append(dict(case_number=c["case_number"], patient_id=c["patient_id"], day=c["day"], range=c["range"],
                        codes=[dict(code=k, name=names.get(k, ""), count=v) for k, v in sorted(t.items())],
                        entered=e, changed=bool(e) and e["codes"] != _totals(totals_all[c["case_number"]]),
                        seen=_totals(totals_all[c["case_number"]])))     # RF1: what „Označi” stores
    return out


def corrections(conn, workplace: str) -> list[dict]:
    """Cases marked „uneto u BIRPIS” whose codes changed since: [{case_number, patient_id, code, name, was, now,
    entered_at, entered_name, seen}] (seen: all codes of the case as listed, what marking the correction stores)."""
    done = entered(conn, workplace)
    if not done:
        return []
    names = code_names(conn)
    by_case: dict[str, list] = {}
    for x in lines(conn, events(conn, set(done))):      # v0.156.0: only the cases marked entered
        if x["workplace"] == workplace and x["case_number"] in done:
            by_case.setdefault(x["case_number"], []).append(x)
    out = []
    for number, e in sorted(done.items()):
        now = _totals(by_case.get(number, []))
        for code in sorted(set(now) | set(e["codes"])):
            was, cur = e["codes"].get(code, 0), now.get(code, 0)
            if was != cur:
                out.append(dict(case_number=number, patient_id=e["patient_id"], code=code, name=names.get(code, ""),
                                was=was, now=cur, entered_at=e["at"], entered_name=e["by_name"], seen=now))
    return out


def mark_entered(conn, user, workplace: str, case_numbers) -> int:
    """„Uneto u BIRPIS” for the cases; a correction is marked the same way. Returns how many were marked.

    RF1: case_numbers is {PH number: {code: count}} – exactly the codes the technician had on screen or pasted
    (sheet rows' "seen", correction rows' "seen", the paste panel's CaseQueue.target), so a code another PC added
    in the meantime is not stored as entered and comes up under „Ispravke”. A plain list of numbers stores the codes
    as they stand at this moment (only for a caller that shows nothing)."""
    _require(user, "lab_work", "RFZO šifre u BIRPIS unosi laboratorijski tehničar (ili administrator).")
    seen = dict(case_numbers) if isinstance(case_numbers, dict) else None
    wanted = set(seen if seen is not None else case_numbers)
    by_case: dict[str, list] = {}
    for x in lines(conn, events(conn, wanted)) if wanted else []:     # v0.156.0: only these cases
        if x["workplace"] == workplace and x["case_number"] in wanted:
            by_case.setdefault(x["case_number"], []).append(x)
    now = _now()
    with conn:
        for number in wanted:
            items = by_case.get(number, [])
            pid = items[0]["patient_id"] if items else None
            codes = ({str(k): int(v) for k, v in (seen[number] or {}).items() if int(v)} if seen is not None
                     else _totals(items))
            conn.execute("INSERT OR REPLACE INTO rfzo_entered (workplace, case_number, patient_id, codes, by_user,"
                         " by_name, at) VALUES (?,?,?,?,?,?,?)",
                         (workplace, number, pid, json.dumps(codes, sort_keys=True),
                          user.username if user else None, user.display if user else None, now))
    return len(wanted)


# ---------------------------------------------------------------- export and print
def _d(day: str) -> str:
    try:
        return f"{date.fromisoformat(day):%d.%m.%Y.}"
    except (TypeError, ValueError):
        return day or ""


def flat(rows: list[dict]) -> list[tuple]:
    """One line per code: (dan, PH broj, ID pacijenta, šifra, naziv, količina, uneto)."""
    out = []
    for r in rows:
        mark = ""
        if r["entered"]:
            mark = f"uneto {_d(r['entered']['at'][:10])}" + (" – ima ispravku" if r["changed"] else "")
        for c in r["codes"]:
            number = r["case_number"] + (f" (raspon {r['range']})" if r.get("range") else "")
            out.append((_d(r["day"]), number, r["patient_id"], c["code"], c["name"], c["count"], mark))
    return out


HEADER = ("Datum", "PH broj", "ID pacijenta", "Šifra", "Naziv usluge", "Količina", "BIRPIS")


def export_name(workplace_name: str, date_from: str, date_to: str) -> str:
    safe = re.sub(r"[^\w-]+", "_", workplace_name)
    return f"RFZO_{safe}_{date_from}" + (f"_{date_to}" if date_to != date_from else "") + ".xlsx"


def export_xlsx(conn, path, workplace: str, date_from: str, date_to: str) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wp = next((w["name"] for w in workplaces(conn, False) if w["key"] == workplace), workplace)
    wb = Workbook()
    ws = wb.active
    ws.title = "RFZO usluge"
    xlsx_out.append(ws, [f"RFZO usluge – {wp}, {_d(date_from)}"
                         + (f" – {_d(date_to)}" if date_to != date_from else "")])
    xlsx_out.append(ws, [since_text(conn)])
    ws["A1"].font = Font(bold=True)
    xlsx_out.append(ws, list(HEADER))
    for cell in ws[3]:
        cell.font = Font(bold=True)
    for row in flat(sheet(conn, workplace, date_from, date_to)):
        xlsx_out.append(ws, list(row))
    for col, width in zip("ABCDEFG", (12, 14, 14, 10, 70, 10, 24)):
        ws.column_dimensions[col].width = width
    fix = corrections(conn, workplace)
    if fix:
        w2 = wb.create_sheet("Ispravke")
        xlsx_out.append(w2, ["PH broj", "ID pacijenta", "Šifra", "Naziv usluge", "Uneto", "Sada", "Uneto kada",
                             "Uneo/la"])
        for f in fix:
            xlsx_out.append(w2, [f["case_number"], f["patient_id"], f["code"], f["name"], f["was"], f["now"],
                                 f["entered_at"].replace("T", " "), f["entered_name"]])
    xlsx_out.save(wb, path)


def sheet_html(conn, workplace: str, date_from: str, date_to: str) -> str:
    wp = next((w["name"] for w in workplaces(conn, False) if w["key"] == workplace), workplace)
    period = _d(date_from) + (f" – {_d(date_to)}" if date_to != date_from else "")
    head = "".join(f"<th>{_esc(h)}</th>" for h in HEADER)
    body = "".join("<tr>" + "".join(f"<td>{_esc(str(v))}</td>" for v in row) + "</tr>"
                   for row in flat(sheet(conn, workplace, date_from, date_to)))
    return (f"<h3>RFZO usluge – {_esc(wp)}, {_esc(period)}</h3>"
            f"<table border='1' cellspacing='0' cellpadding='3'><tr>{head}</tr>{body}</table>"
            f"<p>{_esc(since_text(conn))}</p>")
