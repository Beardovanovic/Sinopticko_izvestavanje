"""Antibody usage in Imunolab, „Potrošnja antitela” (PR B, Bojan 29 Nov 2026) – like a pharmacy's stock book.

No Qt here, so it can be tested on its own.

- Every antibody line of an IHC order is one stained slide. The technician marks how much of the slide the tissue
  covers – 1/3, 2/3 or the whole slide (default) – in „Na bojenju…” and may change it later (set_areas).
- Imunolab sets per antibody the volume a whole slide takes (µl) and what share of it the 1/3 and the 2/3 marks
  take (their own percentages; 33 % and 67 % until they set them), so the amount per slide is theirs to define.
- Stock: the laboratory enters the amount it has (a count, „stanje”) and what it receives („prijem”), as rows of
  lab_stock_moves; amount left = the last count + what was received since − what was used since.
- A slide counts as used on the day it went into staining (staining_at), or else on the day the card was finished;
  lines of finished orders count, and ticked lines of a card still in work. At „Završeno i predato” the volume of
  each line is kept (used_ul, like klon and lot), so a later change of the settings does not rewrite history; a
  line without a volume (none set yet) takes the present setting until it gets one.
- „Potrošnja antitela”: per antibody the slides and volume of the last 1, 3, 6 and 12 months, each compared with
  the previous period of the same length; the amount left and the time until it runs out at the pace of the last
  3 months; suggestions (flags) when usage rose by more than 10 % or significantly (p < 0.05, one-sided exact
  conditional binomial test of two Poisson counts, the periods' days as exposure).
- Excel export of a chosen period (export_xlsx). Bojan sends the template to copy; until then a plain layout.
"""
from __future__ import annotations

import calendar
import json
import math
from datetime import date, datetime, timedelta

AREAS = {"1": "cela pločica", "2/3": "2/3 pločice", "1/3": "1/3 pločice"}     # the marks, whole slide first
AREA_SHORT = {"1": "cela", "2/3": "2/3", "1/3": "1/3"}
DEFAULT_AREA = "1"
DEFAULT_PCT = {"1/3": 100 / 3, "2/3": 200 / 3}       # the share of the whole slide's volume, until the lab sets it
WINDOWS = (1, 3, 6, 12)                               # months
PACE_DAYS = 90                                        # „dovoljno za”: at the pace of the last 3 months
RISE_PCT = 10.0                                       # a rise of more than this (percent) is flagged …
P_LIMIT = 0.05                                        # … and so is a significant one
MIN_EACH = 5          # a rise in percent counts only when both periods had at least 5 slides
MIN_TOTAL = 10        # the test counts only when the two periods together had at least 10 slides
MAX_UL = 1_000_000.0  # one entry of stock or volume (µl): a litre is more than any laboratory keeps
AREA_ACTION = "površina"            # lab_log: the marks of the lines of an order were changed
SETTINGS_ACTION = "količina antitela"
STOCK_ACTION = "zaliha antitela"
STOCK_KINDS = {"set": "stanje (prebrojano)", "add": "prijem"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS lab_stock_moves (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    antibody_id INTEGER NOT NULL,
    at          TEXT NOT NULL,                 -- when it was entered (local time, like lab_log)
    kind        TEXT NOT NULL,                 -- set: the amount there is now (a count) | add: received
    amount_ul   REAL NOT NULL,
    user        TEXT,
    name        TEXT,
    note        TEXT
);
CREATE INDEX IF NOT EXISTS idx_lab_stock_moves ON lab_stock_moves(antibody_id, at);
"""
COLUMNS = (
    ("lab_antibodies", "whole_ul", "REAL"),              # µl for a whole slide; NULL = not set
    ("lab_antibodies", "pct_third", "REAL"),             # % of whole_ul for the 1/3 mark; NULL = DEFAULT_PCT
    ("lab_antibodies", "pct_two_thirds", "REAL"),        # % for the 2/3 mark
    ("lab_order_antibodies", "area", "TEXT"),            # 1/3 | 2/3 | 1; NULL = the whole slide
    ("lab_order_antibodies", "used_ul", "REAL"),         # the volume kept at „Završeno i predato”
)


class UsageError(Exception):
    """A message for the user (Serbian)."""


def create(conn) -> None:
    """The table of stock moves and the new columns; safe to run at every start."""
    conn.executescript(SCHEMA)
    for table, column, kind in COLUMNS:
        if column not in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
    conn.commit()


# ---------------------------------------------------------------- small helpers
def _now() -> str:
    from . import lab
    return lab._now()


def fmt_num(x: float | None, decimals: int = 0) -> str:
    """Serbian number: 12.345 or 12,5; '' for None."""
    if x is None:
        return ""
    s = f"{x:,.{decimals}f}"
    return s.replace(",", " ").replace(".", ",").replace(" ", ".")


def fmt_ul(x: float | None) -> str:
    if x is None:
        return ""
    return fmt_num(x, 0 if abs(x) >= 100 or float(x).is_integer() else 1) + " µl"


def fmt_pct(x: float | None) -> str:
    if x is None:
        return ""
    return ("+" if x > 0 else "") + fmt_num(x, 0) + " %"


def fmt_p(p: float | None) -> str:
    if p is None:
        return ""
    if p < 0.001:
        return "p < 0,001"
    return "p = " + fmt_num(p, 3)


def parse_amount(text, what: str = "Količina", allow_zero: bool = True) -> float:
    """„250”, „1.250”, „12,5” → float µl."""
    t = str(text or "").strip().replace(" ", "").replace("µl", "").replace("ul", "")
    if not t:
        raise UsageError(f"{what}: upišite broj mikrolitara.")
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    elif t.count(".") == 1 and len(t.split(".")[1]) == 3:
        t = t.replace(".", "")                     # 1.250 = hiljadu dvesta pedeset
    try:
        v = float(t)
    except ValueError:
        raise UsageError(f"{what}: „{text}” nije broj.") from None
    if not math.isfinite(v) or v < 0 or (v == 0 and not allow_zero) or v > MAX_UL:
        raise UsageError(f"{what}: broj od {0 if allow_zero else 'više od 0'} do {fmt_num(MAX_UL)} µl.")
    return v


def months_back(day: date, months: int) -> date:
    """The same day `months` months earlier (31 March - 1 month = 28/29 February)."""
    y, m = divmod(day.year * 12 + day.month - 1 - months, 12)
    m += 1
    return date(y, m, min(day.day, calendar.monthrange(y, m)[1]))


def periods(months: int, today_: date | None = None) -> tuple[tuple[date, date], tuple[date, date]]:
    """(current, previous) as inclusive day ranges: the last `months` months up to today, and the equal period
    just before it."""
    today_ = today_ or date.today()
    cur_from = months_back(today_, months) + timedelta(days=1)
    prev_to = cur_from - timedelta(days=1)
    prev_from = months_back(prev_to, months) + timedelta(days=1)
    return (cur_from, today_), (prev_from, prev_to)


def _days(r: tuple[date, date]) -> int:
    return (r[1] - r[0]).days + 1


# ---------------------------------------------------------------- the statistics
def _log_binom_pmf(k: int, n: int, p: float) -> float:
    return (math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)
            + (k * math.log(p) if k else 0.0) + ((n - k) * math.log1p(-p) if n - k else 0.0))


def rise_p(current: int, previous: int, days_current: int = 1, days_previous: int = 1) -> float | None:
    """One-sided p value that the rate of the current period is higher than that of the previous one, for two
    counts (slides) over the periods' days: the exact conditional binomial test of two Poisson rates – given
    n = current + previous, under equal rates `current` ~ Binomial(n, d_cur / (d_cur + d_prev)), and
    p = P(X >= current). None when there is nothing to test (n = 0)."""
    n = current + previous
    if n <= 0 or current < 0 or previous < 0:
        return None
    p0 = days_current / (days_current + days_previous)
    if current == 0:
        return 1.0
    terms = [_log_binom_pmf(k, n, p0) for k in range(current, n + 1)]
    top = max(terms)
    return min(1.0, math.exp(top) * sum(math.exp(t - top) for t in terms))


def change_pct(current: float, previous: float, days_current: int = 1, days_previous: int = 1) -> float | None:
    """Change of the daily rate in percent; None when the previous period had none."""
    if previous <= 0:
        return None
    return ((current / days_current) / (previous / days_previous) - 1) * 100


# ---------------------------------------------------------------- settings of an antibody
def pct_of(antibody: dict, area: str | None) -> float:
    area = area or DEFAULT_AREA
    if area == "1/3":
        return antibody.get("pct_third") if antibody.get("pct_third") is not None else DEFAULT_PCT["1/3"]
    if area == "2/3":
        return antibody.get("pct_two_thirds") if antibody.get("pct_two_thirds") is not None else DEFAULT_PCT["2/3"]
    return 100.0


def per_slide(antibody: dict | None, area: str | None) -> float | None:
    """µl one slide with this mark takes; None when the whole slide's volume is not set."""
    if not antibody or antibody.get("whole_ul") is None:
        return None
    return antibody["whole_ul"] * pct_of(antibody, area) / 100


def set_volume(lab, antibody_id: int, user, whole, pct_third=None, pct_two_thirds=None) -> None:
    """The volume of a whole slide (µl; empty = not set) and the shares of the 1/3 and 2/3 marks (%, empty =
    the default)."""
    _need(user)
    whole = None if str(whole or "").strip() == "" else parse_amount(whole, "Cela pločica", allow_zero=False)

    def pct(v, what, default):
        if v is None or str(v).strip() == "":
            return None
        try:
            x = float(str(v).replace(",", ".").replace("%", "").strip())
        except ValueError:
            raise UsageError(f"{what}: „{v}” nije broj.") from None
        if not 1 <= x <= 100:
            raise UsageError(f"{what}: procenat od 1 do 100.")
        return None if abs(x - default) < 1e-9 else x
    third = pct(pct_third, "1/3 pločice", DEFAULT_PCT["1/3"])
    two = pct(pct_two_thirds, "2/3 pločice", DEFAULT_PCT["2/3"])
    if third is not None and two is not None and third > two:
        raise UsageError("1/3 pločice ne može da troši više nego 2/3 pločice.")
    with lab.conn:
        row = lab.conn.execute("SELECT name FROM lab_antibodies WHERE id=?", (antibody_id,)).fetchone()
        if row is None:
            raise UsageError("Antitelo više ne postoji.")
        lab.conn.execute("UPDATE lab_antibodies SET whole_ul=?, pct_third=?, pct_two_thirds=? WHERE id=?",
                         (whole, third, two, antibody_id))
        lab._log(None, SETTINGS_ACTION, user, json.dumps(
            {"antibody": row[0], "whole_ul": whole, "pct_third": third, "pct_two_thirds": two}, ensure_ascii=False))


def _need(user) -> None:
    from .lab import user_labs
    if user is not None and not (user.can("lab_usage") and "imuno" in user_labs(user)):
        raise UsageError("Potrošnju antitela vodi Imunolab (ili administrator).")


# ---------------------------------------------------------------- marks of the slides
def set_areas(lab, order_id: int, user, areas: dict) -> None:
    """areas {n: "1/3" | "2/3" | "1"}: how much of the slide of each antibody line the tissue covers – while the
    card is in work or after it was finished. A finished line gets its volume again at the present setting."""
    from .lab import LabConflict, LabError
    o = lab._mine(order_id, user)
    if o["kind"] != "antibodies":
        raise LabError("Površina pločice se označava samo za imunohistohemiju.")
    if o["status"] not in ("working", "done"):
        raise LabConflict(lab._changed(order_id))
    known = {a["n"]: a for a in o["antibodies"]}
    changes = {}
    for n, area in (areas or {}).items():
        n = int(n)
        if n not in known:
            raise LabError("Narudžbenica je u međuvremenu promenjena. Pogledajte je ponovo.")
        if area not in AREAS:
            raise LabError("Površina je 1/3, 2/3 ili cela pločica.")
        if (known[n].get("area") or DEFAULT_AREA) != area:
            changes[n] = area
    if not changes:
        return
    abs_ = {a["id"]: a for a in lab.antibodies(active_only=False)}
    with lab.conn:
        for n, area in changes.items():
            used = per_slide(abs_.get(known[n]["antibody_id"]), area) if o["status"] == "done" else None
            lab.conn.execute("UPDATE lab_order_antibodies SET area=?, used_ul=? WHERE order_id=? AND n=?",
                             (None if area == DEFAULT_AREA else area, used, order_id, n))
        lab._log(order_id, AREA_ACTION, user, ", ".join(f"{known[n]['name']}: {AREA_SHORT[a]}"
                                                        for n, a in sorted(changes.items())))


def freeze(conn, order_id: int) -> None:
    """At „Završeno i predato” (inside its transaction): each line keeps the volume of its slide."""
    rows = conn.execute("SELECT a.n, a.area, b.whole_ul, b.pct_third, b.pct_two_thirds FROM lab_order_antibodies a"
                        " LEFT JOIN lab_antibodies b ON b.id = a.antibody_id WHERE a.order_id=?", (order_id,))
    conn.executemany("UPDATE lab_order_antibodies SET used_ul=? WHERE order_id=? AND n=?",
                     [(per_slide(dict(r), r["area"]), order_id, r["n"]) for r in rows.fetchall()])


def area_of(line: dict) -> str:
    return line.get("area") or DEFAULT_AREA


# ---------------------------------------------------------------- stock
def add_stock(lab, antibody_id: int, user, kind: str, amount, note: str = "") -> None:
    """kind set: the amount there is now (counted); add: received. Both are kept with who and when."""
    _need(user)
    if kind not in STOCK_KINDS:
        raise UsageError("Izaberite: stanje ili prijem.")
    amount = parse_amount(amount, "Količina", allow_zero=(kind == "set"))
    note = " ".join(str(note or "").split())[:200]
    with lab.conn:
        row = lab.conn.execute("SELECT name FROM lab_antibodies WHERE id=?", (antibody_id,)).fetchone()
        if row is None:
            raise UsageError("Antitelo više ne postoji.")
        lab.conn.execute("INSERT INTO lab_stock_moves (antibody_id, at, kind, amount_ul, user, name, note)"
                         " VALUES (?,?,?,?,?,?,?)", (antibody_id, _now(), kind, amount,
                                                     user.username if user else None, user.display if user else None,
                                                     note or None))
        lab._log(None, STOCK_ACTION, user, f"{row[0]}: {STOCK_KINDS[kind]} {fmt_ul(amount)}"
                                           + (f" ({note})" if note else ""))


def stock_moves(conn, antibody_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM lab_stock_moves WHERE antibody_id=? ORDER BY at, id",
                                          (antibody_id,))]


# ---------------------------------------------------------------- what was used
def lines(conn, date_from: str | None = None, date_to: str | None = None) -> list[dict]:
    """Every used slide: {order_id, n, antibody_id, name, area, case_number, block, at (when used), day, ul}.
    ul: the kept volume, else the present setting (None when no volume is set). date_from / date_to: days,
    inclusive."""
    abs_ = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM lab_antibodies")}
    out = []
    for r in conn.execute(
            "SELECT a.order_id, a.n, a.antibody_id, a.name, a.area, a.used_ul, a.staining_at, o.done_at, o.status,"
            " o.case_number, o.block FROM lab_order_antibodies a JOIN lab_orders o ON o.id = a.order_id"
            " WHERE o.kind = 'antibodies' AND (o.status = 'done' OR (o.status = 'working'"
            " AND a.staining_at IS NOT NULL)) ORDER BY COALESCE(a.staining_at, o.done_at), a.order_id, a.n"):
        at = r["staining_at"] or r["done_at"]
        if not at:
            continue
        day = at[:10]
        if (date_from and day < date_from) or (date_to and day > date_to):
            continue
        d = dict(r)
        d["at"], d["day"] = at, day
        d["ul"] = r["used_ul"] if r["used_ul"] is not None else per_slide(abs_.get(r["antibody_id"]), r["area"])
        out.append(d)
    return out


def left(conn, antibody: dict, used: list[dict] | None = None) -> float | None:
    """Amount left (µl): the last count + received since − used since; None when no stock was ever entered.
    Slides without a volume are left out (their volume is unknown)."""
    moves = stock_moves(conn, antibody["id"])
    if not moves:
        return None
    base = max((i for i, m in enumerate(moves) if m["kind"] == "set"), default=0)
    since = moves[base]["at"]
    amount = sum(m["amount_ul"] for m in moves[base:])
    used = used if used is not None else lines(conn)
    amount -= sum(u["ul"] or 0 for u in used if u["antibody_id"] == antibody["id"] and u["at"] >= since)
    return amount


def _sum(rows, a, b):
    rs = [r for r in rows if a.isoformat() <= r["day"] <= b.isoformat()]
    vol = sum(r["ul"] for r in rs if r["ul"] is not None)
    return len(rs), vol, all(r["ul"] is not None for r in rs)


def overview(conn, months: int, today_: date | None = None, antibodies: list[dict] | None = None) -> list[dict]:
    """Per antibody (those on the list, and any other that was used): the slides and volume of the last `months`
    months and of the period before, the change, the p value, whether it is flagged, the amount left and how long
    it lasts at the pace of the last 3 months."""
    today_ = today_ or date.today()
    cur, prev = periods(months, today_)
    pace = (today_ - timedelta(days=PACE_DAYS - 1), today_)
    every = lines(conn)                               # for the amount left (since the last count)
    start = min(prev[0], pace[0]).isoformat()
    used = [u for u in every if start <= u["day"] <= today_.isoformat()]
    if antibodies is None:
        antibodies = [dict(r) for r in conn.execute("SELECT * FROM lab_antibodies")]
    seen = {a["id"] for a in antibodies}
    by_id: dict = {}
    for u in used:
        by_id.setdefault(u["antibody_id"], []).append(u)
    out = []
    from .lab import natural_key
    for a in sorted(antibodies, key=lambda a: natural_key(a["name"])):
        rows = by_id.get(a["id"], [])
        if not a.get("active", 1) and not rows:
            continue
        s_cur, v_cur, k_cur = _sum(rows, *cur)
        s_prev, v_prev, k_prev = _sum(rows, *prev)
        s_pace, v_pace, _ = _sum(rows, *pace)
        dc, dp = _days(cur), _days(prev)
        by_volume = a.get("whole_ul") is not None and k_cur and k_prev and (v_cur or v_prev)
        pct = change_pct(v_cur, v_prev, dc, dp) if by_volume else change_pct(s_cur, s_prev, dc, dp)
        p = rise_p(s_cur, s_prev, dc, dp)
        rest = left(conn, a, every)
        rate = v_pace / PACE_DAYS if v_pace else 0.0
        flags = []
        if pct is not None and pct > RISE_PCT and s_cur >= MIN_EACH and s_prev >= MIN_EACH:
            flags.append("rise")
        if p is not None and p < P_LIMIT and s_cur + s_prev >= MIN_TOTAL and s_cur > s_prev * dc / dp:
            flags.append("significant")
        out.append({"id": a["id"], "name": a["name"], "whole_ul": a.get("whole_ul"), "months": months,
                    "current": cur, "previous": prev, "slides": s_cur, "ul": v_cur if a.get("whole_ul") is not None
                    or v_cur else None, "prev_slides": s_prev, "prev_ul": v_prev if a.get("whole_ul") is not None
                    or v_prev else None, "change": pct, "by_volume": bool(by_volume), "p": p, "flags": flags,
                    "left": rest, "days_left": (rest / rate if rate and rest is not None and rest > 0 else
                                                0.0 if rest is not None and rest <= 0 else None)})
    return out


def period_word(months: int, previous: bool = False) -> str:
    """The period after „u”: u poslednjem mesecu / u poslednja 3 meseca / u poslednjih 6 meseci (and prethodn…)."""
    stem = "prethodn" if previous else "poslednj"
    if months == 1:
        return f"{stem}{'om' if previous else 'em'} mesecu"
    return f"{stem}{'a' if months in (2, 3, 4) else 'ih'} {months} {'meseca' if months in (2, 3, 4) else 'meseci'}"


def _slides_word(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "pločica"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return "pločice"
    return "pločica"


def sentence(row: dict) -> str:
    """The suggestion in plain Serbian: „Ki-67: u poslednja 3 meseca 46 pločica (2.300 µl), u prethodna 3 meseca
    31 pločica (1.550 µl) – više za 48 % (p = 0,012, statistički značajno).”"""
    m = row["months"]

    def amount(s, v):
        return f"{s} {_slides_word(s)}" + (f" ({fmt_ul(v)})" if v else "")
    rise = (f"više za {fmt_num(row['change'], 0)} %" if row["change"] is not None
            else "ranije nije korišćeno")
    test = fmt_p(row["p"]) + (", statistički značajno" if "significant" in row["flags"] else
                              ", nije statistički značajno")
    return (f"{row['name']}: u {period_word(m)} {amount(row['slides'], row['ul'])}, u {period_word(m, True)} "
            f"{amount(row['prev_slides'], row['prev_ul'])} – {rise} ({test}).")


def suggestions(conn, today_: date | None = None) -> list[dict]:
    """Every flagged antibody of the 1, 3, 6 and 12 month comparison: [{name, months, text, flags, …}]."""
    antibodies = [dict(r) for r in conn.execute("SELECT * FROM lab_antibodies")]
    out = []
    for m in WINDOWS:
        for row in overview(conn, m, today_, antibodies):
            if row["flags"]:
                out.append({**row, "text": sentence(row)})
    return out


def days_text(days: float | None) -> str:
    if days is None:
        return ""
    if days <= 0:
        return "potrošeno"
    if days > 365:
        return "više od godinu dana"
    if days < 1:
        return "manje od dana"
    n = int(days)
    return f"oko {n} {'dan' if n % 10 == 1 and n % 100 != 11 else 'dana'}"


# ---------------------------------------------------------------- Excel
def export_name(date_from: str, date_to: str) -> str:
    """„export za period 01.11.2026-30.11.2026.xlsx”."""
    def d(iso):
        return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}"
    return f"export za period {d(date_from)}-{d(date_to)}.xlsx"


def export_rows(conn, date_from: str, date_to: str) -> dict:
    """What the export holds: {"summary": (header, rows), "lines": (header, rows)}."""
    used = lines(conn, date_from, date_to)
    every = lines(conn)
    antibodies = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM lab_antibodies")}
    from .lab import natural_key
    names = sorted({u["antibody_id"] for u in used} | {i for i, a in antibodies.items() if a["active"]},
                   key=lambda i: natural_key((antibodies.get(i) or {"name": ""})["name"]))
    summary = []
    for i in names:
        a = antibodies.get(i)
        rs = [u for u in used if u["antibody_id"] == i]
        counts = {k: sum(1 for u in rs if area_of(u) == k) for k in AREAS}
        vol = sum(u["ul"] for u in rs if u["ul"] is not None)
        rest = left(conn, a, every) if a else None
        known = (a or {}).get("whole_ul") is not None
        summary.append([a["name"] if a else (rs[0]["name"] if rs else "?"), a.get("whole_ul") if a else None,
                        len(rs), counts["1"], counts["2/3"], counts["1/3"],
                        round(vol, 1) if known or vol else None, round(rest, 1) if rest is not None else None])
    sheet1 = (["Antitelo", "µl za celu pločicu", "Pločica", "Cela pločica", "2/3 pločice", "1/3 pločice",
               "Utrošeno (µl)", "Zaliha sada (µl)"], summary)
    sheet2 = (["Datum", "PH broj", "Kalup", "Antitelo", "Površina", "µl"],
              [[datetime.fromisoformat(u["at"]), u["case_number"], u["block"] or "", u["name"],
                AREAS[area_of(u)], round(u["ul"], 1) if u["ul"] is not None else None] for u in used])
    return {"summary": sheet1, "lines": sheet2}


def export_xlsx(conn, path, date_from: str, date_to: str) -> None:
    """The export of a period. PLAIN LAYOUT until Bojan's filled template arrives: then this one function copies
    its style and options, nothing else changes."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    data = export_rows(conn, date_from, date_to)
    wb = Workbook()
    ws = wb.active
    ws.title = "Potrošnja"
    ws.append([f"Potrošnja antitela {date_from[8:10]}.{date_from[5:7]}.{date_from[:4]}. – "
               f"{date_to[8:10]}.{date_to[5:7]}.{date_to[:4]}."])
    ws["A1"].font = Font(bold=True)
    header, rows = data["summary"]
    ws.append(header)
    for c in ws[2]:
        c.font = Font(bold=True)
    for r in rows:
        ws.append(r)
    ws2 = wb.create_sheet("Pločice")
    header, rows = data["lines"]
    ws2.append(header)
    for c in ws2[1]:
        c.font = Font(bold=True)
    for r in rows:
        ws2.append(r)
        ws2.cell(ws2.max_row, 1).number_format = "DD.MM.YYYY HH:MM"
    for sheet in (ws, ws2):
        for col in sheet.columns:
            width = max(len(str(c.value or "")) for c in col[1:] or col)
            sheet.column_dimensions[col[0].column_letter].width = min(40, max(10, width + 2))
    wb.save(str(path))
