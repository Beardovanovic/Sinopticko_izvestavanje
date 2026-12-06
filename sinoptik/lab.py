"""Laboratory orders (v0.34): additional processing of material that a pathologist orders from the
immunohistochemistry lab (Imunolab) and the histology lab (Histolab), and the laboratory's own register.

No Qt here, so it can be tested on its own. The tables live in the same (encrypted) database file as the
reports, but they are self-contained: every order carries its own copy of the patient ID, PH number,
pathologist and organ, so the register reads without the cases table and stays complete when a case is
deleted. Ordered antibodies are rows (lab_order_antibodies), so the list can grow from 100 to 300 and more
without any change; the register shows them as columns at the end.

Every analysis belongs to exactly one laboratory, and so does every order: only the laboratory an order is
addressed to sees its card. An order is one analysis on one case. Its life: (proposed by a resident →) ordered → working → done.
Every change of state is a conditional UPDATE (… WHERE status = the state the user saw), so two technicians
pressing „Preuzmi” at the same moment cannot both take the card; who did what and when is kept in lab_log.

Orders from a paper Uputnica (v0.60.1): a doctor who orders by hand on the paper form leaves the order to the
laboratory, and its technician enters it on the board („Nova narudžbenica sa uputnice…”, permission lab_paper).
Such an order is an ordinary order from then on; the technician who entered it is ordered_by, the doctor named on
the paper is the pathologist on the card, and a lab_log row (PAPER_ACTION) keeps the fact with who entered it.

Send-outs (v0.38): material that goes to a laboratory outside the hospital is the analysis „Spoljna laboratorija”
(kind sendout) that both laboratories have. Its card takes the same three columns with its own two steps:
„Poslato” (ordered → working, with the day it left and where to) and „Rezultat stigao” (working → done, with the
day and the result in short). There is no predicted time for it.
"""
from __future__ import annotations

import calendar
import csv
import json
import re
import sqlite3
from html import escape as _esc
from datetime import date, datetime, timedelta
from pathlib import Path

from . import hitno as H
from .storage import IntegrityErrors

LABS = {"imuno": "Imunolab", "histo": "Histolab", "cyto": "Citologija"}     # cyto: the cytology bench (cyto_bench.py)
LAB_CHOICES = {"imuno": "Imunolab", "histo": "Histolab", "both": "Imunolab i Histolab", "cyto": "Citologija"}
BOTH = ("imuno", "histo")     # a technician's "both" (and the board's scope "both"): Imunolab and Histolab
ALL = "all"                   # the board's scope of the administrator: every laboratory
# what the doctor enters with the analysis
KINDS = {"plain": "kalup", "antibodies": "kalup i antitela", "levels": "kalup i broj nivoa",
         "reserve": "broj slučaja (rezerva)", "sendout": "kalup, šta se šalje, odredište i traženu analizu"}
STATUS = {"proposed": "predlog – čeka patologa", "ordered": "naručeno", "working": "u radu",
          "done": "završeno i predato", "impossible": "nije moguće", "cancelled": "otkazano",
          "rejected": "predlog odbijen"}
OPEN = ("proposed", "ordered", "working")
_OPEN_SQL = "status IN ('proposed', 'ordered', 'working')"
HITNO_REFUSED = "Oznaku „Hitno” stavlja i skida samo patolog ili administrator."
MAX_NAME = 60                 # a longer text is a sentence, not the name of an antibody
MAX_ANTIBODIES = 100          # in one order; the list of antibodies itself has no limit
MAX_LEVELS = 50
# v0.38, reagents: the state the laboratory sets for an antibody. „pri kraju” can still be ordered.
STOCK = {"ok": "dostupno", "low": "pri kraju", "out": "nije trenutno dostupno"}
EXPIRY_WARNING_DAYS = 30      # a lot that expires within this many days is marked in the laboratory
MAX_DETAIL = 60               # klon, proizvođač, lot
DETAILS = {"clone": "klon", "maker": "proizvođač", "lot": "lot", "expires": "rok trajanja"}
# v0.38, send-outs: the analysis every laboratory has for material that goes to a laboratory outside the hospital
SENDOUT = "Spoljna laboratorija"
MATERIAL = {"blocks": "kalup(i)", "slides": "pločice", "both": "kalup(i) i pločice"}       # what is sent
SENDOUT_LISTS = {"dest": "odredište", "request": "tražena analiza"}     # the two lists each laboratory keeps
SENDOUT_STATUS = {"working": "poslato – čeka se rezultat", "done": "rezultat stigao"}
SEED_REQUESTS = ("EGFR", "KRAS", "HER2 FISH", "Konsultacija")
MAX_SENDOUT_TEXT = 120        # an institution with its department; the analysis that is asked for
MAX_RESULT = 1000             # the result in short – the outside laboratory's own report is not kept here

# (laboratory, name, kind) – the analyses of the specification of 25 Nov 2026. „Kalup(i) na uvid” and
# „Prekalupljivanje” exist once for each laboratory: they are two items in the doctor's menu, and the card is seen
# only by the laboratory it was sent to. "n nivoa" and "nnnn/yy" in a name are replaced by what the doctor
# entered (analysis_text).
SEED_SERVICES = (
    ("imuno", "Imunohistohemija", "antibodies"),
    ("imuno", "Kalup(i) na uvid", "plain"),
    ("imuno", "Prekalupljivanje", "plain"),
    ("histo", "Kalup(i) na uvid", "plain"),
    ("histo", "Prekalupljivanje", "plain"),
    ("histo", "Dodatno sečenje – nastaviti niz", "plain"),
    ("histo", "Dodatno sečenje – n nivoa (dubine na po 50 µm)", "levels"),
    ("histo", "Doneti rezervu nnnn/yy na uvid", "reserve"),
    ("histo", "Doneti rezervu nnnn/yy i spremiti kasetice", "reserve"),
)

# The board's finished column of one day (Lab.board) reads only that day's cards, not every finished card. The
# expression and the condition are the board's own, word for word, so that SQLite takes this index for them.
SCHEMA_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_lab_orders_closed ON lab_orders(substr(COALESCE(done_at, closed_at), 1, 10))
    WHERE status IN ('done', 'impossible');
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS lab_services (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    lab        TEXT NOT NULL,                      -- imuno | histo: the laboratory that does it and gets its cards
    name       TEXT NOT NULL COLLATE NOCASE,
    kind       TEXT NOT NULL DEFAULT 'plain',      -- plain | antibodies | levels | reserve
    active     INTEGER NOT NULL DEFAULT 1,         -- 0 = no longer offered to the doctors
    sort       INTEGER NOT NULL DEFAULT 0,
    UNIQUE (lab, name)
);
CREATE TABLE IF NOT EXISTS lab_antibodies (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    available  INTEGER NOT NULL DEFAULT 1,         -- 0 = nije trenutno dostupno (reagents used up)
    active     INTEGER NOT NULL DEFAULT 1,         -- 0 = taken off the list (kept for the old orders)
    low        INTEGER NOT NULL DEFAULT 0,         -- 1 = pri kraju: can be ordered, the doctor sees the mark (v8)
    clone      TEXT,                               -- klon (v8)
    maker      TEXT,                               -- proizvođač (v8)
    lot        TEXT,                               -- the lot in use: one per antibody, a new one replaces it (v8)
    expires    TEXT                                -- rok trajanja of that lot, YYYY-MM-DD; NULL = never expires (v8)
);
CREATE TABLE IF NOT EXISTS lab_orders (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id          INTEGER,              -- the case it was ordered from; the copies below do not depend on it
    patient_id       TEXT,
    case_number      TEXT NOT NULL,        -- PH number
    pathologist      TEXT,                 -- name on top of the card
    pathologist_user TEXT,
    organ            TEXT,
    block            TEXT,                 -- kalup(i)
    service_id       INTEGER,
    service          TEXT NOT NULL,        -- the name when it was ordered
    kind             TEXT NOT NULL,
    levels           INTEGER,
    reserve          TEXT,                 -- nnnn/yy
    lab              TEXT NOT NULL,        -- imuno | histo: the laboratory the order is addressed to
    status           TEXT NOT NULL,        -- proposed | ordered | working | done | impossible | cancelled | rejected
    proposed_by      TEXT, proposed_name TEXT, proposed_at TEXT,
    ordered_by       TEXT, ordered_name  TEXT, ordered_at  TEXT,
    printed_at       TEXT,                 -- when the paper order went to that laboratory's printer; NULL = electronic only
    taken_by         TEXT, taken_name    TEXT, taken_at    TEXT,
    eta_kind         TEXT,                 -- round (IHC: tura + date) | time (danas / sutra + time)
    eta_round        TEXT, eta_date TEXT, eta_time TEXT,
    done_by          TEXT, done_name     TEXT, done_at     TEXT,     -- finished and handed over
    closed_by        TEXT, closed_name   TEXT, closed_at   TEXT,     -- impossible | cancelled | rejected
    reason           TEXT,
    rev              INTEGER NOT NULL DEFAULT 1,
    dest             TEXT,                 -- send-out (v8): where the material goes
    material         TEXT,                 -- send-out: blocks | slides | both
    request          TEXT,                 -- send-out: the analysis that is asked for
    sent_on          TEXT,                 -- send-out: the day the material left (YYYY-MM-DD); who: taken_*
    result_on        TEXT,                 -- send-out: the day the result arrived; who wrote it down: done_*
    result           TEXT,                 -- send-out: the result in short
    corrected_name   TEXT,                 -- send-out: who corrected the result last …
    corrected_at     TEXT,                 --           … and when
    result_before    TEXT,                 -- send-out: [[day, result], …] as it read before each correction
    hitno            INTEGER NOT NULL DEFAULT 0,   -- schema 21: urgent (hitno.py), on top of every list
    num              TEXT                  -- schema 22: the number of a range case (11124/26) the block is from;
                                           --            NULL = a case of one number
);
CREATE INDEX IF NOT EXISTS idx_lab_orders_status ON lab_orders(status, lab);
CREATE INDEX IF NOT EXISTS idx_lab_orders_case ON lab_orders(case_id);
CREATE INDEX IF NOT EXISTS idx_lab_orders_number ON lab_orders(case_number);
CREATE TABLE IF NOT EXISTS lab_order_antibodies (
    order_id    INTEGER NOT NULL,
    n           INTEGER NOT NULL,          -- 1, 2, … as numbered in the doctor's window
    antibody_id INTEGER,
    name        TEXT NOT NULL,
    clone       TEXT,                      -- klon and lot of the antibody as they stood when the card was
    lot         TEXT,                      -- finished („Završeno i predato”): which lot stained this case (v8)
    PRIMARY KEY (order_id, n)
);
CREATE TABLE IF NOT EXISTS lab_log (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER,                      -- NULL: a change of the lists of analyses or antibodies
    at       TEXT NOT NULL,
    action   TEXT NOT NULL,
    user     TEXT,
    name     TEXT,
    detail   TEXT
);
CREATE INDEX IF NOT EXISTS idx_lab_log_order ON lab_log(order_id);
CREATE TABLE IF NOT EXISTS lab_sendout_lists (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    lab  TEXT NOT NULL,                    -- imuno | histo: the laboratory that keeps the list
    kind TEXT NOT NULL,                    -- dest (where material is sent) | request (what is asked for)
    name TEXT NOT NULL COLLATE NOCASE,
    UNIQUE (lab, kind, name)
);
CREATE TABLE IF NOT EXISTS lab_devices (       -- v0.47 (schema 10): „Aparati” – stainers and other devices
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    name    TEXT NOT NULL,                     -- unique among the active devices (checked in Python: č š ž)
    kind    TEXT NOT NULL DEFAULT 'stainer',   -- stainer | other
    model   TEXT,                              -- model / serijski broj
    note    TEXT,                              -- napomena
    active  INTEGER NOT NULL DEFAULT 1         -- 0 = off the list; a device ever used on an order is never deleted
);
"""

# Columns that a database made by v0.34 (schema 7) does not have yet: (table, column, type).
V8_COLUMNS = (
    ("lab_antibodies", "low", "INTEGER NOT NULL DEFAULT 0"),
    ("lab_antibodies", "clone", "TEXT"),
    ("lab_antibodies", "maker", "TEXT"),
    ("lab_antibodies", "lot", "TEXT"),
    ("lab_antibodies", "expires", "TEXT"),
    ("lab_order_antibodies", "clone", "TEXT"),
    ("lab_order_antibodies", "lot", "TEXT"),
    ("lab_orders", "dest", "TEXT"),
    ("lab_orders", "material", "TEXT"),
    ("lab_orders", "request", "TEXT"),
    ("lab_orders", "sent_on", "TEXT"),
    ("lab_orders", "result_on", "TEXT"),
    ("lab_orders", "result", "TEXT"),
    ("lab_orders", "corrected_name", "TEXT"),
    ("lab_orders", "corrected_at", "TEXT"),
    ("lab_orders", "result_before", "TEXT"),
)
# v0.47 (schema 10): the stainer an IHC order was done on. stainer_id while the card is in work; at „Završeno i
# predato” the device's name is copied to stainer (like klon and lot), so the register keeps it whatever happens
# to the device later. On an antibody line the same two columns are an override of the order's stainer (NULL =
# the order's).
V10_COLUMNS = (
    ("lab_orders", "stainer_id", "INTEGER"),
    ("lab_orders", "stainer", "TEXT"),
    ("lab_order_antibodies", "stainer_id", "INTEGER"),
    ("lab_order_antibodies", "stainer", "TEXT"),
)
# v0.49 (schema 12): „na bojenju” – the technician ticks each antibody line of an IHC order in „U radu” when it
# goes into staining; the doctor's report shows that line as „U procesu IHC bojenja”. Never needed to finish.
V12_COLUMNS = (
    ("lab_order_antibodies", "staining_by", "TEXT"),
    ("lab_order_antibodies", "staining_name", "TEXT"),
    ("lab_order_antibodies", "staining_at", "TEXT"),
)
V22_COLUMNS = (("lab_orders", "num", "TEXT"),)     # a range case: the number of its range the order is for
NUM_ACTION = "broj iz raspona"     # the lab_log row of a moved or cleared number; detail: old → new
STAINING_ACTION = "na bojenju"   # the lab_log row of a change of the ticks; detail: what was ticked / unticked
DEVICE_KINDS = {"stainer": "Stainer", "other": "Drugo"}      # v0.49: „Stainer” (was „Bojer”)
MAX_DEVICE_TEXT = 120         # naziv, model / serijski broj
MAX_DEVICE_NOTE = 500
STAINER_ACTION = "stainer"    # the lab_log row of a change of the stainer of an order (until v0.48 "bojer")


class LabError(Exception):
    """A message for the user (Serbian)."""


class LabConflict(LabError):
    """Someone else changed the order since the window showed it."""


# ---------------------------------------------------------------- small helpers
def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def today() -> str:
    """The day as the register sees it (YYYY-MM-DD) – expiry dates are compared with it."""
    return _now()[:10]


_DATE_ISO = re.compile(r"^(\d{4})-(\d{1,2})(?:-(\d{1,2}))?(?:[ T]\d.*)?$")          # 2027-03-31, 2027-03, Excel's date cell
_DATE_DMY = re.compile(r"^(\d{1,2})\s*[./-]\s*(\d{1,2})\s*[./-]\s*(\d{4}|\d{2})\.?(?:[ T]\d.*)?$")   # 31.03.2027. · 31/3/27
_DATE_MY = re.compile(r"^(\d{1,2})\s*[./-]\s*(\d{4})\.?$")                        # 03/2027 – as printed on a vial
_DATE_YM = re.compile(r"^(\d{4})\s*[./]\s*(\d{1,2})\.?$")                         # 2027/03


def parse_date(text) -> str | None:
    """A date as people, reagent boxes and Excel write it → YYYY-MM-DD; empty → None. Day.month.year is the
    order that is tried first („03/04/2027” is the 3rd of April); a month without a day is its last day, as an
    expiry date printed „03/2027” means. LabError when the text is not a date."""
    t = " ".join(str(text or "").split())
    if not t:
        return None

    def make(y: int, m: int, d: int | None = None) -> str:
        if not 2000 <= y <= 2100:
            raise ValueError(y)
        return date(y, m, calendar.monthrange(y, m)[1] if d is None else d).isoformat()
    try:
        if m := _DATE_ISO.match(t):
            return make(int(m[1]), int(m[2]), int(m[3]) if m[3] else None)
        if m := _DATE_DMY.match(t):
            d, mo, y = int(m[1]), int(m[2]), int(m[3])
            y += 2000 if y < 100 else 0
            try:
                return make(y, mo, d)
            except ValueError:
                return make(y, d, mo)               # 03/31/2027, the way some boxes are printed
        if m := _DATE_MY.match(t):
            return make(int(m[2]), int(m[1]))
        if m := _DATE_YM.match(t):
            return make(int(m[1]), int(m[2]))
    except ValueError:
        pass
    raise LabError(f"Datum „{t}” nije prepoznat. Upišite ga kao dan.mesec.godina, npr. 31.03.2027.")


def fmt_date(iso: str | None) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}." if iso and len(iso) >= 10 else ""


def days_left(antibody, today_: str | None = None) -> int | None:
    """Days until the lot of this antibody expires: 0 = today is its last day, negative = expired; None = no
    expiry date."""
    try:
        return (date.fromisoformat(antibody.get("expires") or "") - date.fromisoformat(today_ or today())).days
    except ValueError:
        return None


def stored_stock(antibody) -> str:
    """What the laboratory set for an antibody: ok (dostupno) · low (pri kraju) · out (nije trenutno dostupno)."""
    if not antibody.get("available", 1):
        return "out"
    return "low" if antibody.get("low") else "ok"


def stock_state(antibody, today_: str | None = None) -> str:
    """What the doctor's menu does with an antibody: ok · low (pri kraju – can still be ordered) · out (nije
    trenutno dostupno) · expired (the date of its lot has passed). „out” cannot be ordered; „expired” can (v0.46),
    with a notice at sending and a mark that goes with the order to the laboratory."""
    state = stored_stock(antibody)
    left = days_left(antibody, today_)
    return "expired" if state != "out" and left is not None and left < 0 else state


def cannot_order(antibody, today_: str | None = None) -> str | None:
    """Why an antibody cannot be ordered now – the message for the doctor; None when it can."""
    state = stock_state(antibody, today_)
    if state == "out":
        return f"Antitelo „{antibody['name']}” trenutno nije dostupno."
    return None


EXPIRED_ACTION = "istekao rok"   # the lab_log row of an order sent with expired reagents: detail [[name, expires], …]


def expired_of(antibodies, today_: str | None = None) -> list[list[str]]:
    """[[name, expires], …] of the antibodies whose lot has expired by that day – in the order given."""
    day = today_ or today()
    return [[a["name"], a.get("expires") or ""] for a in antibodies if stock_state(a, day) == "expired"]


def expired_list(expired) -> str:
    """„CD30 (31.10.2026.), ER (01.11.2026.)”."""
    return ", ".join(f"{name} ({fmt_date(expires)})" if expires else name for name, expires in expired or ())


def expired_line(order) -> str:
    """The mark an order carries when it was sent with an expired antibody: „Istekao rok: CD30 (31.10.2026.)”;
    empty otherwise."""
    return f"Istekao rok: {expired_list(order.get('expired'))}" if order.get("expired") else ""


def expired_notice(expired) -> str:
    """The text of the notice at sending (one per order)."""
    return (f"Reagensu je istekao rok trajanja: {expired_list(expired)}. Narudžbenica se može poslati, "
            "laboratorija će videti oznaku.")


PAPER_ACTION = "sa uputnice"     # the lab_log row of an order entered by the laboratory from a paper Uputnica (v0.60.1);
                                 # detail: {"doctor": the name on the paper, "doctor_user": username or null}


def paper_line(order) -> str:
    """„Sa uputnice (dr Petar Petrović) · upisala laboratorija: Mara Marković, 29.11.2026. 21:05”; empty for an
    order a doctor sent from Sinoptik."""
    p = order.get("paper")
    if not p:
        return ""
    doctor = p.get("doctor") or order.get("pathologist") or ""
    return ("Sa uputnice" + (f" ({doctor})" if doctor else "")
            + f" · upisala laboratorija: {p.get('by') or '?'}" + (f", {fmt_dt(p['at'])}" if p.get("at") else ""))


def stock_text(antibody, today_: str | None = None) -> str:
    """The state as the laboratory's list writes it."""
    if not antibody.get("active", 1):
        return "uklonjeno sa spiska"
    state = stock_state(antibody, today_)
    return "istekao rok" if state == "expired" else STOCK[state]


def expiry_text(antibody, today_: str | None = None) -> str:
    """The expiry date as the laboratory's list writes it: „31.03.2027. (još 12 dana)”."""
    left = days_left(antibody, today_)
    if left is None:
        return ""
    note = ("istekao" if left < 0 else "ističe danas" if left == 0 else
            f"još {left} {_days_word(left)}" if left <= EXPIRY_WARNING_DAYS else "")
    return fmt_date(antibody["expires"]) + (f" ({note})" if note else "")


def _days_word(n: int) -> str:
    return "dan" if n % 10 == 1 and n % 100 != 11 else "dana"


def _count_word(n: int, one: str, few: str, many: str) -> str:
    """1 istekao · 2 istekla · 5 isteklo · 21 istekao."""
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else many


def alerts_of(antibodies, today_: str | None = None) -> dict:
    """What the Imunolab should look at, as lists of names of the antibodies on the list: expired (the date of
    the lot has passed) · soon (expires within EXPIRY_WARNING_DAYS) · low (pri kraju) · out (nije trenutno
    dostupno). An antibody the laboratory has already set to „nije trenutno dostupno” is only under „out”: the
    doctors cannot order it either way, so the date of its lot is no news – and setting an expired antibody to
    „nije trenutno dostupno” is how the laboratory says that it has seen it."""
    day = today_ or today()
    out: dict[str, list[str]] = {"expired": [], "soon": [], "low": [], "out": []}
    for a in antibodies:
        if not a.get("active", 1):
            continue
        state = stored_stock(a)
        left = days_left(a, day)
        if state != "out" and left is not None and left <= EXPIRY_WARNING_DAYS:
            out["expired" if left < 0 else "soon"].append(a["name"])
        if state != "ok":
            out[state].append(a["name"])
    return out


def alerts_text(alerts: dict) -> str:
    """One line for the board of the Imunolab: „Reagensi: 1 istekao, 3 ističu u narednih 30 dana”; empty when
    nothing needs attention. alerts: Lab.stock_alerts()."""
    gone, soon = len(alerts.get("expired") or ()), len(alerts.get("soon") or ())
    parts = []
    if gone:
        parts.append(f"{gone} {_count_word(gone, 'istekao', 'istekla', 'isteklo')}")
    if soon:
        parts.append(f"{soon} {_count_word(soon, 'ističe', 'ističu', 'ističe')} u narednih {EXPIRY_WARNING_DAYS} dana")
    return "Reagensi: " + ", ".join(parts) if parts else ""


def _detail(value, what: str) -> str | None:
    """Klon, proizvođač or lot as typed: spaces tidied, empty → None."""
    v = " ".join(str(value or "").split())
    if len(v) > MAX_DETAIL:
        raise LabError(f"{what.capitalize()} može da ima najviše {MAX_DETAIL} znakova.")
    return v or None


def _line(value, what: str, most: int = MAX_SENDOUT_TEXT) -> str:
    """A short text typed in one line (a destination, a requested analysis): spaces tidied."""
    v = " ".join(str(value or "").split())
    if len(v) > most:
        raise LabError(f"{what} može da ima najviše {most} znakova.")
    return v


def _result_text(text) -> str:
    """The result of a send-out as typed: line breaks stay, spaces are tidied."""
    lines = [" ".join(ln.split()) for ln in str(text or "").replace("\r", "").split("\n")]
    v = re.sub(r"\n{3,}", "\n\n", "\n".join(lines).strip())
    if not v:
        raise LabError("Upišite rezultat koji je stigao.")
    if len(v) > MAX_RESULT:
        raise LabError(f"Rezultat može da ima najviše {MAX_RESULT} znakova (upisano je {len(v)}). Upišite ga ukratko.")
    return v


def stainer_text(order) -> str:
    """The stainer of an IHC order in one line: „Bond III-1”, with the antibody lines done on another one
    after it – „Bond III-1; CD20, CD3: Benchmark”. Empty when nothing is written down."""
    main = order.get("stainer_name") or ""
    other: dict[str, list[str]] = {}
    for a in order.get("antibodies") or []:
        name = a.get("stainer_name") or ""
        if name and name != main:
            other.setdefault(name, []).append(a["name"])
    parts = [main] if main else []
    parts += [f"{', '.join(names)}: {device}" for device, names in other.items()]
    return "; ".join(parts)


def staining_text(order) -> str:
    """„Na bojenju: 2/5” for an IHC card in work; "" for anything else."""
    abs_ = order.get("antibodies") or []
    if order.get("kind") != "antibodies" or order.get("status") != "working" or not abs_:
        return ""
    return f"Na bojenju: {sum(1 for a in abs_ if a.get('staining_at'))}/{len(abs_)}"


def antibody_stainer(order, antibody) -> str:
    """The stainer one antibody line of the order was done on: its own, else the order's."""
    return antibody.get("stainer_name") or order.get("stainer_name") or ""


def status_text(order) -> str:
    """The state in a word or two, for lists and for the register. A send-out is „poslato” while its result is
    awaited and „rezultat stigao” when it is in."""
    s = order["status"]
    if order.get("kind") == "sendout" and s in SENDOUT_STATUS:
        return SENDOUT_STATUS[s]
    return STATUS.get(s, s)


def sendout_text(order) -> str:
    """What goes where, in a few words: „šalje se: kalup(i) i pločice · odredište: Institut X” – the destination
    only when it is known. For the lines in which the doctor sees a send-out."""
    material = MATERIAL.get(order.get("material") or "")
    return " · ".join(p for p in (f"šalje se: {material}" if material else "",
                                  f"odredište: {order['dest']}" if order.get("dest") else "") if p)


def sendout_report_line(order) -> str:
    """A finished send-out as it is offered for the report: „EGFR – Institut X (kalup A3), rezultat od
    26.11.2026.: …”. A result of several lines goes under that line, indented as a long answer is in the
    report. The pathologist changes it as he likes before it goes into the report."""
    block = (order.get("block") or "?") + (f", {order['num']}" if order.get("num") else "")   # a range: its number
    material = {"slides": f"pločice kalupa {block}", "both": f"kalup i pločice {block}"}.get(
        order.get("material") or "", f"kalup {block}")
    head = (order.get("request") or SENDOUT) + (f" – {order['dest']}" if order.get("dest") else "")
    result = order.get("result") or ""
    if "\n" in result:                               # an empty line stays empty: the report keeps no stray spaces
        result = "".join(f"\n    {ln}" if ln else "\n" for ln in result.split("\n"))
    else:
        result = " " + result
    return f"{head} ({material}), rezultat od {fmt_date(order.get('result_on'))}:{result}".rstrip()


def corrected_text(order, lead: str = "") -> str:
    """„ispravljeno 26.11.2026. (Mara Marković)” for a send-out whose result was corrected; "" for any other."""
    if not order.get("corrected_at"):
        return ""
    return f"{lead}ispravljeno {fmt_date(order['corrected_at'])} ({order.get('corrected_name') or '?'})"


def earlier_results(order) -> list[tuple[str, str]]:
    """What the result of a send-out read before each of its corrections, oldest first: (day, text)."""
    try:
        rows = json.loads(order.get("result_before") or "[]")
    except (TypeError, ValueError):
        return []
    if not isinstance(rows, list):
        return []
    return [(str(r[0] or ""), str(r[1] or "")) for r in rows if isinstance(r, (list, tuple)) and len(r) == 2]


def earlier_report_lines(order) -> list[str]:
    """The lines that were offered for the report before the result of this send-out was corrected – what a
    report may still hold. The line that is offered now is not among them."""
    now, out = sendout_report_line(order), []
    for day, text in earlier_results(order):
        line = sendout_report_line({**order, "result_on": day, "result": text})
        if line != now and line not in out:
            out.append(line)
    return out


def natural_key(name: str):
    """CD3 before CD10 before CD20; case does not matter."""
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", name.casefold())]


def user_labs(user) -> tuple[str, ...]:
    """Laboratories whose board the user works on: a technician his own (or Imunolab and Histolab), the
    administrator every one."""
    if user is None:
        return tuple(LABS)
    if not user.can("lab_work"):
        return ()
    lab = getattr(user, "lab", "") or ""
    if user.role == "admin":
        return tuple(LABS)
    if lab == "both":
        return BOTH
    return (lab,) if lab in LABS else ()


def service_label(service) -> str:
    """An analysis in the doctor's menu, with the laboratory the order goes to: „Histolab · Kalup(i) na uvid”."""
    return f"{LABS.get(service['lab'], service['lab'])} · {service['name']}"


def fmt_dt(iso: str | None, year: bool = True) -> str:
    if not iso or len(iso) < 16:
        return ""
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4] + '.' if year else ''} {iso[11:16]}"


def _levels_word(n: int) -> str:
    return "nivo" if n % 10 == 1 and n % 100 != 11 else "nivoa"


def analysis_text(order, antibodies: bool = True) -> str:
    """The analysis as written on the card: the name with what the doctor entered."""
    name = order["service"]
    kind = order["kind"]
    if kind == "levels":
        n = order.get("levels") or 0
        text = f"{n} {_levels_word(n)}"
        name = name.replace("n nivoa", text) if "n nivoa" in name else f"{name}: {text}"
    elif kind == "reserve":
        r = order.get("reserve") or ""
        name = name.replace("nnnn/yy", r) if "nnnn/yy" in name else f"{name}: {r}"
    elif kind == "antibodies" and antibodies:
        abs_ = order.get("antibodies") or []
        if abs_:
            name += ": " + ", ".join(f"{a['n']}. {a['name']}" for a in abs_)
    elif kind in ("sendout", "external", "cytology") and order.get("request"):   # external: Konsultacija, …
        name += f": {order['request']}"
    return name


def eta_text(order, today: str | None = None, relative: bool = True) -> str:
    """Predicted end as the technician entered it: „tura 2, 26.11.2026.” or „danas u 14:30”. relative=False
    (the register) always writes the date."""
    kind = order.get("eta_kind")
    if not kind:
        return ""
    d = order.get("eta_date") or ""
    day = f"{d[8:10]}.{d[5:7]}.{d[:4]}." if len(d) >= 10 else ""
    if kind == "round":
        return ", ".join(p for p in (f"tura {order.get('eta_round')}" if order.get("eta_round") else "", day) if p)
    word = day
    if relative:
        today = today or date.today().isoformat()
        try:
            tomorrow = (date.fromisoformat(today) + timedelta(days=1)).isoformat()
        except ValueError:
            tomorrow = ""
        word = "danas" if d == today else "sutra" if d == tomorrow else day
    return f"{word} u {order.get('eta_time')}" if order.get("eta_time") else word


def state_text(order, today: str | None = None) -> str:
    """One line for the doctor: the state, who and when, the predicted end or the reason."""
    s = order["status"]
    if s == "proposed":
        return f"predlog ({order.get('proposed_name') or order.get('proposed_by') or '?'}) – čeka potvrdu patologa"
    if s == "ordered":
        return (f"naručeno {fmt_dt(order.get('ordered_at'), year=False)}"
                + (", odštampano u laboratoriji" if order.get("printed_at") else ""))
    if s == "working" and order.get("kind") == "sendout":
        return (f"poslato {fmt_date(order.get('sent_on'))}" + (f" – {order['dest']}" if order.get("dest") else "")
                + f" ({order.get('taken_name') or '?'}) · čeka se rezultat")
    if s == "done" and order.get("kind") == "sendout":
        return (f"rezultat stigao {fmt_date(order.get('result_on'))} ({order.get('done_name') or '?'})"
                + corrected_text(order, " · "))
    if s == "working":
        eta = eta_text(order, today)
        return (f"u radu ({order.get('taken_name') or '?'}, "
                f"od {fmt_dt(order.get('taken_at'), year=False)})"
                + (f" · predviđeno: {eta}" if eta else " · predviđeno vreme nije upisano"))
    if s == "done":
        return f"završeno i predato {fmt_dt(order.get('done_at'), year=False)} ({order.get('done_name') or '?'})"
    who = f"{order.get('closed_name') or '?'}, {fmt_dt(order.get('closed_at'), year=False)}"
    if s == "impossible":
        return f"nije moguće: {order.get('reason') or ''} ({who})"
    if s == "rejected":
        return "predlog odbijen" + (f": {order['reason']}" if order.get("reason") else "") + f" ({who})"
    return f"otkazano ({who})"


def range_numbers(case_number: str) -> list[str]:
    """The numbers of a range case (11123-11125/26 → 11123/26, 11124/26, 11125/26); [] for one number."""
    from . import casenum
    nums = casenum.case_numbers(case_number or "")
    return nums if len(nums) > 1 else []


def check_num(case_number: str, num: str | None) -> str | None:
    """The number of a range case an order is for (schema 22): one of the range's numbers, required for a range
    (Bojan: blocks, labels and orders belong to one number); None for a case of one number."""
    from . import casenum
    numbers = range_numbers(case_number)
    if not numbers:
        return None
    got = casenum.case_numbers((num or "").strip())
    if len(got) != 1:
        raise LabError(f"Slučaj {case_number} ima više brojeva: izaberite broj iz raspona kome kalup pripada.")
    if got[0] not in numbers:
        raise LabError(f"Broj {got[0]} nije u rasponu {case_number}.")
    return got[0]


def moved_num(num: str | None, old_case: str, new_case: str) -> str | None:
    """The number of an order after its case number was corrected: kept while it is in the new range, else the
    number at the same place of the new range (110-114 → 210-214 turns 112 into 212), else None."""
    if not num:
        return None
    new = range_numbers(new_case)
    if num in new:
        return num
    old = range_numbers(old_case)
    if num in old and old.index(num) < len(new):
        return new[old.index(num)]
    return None


def place_text(order, esc=lambda t: t, sep: str = " · ") -> str:
    """Where an order's material is: „11124/26 · kalup A1”, „kalup A1”, „11124/26” or "" (escaped with esc)."""
    parts = []
    if order.get("num"):
        parts.append(esc(order["num"]))
    if order.get("block"):
        parts.append(f"kalup {esc(order['block'])}")
    return sep.join(parts)


def _nums(case_number: str, parts, nums) -> list[str | None]:
    """check_num for every block of a sending (nums: one per part); the error names the block."""
    out = []
    for i, (block, _p) in enumerate(parts):
        try:
            out.append(check_num(case_number, nums[i] if i < len(nums) else ""))
        except LabError as e:
            name = " ".join((block or "").split())
            raise LabError(f"Kalup {name}: {e}" if name and len(parts) > 1 else str(e)) from None
    return out


def block_cell(order) -> str:
    """The Kalup cell of the registers: „11124/26 A1” for a range case, else the block."""
    return " ".join(t for t in (order["num"] or "", order["block"] or "") if t)


def order_html(order) -> str:
    """The paper order for the laboratory's printer: what the yellow card shows, with lines for the technician
    to write on. Plain HTML that QTextDocument prints."""
    e = _esc
    rows = [("PH broj", f"<span style='font-size:20pt'><b>{e(order['case_number'])}</b></span>"),
            ("ID pacijenta", f"<b>{e(order.get('patient_id') or 'nije upisan')}</b>"),
            ("Organ", e(order.get("organ") or "–")),
            ("Patolog", f"<b>{e(order.get('pathologist') or '–')}</b>")]
    if order.get("num"):                           # schema 22: the number of the range the block is from
        rows.append(("Broj", f"<span style='font-size:16pt'><b>{e(order['num'])}</b></span>"))
    if order.get("block"):
        rows.append(("Kalup", f"<span style='font-size:14pt'><b>{e(order['block'])}</b></span>"))
    rows.append(("Analiza", f"<b>{e(analysis_text(order, antibodies=False))}</b>"))
    sendout = order.get("kind") == "sendout"
    if order.get("external"):                      # Spoljašnji materijal: who sent it, what came
        from . import external
        x = order["external"]
        rows.append(("Ustanova", f"<b>{e(x.get('sender') or '')}</b>"))
        rows.append(("Primljeno", e(", ".join(p for p in (external.received_text(x), external.marks_text(x)) if p))))
    if sendout:
        rows.append(("Šalje se", f"<b>{e(MATERIAL.get(order.get('material') or '', '–'))}</b>"))
        rows.append(("Odredište", f"<b>{e(order['dest'])}</b>" if order.get("dest") else
                     "upisuje laboratorija pri slanju"))
    abs_ = order.get("antibodies") or []
    if abs_:
        per_row = 3                 # long names („Citokeratin AE1/AE3”) stay in one line; 100 fit on the page
        cells = [f"<td width='33%'>{a['n']}.&nbsp;{e(a['name'])}</td>" for a in abs_]
        lines = "".join("<tr>" + "".join(cells[i:i + per_row]) + "</tr>" for i in range(0, len(cells), per_row))
        rows.append((f"Antitela ({len(abs_)})", f"<table width='100%' cellspacing='0' cellpadding='2'>{lines}</table>"))
    if order.get("expired"):
        rows.append(("Istekao rok", f"<b>{e(expired_list(order['expired']))}</b>"))
    who = e(order.get("ordered_name") or "")
    if order.get("proposed_name"):
        who += f" (predložio: {e(order['proposed_name'])})"
    if order.get("paper"):                          # v0.60.1: the doctor ordered on paper, the laboratory entered it
        rows.append(("Uputnica", f"<b>{e(paper_line(order))}</b>"))
    rows.append(("Naručeno", f"{fmt_dt(order.get('ordered_at'))}{' · ' + who if who else ''}"))
    body = "".join(f"<tr><td width='24%' valign='top'>{k}:</td><td valign='top'>{v}</td></tr>" for k, v in rows)
    blank = "_" * 26
    foot = ((f"Poslao: {blank}", f"Datum: {blank}", f"Rezultat stigao: {blank}", f"Upisao: {blank}") if sendout else
            (f"Preuzeo: {blank}", f"Vreme: {blank}", f"Završio i predao: {blank}", f"Vreme: {blank}"))
    urgent = (f"<p align='center' style='margin:0'><span style='font-size:22pt'><b>{H.BADGE}</b></span></p>"
              if order.get(H.COLUMN) else "")    # schema 21: printed black, the first thing on the paper
    return (f"<html><body style='font-family: Segoe UI, Arial, sans-serif; font-size:11pt'>{urgent}"
            f"<table width='100%'><tr><td><span style='font-size:13pt'><b>Narudžbenica za dodatnu obradu "
            f"materijala</b></span></td><td align='right'><span style='font-size:13pt'><b>"
            f"{e(LABS.get(order.get('lab'), order.get('lab') or ''))}</b></span></td></tr></table><hr>"
            f"<table width='100%' cellspacing='0' cellpadding='4'>{body}</table><hr>"
            f"<table width='100%' cellpadding='6'><tr><td>{foot[0]}</td><td>{foot[1]}</td></tr>"
            f"<tr><td>{foot[2]}</td><td>{foot[3]}</td></tr></table>"
            f"<p style='font-size:8pt; color:#555'>BRPIS · narudžbenica br. {order.get('id', '')}</p>"   # paper
            f"</body></html>")


def may_cancel(user, order) -> bool:
    """„Otkaži”: whoever ordered or proposed it, the pathologist of the order or the administrator – while the
    laboratory has not taken the card."""
    if order["status"] not in ("proposed", "ordered"):
        return False
    if user is None or user.role == "admin":
        return True
    if order.get("paper") and order["status"] == "ordered" and user.can("lab_paper") \
            and user.username == order.get("ordered_by"):
        return True                                 # v0.60.1: the technician took the paper order wrongly
    if order["status"] == "proposed":
        return user.username == order.get("proposed_by") or user.can("lab_order")
    return user.can("lab_order") and user.username in (order.get("ordered_by"), order.get("pathologist_user"))


class Lab:
    """The laboratory's register inside the case database (CaseDB.lab)."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._done_ids: tuple | None = None         # board(): (key, ids) of the last search by a whole PH number

    # ---------------------------------------------------------------- set-up
    def create_indexes(self) -> None:
        """Indexes added without a schema bump: made at every start, a no-op once they exist."""
        self.conn.executescript(SCHEMA_INDEXES)

    def create_tables(self, seed: bool = False) -> None:
        """Makes the tables of a new database and brings the tables of an older one (schema 7) up to date."""
        self.conn.executescript(SCHEMA)
        from . import ihc_store                     # v0.49: the results the pathologist writes per antibody line
        ihc_store.create(self.conn)
        from . import ab_usage                      # antibody usage: slide marks, volumes, stock moves
        ab_usage.create(self.conn)
        for table, column, kind in V8_COLUMNS + V10_COLUMNS + V12_COLUMNS + V22_COLUMNS:
            if column not in {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
        self.conn.commit()
        self.create_indexes()
        if not seed:
            return
        if not self.conn.execute("SELECT 1 FROM lab_services LIMIT 1").fetchone():
            self.conn.executemany(
                "INSERT INTO lab_services (lab, name, kind, sort) VALUES (?,?,?,?)",
                [(lab, name, kind, n * 10) for n, (lab, name, kind) in enumerate(SEED_SERVICES, 1)])
        # v8: every laboratory gets „Spoljna laboratorija” (last in its part of the doctor's menu) and a short
        # list of what is usually asked for. A database of v0.34 gets them at its upgrade, once. The cytology bench
        # (cyto_bench.py) receives samples and sends nothing out; its analyses are the ones it adds itself.
        for lab in BOTH:
            row = self.conn.execute("SELECT id, kind FROM lab_services WHERE lab=? AND name=?",
                                    (lab, SENDOUT)).fetchone()
            if row is None:
                top = self.conn.execute("SELECT COALESCE(MAX(sort), 0) FROM lab_services").fetchone()[0]
                self.conn.execute("INSERT INTO lab_services (lab, name, kind, sort) VALUES (?,?,'sendout',?)",
                                  (lab, SENDOUT, top + 10))
            elif row["kind"] != "sendout":          # the laboratory had made such an item itself: it is this one
                self.conn.execute("UPDATE lab_services SET kind='sendout' WHERE id=?", (row["id"],))
            else:
                continue                            # it has the analysis already, and its list is its own
            self.conn.executemany("INSERT OR IGNORE INTO lab_sendout_lists (lab, kind, name) VALUES (?, 'request', ?)",
                                  [(lab, name) for name in SEED_REQUESTS])
        self.conn.commit()

    def _log(self, order_id, action: str, user, detail: str | None = None) -> None:
        self.conn.execute("INSERT INTO lab_log (order_id, at, action, user, name, detail) VALUES (?,?,?,?,?,?)",
                          (order_id, _now(), action, user.username if user else None,
                           user.display if user else None, detail))

    def stamp(self) -> int:
        """Changes whenever anything in the register changes – the windows reload only then."""
        return self.conn.execute("SELECT COALESCE(MAX(id), 0) FROM lab_log").fetchone()[0]

    def history(self, order_id: int) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM lab_log WHERE order_id=? ORDER BY id", (order_id,))]

    @staticmethod
    def _need(user, action: str) -> None:
        if user is not None and not user.can(action):
            raise LabError("Ovo nije dozvoljeno za vaš nivo naloga.")

    # ---------------------------------------------------------------- analyses the laboratories offer
    def services(self, lab: str | None = None, active_only: bool = True) -> list[dict]:
        """lab: imuno | histo | cyto → what that laboratory does; None or both → everything (Imunolab first)."""
        where, args = [], []
        if active_only:
            where.append("active=1")
        if lab in LABS:
            where.append("lab=?")
            args.append(lab)
        rows = self.conn.execute("SELECT * FROM lab_services" + (" WHERE " + " AND ".join(where) if where else "")
                                 + " ORDER BY CASE lab WHEN 'imuno' THEN 0 WHEN 'histo' THEN 1 ELSE 2 END, sort, id", args)
        return [dict(r) for r in rows]

    def service(self, service_id: int) -> dict | None:
        r = self.conn.execute("SELECT * FROM lab_services WHERE id=?", (service_id,)).fetchone()
        return dict(r) if r else None

    def add_service(self, name: str, kind: str = "plain", lab: str = "", user=None) -> int:
        """A laboratory adds an analysis it offers; the doctors see it in their menu at once."""
        self._need(user, "lab_catalog")
        name = " ".join(name.split())
        if not name:
            raise LabError("Upišite naziv analize.")
        if kind not in ("plain", "levels", "reserve"):       # the antibody list belongs to Imunohistohemija only
            raise LabError("Nepoznata vrsta analize.")
        if lab not in LABS:
            raise LabError("Izaberite laboratoriju koja radi analizu.")
        if lab not in user_labs(user):
            raise LabError("Analizu dodajete samo za svoju laboratoriju.")
        same = next((r for r in self.conn.execute("SELECT name, active FROM lab_services WHERE lab=?", (lab,))
                     if r["name"].casefold() == name.casefold()), None)     # NOCASE knows only A–Z, not č š ž
        if same:
            raise LabError(f"{LABS[lab]} već ima analizu „{same['name']}”." if same["active"] else
                           f"{LABS[lab]} već ima analizu „{same['name']}”, uklonjenu iz ponude. Vratite je dugmetom "
                           "„Vrati u ponudu”.")
        with self.conn:
            top = self.conn.execute("SELECT COALESCE(MAX(sort), 0) FROM lab_services").fetchone()[0]
            cur = self.conn.execute("INSERT INTO lab_services (lab, name, kind, sort) VALUES (?,?,?,?)",
                                    (lab, name, kind, top + 10))
            self._log(None, "analiza dodata", user, f"{LABS[lab]}: {name}")
        return cur.lastrowid

    def set_service_active(self, service_id: int, active: bool, user=None) -> None:
        self._need(user, "lab_catalog")
        s = self.service(service_id)
        if s is None:
            raise LabError("Analiza više ne postoji.")
        if s["lab"] not in user_labs(user):
            raise LabError("Ovu analizu radi druga laboratorija.")
        with self.conn:
            self.conn.execute("UPDATE lab_services SET active=? WHERE id=?", (int(active), service_id))
            self._log(None, "analiza vraćena u ponudu" if active else "analiza uklonjena iz ponude", user,
                      f"{LABS[s['lab']]}: {s['name']}")

    # ---------------------------------------------------------------- send-outs: the two lists of a laboratory
    def sendout_items(self, lab: str | None = None, kind: str | None = None) -> list[dict]:
        """Where a laboratory usually sends material (kind dest) and what is usually asked for (kind request):
        what the doctor's two menus offer. He may type something else – that stays on his order only."""
        where, args = [], []
        if lab in LABS:
            where.append("lab=?")
            args.append(lab)
        if kind in SENDOUT_LISTS:
            where.append("kind=?")
            args.append(kind)
        rows = [dict(r) for r in self.conn.execute(
            "SELECT * FROM lab_sendout_lists" + (" WHERE " + " AND ".join(where) if where else ""), args)]
        return sorted(rows, key=lambda r: (r["lab"] != "imuno", r["kind"], natural_key(r["name"])))

    def add_sendout_item(self, lab: str, kind: str, name: str, user=None) -> int:
        self._need(user, "lab_catalog")
        if lab not in LABS or kind not in SENDOUT_LISTS:
            raise LabError("Nepoznat spisak.")
        if lab not in user_labs(user):
            raise LabError("Ovaj spisak vodi druga laboratorija.")
        name = _line(name, SENDOUT_LISTS[kind].capitalize())
        if not name:
            raise LabError("Upišite odredište." if kind == "dest" else "Upišite traženu analizu.")
        same = next((r["name"] for r in self.conn.execute(
            "SELECT name FROM lab_sendout_lists WHERE lab=? AND kind=?", (lab, kind))
            if r["name"].casefold() == name.casefold()), None)          # NOCASE knows only A–Z, not č š ž
        if same:
            raise LabError(f"„{same}” je već na spisku.")
        with self.conn:
            cur = self.conn.execute("INSERT INTO lab_sendout_lists (lab, kind, name) VALUES (?,?,?)", (lab, kind, name))
            self._log(None, "odredište dodato" if kind == "dest" else "tražena analiza dodata", user,
                      f"{LABS[lab]}: {name}")
        return cur.lastrowid

    def remove_sendout_item(self, item_id: int, user=None) -> None:
        """Off the list. Orders keep what was written on them."""
        self._need(user, "lab_catalog")
        r = self.conn.execute("SELECT * FROM lab_sendout_lists WHERE id=?", (item_id,)).fetchone()
        if r is None:
            return                                  # a colleague removed it a moment ago
        if r["lab"] not in user_labs(user):
            raise LabError("Ovaj spisak vodi druga laboratorija.")
        with self.conn:
            self.conn.execute("DELETE FROM lab_sendout_lists WHERE id=?", (item_id,))
            self._log(None, "odredište uklonjeno" if r["kind"] == "dest" else "tražena analiza uklonjena", user,
                      f"{LABS[r['lab']]}: {r['name']}")

    # ---------------------------------------------------------------- devices („Aparati”, v0.47)
    def devices(self, kind: str | None = None, active_only: bool = True) -> list[dict]:
        """The devices of the laboratories; kind stainer → the stainers an IHC order can be done on."""
        where, args = [], []
        if active_only:
            where.append("active=1")
        if kind in DEVICE_KINDS:
            where.append("kind=?")
            args.append(kind)
        rows = [dict(r) for r in self.conn.execute(
            "SELECT * FROM lab_devices" + (" WHERE " + " AND ".join(where) if where else ""), args)]
        for r in rows:
            r["used"] = self._device_used(r["id"])
        return sorted(rows, key=lambda d: (not d["active"], d["kind"] != "stainer", natural_key(d["name"])))

    def device(self, device_id) -> dict | None:
        r = self.conn.execute("SELECT * FROM lab_devices WHERE id=?", (device_id,)).fetchone()
        return dict(r) if r else None

    def _device_used(self, device_id: int) -> bool:
        return bool(self.conn.execute(
            "SELECT 1 FROM lab_orders WHERE stainer_id=? UNION ALL SELECT 1 FROM lab_order_antibodies"
            " WHERE stainer_id=? LIMIT 1", (device_id, device_id)).fetchone())

    def _device_fields(self, name, kind, model, note) -> tuple:
        name = _line(name, "Naziv aparata", MAX_DEVICE_TEXT)
        if not name:
            raise LabError("Upišite naziv aparata.")
        if kind not in DEVICE_KINDS:
            raise LabError("Izaberite vrstu aparata.")
        model = _line(model, "Model / serijski broj", MAX_DEVICE_TEXT) or None
        note = " ".join(str(note or "").split())
        if len(note) > MAX_DEVICE_NOTE:
            raise LabError(f"Napomena je duža od {MAX_DEVICE_NOTE} znakova.")
        return name, kind, model, note or None

    def _same_active(self, name: str, but: int | None = None) -> str | None:
        """The name of an active device that has this name (letter case aside), other than `but`."""
        return next((r["name"] for r in self.conn.execute("SELECT id, name FROM lab_devices WHERE active=1")
                     if r["id"] != but and r["name"].casefold() == name.casefold()), None)

    def add_device(self, name: str, kind: str = "stainer", model: str = "", note: str = "", user=None) -> int:
        """A technician (or the administrator) puts a stainer or another device on the list."""
        self._need(user, "lab_catalog")
        name, kind, model, note = self._device_fields(name, kind, model, note)
        same = self._same_active(name)
        if same:
            raise LabError(f"Aparat „{same}” je već na spisku.")
        with self.conn:
            cur = self.conn.execute("INSERT INTO lab_devices (name, kind, model, note) VALUES (?,?,?,?)",
                                    (name, kind, model, note))
            self._log(None, "aparat dodat", user, f"{DEVICE_KINDS[kind]}: {name}")
        return cur.lastrowid

    def edit_device(self, device_id: int, name: str, kind: str = "stainer", model: str = "", note: str = "",
                    user=None) -> None:
        """Naziv, vrsta, model / serijski broj and napomena. Finished orders keep the name the device had when
        they were finished; a device used on an order stays a stainer, so that those orders keep it."""
        self._need(user, "lab_catalog")
        d = self.device(device_id)
        if d is None:
            raise LabError("Aparat više ne postoji.")
        name, kind, model, note = self._device_fields(name, kind, model, note)
        if d["active"]:
            same = self._same_active(name, but=device_id)
            if same:
                raise LabError(f"Aparat „{same}” je već na spisku.")
        if kind != d["kind"] and d["kind"] == "stainer" and self._device_used(device_id):
            raise LabError("Na ovom stainer aparatu su rađene narudžbenice, pa ostaje stainer.")
        with self.conn:
            self.conn.execute("UPDATE lab_devices SET name=?, kind=?, model=?, note=? WHERE id=?",
                              (name, kind, model, note, device_id))
            self._log(None, "aparat izmenjen", user,
                      f"{DEVICE_KINDS[kind]}: {name}" + (f" (ranije „{d['name']}”)" if name != d["name"] else ""))

    def set_device_active(self, device_id: int, active: bool, user=None) -> None:
        """Off the list (deactivated) or back on it. A device off the list is no longer offered on the cards;
        the orders done on it keep it."""
        self._need(user, "lab_catalog")
        d = self.device(device_id)
        if d is None:
            raise LabError("Aparat više ne postoji.")
        if active and not d["active"]:
            same = self._same_active(d["name"])
            if same:
                raise LabError(f"Na spisku je već aparat „{same}”. Preimenujte jedan od njih.")
        with self.conn:
            cur = self.conn.execute("UPDATE lab_devices SET active=? WHERE id=? AND active!=?",
                                    (int(active), device_id, int(active)))
            if cur.rowcount:
                self._log(None, "aparat vraćen na spisak" if active else "aparat uklonjen sa spiska", user,
                          f"{DEVICE_KINDS.get(d['kind'], d['kind'])}: {d['name']}")

    def remove_device(self, device_id: int, user=None) -> str:
        """„Ukloni sa spiska”: a device that was never used on an order is deleted; one that was used is only
        deactivated, so that the orders done on it stay readable. Returns "deleted" or "deactivated"."""
        self._need(user, "lab_catalog")
        d = self.device(device_id)
        if d is None:
            return "deleted"                        # a colleague removed it a moment ago
        if self._device_used(device_id):
            self.set_device_active(device_id, False, user)
            return "deactivated"
        with self.conn:
            self.conn.execute("DELETE FROM lab_devices WHERE id=?", (device_id,))
            self._log(None, "aparat obrisan", user, f"{DEVICE_KINDS.get(d['kind'], d['kind'])}: {d['name']}")
        return "deleted"

    # ---------------------------------------------------------------- the stainer of an IHC order in work
    def set_stainer(self, order_id: int, user, stainer_id=None, lines: dict | None = None,
                    seen: dict | None = None) -> None:
        """The stainer an IHC order in „U radu” is done on: stainer_id for the whole order (None = not written
        down) and, for an order split across machines, lines {n: stainer_id or None} – an antibody line done on
        another stainer (None or the order's own = the order's). Changeable while the card is in work; it is
        frozen with the rest at „Završeno i predato”. Never needed to finish."""
        o = self._mine(order_id, user)
        if o["kind"] != "antibodies":
            raise LabError("Stainer se upisuje samo za imunohistohemiju.")
        if o["status"] != "working":
            raise LabConflict(self._changed(order_id))
        lines = {int(n): v for n, v in (lines or {}).items()}
        stainers = {d["id"]: d for d in self.devices("stainer", active_only=False)}
        known = {a["n"]: a for a in o["antibodies"]}

        def check(device_id, now_id=None):
            if device_id in (None, ""):
                return None
            d = stainers.get(int(device_id))
            if d is None:
                raise LabError("Izabrani stainer više nije na spisku aparata.")
            if not d["active"] and d["id"] != now_id:     # what is already written down may stay
                raise LabError(f"Stainer „{d['name']}” je uklonjen sa spiska aparata.")
            return d["id"]
        main = check(stainer_id, o.get("stainer_id"))
        per: dict[int, int | None] = {}
        for n, v in lines.items():
            if n not in known:
                raise LabError("Narudžbenica je u međuvremenu promenjena. Pogledajte je ponovo.")
            v = check(v, known[n].get("stainer_id"))
            per[n] = None if v == main else v
        for n, a in known.items():
            per.setdefault(n, None if a.get("stainer_id") == main else a.get("stainer_id"))
        held, held_args = self._held(seen)
        with self.conn:
            cur = self.conn.execute(
                f"UPDATE lab_orders SET stainer_id=?, rev=rev+1 WHERE id=? AND status='working'{held}",
                (main, order_id, *held_args))
            if cur.rowcount == 0:
                raise LabConflict(self._changed(order_id))
            self.conn.executemany("UPDATE lab_order_antibodies SET stainer_id=? WHERE order_id=? AND n=?",
                                  [(v, order_id, n) for n, v in per.items()])
            names = {i: d["name"] for i, d in stainers.items()}
            shown = {"stainer_name": names.get(main, ""),
                     "antibodies": [{"name": known[n]["name"], "stainer_name": names.get(v, "")}
                                    for n, v in sorted(per.items())]}
            self._log(order_id, STAINER_ACTION, user, stainer_text(shown) or "uklonjen")

    def set_staining(self, order_id: int, user, lines: dict, seen: dict | None = None) -> None:
        """„Na bojenju”: lines {n: True / False} – which antibody lines of an IHC order in „U radu” went into
        staining (who and when are kept on the line). A tick can be taken back while the card is in work; „Vrati u
        naručene” clears them; „Završeno i predato” never needs them."""
        o = self._mine(order_id, user)
        if o["kind"] != "antibodies":
            raise LabError("Bojenje se označava samo za imunohistohemiju.")
        if o["status"] != "working":
            raise LabConflict(self._changed(order_id))
        known = {a["n"]: a for a in o["antibodies"]}
        lines = {int(n): bool(v) for n, v in (lines or {}).items()}
        if any(n not in known for n in lines):
            raise LabError("Narudžbenica je u međuvremenu promenjena. Pogledajte je ponovo.")
        on = [n for n, v in lines.items() if v and not known[n].get("staining_at")]
        off = [n for n, v in lines.items() if not v and known[n].get("staining_at")]
        if not on and not off:
            return
        held, held_args = self._held(seen)
        now = _now()
        with self.conn:
            cur = self.conn.execute(f"UPDATE lab_orders SET rev=rev+1 WHERE id=? AND status='working'{held}",
                                    (order_id, *held_args))
            if cur.rowcount == 0:
                raise LabConflict(self._changed(order_id))
            self.conn.executemany(
                "UPDATE lab_order_antibodies SET staining_by=?, staining_name=?, staining_at=? WHERE order_id=? AND n=?",
                [(user.username if user else None, user.display if user else None, now, order_id, n) for n in on])
            self.conn.executemany(
                "UPDATE lab_order_antibodies SET staining_by=NULL, staining_name=NULL, staining_at=NULL"
                " WHERE order_id=? AND n=?", [(order_id, n) for n in off])
            from . import ihc_runs                  # 3a: the slides join today's run of their stainer and tura
            ihc_runs.lines_on(self.conn, o, on, user)
            ihc_runs.lines_off(self.conn, order_id, off)
            parts = []
            if on:
                parts.append(", ".join(known[n]["name"] for n in sorted(on)))
            if off:
                parts.append("skinuto: " + ", ".join(known[n]["name"] for n in sorted(off)))
            self._log(order_id, STAINING_ACTION, user, "; ".join(parts))

    # ---------------------------------------------------------------- antibodies (Imunolab)
    def antibodies(self, active_only: bool = True) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM lab_antibodies" + (" WHERE active=1" if active_only else ""))
        return sorted((dict(r) for r in rows), key=lambda a: natural_key(a["name"]))

    def _need_antibodies(self, user) -> None:
        self._need(user, "lab_catalog")
        if "imuno" not in user_labs(user):
            raise LabError("Spisak antitela vodi Imunolab.")

    def _antibody_keys(self) -> dict[str, dict]:
        """Every antibody by its name without letter case. SQLite's NOCASE folds only A–Z, so „ŠOX10” and „šox10”,
        or „λ” and „Λ”, are the same name only here."""
        return {r["name"].casefold(): dict(r)
                for r in self.conn.execute("SELECT id, name, active FROM lab_antibodies")}

    def _add_antibody(self, name: str, user, have: dict | None = None) -> int:
        """Inside the caller's transaction. An antibody that was taken off the list comes back, as available and
        under the name it had – the spelling the doctors know. have: _antibody_keys(), when the caller adds many."""
        have = self._antibody_keys() if have is None else have
        r = have.get(name.casefold())
        if r and r["active"]:
            raise LabError(f"Antitelo „{r['name']}” je već na spisku.")
        if r:
            self.conn.execute("UPDATE lab_antibodies SET active=1, available=1, low=0 WHERE id=?", (r["id"],))
            self._log(None, "antitelo vraćeno na spisak", user, r["name"])
            r["active"] = 1
            return r["id"]
        cur = self.conn.execute("INSERT INTO lab_antibodies (name) VALUES (?)", (name,))
        self._log(None, "antitelo dodato", user, name)
        have[name.casefold()] = {"id": cur.lastrowid, "name": name, "active": 1}
        return cur.lastrowid

    def add_antibody(self, name: str, user=None) -> int:
        self._need_antibodies(user)
        name = " ".join(name.split())
        if not name:
            raise LabError("Upišite naziv antitela.")
        if len(name) > MAX_NAME:
            raise LabError(f"Naziv antitela može da ima najviše {MAX_NAME} znakova.")
        with self.conn:
            return self._add_antibody(name, user)

    def check_antibody_names(self, names) -> list[tuple[str, str]]:
        """What adding a list would do, name by name – for the preview of an import. The state is one of:
        new · listed (already on the list) · removed (was taken off the list, comes back) · long (skipped)."""
        have = {r["name"].casefold(): r["active"] for r in self.conn.execute("SELECT name, active FROM lab_antibodies")}
        out, seen = [], set()
        for raw in names:
            name = " ".join(str(raw).split())
            key = name.casefold()
            if not name or key in seen:
                continue
            seen.add(key)
            out.append((name, "long" if len(name) > MAX_NAME else "new" if key not in have else
                        "listed" if have[key] else "removed"))
        return out

    def add_antibody_names(self, names, user=None) -> tuple[list[str], list[str]]:
        """Adds a whole list (pasted or read from a file) in one step. Returns (added, skipped): names that are
        already on the list, or too long to be a name, are skipped."""
        self._need_antibodies(user)
        added, skipped = [], []
        with self.conn:                             # one transaction: 300 names over the network in one write
            have = self._antibody_keys()
            for name, state in self.check_antibody_names(names):
                if state in ("new", "removed"):
                    try:
                        self._add_antibody(name, user, have)
                        added.append(have[name.casefold()]["name"])      # a returning one: under its old name
                        continue
                    except (LabError, *IntegrityErrors):    # added on another computer a moment ago
                        pass
                skipped.append(name)
        return added, skipped

    def check_antibody_rows(self, items) -> list[dict]:
        """What importing these rows would do, row by row – for the preview. items: [{"name", "clone", "maker",
        "lot", "expires"}], the values as text from the file (any of the four may be missing; "more": the name
        repeats in the file with other data – rows_from). Each result: name · state (new · listed · removed ·
        long, as check_antibody_names) · details: what would be written – only cells that are filled and valid,
        the date as YYYY-MM-DD · update: the antibody is already known and its data would change („menja
        podatke”) · was: the data that would be replaced, {field: what is stored now} · notes: what is left out
        and why."""
        have = {r["name"].casefold(): dict(r) for r in self.conn.execute("SELECT * FROM lab_antibodies")}
        out, seen = [], set()
        for item in items:
            name = " ".join(str(item.get("name") or "").split())
            key = name.casefold()
            if not name or key in seen:
                continue
            seen.add(key)
            old = have.get(key)
            state = ("long" if len(name) > MAX_NAME else "new" if old is None else
                     "listed" if old["active"] else "removed")
            details, notes = {}, []
            for field, label in DETAILS.items() if state != "long" else ():
                raw = " ".join(str(item.get(field) or "").split())
                if not raw:
                    continue                            # an empty cell changes nothing
                try:
                    details[field] = parse_date(raw) if field == "expires" else _detail(raw, label)
                except LabError:
                    notes.append(f"{label} „{raw[:24]}” nije prepoznat kao datum" if field == "expires" else
                                 f"{label} je predugačak")
            if item.get("more") and state != "long":
                notes.append("u fajlu više puta, uzet je prvi red")
            was = {k: old[k] for k, v in details.items() if old and old.get(k) and old[k] != v}
            update = old is not None and any((old.get(k) or None) != v for k, v in details.items())
            out.append({"name": name, "state": state, "details": details, "update": update, "was": was,
                        "notes": notes})
        return out

    def import_antibodies(self, items, user=None) -> dict:
        """Adds the rows of a file in one step: new names come to the list with their klon, proizvođač, lot and
        rok trajanja; a name that is already on the list takes the data the file gives for it (a new lot replaces
        the old one – the preview showed it as „menja podatke”); empty cells change nothing. Returns
        {"added", "updated", "skipped"}: lists of names."""
        self._need_antibodies(user)
        added, updated, skipped = [], [], []
        with self.conn:                             # one transaction: 300 rows over the network in one write
            have = self._antibody_keys()
            for row in self.check_antibody_rows(items):
                name, key = row["name"], row["name"].casefold()
                if row["state"] == "long":
                    skipped.append(name)
                    continue
                listed = bool(have.get(key, {}).get("active"))      # also: added on another computer a moment ago
                if not listed:
                    try:
                        self._add_antibody(name, user, have)
                    except (LabError, *IntegrityErrors):
                        skipped.append(name)
                        continue
                    added.append(have[key]["name"])                 # a returning one: under its old name
                changed = bool(row["details"]) and self._write_details(
                    self.antibody(have[key]["id"]), row["details"], user)
                if listed:
                    (updated if changed else skipped).append(have[key]["name"])
        return {"added": added, "updated": updated, "skipped": skipped}

    def add_antibodies(self, text: str, user=None) -> tuple[list[str], list[str]]:
        """A pasted list: one antibody per line, or separated by ; or tab – or, when it is all in one line, by
        commas. Numbering typed in front of a name („1. ER”) is left out. Returns (added, skipped)."""
        text = text or ""
        parts = re.split(r"[\n\r;\t]+", text)
        if len([p for p in parts if p.strip()]) == 1 and "," in text:
            parts = text.split(",")
        return self.add_antibody_names([clean_name(p) for p in parts], user)

    def set_stock(self, antibody_id: int, state: str, user=None) -> None:
        """dostupno · pri kraju · nije trenutno dostupno. An antibody that is not available is grey in the
        doctors' menu and cannot be ordered; one that is „pri kraju” can, and the doctor sees the mark."""
        if state not in STOCK:
            raise LabError("Nepoznato stanje antitela.")
        self._need_antibodies(user)
        available, low = int(state != "out"), int(state == "low")
        with self.conn:
            cur = self.conn.execute("UPDATE lab_antibodies SET available=?, low=? WHERE id=? AND (available!=? OR low!=?)",
                                    (available, low, antibody_id, available, low))
            if cur.rowcount:
                name = self.conn.execute("SELECT name FROM lab_antibodies WHERE id=?", (antibody_id,)).fetchone()[0]
                self._log(None, "antitelo " + STOCK[state], user, name)

    def set_available(self, antibody_id: int, available: bool, user=None) -> None:
        """dostupno ↔ nije trenutno dostupno (reagents used up): the doctors see it greyed and cannot order it."""
        self.set_stock(antibody_id, "ok" if available else "out", user)

    def antibody(self, antibody_id: int) -> dict | None:
        r = self.conn.execute("SELECT * FROM lab_antibodies WHERE id=?", (antibody_id,)).fetchone()
        return dict(r) if r else None

    @staticmethod
    def _lot_text(lot, expires) -> str:
        return (f"lot {lot}" if lot else "bez lota") + (f", rok {fmt_date(expires)}" if expires else "")

    def _write_details(self, old: dict, new: dict, user) -> bool:
        """Inside the caller's transaction: writes klon, proizvođač, lot and rok trajanja where they differ from
        what is stored, and puts the change in the laboratory's log – the lot that was replaced stays there."""
        changed = {k: v for k, v in new.items() if k in DETAILS and (old.get(k) or None) != (v or None)}
        if not changed:
            return False
        self.conn.execute(f"UPDATE lab_antibodies SET {', '.join(k + '=?' for k in changed)} WHERE id=?",
                          (*[v or None for v in changed.values()], old["id"]))
        now = {**old, **changed}
        if changed.get("lot"):                      # L2: a lot this antibody never had starts „Nije verifikovan”
            from . import lot_checks
            lot_checks.seen(self.conn, old["id"], changed["lot"])
        if "lot" in changed or "expires" in changed:
            self._log(None, "antitelo: novi lot" if changed.get("lot") else "antitelo: lot obrisan"
                      if "lot" in changed else "antitelo: rok trajanja izmenjen", user,
                      f"{old['name']}: {self._lot_text(old.get('lot'), old.get('expires'))} → "
                      f"{self._lot_text(now.get('lot'), now.get('expires'))}")
        other = [f"{DETAILS[k]} {old.get(k) or '–'} → {now.get(k) or '–'}" for k in ("clone", "maker") if k in changed]
        if other:
            self._log(None, "antitelo: podaci izmenjeni", user, f"{old['name']}: " + "; ".join(other))
        return True

    def set_antibody_details(self, antibody_id: int, user=None, *, clone="", maker="", lot="", expires="",
                             state: str | None = None, seen: dict | None = None) -> None:
        """Klon, proizvođač, the lot in use and its rok trajanja – all optional; an antibody without a date never
        expires. One lot per antibody: a new one replaces the old one (the window asks first), and the old one
        stays in the laboratory's log and on the orders finished with it. expires: a date as typed or YYYY-MM-DD.
        state: also sets dostupno / pri kraju / nije trenutno dostupno. seen: the antibody as the window showed
        it – if a colleague changed its data meanwhile, nothing is written and LabConflict says so."""
        self._need_antibodies(user)
        if state is not None and state not in STOCK:
            raise LabError("Nepoznato stanje antitela.")
        new = {"clone": _detail(clone, "klon"), "maker": _detail(maker, "proizvođač"), "lot": _detail(lot, "lot"),
               "expires": parse_date(expires)}
        with self.conn:
            old = self.antibody(antibody_id)
            if old is None:
                raise LabConflict("Antitelo više ne postoji.")
            if seen is not None and any((old.get(k) or None) != (seen.get(k) or None) for k in DETAILS):
                now = self._lot_text(old.get("lot"), old.get("expires")).rstrip(".")
                raise LabConflict(f"Podatke antitela „{old['name']}” je u međuvremenu izmenio neko drugi – sada je: "
                                  f"{now}. Pogledajte ih ponovo.")
            self._write_details(old, new, user)
        if state is not None:
            self.set_stock(antibody_id, state, user)

    def stock_alerts(self, today_: str | None = None) -> dict:
        """What the Imunolab should look at, as lists of names: expired (the date of the lot has passed) · soon
        (expires within EXPIRY_WARNING_DAYS) · low (pri kraju) · out (nije trenutno dostupno)."""
        return alerts_of(self.antibodies(), today_)

    def set_antibody_active(self, antibody_id: int, active: bool, user=None) -> None:
        self._need_antibodies(user)
        with self.conn:
            cur = self.conn.execute("UPDATE lab_antibodies SET active=? WHERE id=? AND active!=?",
                                    (int(active), antibody_id, int(active)))
            if cur.rowcount:
                name = self.conn.execute("SELECT name FROM lab_antibodies WHERE id=?", (antibody_id,)).fetchone()[0]
                self._log(None, "antitelo vraćeno na spisak" if active else "antitelo uklonjeno sa spiska", user, name)

    def rename_antibody(self, antibody_id: int, name: str, user=None) -> None:
        self._need_antibodies(user)
        name = " ".join(name.split())
        if not name:
            raise LabError("Upišite naziv antitela.")
        if len(name) > MAX_NAME:
            raise LabError(f"Naziv antitela može da ima najviše {MAX_NAME} znakova.")
        other = self._antibody_keys().get(name.casefold())
        if other and other["id"] != antibody_id:
            raise LabError(f"Antitelo „{other['name']}” je već na spisku." if other["active"] else
                           f"Antitelo „{other['name']}” postoji među uklonjenima. Uključite „Prikaži uklonjena” i "
                           "vratite ga na spisak.")
        with self.conn:
            old = self.conn.execute("SELECT name FROM lab_antibodies WHERE id=?", (antibody_id,)).fetchone()
            if old is None:
                raise LabError("Antitelo više ne postoji.")
            self.conn.execute("UPDATE lab_antibodies SET name=? WHERE id=?", (name, antibody_id))
            self._log(None, "antitelo preimenovano", user, f"{old[0]} → {name}")

    # ---------------------------------------------------------------- orders: the doctor's side
    def _check(self, service: dict, block: str, antibodies, levels, reserve: str) -> tuple:
        """Validates what the doctor entered for this kind of analysis; returns it normalized."""
        kind = service["kind"]
        block = " ".join((block or "").split())
        reserve = " ".join((reserve or "").split())
        picked: list[dict] = []
        if kind == "reserve":
            if not reserve:
                raise LabError("Upišite broj slučaja čija se rezerva traži (npr. 1234/26).")
            levels = None
        else:
            reserve = ""
            if not block:                           # the cytology bench: a smear, not a block
                raise LabError("Upišite oznaku razmaza." if service.get("lab") == "cyto" else "Upišite broj kalupa.")
        if kind == "levels":
            try:
                levels = int(levels)
            except (TypeError, ValueError):
                raise LabError("Upišite broj nivoa.") from None
            if not 1 <= levels <= MAX_LEVELS:
                raise LabError(f"Broj nivoa je od 1 do {MAX_LEVELS}.")
        elif kind != "reserve":
            levels = None
        if kind == "antibodies":
            ids = [int(a) for a in antibodies or []]
            if not ids:
                raise LabError("Izaberite bar jedno antitelo.")
            if len(ids) > MAX_ANTIBODIES:
                raise LabError(f"U jednoj narudžbenici je najviše {MAX_ANTIBODIES} antitela.")
            known = {a["id"]: a for a in self.antibodies(active_only=False)}
            for i in ids:
                a = known.get(i)
                if a is None or not a["active"]:
                    raise LabError("Izabrano antitelo više nije na spisku.")
                if any(p["id"] == i for p in picked):
                    raise LabError(f"Antitelo „{a['name']}” je izabrano dva puta.")
                refusal = cannot_order(a)
                if refusal:
                    raise LabError(refusal)
                picked.append(a)
        return block, picked, levels, reserve

    @staticmethod
    def _sendout(service: dict, dest, material, request) -> tuple:
        """What a send-out needs besides the block: what is sent and which analysis is asked for. Where it goes
        may be left to the laboratory – it is asked for again at „Poslato”. Other analyses have none of this."""
        if service["kind"] != "sendout":
            return None, None, None
        dest, request = _line(dest, "Odredište"), _line(request, "Tražena analiza")
        if material not in MATERIAL:
            raise LabError("Označite šta se šalje: kalup(i), pločice ili oboje.")
        if not request:
            raise LabError("Upišite koja se analiza traži od spoljne laboratorije.")
        return dest or None, material, request

    def check(self, service_id: int, *, block: str = "", antibodies=(), levels=None, reserve: str = "",
              dest: str = "", material: str = "", request: str = "", case_number: str = "", num: str = "") -> None:
        """Raises LabError when the order could not be sent as it is entered – asked before the doctor is
        asked how to send it. case_number + num: a range case needs the number of its range (check_num)."""
        s = self.service(service_id)
        if s is None or not s["active"]:
            raise LabError("Ova analiza više nije u ponudi laboratorije.")
        check_num(case_number, num)
        self._check(s, block, antibodies, levels, reserve)
        self._sendout(s, dest, material, request)

    def _parts(self, service: dict, parts, levels, reserve, nums=()) -> list[tuple]:
        """v0.56 („Dodaj kalup”): one sending of immunohistochemistry for several blocks of a case, each with its
        own antibodies – [(block, antibodies), …], one order per block. Each part is validated as an order of its
        own (an error names its block); the same block twice is refused – its antibodies belong in one part. nums:
        the numbers of a range case the parts are from (schema 22) – block A1 of two numbers is two blocks."""
        parts = list(parts or [])
        if not parts:
            raise LabError("Upišite broj kalupa.")
        if len(parts) > 1 and service["kind"] != "antibodies":
            raise LabError("Više kalupa u jednom slanju ima samo imunohistohemija.")
        out, seen = [], {}
        for i, (block, antibodies) in enumerate(parts, 1):
            name = " ".join((block or "").split())
            try:
                checked = self._check(service, block, antibodies, levels, reserve)
            except LabError as e:
                if len(parts) == 1:
                    raise
                raise LabError(f"Kalup {name or f'br. {i}'}: {e}") from None
            num = (list(nums)[i - 1:i] or [""])[0] or ""
            same = (num, checked[0].casefold())
            if same in seen:
                raise LabError(f"Kalup {seen[same]} je upisan dva puta. Sva antitela jednog kalupa "
                               "izaberite na jednom mestu.")
            seen[same] = f"{checked[0]} ({num})" if num else checked[0]
            out.append(checked)
        return out

    def check_many(self, service_id: int, parts, *, levels=None, reserve: str = "", case_number: str = "",
                   nums=()) -> None:
        """check() for a sending of several blocks (v0.56): raises LabError when any part could not go."""
        s = self.service(service_id)
        if s is None or not s["active"]:
            raise LabError("Ova analiza više nije u ponudi laboratorije.")
        self._parts(s, parts, levels, reserve, _nums(case_number, parts, nums))

    def _write_antibodies(self, order_id: int, picked: list[dict]) -> None:
        self.conn.execute("DELETE FROM lab_order_antibodies WHERE order_id=?", (order_id,))
        self.conn.executemany("INSERT INTO lab_order_antibodies (order_id, n, antibody_id, name) VALUES (?,?,?,?)",
                              [(order_id, n, a["id"], a["name"]) for n, a in enumerate(picked, 1)])

    def _log_expired(self, order_id: int, picked: list[dict], user) -> None:
        """An order goes to the laboratory with antibodies past the date of their lot: the fact, as it was on the
        day of sending, stays with the order (lab_log), so that the card and the paper order show it."""
        expired = expired_of(picked)
        if expired:
            self._log(order_id, EXPIRED_ACTION, user, json.dumps(expired, ensure_ascii=False))

    def expired_antibodies(self, antibody_ids) -> list[list[str]]:
        """[[name, expires], …] of these antibodies (ids) whose lot has expired today – for the notice."""
        known = {a["id"]: a for a in self.antibodies(active_only=False)}
        return expired_of([known[i] for i in antibody_ids if i in known])

    def create(self, *, case_number: str, service_id: int, user, case_id: int | None = None, patient_id: str = "",
               organ: str = "", pathologist: str = "", pathologist_user: str | None = None, block: str = "",
               antibodies=(), levels=None, reserve: str = "", proposed: bool = False,
               dest: str = "", material: str = "", request: str = "", hitno: bool = False, num: str = "") -> int:
        """A new order (a pathologist or the administrator) or a proposal (a resident: the laboratory gets it
        only when a pathologist confirms it). num: the number of a range case the block is from (check_num)."""
        return self.create_many(case_number=case_number, service_id=service_id, user=user, case_id=case_id,
                                patient_id=patient_id, organ=organ, pathologist=pathologist,
                                pathologist_user=pathologist_user, parts=[(block, antibodies)], levels=levels,
                                reserve=reserve, proposed=proposed, dest=dest, material=material, request=request,
                                hitno=hitno, nums=[num])[0]

    def create_many(self, *, case_number: str, service_id: int, user, parts, case_id: int | None = None,
                    patient_id: str = "", organ: str = "", pathologist: str = "", pathologist_user: str | None = None,
                    levels=None, reserve: str = "", proposed: bool = False,
                    dest: str = "", material: str = "", request: str = "", paper: bool = False,
                    hitno: bool = False, nums=None) -> list[int]:
        """create() for one or more blocks (v0.56, „Dodaj kalup”): parts = [(block, antibodies), …]. Each block
        becomes an order of its own – its own card, paper order, stainer, ticks and rows in the report – and all
        of them are written together or none is. Returns their ids in the order of the parts.

        paper=True (v0.60.1): the laboratory enters an order a doctor wrote on a paper Uputnica – `pathologist` is
        the doctor named on the paper (required), `pathologist_user` his account when he has one. Only for an
        analysis of the user's own laboratory; never a proposal.

        hitno (schema 21): the order is urgent – a red HITNO mark, on top of every list (hitno.py).

        nums (schema 22): for a range case the number each block is from, one per part (check_num)."""
        if paper:
            self._need(user, "lab_paper")
            proposed = False
            pathologist = _line(pathologist, "Lekar koji je naručio")
            if not pathologist:
                raise LabError("Upišite lekara koji je naručio na uputnici.")
        else:
            self._need(user, "lab_propose" if proposed else "lab_order")
        if hitno and not H.may_set(user):            # Bojan: only a pathologist marks an order „Hitno”
            raise LabError(HITNO_REFUSED)
        case_number = (case_number or "").strip()
        if not case_number:
            raise LabError("Slučaj nema broj (PH broj).")
        s = self.service(service_id)
        if s is None or not s["active"]:
            raise LabError("Ova analiza više nije u ponudi laboratorije.")
        if paper and user is not None and s["lab"] not in user_labs(user):
            raise LabError(f"Narudžbenicu sa uputnice upisuje {LABS.get(s['lab'], s['lab'])}.")
        nums = _nums(case_number, parts, nums or ())
        checked = self._parts(s, parts, levels, reserve, nums)
        sendout = self._sendout(s, dest, material, request)
        now = _now()
        who = (user.username if user else None, user.display if user else None, now)
        ids: list[int] = []
        with self.conn:
            for (block, picked, levels_, reserve_), num in zip(checked, nums):
                cur = self.conn.execute(
                    "INSERT INTO lab_orders (case_id, patient_id, case_number, pathologist, pathologist_user, organ,"
                    " block, service_id, service, kind, levels, reserve, lab, status,"
                    " proposed_by, proposed_name, proposed_at, ordered_by, ordered_name, ordered_at,"
                    " dest, material, request, hitno, num)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (case_id, (patient_id or "").strip(), case_number, pathologist, pathologist_user, organ, block,
                     s["id"], s["name"], s["kind"], levels_, reserve_ or None, s["lab"],
                     "proposed" if proposed else "ordered",
                     *(who if proposed else (None, None, None)), *((None, None, None) if proposed else who),
                     *sendout, 1 if hitno else 0, num))
                self._write_antibodies(cur.lastrowid, picked)
                self._log(cur.lastrowid, "predloženo" if proposed else "naručeno", user)
                if hitno:
                    self._log(cur.lastrowid, H.ON_ACTION, user, "pri naručivanju")
                if paper:
                    self._log(cur.lastrowid, PAPER_ACTION, user, json.dumps(
                        {"doctor": pathologist, "doctor_user": pathologist_user}, ensure_ascii=False))
                if not proposed:                     # a proposal is judged again on the day it is confirmed
                    self._log_expired(cur.lastrowid, picked, user)
                ids.append(cur.lastrowid)
        return ids

    def _decides(self, user, order: dict) -> bool:
        """Whether this user decides about a resident's proposal (confirms, changes, rejects it): the administrator,
        the pathologist the order names, or a pathologist who sees the case it was proposed from."""
        if user is None or user.can("see_all"):
            return True
        if not user.can("lab_order"):
            return False
        if (order.get("pathologist_user") or user.username) == user.username:
            return True
        if order.get("case_id") is None:
            return False
        from .auth import OWNER_COLUMNS
        return self.conn.execute(
            f"SELECT 1 FROM cases WHERE id=? AND ({' OR '.join(c + '=?' for c in OWNER_COLUMNS)})",
            (order["case_id"], *[user.username] * len(OWNER_COLUMNS))).fetchone() is not None

    def update_proposal(self, order_id: int, user, *, block: str = "", antibodies=(), levels=None,
                        reserve: str = "", expected_rev: int | None = None,
                        dest: str = "", material: str = "", request: str = "", hitno: bool | None = None,
                        num: str | None = None) -> None:
        """A proposal can still be changed – by the resident who made it or by the pathologist before he
        confirms it. The analysis itself stays; for another analysis the proposal is rejected and a new one made.
        expected_rev: the revision the user was looking at (see confirm). hitno: the mark as the form shows it
        (None = unchanged)."""
        o = self.get(order_id)
        if o is None:
            raise LabConflict("Predlog više ne postoji.")
        if user is not None and user.username != o["proposed_by"] and not self._decides(user, o):
            raise LabError("Predlog menja onaj ko ga je napravio ili patolog slučaja.")
        s = self.service(o["service_id"]) or {"kind": o["kind"]}
        block, picked, levels, reserve = self._check(s, block, antibodies, levels, reserve)
        sendout = self._sendout(s, dest, material, request)
        num = o.get("num") if num is None else check_num(o["case_number"], num)   # None: unchanged
        with self.conn:
            urgent = bool(o.get(H.COLUMN)) if hitno is None or not H.may_set(user) else bool(hitno)
            cur = self.conn.execute("UPDATE lab_orders SET block=?, levels=?, reserve=?, dest=?, material=?, request=?,"
                                    " hitno=?, num=?, rev=rev+1 WHERE id=? AND status='proposed'"
                                    " AND (? IS NULL OR rev=?)",
                                    (block, levels, reserve or None, *sendout, 1 if urgent else 0, num, order_id,
                                     expected_rev, expected_rev))
            if cur.rowcount == 0:
                raise LabConflict(self._changed(order_id))
            self._write_antibodies(order_id, picked)
            self._log(order_id, "predlog izmenjen", user)
            if urgent != bool(o.get(H.COLUMN)):
                self._log(order_id, H.ON_ACTION if urgent else H.OFF_ACTION, user)

    def confirm(self, order_id: int, user, pathologist: str = "", pathologist_user: str | None = None,
                expected_rev: int | None = None) -> None:
        """A pathologist confirms a resident's proposal: from now on the laboratory sees it. expected_rev: the
        revision of the proposal he was looking at – if the resident changed it meanwhile on another computer,
        nothing is sent and LabConflict says so (he confirms what he has seen, not what is there now)."""
        self._need(user, "lab_order")
        o = self.get(order_id)
        if o is None:
            raise LabConflict("Predlog više ne postoji.")
        if not self._decides(user, o):
            raise LabError("Predlog potvrđuje patolog slučaja.")
        s = self.service(o["service_id"])
        if s is None or not s["active"]:
            raise LabError("Ova analiza više nije u ponudi laboratorije.")
        if o["status"] == "proposed":               # e.g. an antibody ran out since the proposal was made
            self._check(s, o["block"], [a["antibody_id"] for a in o["antibodies"]], o["levels"], o["reserve"] or "")
            self._sendout(s, o.get("dest"), o.get("material"), o.get("request"))
        with self.conn:
            cur = self.conn.execute(
                "UPDATE lab_orders SET status='ordered', ordered_by=?, ordered_name=?, ordered_at=?,"
                " pathologist=COALESCE(NULLIF(?, ''), pathologist), pathologist_user=COALESCE(?, pathologist_user),"
                " rev=rev+1 WHERE id=? AND status='proposed' AND (? IS NULL OR rev=?)",
                (user.username if user else None, user.display if user else None, _now(), pathologist,
                 pathologist_user, order_id, expected_rev, expected_rev))
            if cur.rowcount == 0:
                raise LabConflict(self._changed(order_id))
            self._log(order_id, "predlog potvrđen i naručeno", user)
            known = {a["id"]: a for a in self.antibodies(active_only=False)}
            self._log_expired(order_id, [known[a["antibody_id"]] for a in o["antibodies"]
                                         if a.get("antibody_id") in known], user)

    def reject(self, order_id: int, user, reason: str = "", expected_rev: int | None = None) -> None:
        self._need(user, "lab_order")
        o = self.get(order_id)
        if o is not None and not self._decides(user, o):
            raise LabError("Predlog odbija patolog slučaja.")
        self._close(order_id, user, "rejected", ("proposed",), reason.strip(), "predlog odbijen", expected_rev)

    def cancel(self, order_id: int, user) -> None:
        """While the laboratory has not taken the card."""
        o = self.get(order_id)
        if o is None:
            raise LabConflict("Narudžbenica više ne postoji.")
        if o["status"] in ("proposed", "ordered") and not may_cancel(user, o):
            raise LabError("Narudžbenicu otkazuje onaj ko ju je naručio.")
        if (o["status"] == "proposed" and user is not None and user.username != o["proposed_by"]
                and not self._decides(user, o)):
            raise LabError("Predlog povlači onaj ko ga je napravio ili patolog slučaja.")
        self._close(order_id, user, "cancelled", ("proposed", "ordered"), "", "otkazano")

    @staticmethod
    def may_switch_hitno(user, order: dict) -> bool:
        """„Označi kao hitno” / „Ukloni oznaku hitno” (schema 21): while the order is open, by any pathologist or the
        Administrator – whoever made the order (a paper Uputnica, a resident's proposal, Spoljašnji materijal)."""
        return order["status"] in OPEN and H.may_set(user)

    def set_hitno(self, order_id: int, user, on: bool) -> bool:
        """Switches the mark of an open order; written to the order's log with who and when. Returns whether it
        changed (False: it already was so)."""
        o = self.get(order_id)
        if o is None:
            raise LabConflict("Narudžbenica više ne postoji.")
        if o["status"] not in OPEN:
            raise LabConflict(f"Narudžbenica je u međuvremenu zatvorena – sada je: {state_text(o)}.")
        if not self.may_switch_hitno(user, o):
            raise LabError(HITNO_REFUSED)
        if bool(o.get(H.COLUMN)) == bool(on):
            return False
        with self.conn:
            cur = self.conn.execute(
                f"UPDATE lab_orders SET hitno=?, rev=rev+1 WHERE id=? AND status IN ({','.join('?' * len(OPEN))})",
                (1 if on else 0, order_id, *OPEN))
            if cur.rowcount == 0:
                raise LabConflict(self._changed(order_id))
            self._log(order_id, H.ON_ACTION if on else H.OFF_ACTION, user)
        return True

    def _close(self, order_id: int, user, status: str, when: tuple, reason: str, action: str,
               expected_rev: int | None = None, held: tuple[str, list] = ("", [])) -> None:
        with self.conn:
            cur = self.conn.execute(
                f"UPDATE lab_orders SET status=?, closed_by=?, closed_name=?, closed_at=?, reason=?, rev=rev+1"
                f" WHERE id=? AND status IN ({','.join('?' * len(when))}) AND (? IS NULL OR rev=?){held[0]}",
                (status, user.username if user else None, user.display if user else None, _now(), reason or None,
                 order_id, *when, expected_rev, expected_rev, *held[1]))
            if cur.rowcount == 0:
                raise LabConflict(self._changed(order_id))
            self._log(order_id, action, user, reason or None)

    def case_changed(self, case_id: int, *, case_number: str, patient_id: str = "", organ: str = "",
                     pathologist: str = "", pathologist_user: str | None = None, user=None) -> int:
        """The case of these orders was saved (inside the caller's transaction). A corrected PH number, patient ID
        or organ goes to every order of the case, the closed ones too, so that the register never holds one case
        under two numbers. Another pathologist goes only to the orders that are still open: a closed order keeps
        the pathologist it was done for. Each changed order gets a line in the log with the old and the new
        value – that line is also what makes the boards and the strips on other computers read again."""
        labels = {"case_number": "PH broj", "patient_id": "ID pacijenta", "organ": "organ", "pathologist": "patolog"}
        rows = self.conn.execute("SELECT id, status, case_number, patient_id, organ, pathologist, pathologist_user,"
                                 " num FROM lab_orders WHERE case_id=?", (case_id,)).fetchall()
        changed = 0
        for r in rows:
            if r["num"] and (case_number or "").strip():   # a range: the number follows a corrected range
                num = moved_num(r["num"], r["case_number"], case_number.strip())
                if num != r["num"]:
                    self.conn.execute("UPDATE lab_orders SET num=?, rev=rev+1 WHERE id=?", (num, r["id"]))
                    self._log(r["id"], NUM_ACTION, user, f"{r['num']} → {num or '–'}")
                    changed += 1
            new = {"case_number": (case_number or "").strip(), "patient_id": (patient_id or "").strip(),
                   "organ": organ or ""}
            if r["status"] in OPEN:
                if pathologist:
                    new["pathologist"] = pathologist
                if pathologist_user:
                    new["pathologist_user"] = pathologist_user
            if not new["case_number"]:
                del new["case_number"]              # a case always has a number; never blank the order's
            diff = {k: v for k, v in new.items() if (r[k] or "") != v}
            if not diff:
                continue
            self.conn.execute(f"UPDATE lab_orders SET {', '.join(k + '=?' for k in diff)}, rev=rev+1 WHERE id=?",
                              (*diff.values(), r["id"]))
            detail = "; ".join(f"{labels[k]}: {r[k] or '–'} → {v or '–'}" for k, v in diff.items() if k in labels)
            self._log(r["id"], "podaci slučaja ispravljeni", user, detail or None)
            changed += 1
        return changed

    def case_deleted(self, case_id: int, user=None) -> int:
        """The case of these orders is being deleted (inside the caller's transaction): what the laboratory has
        not taken yet is cancelled; cards in work and finished ones stay in the register as they are."""
        ids = [r[0] for r in self.conn.execute(
            "SELECT id FROM lab_orders WHERE case_id=? AND status IN ('proposed', 'ordered')", (case_id,))]
        for oid in ids:
            self.conn.execute(
                "UPDATE lab_orders SET status='cancelled', closed_by=?, closed_name=?, closed_at=?, reason=?,"
                " rev=rev+1 WHERE id=?", (user.username if user else None, user.display if user else None, _now(),
                                          "slučaj je obrisan", oid))
            self._log(oid, "otkazano", user, "slučaj je obrisan")
        return len(ids)

    def mark_printed(self, order_id: int, user=None) -> None:
        """The paper order went to the printer of the laboratory the order is addressed to."""
        with self.conn:
            self.conn.execute("UPDATE lab_orders SET printed_at=? WHERE id=?", (_now(), order_id))
            self._log(order_id, "odštampano u laboratoriji", user)

    # ---------------------------------------------------------------- orders: the laboratory's side
    def take(self, order_id: int, user) -> None:
        """„Preuzmi”: the card goes to „U radu” (yellow to green), with the time and the technician."""
        if self._mine(order_id, user)["kind"] == "sendout":
            raise LabError("Za slanje u spoljnu laboratoriju upišite „Poslato”.")
        with self.conn:
            cur = self.conn.execute(
                "UPDATE lab_orders SET status='working', taken_by=?, taken_name=?, taken_at=?, rev=rev+1"
                " WHERE id=? AND status='ordered'",
                (user.username if user else None, user.display if user else None, _now(), order_id))
            if cur.rowcount == 0:
                raise LabConflict(self._changed(order_id))
            self._log(order_id, "preuzeto", user)

    def _mine(self, order_id: int, user) -> dict:
        self._need(user, "lab_work")
        o = self.get(order_id)
        if o is None:
            raise LabConflict("Narudžbenica više ne postoji.")
        if o["lab"] not in user_labs(user):
            raise LabError("Ova kartica je upućena drugoj laboratoriji.")
        return o

    @staticmethod
    def _held(seen: dict | None) -> tuple[str, list]:
        """A condition for a change of a card in work: it is still held by the technician, and since the time,
        that the card on the screen showed (seen = the order as it was shown). A card that was given back and
        taken by a colleague meanwhile is left alone, and the user is told (LabConflict)."""
        if seen is None:
            return "", []
        return " AND taken_by IS ? AND taken_at IS ?", [seen.get("taken_by"), seen.get("taken_at")]

    def set_eta(self, order_id: int, user, *, round_: str = "", day: str = "", time: str = "",
                seen: dict | None = None) -> None:
        """Predicted end, while the card is in work. Immunohistochemistry: round (tura) + date; everything else:
        date (today / tomorrow) + time. All empty: the prediction is removed."""
        o = self._mine(order_id, user)
        if o["kind"] == "sendout":
            raise LabError("Za slanje u spoljnu laboratoriju se ne upisuje predviđeno vreme.")
        round_, day, time = (round_ or "").strip(), (day or "").strip(), (time or "").strip()
        if day:
            try:
                date.fromisoformat(day)
            except ValueError:
                raise LabError("Datum nije ispravan.") from None
        if o["kind"] == "antibodies":
            kind = "round" if (round_ or day) else None
            if kind and not (round_ and day):
                raise LabError("Upišite i turu i datum.")
            time = ""
        else:
            kind = "time" if (day or time) else None
            if kind and not (day and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", time)):
                raise LabError("Izaberite dan i upišite vreme (npr. 14:30).")
            round_ = ""
        held, held_args = self._held(seen)
        with self.conn:
            cur = self.conn.execute(
                "UPDATE lab_orders SET eta_kind=?, eta_round=?, eta_date=?, eta_time=?, rev=rev+1"
                f" WHERE id=? AND status='working'{held}",
                (kind, round_ or None, day or None, time or None, order_id, *held_args))
            if cur.rowcount == 0:
                raise LabConflict(self._changed(order_id))
            self._log(order_id, "predviđeno vreme", user,
                      eta_text({"eta_kind": kind, "eta_round": round_, "eta_date": day, "eta_time": time},
                               relative=False) or "uklonjeno")

    def give_back(self, order_id: int, user, seen: dict | None = None) -> None:
        """„Vrati u naručene”: the card was taken (or a send-out marked as sent) by mistake."""
        self._mine(order_id, user)
        held, held_args = self._held(seen)
        with self.conn:
            cur = self.conn.execute(
                "UPDATE lab_orders SET status='ordered', taken_by=NULL, taken_name=NULL, taken_at=NULL,"
                " eta_kind=NULL, eta_round=NULL, eta_date=NULL, eta_time=NULL, sent_on=NULL, stainer_id=NULL,"
                f" rev=rev+1 WHERE id=? AND status='working'{held}", (order_id, *held_args))
            if cur.rowcount == 0:
                raise LabConflict(self._changed(order_id))
            self.conn.execute("UPDATE lab_order_antibodies SET stainer_id=NULL, staining_by=NULL, staining_name=NULL,"
                              " staining_at=NULL WHERE order_id=?", (order_id,))
            from . import ihc_runs                  # 3a: out of their runs while no control is judged
            ihc_runs.lines_off(self.conn, order_id,
                               [r[0] for r in self.conn.execute("SELECT n FROM lab_order_antibodies WHERE order_id=?",
                                                                (order_id,))])
            self._log(order_id, "vraćeno u naručene", user)

    def finish(self, order_id: int, user, seen: dict | None = None) -> None:
        """„Završeno i predato”: the card becomes green, with who finished it and when it was handed over."""
        o = self._mine(order_id, user)
        if o["kind"] == "sendout":
            raise LabError("Za slanje u spoljnu laboratoriju upišite „Rezultat stigao”.")
        held, held_args = self._held(seen)
        with self.conn:
            cur = self.conn.execute(
                "UPDATE lab_orders SET status='done', done_by=?, done_name=?, done_at=?, rev=rev+1"
                f" WHERE id=? AND status='working'{held}",
                (user.username if user else None, user.display if user else None, _now(), order_id, *held_args))
            if cur.rowcount == 0:
                raise LabConflict(self._changed(order_id))
            # which reagent stained this case: klon and lot as they stand now stay with the order
            self.conn.execute(
                "UPDATE lab_order_antibodies SET"
                " clone=(SELECT a.clone FROM lab_antibodies a WHERE a.id=lab_order_antibodies.antibody_id),"
                " lot=(SELECT a.lot FROM lab_antibodies a WHERE a.id=lab_order_antibodies.antibody_id),"
                " stainer=(SELECT d.name FROM lab_devices d WHERE d.id=lab_order_antibodies.stainer_id)"
                " WHERE order_id=?", (order_id,))
            self.conn.execute("UPDATE lab_orders SET stainer=(SELECT d.name FROM lab_devices d WHERE"
                              " d.id=lab_orders.stainer_id) WHERE id=?", (order_id,))
            from . import ab_usage                  # each slide keeps its volume (Potrošnja antitela)
            ab_usage.freeze(self.conn, order_id)
            from . import ihc_runs                  # 3b: a Histolab special stain joins today's run
            ihc_runs.stain_done(self.conn, o, user)
            self._log(order_id, "završeno i predato", user)

    def impossible(self, order_id: int, user, reason: str, seen: dict | None = None) -> None:
        """„Nije moguće”: e.g. no tissue left in the block. The reason is mandatory; the pathologist sees it.
        A send-out can be closed so before it is sent, too (there is no „Preuzmi” for it)."""
        o = self._mine(order_id, user)
        reason = " ".join((reason or "").split())
        if not reason:
            raise LabError("Upišite razlog.")
        when = ("ordered", "working") if o["kind"] == "sendout" else ("working",)
        self._close(order_id, user, "impossible", when, reason, "nije moguće", held=self._held(seen))

    # ---------------------------------------------------------------- send-outs: „Poslato”, „Rezultat stigao”
    @staticmethod
    def _past_day(text, what: str, not_before: str | None = None) -> str:
        """A day entered for a send-out: today when empty, an earlier day when typed – never a later one."""
        day = parse_date(text) if str(text or "").strip() else today()
        if day > today():
            raise LabError(f"{what} ne može da bude u budućnosti.")
        if not_before and day < not_before:
            raise LabError(f"{what} ne može da bude pre dana kada je materijal poslat ({fmt_date(not_before)}).")
        return day

    def send_out(self, order_id: int, user, *, day: str = "", dest: str = "") -> None:
        """„Poslato”: the material left for the outside laboratory. The card goes to „U radu” with the day it was
        sent and who sent it. day: today when empty; an earlier day may be entered. dest: where it went – it has
        to be known now, even if the doctor left it to the laboratory."""
        o = self._mine(order_id, user)
        if o["kind"] != "sendout":
            raise LabError("Ova kartica nije slanje u spoljnu laboratoriju.")
        day = self._past_day(day, "Datum slanja")
        dest = _line(dest, "Odredište") or (o.get("dest") or "")
        if not dest:
            raise LabError("Upišite kome se materijal šalje.")
        with self.conn:
            cur = self.conn.execute(
                "UPDATE lab_orders SET status='working', taken_by=?, taken_name=?, taken_at=?, sent_on=?, dest=?,"
                " rev=rev+1 WHERE id=? AND status='ordered'",
                (user.username if user else None, user.display if user else None, _now(), day, dest, order_id))
            if cur.rowcount == 0:
                raise LabConflict(self._changed(order_id))
            self._log(order_id, "poslato", user, f"{dest}, {fmt_date(day)}")

    def records_result(self, user, order: dict) -> bool:
        """Who writes down the result of a send-out: the laboratory it went through, the pathologist of the case
        or the administrator."""
        if user is None:
            return True
        if user.can("lab_work") and order["lab"] in user_labs(user):
            return True
        return user.can("lab_order") and self._decides(user, order)

    def _result_of(self, order_id: int, user) -> dict:
        o = self.get(order_id)
        if o is None:
            raise LabConflict("Narudžbenica više ne postoji.")
        if o["kind"] != "sendout":
            raise LabError("Ova kartica nije slanje u spoljnu laboratoriju.")
        if not self.records_result(user, o):
            raise LabError("Rezultat upisuje laboratorija koja je materijal poslala, patolog slučaja ili "
                           "administrator.")
        return o

    def result_arrived(self, order_id: int, user, *, day: str = "", result: str = "",
                       seen: dict | None = None) -> None:
        """„Rezultat stigao”: the outside laboratory answered. The card becomes green, with the day the result
        came, the result in short and who wrote it down. day: today when empty; an earlier day may be entered,
        but not one before the material was sent."""
        o = self._result_of(order_id, user)
        if o["status"] == "ordered":
            raise LabError("Laboratorija još nije upisala da je materijal poslat.")
        text = _result_text(result)
        day = self._past_day(day, "Datum rezultata", o.get("sent_on"))
        held, held_args = self._held(seen)
        with self.conn:
            cur = self.conn.execute(
                "UPDATE lab_orders SET status='done', done_by=?, done_name=?, done_at=?, result_on=?, result=?,"
                f" rev=rev+1 WHERE id=? AND status='working'{held}",
                (user.username if user else None, user.display if user else None, _now(), day, text, order_id,
                 *held_args))
            if cur.rowcount == 0:
                raise LabConflict(self._changed(order_id))
            self._log(order_id, "rezultat stigao", user, f"{fmt_date(day)}: {text}")

    def correct_result(self, order_id: int, user, *, day: str = "", result: str = "",
                       expected_rev: int | None = None) -> bool:
        """A mistyped result or day of a finished send-out is corrected by those who may write it down; the old
        text stays in the log and on the order (result_before), which also says who corrected it last and when –
        a report that already took the old text does not change by itself, so the doctor has to see it.
        expected_rev: the revision the user was looking at. True when something changed."""
        o = self._result_of(order_id, user)
        if o["status"] != "done":
            raise LabConflict(self._changed(order_id))
        text = _result_text(result)
        day = self._past_day(day, "Datum rezultata", o.get("sent_on")) if str(day or "").strip() else o["result_on"]
        if (text, day) == (o["result"], o["result_on"]) and expected_rev in (None, o["rev"]):
            return False
        before = json.dumps([*earlier_results(o), [o["result_on"], o["result"]]], ensure_ascii=False)
        with self.conn:
            cur = self.conn.execute(
                "UPDATE lab_orders SET result_on=?, result=?, corrected_name=?, corrected_at=?, result_before=?,"
                " rev=rev+1 WHERE id=? AND status='done' AND (? IS NULL OR rev=?)",
                (day, text, user.display if user else None, _now(), before, order_id, expected_rev, expected_rev))
            if cur.rowcount == 0:
                raise LabConflict(self._changed(order_id))
            self._log(order_id, "rezultat ispravljen", user,
                      f"{fmt_date(o['result_on'])}: {o['result']} → {fmt_date(day)}: {text}")
        return True

    def _changed(self, order_id: int) -> str:
        o = self.get(order_id)
        if o is None:
            return "Narudžbenica više ne postoji."
        if o["status"] == "proposed":               # still a proposal: its content was changed on another computer
            where = place_text(o, sep=", ")
            return ("Predlog je u međuvremenu izmenjen – sada je: " + analysis_text(o)
                    + (f", {where}" if where else "") + ". Pogledajte ga ponovo.")
        return f"Narudžbenica je u međuvremenu promenjena – sada je: {state_text(o)}."

    # ---------------------------------------------------------------- reading
    def _rows(self, sql: str, args=()) -> list[dict]:
        rows = [dict(r) for r in self.conn.execute(sql, args)]
        if rows:
            ids = [r["id"] for r in rows]
            abs_: dict[int, list[dict]] = {}
            for i in range(0, len(ids), 500):
                part = ids[i:i + 500]
                for a in self.conn.execute(
                        "SELECT order_id, n, antibody_id, name, clone, lot, stainer_id, stainer, staining_by,"
                        " staining_name, staining_at, area, used_ul FROM lab_order_antibodies"
                        " WHERE order_id IN"
                        f" ({','.join('?' * len(part))}) ORDER BY order_id, n", part):
                    abs_.setdefault(a["order_id"], []).append(dict(a))
            expired: dict[int, list] = {}
            paper: dict[int, dict] = {}
            for i in range(0, len(ids), 500):
                part = ids[i:i + 500]
                for e in self.conn.execute(
                        "SELECT order_id, action, detail, name, at FROM lab_log WHERE action IN (?, ?) AND order_id IN"
                        f" ({','.join('?' * len(part))}) ORDER BY id", (EXPIRED_ACTION, PAPER_ACTION, *part)):
                    try:
                        if e["action"] == PAPER_ACTION:
                            d = json.loads(e["detail"] or "{}")
                            paper[e["order_id"]] = {"doctor": d.get("doctor") or "",
                                                    "doctor_user": d.get("doctor_user"), "by": e["name"] or "",
                                                    "at": e["at"]}
                        else:
                            expired[e["order_id"]] = [list(x) for x in json.loads(e["detail"] or "[]")]
                    except (ValueError, TypeError, AttributeError):
                        pass
            ext_ids = [r["id"] for r in rows if r["kind"] == "external"]
            if ext_ids:                                # Spoljašnji materijal: the receipt behind the card
                from . import external
                receipts = external.for_orders(self.conn, ext_ids)
                for r in rows:
                    if r["id"] in receipts:
                        r["external"] = receipts[r["id"]]
            devices = {d["id"]: d["name"] for d in self.conn.execute("SELECT id, name FROM lab_devices")}
            for r in rows:
                r["antibodies"] = abs_.get(r["id"], [])
                r["expired"] = expired.get(r["id"], [])
                r["paper"] = paper.get(r["id"])          # v0.60.1: entered by the laboratory from a paper Uputnica
                r["stainer_name"] = r.get("stainer") or devices.get(r.get("stainer_id"), "")
                for a in r["antibodies"]:
                    a["stainer_name"] = a.get("stainer") or devices.get(a.get("stainer_id"), "")
        return rows

    def get(self, order_id: int) -> dict | None:
        rows = self._rows("SELECT * FROM lab_orders WHERE id=?", (order_id,))
        return rows[0] if rows else None

    def for_case(self, case_id: int | None) -> list[dict]:
        """Orders of one case for the doctor's window: the open ones first, then the closed, newest first."""
        if case_id is None:
            return []
        return self._rows(
            f"SELECT * FROM lab_orders WHERE case_id=? ORDER BY {H.order_sql(only_when=_OPEN_SQL)},"
            " CASE status WHEN 'proposed' THEN 0 WHEN 'working' THEN 1 WHEN 'ordered' THEN 2 ELSE 3 END, id DESC",
            (case_id,))

    def overview(self, user, own: tuple[str, list] = ("", []), open_only: bool = False,
                 limit: int = 1000) -> list[dict]:
        """„Laboratorija” in the doctor's toolbar: the orders of the cases he sees and those he made himself
        (the administrator: all). own: CaseDB._own(user, "c.") – the condition on the cases table."""
        where, args = [], []
        if user is not None and not user.can("see_all"):
            mine = "o.ordered_by=? OR o.proposed_by=? OR o.pathologist_user=?"
            args += [user.username] * 3
            if own[0]:
                mine += f" OR (c.id IS NOT NULL AND {own[0]})"
                args += list(own[1])
            where.append(f"({mine})")
        if open_only:
            where.append("o.status IN ('proposed', 'ordered', 'working')")
        return self._rows(
            "SELECT o.* FROM lab_orders o LEFT JOIN cases c ON c.id = o.case_id"
            + (" WHERE " + " AND ".join(where) if where else "")
            + f" ORDER BY {H.order_sql('o.', _OPEN_SQL.replace('status', 'o.status'))},"
              " CASE o.status WHEN 'proposed' THEN 0 WHEN 'working' THEN 1 WHEN 'ordered' THEN 2 ELSE 3 END,"
              " o.id DESC LIMIT ?", (*args, limit))

    def waiting(self, user, own: tuple[str, list] = ("", [])) -> int:
        """Proposals of residents that wait for this pathologist's confirmation (on the cases he sees)."""
        if user is not None and not user.can("lab_order"):
            return 0
        sql = "SELECT COUNT(*) FROM lab_orders o JOIN cases c ON c.id = o.case_id WHERE o.status='proposed'"
        if user is not None and not user.can("see_all") and own[0]:
            return self.conn.execute(f"{sql} AND {own[0]}", own[1]).fetchone()[0]
        return self.conn.execute(sql).fetchone()[0]

    def board(self, lab: str = "both", done_day: str | None = None, done_number: str = "",
              limit: int = 300) -> dict:
        """The laboratory's three columns: {"ordered": [...], "working": [...], "done": [...], "total": {...}}.
        lab: imuno | histo | cyto, both (Imunolab and Histolab) or all. The right column holds what was finished on done_day (today when None), or –
        when a PH number or a patient ID is given – the finished orders of that case or patient of any day.
        A column shows at most `limit` cards (the oldest open ones, the last finished ones); "total" says how
        many there are, so that the board can tell when some are not shown."""
        labs = (lab,) if lab in LABS else BOTH if lab == "both" else tuple(LABS)
        mark = ",".join("?" * len(labs))
        out: dict = {}
        total: dict[str, int] = {}
        # in „U radu” the send-outs that wait for a result (for weeks) come after the cards that are in work
        for key, order in (("ordered", "ordered_at"), ("working", "kind = 'sendout', taken_at")):
            out[key] = self._rows(f"SELECT * FROM lab_orders WHERE status=? AND lab IN ({mark})"
                                  f" ORDER BY {H.order_sql()}, {order}, id LIMIT ?", (key, *labs, limit))
            total[key] = len(out[key]) if len(out[key]) < limit else self.conn.execute(
                f"SELECT COUNT(*) FROM lab_orders WHERE status=? AND lab IN ({mark})", (key, *labs)).fetchone()[0]
        closed = "COALESCE(done_at, closed_at)"
        text = done_number.strip()
        whole = re.fullmatch(r"0*(\d+)\s*[/_-]\s*(\d+)", text)                # 1234/26, also typed as 1234-26
        closed_in = f"status IN ('done', 'impossible') AND lab IN ({mark})"
        if whole:               # a whole PH number is that case only: 1/26 is not 11/26 or 21/26 (0001/26 is)
            same = re.compile(rf"(?<!\d)0*{whole.group(1)}/{whole.group(2)}(?!\d)")
            # every card that holds the number is looked at (three short columns), so that newer cards of the
            # look-alike numbers cannot push this case out; only the cards that are shown are then read whole
            # that look reads every finished card, so its answer is kept until something changes in the register
            # (stamp): the board reloads for other reasons too (the temperatures, a forced reload)
            key = (self.stamp(), labs, text)
            if self._done_ids is not None and self._done_ids[0] == key:
                ids = self._done_ids[1]
            else:
                ids = [r[0] for r in self.conn.execute(
                    f"SELECT id, case_number, patient_id, num FROM lab_orders WHERE {closed_in}"
                    f" AND (case_number LIKE ? OR num LIKE ? OR patient_id = ?)"     # schema 22: a number of a range
                    f" ORDER BY {H.order_sql()}, {closed} DESC, id DESC",
                    (*labs, f"%{whole.group(1)}/{whole.group(2)}%", f"%{whole.group(1)}/{whole.group(2)}%", text))
                       if r[2] == text or same.search(r[1] or "") or same.search(r[3] or "")]
                self._done_ids = (key, ids)
            total["done"] = len(ids)
            ids = ids[:limit]
            done = self._rows(f"SELECT * FROM lab_orders WHERE id IN ({','.join('?' * len(ids))})"
                              f" ORDER BY {H.order_sql()}, {closed} DESC, id DESC", ids) if ids else []
        else:
            if text:                                  # schema 22: a number of a range finds its orders too
                cond, args = "(case_number LIKE ? OR num LIKE ? OR patient_id = ?)", [f"%{text}%", f"%{text}%", text]
            else:
                cond, args = f"substr({closed}, 1, 10) = ?", [done_day or date.today().isoformat()]
            where = f"{closed_in} AND {cond}"
            done = self._rows(f"SELECT * FROM lab_orders WHERE {where} ORDER BY {H.order_sql()}, {closed} DESC, id DESC"
                              " LIMIT ?",
                              (*labs, *args, limit))
            total["done"] = len(done) if len(done) < limit else self.conn.execute(
                f"SELECT COUNT(*) FROM lab_orders WHERE {where}", (*labs, *args)).fetchone()[0]
        out["done"] = done
        out["total"] = total
        return out

    # ---------------------------------------------------------------- the register (administrator)
    def registry(self, date_from: str | None = None, date_to: str | None = None) -> tuple[list[str], list[list]]:
        """One row per order that reached the laboratory, in the order of the specification: patient ID, PH
        number, pathologist (+ organ, block); a column for every analysis; the data of the card; and the
        antibodies as columns at the end. Cells are str, int, datetime or None."""
        where, args = ["ordered_at IS NOT NULL"], []
        if date_from:
            where.append("substr(ordered_at, 1, 10) >= ?")
            args.append(date_from)
        if date_to:
            where.append("substr(ordered_at, 1, 10) <= ?")
            args.append(date_to)
        orders = self._rows(f"SELECT * FROM lab_orders WHERE {' AND '.join(where)} ORDER BY ordered_at, id", args)
        services = self.services(active_only=False)
        used = {a["antibody_id"] for o in orders for a in o["antibodies"]}
        antibodies = [a for a in self.antibodies(active_only=False) if a["active"] or a["id"] in used]
        known = {a["id"] for a in antibodies}
        extra = sorted({a["name"] for o in orders for a in o["antibodies"] if a["antibody_id"] not in known},
                       key=natural_key)                       # ordered once, the row is gone: keep its name
        names = [s["name"].casefold() for s in services]          # the same analysis in both laboratories: say which
        header = (["ID pacijenta", "PH broj", "Patolog", "Organ", "Kalup"]
                  + [s["name"] + (f" ({LABS[s['lab']]})" if names.count(s["name"].casefold()) > 1 else "")
                     for s in services]
                  + ["Naručeno", "Naručio", "Predložio", "Sa uputnice", "Slanje", "Laboratorija", "Preuzeo", "Preuzeto", "Predviđeno",
                     "Stainer", "Završio", "Završeno i predato", "Stanje", "Razlog", "Zatvorio", "Zatvoreno"]
                  + list(SENDOUT_COLUMNS) + [a["name"] for a in antibodies] + extra)
        rows = []
        for o in orders:
            cells: list = [o["patient_id"] or "", o["case_number"], o["pathologist"] or "", o["organ"] or "",
                           block_cell(o)]
            for s in services:
                if s["id"] != o["service_id"]:
                    cells.append(None)
                elif o["kind"] == "levels":
                    cells.append(o["levels"])
                elif o["kind"] == "reserve":
                    cells.append(o["reserve"] or "")
                elif o["kind"] == "antibodies":
                    cells.append(len(o["antibodies"]))
                else:
                    cells.append(1)
            cells += [_dt(o["ordered_at"]), o["ordered_name"] or "", o["proposed_name"] or "",
                      ((o["paper"] or {}).get("doctor") or o["pathologist"] or "da") if o.get("paper") else "",
                      "elektronski i odštampano" if o["printed_at"] else "elektronski", LABS.get(o["lab"], o["lab"]),
                      o["taken_name"] or "", _dt(o["taken_at"]), eta_text(o, relative=False),
                      stainer_text(o) if o["kind"] == "antibodies" else "", o["done_name"] or "",
                      _dt(o["done_at"]), status_text(o), o["reason"] or "",
                      o["closed_name"] or "", _dt(o["closed_at"]),       # nije moguće / otkazano: who and when
                      o["dest"] or "", MATERIAL.get(o["material"] or "", ""), o["request"] or "",   # send-outs
                      _day(o["sent_on"]), _day(o["result_on"]), o["result"] or ""]
            mine = {a["antibody_id"] for a in o["antibodies"]}
            gone = {a["name"] for a in o["antibodies"] if a["antibody_id"] not in known}
            cells += [1 if a["id"] in mine else None for a in antibodies] + [1 if n in gone else None for n in extra]
            rows.append(cells)
        return header, rows

    def registry_antibodies(self, date_from: str | None = None,
                            date_to: str | None = None) -> tuple[list[str], list[list]]:
        """The second sheet of the register: one row per antibody of an order of the same period – which klon
        and which lot stained which case. Klon and lot are those the antibody had when the card was finished,
        so they are empty for an order that is not finished yet."""
        where, args = ["o.ordered_at IS NOT NULL"], []
        if date_from:
            where.append("substr(o.ordered_at, 1, 10) >= ?")
            args.append(date_from)
        if date_to:
            where.append("substr(o.ordered_at, 1, 10) <= ?")
            args.append(date_to)
        header = ["PH broj", "ID pacijenta", "Kalup", "Antitelo", "Klon", "Lot", "Stainer", "Završeno i predato",
                  "Stanje", "Rezultat", "Procenat", "Intenzitet", "Napomena"]
        # the stainer of the line: its own (an order split across machines), else the order's – the name copied
        # at „Završeno i predato”, or the device's present name while the card is in work
        # v0.49: the result the pathologist wrote for the line (ihc_results; the report says it as „Imunofenotip”)
        from . import ihc
        rows = [[r["case_number"], r["patient_id"] or "", block_cell(r), r["name"], r["clone"] or "",
                 r["lot"] or "", r["stainer"] or "", _dt(r["done_at"]), STATUS.get(r["status"], r["status"]),
                 ihc.result_label(r["result"]), r["percent"], ihc.intensity_label(r["intensity"]), r["note"] or ""]
                for r in self.conn.execute(                                                 # never a send-out
                    "SELECT o.case_number, o.patient_id, o.block, o.num, o.done_at, o.status, a.name, a.clone, a.lot,"
                    " COALESCE(a.stainer, (SELECT d.name FROM lab_devices d WHERE d.id = a.stainer_id),"
                    " o.stainer, (SELECT d.name FROM lab_devices d WHERE d.id = o.stainer_id)) AS stainer,"
                    " x.result, x.percent, x.intensity, x.note"
                    " FROM lab_order_antibodies a JOIN lab_orders o ON o.id = a.order_id"
                    " LEFT JOIN ihc_results x ON x.order_id = a.order_id AND x.n = a.n"
                    f" WHERE {' AND '.join(where)} ORDER BY o.ordered_at, o.id, a.n", args)]
        return header, rows


# send-outs in the register: for such an order „Preuzeo” / „Preuzeto” say who wrote „Poslato” and when, and
# „Završio” / „Završeno i predato” who wrote down the result and when
SENDOUT_COLUMNS = ("Odredište", "Šalje se", "Tražena analiza", "Poslato", "Rezultat stigao", "Rezultat")


def _dt(iso: str | None):
    try:
        return datetime.fromisoformat(iso) if iso else None
    except ValueError:
        return None


def _day(iso: str | None):
    try:
        return date.fromisoformat(iso) if iso else None
    except ValueError:
        return None


def cell_text(v) -> str:
    """A register cell as text (the table in the window)."""
    if v is None:
        return ""
    if isinstance(v, datetime):
        return f"{v:%d.%m.%Y. %H:%M}"
    if isinstance(v, date):
        return f"{v:%d.%m.%Y.}"
    return str(v)


def registry_to_xlsx(path: str | Path, header: list[str], rows: list[list], more=()) -> None:
    """The register as an Excel workbook: numbers stay numbers, times stay times, the patient ID stays text.
    more: further sheets as (title, header, rows, frozen cell) – e.g. the antibodies with klon and lot."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    sheets = [("Evidencija laboratorije", header, rows, "F2"),   # patient, PH number, pathologist, organ, block stay
              *more]
    for n, (title, head, body, frozen) in enumerate(sheets):
        ws = wb.active if n == 0 else wb.create_sheet()
        ws.title = title
        ws.append(head)
        for c in ws[1]:
            c.font = Font(bold=True)
            c.alignment = Alignment(vertical="top", wrap_text=True)
            if isinstance(c.value, str) and c.value.startswith("="):   # an analysis or an antibody named „=…”
                c.data_type = "s"                                      # is a title, not a formula
        for r in body:
            ws.append(r)
        for row in ws.iter_rows(min_row=2):
            for c in row:
                if isinstance(c.value, datetime):
                    c.number_format = "DD.MM.YYYY HH:MM"
                elif isinstance(c.value, date):
                    c.number_format = "DD.MM.YYYY"
                elif isinstance(c.value, str):
                    c.number_format = "@"                  # text: a patient ID or a lot keeps its leading zeros
                    if c.value.startswith("="):            # a reason or a block typed as „=…” is text, not a formula
                        c.data_type = "s"
        ws.freeze_panes = frozen
        for i, h in enumerate(head, 1):
            longest = max([len(str(h))] + [len(cell_text(r[i - 1])) for r in body[:300]])
            ws.column_dimensions[get_column_letter(i)].width = max(6, min(longest + 2, 42))
    wb.save(path)


# ---------------------------------------------------------------- a list read from a file (antibodies)
IMPORT_SUFFIXES = (".txt", ".csv", ".tsv", ".xlsx", ".xlsm")
IMPORT_MAX_BYTES = 5_000_000
HEADER_ROWS = 6                     # a header row is looked for this far down: a title of the list may stand above it
_HEADER_WORDS = ("antitel", "antibod", "naziv", "name", "marker")        # the title of the column of names
_TITLE_WORDS = _HEADER_WORDS + ("klon", "clone", "razbla", "dilution", "proizvođač", "proizvodjac", "manufacturer",
                                "r.br", "r. br", "red.br", "red. br", "redni", "kataloš", "katalos", "catalog",
                                "napomena")                               # … of any column
_CAPTION_WORDS = ("spisak", "lista", "popis", "antitela", "antibodies")   # the title of the whole list
_LETTER = re.compile(r"[^\W\d_]")
_MARKER = re.compile(r"^\s*(?:\d{1,3}[.)]|[•·*–—-])\s+")                # „1. ”, „2) ”, „- ”, „• ” typed before a name


def clean_name(cell) -> str:
    """A name as it was typed in a list: without the numbering or the bullet in front, spaces tidied."""
    return " ".join(_MARKER.sub("", str(cell or "")).split())


def _decode(raw: bytes) -> str:
    """A text file as Windows programs write it: UTF-8 (with or without the mark), UTF-16 (Excel's „Unicode
    tekst”), or the Central European code page of older programs."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    for enc in ("utf-8-sig", "cp1250"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return " ".join(str(v).split())


def _read_xlsx(path: Path, max_rows: int, max_cols: int) -> list[tuple[str, list[list[str]]]]:
    """Every visible sheet of the workbook: (its name, its rows)."""
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        return [(ws.title, [[_cell(v) for v in row]
                            for row in ws.iter_rows(max_row=max_rows, max_col=max_cols, values_only=True)])
                for ws in wb.worksheets if getattr(ws, "sheet_state", "visible") == "visible"]
    finally:
        wb.close()                                  # read-only mode keeps the file open – Windows would lock it


def _read_text(path: Path, suffix: str, max_rows: int, max_cols: int) -> list[list[str]]:
    lines = [ln for ln in _decode(path.read_bytes()).splitlines() if ln.strip()][:max_rows]
    for delim in ("\t", ";", "," if suffix == ".csv" or len(lines) == 1 else None):   # one line: „ER, PR, HER2”
        if delim and any(delim in ln for ln in lines):
            return [[" ".join(c.split()) for c in row[:max_cols]] for row in csv.reader(lines, delimiter=delim)]
    return [[" ".join(ln.split())] for ln in lines]


def read_tables(path: str | Path, max_rows: int = 5000, max_cols: int = 40) -> list[dict]:
    """The lists in a file: [{"name", "rows"}], rows of text cells. Excel (.xlsx): one per sheet that holds
    names, "name" is the sheet's. Text (.txt, .csv): one, one row per line, cells split at tabs or semicolons
    (at commas in a .csv that has neither, and in a list written in a single line)."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".xls":
        raise LabError("Stari Excel format (.xls) se ne čita. U Excelu izaberite „Sačuvaj kao” i tip „Excel radna "
                       "sveska (.xlsx)”, pa uvezite taj fajl.")
    if suffix not in IMPORT_SUFFIXES:
        raise LabError("Spisak se uvozi iz tekstualnog fajla (.txt, .csv) ili iz Excela (.xlsx).")
    excel = suffix in (".xlsx", ".xlsm")
    try:
        if path.stat().st_size > IMPORT_MAX_BYTES:
            raise LabError("Fajl je prevelik za spisak antitela. Sačuvajte samo list sa spiskom u poseban fajl "
                           "(.xlsx ili .txt), pa uvezite taj fajl.")
        sheets = (_read_xlsx(path, max_rows, max_cols) if excel else
                  [("", _read_text(path, suffix, max_rows, max_cols))])
    except LabError:
        raise
    except FileNotFoundError:
        raise LabError("Fajl ne postoji – premešten je ili obrisan. Izaberite ga ponovo.") from None
    except PermissionError:
        raise LabError("Fajl ne može da se otvori. Ako je otvoren u Excelu, zatvorite ga pa pokušajte "
                       "ponovo.") from None
    except OSError as e:                    # the share or the disk is away
        raise LabError("Fajl trenutno ne može da se pročita (disk ili mreža). Pokušajte ponovo.") from e
    except Exception as e:  # noqa: BLE001 - a damaged file: say what to do, no traceback and no English
        raise LabError("Fajl nije ispravna Excel radna sveska. Otvorite ga u Excelu i sačuvajte ponovo kao „Excel "
                       "radna sveska (.xlsx)”, pa uvezite taj fajl." if excel else
                       "Fajl ne može da se pročita kao tekst. Sačuvajte spisak kao „Običan tekst (.txt)” ili kao "
                       "Excel (.xlsx), pa uvezite taj fajl.") from e
    tables = []
    for name, rows in sheets:
        for r in rows:
            while r and not r[-1]:                  # Excel pads the rows to the width of the sheet
                r.pop()
        rows = [r for r in rows if any(r)]
        if any(_is_name(c) for r in rows for c in r):
            tables.append({"name": name, "rows": rows})
    if not tables:
        raise LabError("U fajlu nema nijednog naziva. Izaberite fajl u kome je spisak antitela – po jedan naziv "
                       "u redu ili u jednoj koloni.")
    return tables


def best_table(tables: list[dict]) -> int:
    """The sheet the preview starts with: the one that says it is a list of antibodies (in a column title or in
    the sheet's name), else one with a titled column of names, else the one with the most names."""
    def score(t: dict) -> tuple:
        rows = t["rows"]
        column, skip = guess_import(rows)
        head = rows[skip - 1] if skip else []
        title = head[column].casefold() if column is not None and column < len(head) else ""
        says = any(w in title or w in t["name"].casefold() for w in ("antitel", "antibod"))
        return (2 if says else 1 if title else 0, len(names_from(rows, column, skip)))
    return max(range(len(tables)), key=lambda i: (score(tables[i]), -i))


def read_table(path: str | Path, max_rows: int = 5000, max_cols: int = 40) -> list[list[str]]:
    """The list in a file as rows of text cells – of a workbook with several sheets, the best_table()."""
    tables = read_tables(path, max_rows, max_cols)
    return tables[best_table(tables)]["rows"]


def _is_name(cell: str) -> bool:
    return bool(_LETTER.search(cell or ""))         # a row number or a dilution is not a name


def _is_title(cell: str, words: tuple = _TITLE_WORDS) -> bool:
    """A column title – „Antitelo”, „Naziv antitela”, „Klon”, „R.br.”: a few words that start with a title word
    and hold no digits. „ER (klon SP1)” and „klon 1E2” are data, however they mention a clone."""
    c = (cell or "").casefold().strip(" .:–-")
    return (bool(c) and not any(ch.isdigit() for ch in c) and len(c.split()) <= 3
            and any(c.startswith(w) for w in words))


def _is_header(cell: str) -> bool:
    return _is_title(cell, _HEADER_WORDS)           # the title of the column that holds the names


def _is_caption(row: list[str]) -> bool:
    """The title of the whole list in a row of its own: „Spisak antitela – Imunolab 2026”."""
    cells = [c for c in row if c]
    return len(cells) == 1 and cells[0].casefold().startswith(_CAPTION_WORDS)


def column_letter(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def text_columns(rows: list[list[str]]) -> list[dict]:
    """Columns that hold names: [{index, letter, count, first}], in the order of the file."""
    out = []
    for i in range(max((len(r) for r in rows), default=0)):
        cells = [r[i] for r in rows if i < len(r) and _is_name(r[i])]
        if cells:
            out.append({"index": i, "letter": column_letter(i), "count": len(cells), "first": cells[0]})
    return out


def guess_import(rows: list[list[str]]) -> tuple[int | None, int]:
    """(column, skip) to start the preview with: the column that holds the names (None = every cell of the
    table) and how many rows at the top are titles and are left out. A column whose title says „Antitelo”,
    „Naziv”… wins – the title is looked for in the first HEADER_ROWS rows, because the name of the whole list
    often stands above it. A single row is a list written in one line. Otherwise: the first column that is full
    of text (a column of row numbers is not), below any rows that are titles."""
    cols = text_columns(rows)
    if len(rows) > 1:
        for i, row in enumerate(rows[:HEADER_ROWS]):
            for c in cols:
                j = c["index"]
                if j < len(row) and _is_header(row[j]) and any(_is_name(r[j]) for r in rows[i + 1:] if j < len(r)):
                    return j, i + 1
    if len(rows) == 1 or not cols:
        return None, 0
    skip = 0
    for i, row in enumerate(rows[:min(HEADER_ROWS, len(rows) - 1)]):      # „Klon”, „Razblaženje”… or a caption
        if _is_caption(row) or any(_is_title(cell) for cell in row):
            skip = i + 1
    cols = text_columns(rows[skip:]) or cols
    most = max(c["count"] for c in cols)
    return next(c["index"] for c in cols if c["count"] * 2 >= most), skip


# Titles of the columns that hold an antibody's data: the first word of the title, or how the title begins.
_DETAIL_TITLES = {
    "clone": (("klon", "clone"), ()),
    "maker": ((), ("proizvođ", "proizvod", "manufactur", "vendor", "dobavlja", "firma")),
    "lot": (("lot", "serija", "šarža", "sarza", "batch"), ("broj lota", "br. lota", "serijski")),
    "expires": (("rok", "exp", "expiry", "expires", "expiration", "valid"),
                ("važi", "vazi", "istek", "ističe", "istice", "datum iste", "upotrebljiv", "use by", "best before")),
}


def _tidy(cell) -> str:
    return " ".join(str(cell or "").split())


def _title_field(cell: str) -> str | None:
    """Which of klon / proizvođač / lot / rok trajanja a column title names, if any."""
    c = (cell or "").casefold().strip(" .:–-")
    if not c or len(c) > 40:
        return None
    first = re.split(r"[\s./:()\-]+", c)[0]
    for field, (words, stems) in _DETAIL_TITLES.items():
        if first in words or any(c.startswith(stem) for stem in stems):
            return field
    return None


def data_columns(rows: list[list[str]], skip: int = 0) -> list[dict]:
    """Every column that holds something below the title rows: [{index, letter, title}], in the order of the
    file – for choosing the columns of klon, proizvođač, lot and rok trajanja. title: what the header row (the
    last title row) says, else the first value of the column."""
    head = rows[skip - 1] if 0 < skip <= len(rows) else []
    out = []
    for i in range(max((len(r) for r in rows), default=0)):
        cells = [r[i] for r in rows[int(skip):] if i < len(r) and r[i]]
        if cells:
            out.append({"index": i, "letter": column_letter(i),
                        "title": (head[i] if i < len(head) else "") or cells[0]})
    return out


def guess_details(rows: list[list[str]], skip: int, column: int | None = None) -> dict[str, int]:
    """{field: column} for klon, proizvođač, lot and rok trajanja, told by the titles of the header row – the
    last title row above the names (row skip - 1). Without a header row there is nothing to tell the columns
    by, and the user picks them. column: the column of the names, never taken for a detail."""
    if not skip or skip > len(rows):
        return {}
    out: dict[str, int] = {}
    for j, cell in enumerate(rows[skip - 1]):
        field = _title_field(cell)
        if field and field not in out and j != column:
            out[field] = j
    return out


def rows_from(rows: list[list[str]], column: int, skip: int = 0, details: dict | None = None) -> list[dict]:
    """One antibody per row of the names column, with what the columns named in `details` ({field: column})
    hold for it: [{"name", "clone", …}] – the input of Lab.check_antibody_rows. A name that repeats keeps its
    first row – one lot per antibody; "more": True marks it when a later row gives other data for it (a list
    with a row for every vial), so that the preview can say so. Numbering typed in front of a name is left out."""
    out, first = [], {}
    for r in rows[int(skip):]:
        name = clean_name(r[column]) if 0 <= column < len(r) else ""
        if not _is_name(name):
            continue
        item = {"name": name}
        for field, j in (details or {}).items():
            if j is not None and 0 <= j < len(r) and j != column:
                item[field] = r[j]
        kept = first.setdefault(name.casefold(), item)
        if kept is item:
            out.append(item)
        elif any(_tidy(item.get(f)) not in ("", _tidy(kept.get(f))) for f in DETAILS):
            kept["more"] = True
    return out


def names_from(rows: list[list[str]], column: int | None = None, skip: int = 0,
               commas: bool = False) -> list[str]:
    """The names in one column (or, column None, in every cell, row by row). skip: that many rows at the top
    are titles and are left out. Numbering typed in front of a name („1. ER”) is left out too. commas: a cell
    may hold several names separated by commas („ER, PR, HER2”)."""
    out, seen = [], set()
    for r in rows[int(skip):]:
        for cell in (r if column is None else r[column:column + 1]):
            for part in (cell.split(",") if commas else (cell,)):
                name = clean_name(part)
                if _is_name(name) and name.casefold() not in seen:
                    seen.add(name.casefold())
                    out.append(name)
    return out
