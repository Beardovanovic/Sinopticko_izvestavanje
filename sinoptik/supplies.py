"""Zalihe potrošnog materijala (market research L7, 4 Dec 2026): the stock of every consumable of the laboratory.

No Qt here, so it can be tested on its own. The window is sinoptik/ui/supplies.py.

The stock that existed before stays where it is and is not copied: the antibodies (lab_antibodies: dostupno /
pri kraju / nije trenutno dostupno, one lot and its rok trajanja, v0.38) and their microlitres (ab_usage.py,
v0.64). This module adds everything else the laboratory uses up – cassettes, slides, cover glass, blades,
paraffin, formalin, alcohols, xylene, stains, detection kits, labels and ribbons, containers, gloves – and shows
the antibodies' warnings in the same list „Ispod minimuma / ističe uskoro”, read only (they are edited in
„Antitela…”).

- An item has a category, a unit, a minimum, the supplier and catalogue number, the place where it is kept and,
  like an antibody, the lot in use with its rok trajanja (optional; a receipt with a new lot replaces it).
- Movements are only ever added (received, used, written off, correction), with who and when; the quantity on hand
  is their sum. A correction is a count: the difference to what the book says is stored, so the sum stays the
  count. Nothing in the laboratory's work waits for the stock: an order goes through at zero, the quantity may
  even go below zero (a receipt that was not booked) and the list shows it.
- Every change also writes a row of lab_log (order_id NULL, as the lists of analyses and antibodies do), so the
  boards' stamp changes and the live counter of the laboratory (live.py, trigger on lab_log) tells the other PCs.
- Automatic deduction (Administrator, off by default): where BRPIS knows the use, an item the Administrator links
  to it is booked as used – „IHC pločica” (every antibody line of a finished IHC order, counted from the moment
  the switch and the link were both on), „nalepnica kasete” and „nalepnica pločice” (labels printed from BRPIS to a
  printer; a PDF that is only saved is not counted). Nothing is guessed where BRPIS does not know: no item is
  linked until the Administrator links it.
- Excel: the stock list and an order proposal (items below their minimum with the missing quantity).
"""
from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta
from pathlib import Path

from . import lab as L
from . import storage
from . import xlsx_out

TITLE = "Zalihe potrošnog materijala"
STARTER_FILE = Path(__file__).resolve().parent / "data" / "potrosni_materijal.json"
KINDS = {"received": "prijem", "used": "utrošeno", "written_off": "otpis", "correction": "korekcija (prebrojano)"}
AUTO = {"ihc_slide": "IHC pločica (svaka linija antitela završene IHC narudžbenice)",
        "cassette_label": "odštampana nalepnica kasete",
        "slide_label": "odštampana nalepnica pločice"}
AUTO_SHORT = {"ihc_slide": "IHC pločica", "cassette_label": "nalepnica kasete", "slide_label": "nalepnica pločice"}
AUTO_NAME = "automatski"                 # the name on a movement BRPIS booked by itself
EXPIRY_KEY = "zalihe_dana_do_isteka"     # settings: an item whose lot expires within this many days is listed
AUTO_KEY = "zalihe_automatski"           # settings: "1" = automatic deduction on
AUTO_SINCE_KEY = "zalihe_automatski_od"  # settings: when it was last switched on (local time)
DEFAULT_EXPIRY_DAYS = 30
MAX_EXPIRY_DAYS = 365
MAX_TEXT = 120                           # naziv, dobavljač, kataloški broj, mesto
MAX_UNIT = 20
MAX_NOTE = 300
MAX_QTY = 1_000_000_000.0
DEFAULT_UNIT = "kom"
REFUSED_BOOK = "Kretanje zaliha upisuju laboratorijski tehničar i administrator."
REFUSED_ADMIN = "Kategorije, stavke i podešavanja zaliha menja administrator."

SCHEMA = """
CREATE TABLE IF NOT EXISTS lab_supply_categories (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    name   TEXT NOT NULL,
    sort   INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1                -- 0 = off the list (kept for its items' history)
);
CREATE TABLE IF NOT EXISTS lab_supply_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    category_id INTEGER NOT NULL,
    name        TEXT NOT NULL,                       -- unique among the active items (checked in Python: č š ž)
    unit        TEXT NOT NULL DEFAULT 'kom',
    min_qty     REAL NOT NULL DEFAULT 0,             -- 0 = no minimum
    supplier    TEXT,
    catalog_no  TEXT,
    place       TEXT,                                -- where it is kept
    lot         TEXT,                                -- the lot in use; a receipt with a new lot replaces it
    expires     TEXT,                                -- its rok trajanja, YYYY-MM-DD; NULL = does not expire
    auto        TEXT,                                -- ihc_slide | cassette_label | slide_label; NULL = by hand only
    auto_per    REAL,                                -- the amount one use takes (NULL = 1)
    auto_since  TEXT,                                -- when the link was set: nothing earlier is booked
    active      INTEGER NOT NULL DEFAULT 1,          -- 0 = off the list; its movements stay
    sort        INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_lab_supply_items_cat ON lab_supply_items(category_id);
CREATE TABLE IF NOT EXISTS lab_supply_moves (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL,
    at      TEXT NOT NULL,                           -- local time, like lab_log
    kind    TEXT NOT NULL,                           -- received | used | written_off | correction
    qty     REAL NOT NULL,                           -- signed: + received, − used and written off, ± correction
    counted REAL,                                    -- correction: the amount counted
    user    TEXT,
    name    TEXT,
    note    TEXT,
    lot     TEXT,
    expires TEXT,
    source  TEXT NOT NULL DEFAULT 'manual',          -- manual | ihc_slide | cassette_label | slide_label
    ref     TEXT                                     -- automatic: what was booked (never twice)
);
CREATE INDEX IF NOT EXISTS idx_lab_supply_moves_item ON lab_supply_moves(item_id, at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_lab_supply_moves_ref ON lab_supply_moves(ref);
"""


class SupplyError(L.LabError):
    """A message for the user (Serbian). A LabError, so the board's dialogs show it like any other refusal."""


# ---------------------------------------------------------------- set-up
def create(conn, seed: bool = True) -> None:
    """The tables, and the starter list in a database that has no category yet; safe at every start."""
    from . import storage
    conn.executescript(SCHEMA)
    if seed and not conn.execute("SELECT 1 FROM lab_supply_categories LIMIT 1").fetchone():
        storage.seed_once(conn, "SELECT 1 FROM lab_supply_categories LIMIT 1", seed_starter)   # C3


def starter() -> list[dict]:
    """The categories and items of sinoptik/data/potrosni_materijal.json."""
    with open(STARTER_FILE, encoding="utf-8") as f:
        return json.load(f)["categories"]


def seed_starter(conn) -> None:
    """Inside the caller's transaction: the starter list, quantities and minimums zero, nothing linked."""
    for n, cat in enumerate(starter(), 1):
        cid = conn.execute("INSERT INTO lab_supply_categories (name, sort) VALUES (?, ?)",
                           (cat["name"], n * 10)).lastrowid
        conn.executemany("INSERT INTO lab_supply_items (category_id, name, unit, sort) VALUES (?,?,?,?)",
                         [(cid, it["name"], it.get("unit") or DEFAULT_UNIT, k * 10)
                          for k, it in enumerate(cat["items"], 1)])


# ---------------------------------------------------------------- small helpers
def _now() -> str:
    return L._now()


def _today(today_: str | None = None) -> str:
    return today_ or L.today()


def may_book(user) -> bool:
    """Receipts, use, write-offs and counts: the rights of the antibody stock (lab_usage: technician, Admin)."""
    return user is None or user.can("lab_usage")


def may_admin(user) -> bool:
    return user is None or user.role == "admin"


def _need_book(user) -> None:
    if not may_book(user):
        raise SupplyError(REFUSED_BOOK)


def _need_admin(user) -> None:
    if not may_admin(user):
        raise SupplyError(REFUSED_ADMIN)


def _text(value, what: str, most: int = MAX_TEXT, required: bool = False) -> str | None:
    v = " ".join(str(value or "").split())
    if required and not v:
        raise SupplyError(f"Upišite {what}.")
    if len(v) > most:
        raise SupplyError(f"{what.capitalize()} može da ima najviše {most} znakova.")
    return v or None


def _note(value) -> str | None:
    v = str(value or "").strip()
    if len(v) > MAX_NOTE:
        raise SupplyError(f"Napomena može da ima najviše {MAX_NOTE} znakova.")
    return v or None


def fmt_qty(x: float | None) -> str:
    """Serbian number without needless decimals: 12 · 12,5 · 1.250 · −3."""
    if x is None:
        return ""
    x = round(float(x), 3)
    if x == 0:
        x = 0.0                                      # never „-0”
    decimals = 0 if x.is_integer() else len(f"{abs(x):.3f}".rstrip("0").split(".")[1])
    s = f"{abs(x):,.{decimals}f}".replace(",", " ").replace(".", ",").replace(" ", ".")
    return ("−" if x < 0 else "") + s


def parse_qty(text, what: str = "Količina", allow_zero: bool = False) -> float:
    """„250”, „1.250”, „12,5”, „0,5” → float; more than zero unless allow_zero."""
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        v = float(text)
    else:
        t = str(text or "").strip().replace(" ", "")
        if not t:
            raise SupplyError(f"{what}: upišite broj.")
        if "," in t:
            t = t.replace(".", "").replace(",", ".")
        elif t.count(".") == 1 and len(t.split(".")[1]) == 3:
            t = t.replace(".", "")                   # 1.250 = hiljadu dvesta pedeset
        try:
            v = float(t)
        except ValueError:
            raise SupplyError(f"{what}: „{text}” nije broj.") from None
    if not math.isfinite(v) or v < 0 or (v == 0 and not allow_zero) or v > MAX_QTY:
        raise SupplyError(f"{what}: broj {'od 0' if allow_zero else 'veći od 0'} do {fmt_qty(MAX_QTY)}.")
    return v


def _log(conn, action: str, user, detail: str) -> None:
    """A row of the laboratory's log: the boards and the other PCs see that the stock changed."""
    conn.execute("INSERT INTO lab_log (order_id, at, action, user, name, detail) VALUES (NULL,?,?,?,?,?)",
                 (_now(), action, user.username if user else None, user.display if user else AUTO_NAME, detail))


def _setting(conn, key: str, default: str | None = None) -> str | None:
    try:
        r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    except Exception:  # noqa: BLE001 - a register without the settings table (tests of the lab alone)
        return default
    return r[0] if r and r[0] is not None else default


def _set_setting(conn, key: str, value: str | None) -> None:
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, value))


# ---------------------------------------------------------------- settings
def expiry_days(conn) -> int:
    try:
        return max(0, min(MAX_EXPIRY_DAYS, int(_setting(conn, EXPIRY_KEY, str(DEFAULT_EXPIRY_DAYS)))))
    except (TypeError, ValueError):
        return DEFAULT_EXPIRY_DAYS


def set_expiry_days(conn, user, days) -> int:
    _need_admin(user)
    try:
        d = int(str(days).strip())
    except ValueError:
        raise SupplyError("Broj dana: upišite ceo broj.") from None
    if not 0 <= d <= MAX_EXPIRY_DAYS:
        raise SupplyError(f"Broj dana: od 0 do {MAX_EXPIRY_DAYS}.")
    with conn:
        if d != expiry_days(conn):
            _set_setting(conn, EXPIRY_KEY, str(d))
            _log(conn, "zalihe: podešavanje", user, f"upozorenje na rok trajanja {d} dana unapred")
    return d


def auto_on(conn) -> bool:
    return _setting(conn, AUTO_KEY, "0") == "1"


def set_auto(conn, user, on: bool) -> None:
    """The Administrator's switch. Turning it on starts the count from now: nothing earlier is booked."""
    _need_admin(user)
    with conn:
        if bool(on) == auto_on(conn):
            return
        _set_setting(conn, AUTO_KEY, "1" if on else "0")
        if on:
            _set_setting(conn, AUTO_SINCE_KEY, _now())
        _log(conn, "zalihe: podešavanje", user, "automatsko skidanje sa zalihe " + ("uključeno" if on else "isključeno"))


# ---------------------------------------------------------------- categories
def categories(conn, active_only: bool = True) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM lab_supply_categories"
                                          + (" WHERE active=1" if active_only else "") + " ORDER BY sort, id")]


def _category_taken(conn, name: str, except_id: int | None = None) -> bool:
    return any(r["name"].casefold() == name.casefold() and r["id"] != except_id for r in categories(conn))


def add_category(conn, user, name) -> int:
    _need_admin(user)
    name = _text(name, "naziv kategorije", required=True)
    with conn:
        if _category_taken(conn, name):
            raise SupplyError(f"Kategorija „{name}” već postoji.")
        top = conn.execute("SELECT COALESCE(MAX(sort), 0) FROM lab_supply_categories").fetchone()[0]
        cid = conn.execute("INSERT INTO lab_supply_categories (name, sort) VALUES (?, ?)", (name, top + 10)).lastrowid
        _log(conn, "zalihe: nova kategorija", user, name)
    return cid


def rename_category(conn, user, category_id: int, name) -> None:
    _need_admin(user)
    name = _text(name, "naziv kategorije", required=True)
    with conn:
        old = conn.execute("SELECT name FROM lab_supply_categories WHERE id=?", (category_id,)).fetchone()
        if old is None:
            raise SupplyError("Kategorija više ne postoji.")
        if old[0] == name:
            return
        if _category_taken(conn, name, category_id):
            raise SupplyError(f"Kategorija „{name}” već postoji.")
        conn.execute("UPDATE lab_supply_categories SET name=? WHERE id=?", (name, category_id))
        _log(conn, "zalihe: kategorija preimenovana", user, f"{old[0]} → {name}")


def set_category_active(conn, user, category_id: int, active: bool) -> None:
    """Off the list: only a category without active items (move or remove them first)."""
    _need_admin(user)
    with conn:
        row = conn.execute("SELECT name, active FROM lab_supply_categories WHERE id=?", (category_id,)).fetchone()
        if row is None or bool(row["active"]) == bool(active):
            return
        if not active and conn.execute("SELECT 1 FROM lab_supply_items WHERE category_id=? AND active=1",
                                       (category_id,)).fetchone():
            raise SupplyError(f"Kategorija „{row['name']}” još ima stavke: premestite ih ili uklonite sa spiska.")
        conn.execute("UPDATE lab_supply_categories SET active=? WHERE id=?", (int(bool(active)), category_id))
        _log(conn, "zalihe: kategorija " + ("vraćena" if active else "uklonjena"), user, row["name"])


# ---------------------------------------------------------------- items
_ITEMS_SQL = """
SELECT i.*, c.name AS category, c.sort AS category_sort, COALESCE(m.qty, 0) AS qty
FROM lab_supply_items i
LEFT JOIN lab_supply_categories c ON c.id = i.category_id
LEFT JOIN (SELECT item_id, SUM(qty) AS qty FROM lab_supply_moves GROUP BY item_id) m ON m.item_id = i.id
"""


def _clean(row) -> dict:
    d = dict(row)
    d["qty"] = round(float(d.get("qty") or 0), 6)
    return d


def items(conn, active_only: bool = True) -> list[dict]:
    """Every item with its category and quantity on hand (the sum of its movements)."""
    sql = _ITEMS_SQL + (" WHERE i.active=1" if active_only else "") + " ORDER BY c.sort, c.id, i.sort, i.name, i.id"
    return [_clean(r) for r in conn.execute(sql)]


def item(conn, item_id: int) -> dict | None:
    r = conn.execute(_ITEMS_SQL + " WHERE i.id=?", (item_id,)).fetchone()
    return _clean(r) if r else None


def quantity(conn, item_id: int) -> float:
    return round(float(conn.execute("SELECT COALESCE(SUM(qty), 0) FROM lab_supply_moves WHERE item_id=?",
                                    (item_id,)).fetchone()[0]), 6)


FIELDS = ("category_id", "name", "unit", "min_qty", "supplier", "catalog_no", "place", "lot", "expires", "auto",
          "auto_per")
FIELD_NAMES = {"category_id": "kategorija", "name": "naziv", "unit": "jedinica", "min_qty": "minimum",
               "supplier": "dobavljač", "catalog_no": "kataloški broj", "place": "mesto čuvanja", "lot": "lot",
               "expires": "rok trajanja", "auto": "automatsko skidanje", "auto_per": "količina po upotrebi"}


def _item_values(conn, fields: dict) -> dict:
    v = {
        "category_id": fields.get("category_id"),
        "name": _text(fields.get("name"), "naziv", required=True),
        "unit": _text(fields.get("unit") or DEFAULT_UNIT, "jedinica", MAX_UNIT, required=True),
        "min_qty": parse_qty(fields.get("min_qty") or 0, "Minimum", allow_zero=True),
        "supplier": _text(fields.get("supplier"), "dobavljač"),
        "catalog_no": _text(fields.get("catalog_no"), "kataloški broj"),
        "place": _text(fields.get("place"), "mesto čuvanja"),
        "lot": _text(fields.get("lot"), "lot", L.MAX_DETAIL),
        "expires": L.parse_date(fields.get("expires") or ""),
        "auto": fields.get("auto") or None,
        "auto_per": None,
    }
    if v["category_id"] is None or not conn.execute("SELECT 1 FROM lab_supply_categories WHERE id=? AND active=1",
                                                    (v["category_id"],)).fetchone():
        raise SupplyError("Izaberite kategoriju.")
    if v["auto"] is not None and v["auto"] not in AUTO:
        raise SupplyError("Nepoznata veza za automatsko skidanje sa zalihe.")
    if v["auto"]:
        per = fields.get("auto_per")
        v["auto_per"] = parse_qty(per, "Količina po upotrebi") if per not in (None, "") else 1.0
    return v


def _name_taken(conn, name: str, except_id: int | None = None) -> bool:
    return any(r[1].casefold() == name.casefold() and r[0] != except_id
               for r in conn.execute("SELECT id, name FROM lab_supply_items WHERE active=1"))


def save_item(conn, user, item_id: int | None = None, **fields) -> int:
    """A new item (item_id None) or a change of one (Administrator). fields: see FIELDS."""
    _need_admin(user)
    v = _item_values(conn, fields)
    with conn:
        if _name_taken(conn, v["name"], item_id):
            raise SupplyError(f"Stavka „{v['name']}” već postoji na spisku.")
        if item_id is None:
            top = conn.execute("SELECT COALESCE(MAX(sort), 0) FROM lab_supply_items WHERE category_id=?",
                               (v["category_id"],)).fetchone()[0]
            v["auto_since"] = _now() if v["auto"] else None
            cols = list(v) + ["sort"]
            item_id = conn.execute(f"INSERT INTO lab_supply_items ({', '.join(cols)}) VALUES "
                                   f"({', '.join('?' * len(cols))})", (*v.values(), top + 10)).lastrowid
            _log(conn, "zalihe: nova stavka", user, v["name"])
            return item_id
        old = conn.execute("SELECT * FROM lab_supply_items WHERE id=?", (item_id,)).fetchone()
        if old is None:
            raise SupplyError("Stavka više ne postoji.")
        old = dict(old)
        changed = {k: x for k, x in v.items() if old.get(k) != x}
        if not changed:
            return item_id
        if "auto" in changed:
            changed["auto_since"] = _now() if v["auto"] else None
        conn.execute(f"UPDATE lab_supply_items SET {', '.join(k + '=?' for k in changed)} WHERE id=?",
                     (*changed.values(), item_id))
        parts = [FIELD_NAMES[k] for k in FIELDS if k in changed]
        _log(conn, "zalihe: stavka izmenjena", user, f"{old['name']}: " + ", ".join(parts))
    return item_id


def set_item_active(conn, user, item_id: int, active: bool) -> None:
    """Off the list (its movements stay) or back on it."""
    _need_admin(user)
    with conn:
        row = conn.execute("SELECT name, active FROM lab_supply_items WHERE id=?", (item_id,)).fetchone()
        if row is None or bool(row["active"]) == bool(active):
            return
        if active and _name_taken(conn, row["name"], item_id):
            raise SupplyError(f"Stavka „{row['name']}” već postoji na spisku.")
        conn.execute("UPDATE lab_supply_items SET active=? WHERE id=?", (int(bool(active)), item_id))
        _log(conn, "zalihe: stavka " + ("vraćena na spisak" if active else "uklonjena sa spiska"), user, row["name"])


# ---------------------------------------------------------------- movements
def book(conn, user, item_id: int, kind: str, qty, note: str = "", lot: str = "", expires: str = "") -> int:
    """One movement, never changed afterwards. received / used / written_off: an amount above zero;
    correction: the amount counted now (zero allowed) – the difference to the book is stored. A receipt with a lot
    or a rok trajanja makes it the item's lot in use. Nothing refuses a use at zero: the quantity may go below
    zero and the list shows it."""
    _need_book(user)
    if kind not in KINDS:
        raise SupplyError("Nepoznata vrsta kretanja.")
    amount = parse_qty(qty, "Količina", allow_zero=kind == "correction")
    note_v = _note(note)
    lot_v = _text(lot, "lot", L.MAX_DETAIL) if kind == "received" else None
    exp_v = L.parse_date(expires or "") if kind == "received" else None
    with conn:
        it = conn.execute("SELECT * FROM lab_supply_items WHERE id=?", (item_id,)).fetchone()
        if it is None:
            raise SupplyError("Stavka više ne postoji.")
        counted = None
        if kind == "received":
            signed = amount
        elif kind == "correction":
            counted = amount
            signed = round(amount - quantity(conn, item_id), 6)
        else:
            signed = -amount
        mid = conn.execute("INSERT INTO lab_supply_moves (item_id, at, kind, qty, counted, user, name, note, lot, "
                           "expires) VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (item_id, _now(), kind, signed, counted, user.username if user else None,
                            user.display if user else None, note_v, lot_v, exp_v)).lastrowid
        if kind == "received" and (lot_v or exp_v) and (lot_v, exp_v) != (it["lot"], it["expires"]):
            conn.execute("UPDATE lab_supply_items SET lot=?, expires=? WHERE id=?", (lot_v, exp_v, item_id))
        unit = it["unit"]
        what = (f"prebrojano {fmt_qty(counted)} {unit} (razlika {'+' if signed > 0 else ''}{fmt_qty(signed)})"
                if kind == "correction" else f"{'+' if signed > 0 else ''}{fmt_qty(signed)} {unit}")
        _log(conn, "zalihe: " + KINDS[kind], user, f"{it['name']}: {what}")
    return mid


def moves(conn, item_id: int, limit: int | None = None) -> list[dict]:
    """The movements of an item, newest first."""
    sql = "SELECT * FROM lab_supply_moves WHERE item_id=? ORDER BY at DESC, id DESC"
    return [dict(r) for r in conn.execute(sql + (f" LIMIT {int(limit)}" if limit else ""), (item_id,))]


def move_text(m: dict) -> str:
    """The kind of a movement as the window shows it: „utrošeno (automatski: IHC pločica)”."""
    text = KINDS.get(m["kind"], m["kind"])
    if m.get("source") and m["source"] != "manual":
        text += f" ({AUTO_NAME}: {AUTO_SHORT.get(m['source'], m['source'])})"
    return text


# ---------------------------------------------------------------- automatic deduction
def _auto_items(conn, source: str) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM lab_supply_items WHERE active=1 AND auto=?", (source,))]


SYNC_MARK_KEY = "supplies_ihc_mark:"      # + item id: the newest finished IHC card booked for it (v0.156.0)
SYNC_MARGIN = timedelta(days=2)            # cards finished that much earlier are looked at again (PC clocks)


def sync_ihc(conn) -> int:
    """Books every antibody line of a finished IHC order (one slide each) for the items linked to „IHC pločica”,
    once, and only lines finished after both the switch and the item's link were on. Returns how many movements
    were added. Safe on several PCs at once: a line is booked once (unique ref)."""
    if not auto_on(conn):
        return 0
    targets = _auto_items(conn, "ihc_slide")
    if not targets:
        return 0
    since = _setting(conn, AUTO_SINCE_KEY, "") or ""
    added = 0
    names: dict[str, int] = {}
    with conn:
        for it in targets:
            start = max(since, it["auto_since"] or "")
            # v0.156.0 (C46): only the cards finished since the last booking looked at (less a margin for the
            # clocks of the PCs), not every finished IHC card since the switch went on; a line is still booked once
            mark_key = f"{SYNC_MARK_KEY}{it['id']}"
            mark = _setting(conn, mark_key, "") or ""
            if mark > start:
                try:
                    start = max(start, (datetime.fromisoformat(mark) - SYNC_MARGIN).isoformat(timespec="seconds"))
                except ValueError:
                    pass
            per = float(it["auto_per"] or 1)
            prefix = f"ihc:{it['id']}:"
            sql = ("SELECT o.id, a.n, o.case_number, o.done_at FROM lab_order_antibodies a "
                   "JOIN lab_orders o {} ON o.id = a.order_id "
                   "WHERE o.status IN ('done', 'impossible') AND substr(COALESCE(o.done_at, o.closed_at), 1, 10) >= ?"
                   " AND o.status='done' AND o.kind='antibodies' AND o.done_at >= ? AND NOT EXISTS "
                   "(SELECT 1 FROM lab_supply_moves m WHERE m.ref = ? || o.id || ':' || a.n)"
                   " ORDER BY o.done_at, o.id, a.n")
            args = (start[:10], start, prefix)
            try:                               # the board's index of finished cards by day (lab.SCHEMA_INDEXES)
                rows = conn.execute(sql.format("INDEXED BY idx_lab_orders_closed"), args).fetchall()
            except storage.OperationalErrors:
                rows = conn.execute(sql.format(""), args).fetchall()
            for r in rows:
                cur = conn.execute("INSERT OR IGNORE INTO lab_supply_moves (item_id, at, kind, qty, name, note, source, "
                                   "ref) VALUES (?,?,'used',?,?,?,'ihc_slide',?)",
                                   (it["id"], _now(), -per, AUTO_NAME, f"IHC {r['case_number']}",
                                    f"{prefix}{r['id']}:{r['n']}"))
                if cur.rowcount:
                    added += 1
                    names[it["name"]] = names.get(it["name"], 0) + 1
            last = rows[-1]["done_at"] if rows else ""
            if last and last > mark:
                conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (mark_key, last))
        if added:
            _log(conn, "zalihe: " + KINDS["used"], None,
                 "IHC pločice: " + ", ".join(f"{n} ×{k}" for n, k in names.items()))
    return added


def book_labels(conn, user, labels) -> int:
    """After labels went to a printer: the items linked to „nalepnica kasete” / „nalepnica pločice” are booked as
    used, one use per label. labels: labels.Label objects (kind CASSETTE or SLIDE). Returns how many movements."""
    from .labels import CASSETTE, SLIDE
    if not auto_on(conn) or not labels:
        return 0
    counts = {"cassette_label": sum(1 for x in labels if x.kind == CASSETTE),
              "slide_label": sum(1 for x in labels if x.kind == SLIDE)}
    cases = sorted({x.case_number for x in labels})
    note = ", ".join(cases[:5]) + (" …" if len(cases) > 5 else "")
    added = 0
    with conn:
        for source, count in counts.items():
            if not count:
                continue
            for it in _auto_items(conn, source):
                qty = round(count * float(it["auto_per"] or 1), 6)
                conn.execute("INSERT INTO lab_supply_moves (item_id, at, kind, qty, user, name, note, source) "
                             "VALUES (?,?,'used',?,?,?,?,?)",
                             (it["id"], _now(), -qty, user.username if user else None, AUTO_NAME,
                              f"{count} nalepnica: {note}", source))
                _log(conn, "zalihe: " + KINDS["used"], user,
                     f"{it['name']}: −{fmt_qty(qty)} {it['unit']} ({AUTO_SHORT[source]}, {count})")
                added += 1
    return added


# ---------------------------------------------------------------- warnings and the counter
def item_reasons(it: dict, today_: str | None = None, days: int = DEFAULT_EXPIRY_DAYS) -> list[str]:
    """Why an item is on the list „Ispod minimuma / ističe uskoro”: [] when it is not."""
    out = []
    if it["min_qty"] and it["qty"] < it["min_qty"]:
        out.append("ispod minimuma")
    if it.get("expires") and it["qty"] > 0:
        left = (date.fromisoformat(it["expires"]) - date.fromisoformat(_today(today_))).days
        if left < 0:
            out.append("rok istekao")
        elif left <= days:
            out.append("rok ističe danas" if left == 0 else f"rok ističe za {left} {'dan' if left % 10 == 1 and left % 100 != 11 else 'dana'}")
    return out


ANTIBODY_REASONS = {"expired": "rok istekao", "soon": f"rok ističe u narednih {L.EXPIRY_WARNING_DAYS} dana",
                    "low": "pri kraju", "out": "nije trenutno dostupno"}


def warnings(conn, today_: str | None = None, with_antibodies: bool = True) -> list[dict]:
    """The list „Ispod minimuma / ističe uskoro”: the items with their reasons, then the antibodies (read only,
    from the Imunolab's list – Lab.stock_alerts) as rows of the category „Antitela”."""
    days = expiry_days(conn)
    out = []
    for it in items(conn):
        reasons = item_reasons(it, today_, days)
        if reasons:
            out.append({**it, "reasons": reasons, "antibody": False})
    if with_antibodies:
        alerts = L.alerts_of(L.Lab(conn).antibodies(), today_)
        by_name: dict[str, list[str]] = {}
        for key in ("expired", "soon", "low", "out"):
            for name in alerts.get(key) or ():
                by_name.setdefault(name, []).append(ANTIBODY_REASONS[key])
        for name, reasons in sorted(by_name.items(), key=lambda kv: kv[0].casefold()):
            out.append({"id": None, "category": "Antitela", "name": name, "unit": "", "qty": None, "min_qty": None,
                        "reasons": reasons, "antibody": True})
    return out


def count(conn, today_: str | None = None) -> int:
    """The number on the board's „Zalihe” (the rows of the warnings list). Books the finished IHC slides first
    when the automatic deduction is on; a busy database only skips that step."""
    from . import storage
    try:
        sync_ihc(conn)
    except storage.Errors:
        pass
    return len(warnings(conn, today_))


# ---------------------------------------------------------------- order proposal and Excel
def order_proposal(conn) -> list[dict]:
    """Items below their minimum, with the quantity that is missing up to it (a negative book counts as zero)."""
    out = []
    for it in items(conn):
        if it["min_qty"] and it["qty"] < it["min_qty"]:
            out.append({**it, "missing": round(it["min_qty"] - max(it["qty"], 0.0), 6)})
    return out


STOCK_HEADER = ("Kategorija", "Naziv", "Jedinica", "Stanje", "Minimum", "Lot", "Rok trajanja", "Dobavljač",
                "Kataloški broj", "Mesto čuvanja", "Napomena")
ORDER_HEADER = ("Kategorija", "Naziv", "Jedinica", "Stanje", "Minimum", "Nedostaje", "Dobavljač", "Kataloški broj")


def _xlsx(path, title: str, header, rows, widths) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = title[:31]
    xlsx_out.append(ws, list(header))
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        xlsx_out.append(ws, list(r))
    for i, w in enumerate(widths):
        ws.column_dimensions[chr(ord("A") + i)].width = w
    ws.freeze_panes = "A2"
    xlsx_out.save(wb, path)


def stock_rows(conn, today_: str | None = None) -> list[tuple]:
    days = expiry_days(conn)
    return [(it["category"], it["name"], it["unit"], it["qty"], it["min_qty"] or None, it["lot"] or "",
             L.fmt_date(it["expires"]) if it["expires"] else "", it["supplier"] or "", it["catalog_no"] or "",
             it["place"] or "", ", ".join(item_reasons(it, today_, days)))
            for it in items(conn)]


def export_stock_xlsx(conn, path, today_: str | None = None) -> int:
    """The stock list (every active item); returns the number of rows."""
    rows = stock_rows(conn, today_)
    _xlsx(path, "Zalihe", STOCK_HEADER, rows, (26, 44, 10, 10, 10, 14, 13, 24, 16, 20, 26))
    return len(rows)


def export_order_xlsx(conn, path) -> int:
    """The order proposal: the items below their minimum with the missing quantity; returns the number of rows."""
    rows = [(it["category"], it["name"], it["unit"], it["qty"], it["min_qty"], it["missing"], it["supplier"] or "",
             it["catalog_no"] or "") for it in order_proposal(conn)]
    _xlsx(path, "Predlog narudžbine", ORDER_HEADER, rows, (26, 44, 10, 10, 10, 12, 24, 16))
    return len(rows)


def export_name(kind: str, today_: str | None = None) -> str:
    day = date.fromisoformat(_today(today_))
    return f"{'Zalihe' if kind == 'stock' else 'Predlog narudžbine'} {day:%d.%m.%Y}.xlsx"
