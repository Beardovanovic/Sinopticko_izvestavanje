"""Centar za imidžing dijagnostiku: the biopsy order to pathology (Uputnica za biopsiju), no Qt here.

The radiologist orders a biopsy (core, vacuum, lymph node, surgical) or a fine-needle aspiration (cytology) of one
finding of a saved BI-RADS report. The order gets its own number IMG-nnnn/yy, counted per year (Bojan, 29 Nov 2026),
and is printed on A4 with the patient ID as a Code 128 bar code, with a sticker for the container. The pathologist
picks the protocol (only a suggestion is sent). Tracking (Administrator only):

    Popunjeno (saved)  ->  Biopsirano (the time the sample was taken is written)  ->  Primljeno u laboratoriji

The laboratory technician who accepts the sample confirms it with their own Sinoptik sign-in password, so the
record says who took it over. More steps (the PH number and so on) come later.

Like the reports (imaging.py) the orders live in tables of the shared database made when they are first needed
(imaging_orders, imaging_order_log), so no schema version is needed. Only the hospital patient ID, never a name.

Stable API for the windows:
    OrderStore(conn): new_for(report, n) / save(order, user) / get(id) / of_report(id) / of_patient(pid)
                      / board(day, search) / receive(id, users, username, password, count, note)
                      / cancel(id, user, reason) / undo_receive(id, user, reason) / stamp() / log(id)
    number_text(order) / stage(order) / order_missing(order) / cold_ischaemia(order) / finding_label(report, f)
    order_lines(order, names) / label_lines(order)
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, datetime, timedelta

from . import storage
from . import hitno as H
from . import imaging as I

ORDER_PREFIX = "IMG"

# ---------------------------------------------------------------- the fields of the order (approved design v2)
FNA = "Aspiracija tankom iglom (citologija)"
SURGICAL = "Hirurška biopsija"
PROCEDURES = ["Iglena biopsija (core)", "Vakuumska biopsija (VAB)", "Biopsija limfnog čvora (core)", FNA, SURGICAL]
GUIDANCE = ["Ultrazvuk", "Stereotaksija (DM)", "Tomosinteza", "MR"]
NEEDLES = ["14 G", "16 G", "18 G", "21 G", "22 G", "25 G", "VAB 7 G", "VAB 9 G", "VAB 11 G"]
PROTOCOL_DEFAULT = "Bira patolog (predlog: dojka – biopsija)"
PROTOCOL_CYTOLOGY = "Citologija (bez CAP protokola)"
PROTOCOL_LN = "Limfni čvor (netumorski obrazac)"
PROTOCOLS = [PROTOCOL_DEFAULT, PROTOCOL_CYTOLOGY, "Dojka – invazivni karcinom (biopsija)", "Dojka – DCIS (biopsija)",
             PROTOCOL_LN]
# B1 (Bojan, 2 Dec 2026): a breast tissue biopsy is reported only on a CAP breast biopsy protocol, a lymph node core
# also on a lymph node template, a breast FNA only on the breast cytology template cy_breast (task B, 5 Dec 2026;
# order_links.allowed_for_order holds the same rule for cases)
PROTOCOLS_BREAST = (PROTOCOL_DEFAULT, PROTOCOLS[2], PROTOCOLS[3])
FORMALIN = "10 % puferisani formalin"
COLD_ISCHAEMIA_MAX = 60       # minutes from taking the sample to formalin (ASCO/CAP breast guideline: within 1 h)

WHAT = [
    I.Field("o_procedure", "Vrsta biopsije", "combo", tuple(PROCEDURES)),
    I.Field("o_guidance", "Navođenje", "radio", tuple(GUIDANCE)),
    I.Field("o_needle", "Igla", "combo", tuple(NEEDLES)),
    I.Field("o_cores", "Broj uzoraka (cilindara)", "num"),
    I.Field("o_calc", "Kalcifikati na radiografiji uzoraka", "radio", ("Prisutni", "Nisu prisutni", "Nije rađeno")),
    I.Field("o_clip", "Marker (klips) postavljen", "radio", ("Da", "Ne")),
    I.Field("o_protocol", "Protokol patologije", "combo", tuple(PROTOCOLS)),
]
FIXATION = [
    I.Field("o_fixative", "Fiksativ", "radio", (FORMALIN, "Drugo (navesti)")),
    I.Field("o_fixative_other", "Drugi fiksativ", "text"),
]
CYTOLOGY = [
    I.Field("o_passes", "Broj prolaza (punkcija)", "num"),
    I.Field("o_smears", "Broj razmaza (pločica)", "num"),
    I.Field("o_smear_fix", "Fiksacija razmaza", "check", ("Osušeni na vazduhu", "Alkohol 95 %", "Sprej fiksativ")),
    I.Field("o_rinse", "Ispirak igle / tečna citologija / ćelijski blok", "check",
            ("Ispirak igle", "Tečna citologija", "Ćelijski blok")),
    I.Field("o_aspirate", "Izgled aspirata", "radio", ("Bistra tečnost", "Mutna tečnost", "Krvav", "Bez tečnosti")),
]
CLINICAL = [I.Field("o_clinical", "Klinički podaci za patologa", "text")]
ALL_FIELDS = {f.key: f for f in WHAT + FIXATION + CYTOLOGY + CLINICAL}
CORE_ONLY = ("o_cores", "o_calc", "o_clip", "o_fixative", "o_fixative_other")      # not on a cytology order
FNA_ONLY = tuple(f.key for f in CYTOLOGY)

STAGES = {"ordered": "Popunjeno – čeka biopsiju", "biopsied": "Biopsirano – čeka prijem u laboratoriji",
          "received": "Primljeno u laboratoriji", "cancelled": "Poništeno"}
STEPS = ("Popunjeno", "Biopsirano", "Primljeno u lab.")
LATER_STEP = "dodaje se kasnije"


class OrderError(I.ImagingError):
    pass


class OrderConflict(OrderError):
    """Someone saved the order since it was opened."""


def is_fna(order: dict) -> bool:
    return (order.get("answers") or {}).get("o_procedure") == FNA


def number_text(order: dict) -> str:
    """'IMG-0042/26'; '' for an order not saved yet."""
    if not order.get("seq") or not order.get("year"):
        return ""
    return f"{ORDER_PREFIX}-{int(order['seq']):04d}/{int(order['year']) % 100:02d}"


_NUMBER_RE = re.compile(rf"\s*{ORDER_PREFIX}\s*-?\s*(\d{{1,4}})\s*/\s*(\d{{2}})\s*", re.I)


def parse_number(text: str) -> tuple[int, int] | None:
    """'IMG-0042/26', 'img 42/26' -> (2026, 42); None when it is no order number."""
    m = _NUMBER_RE.fullmatch(text or "")
    if not m or int(m.group(1)) == 0:
        return None
    return 2000 + int(m.group(2)), int(m.group(1))


def stage(order: dict) -> str:
    if order.get("status") == "cancelled":
        return "cancelled"
    if order.get("received_at"):
        return "received"
    if order.get("taken_at"):
        return "biopsied"
    return "ordered"


def _dt(iso: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(iso) if iso else None
    except ValueError:
        return None


def when(iso: str | None, year: bool = True) -> str:
    d = _dt(iso)
    if d is None:
        return ""
    return f"{d:%d.%m.%Y. %H:%M}" if year else f"{d:%d.%m. %H:%M}"


def cold_ischaemia(order: dict) -> int | None:
    """Minutes from taking the sample to formalin; None when either time is missing or for cytology."""
    t, f = _dt(order.get("taken_at")), _dt(order.get("formalin_at"))
    if t is None or f is None or is_fna(order):
        return None
    return int((f - t).total_seconds() // 60)


def cold_ischaemia_text(order: dict) -> tuple[str, str]:
    """(text, tone) for the line under the times: ok up to COLD_ISCHAEMIA_MAX minutes, warn above."""
    m = cold_ischaemia(order)
    if m is None:
        return ("Upišite vreme uzimanja uzorka i vreme stavljanja u formalin (hladna ishemija do "
                f"{COLD_ISCHAEMIA_MAX} min). Trajanje fiksacije upisuje laboratorija.", "muted")
    if m < 0:
        return "Vreme stavljanja u formalin je pre vremena uzimanja uzorka – proverite vremena.", "alarm"
    if m > COLD_ISCHAEMIA_MAX:
        return (f"Hladna ishemija: {m} min – duže od {COLD_ISCHAEMIA_MAX} min. Navedite razlog u kliničkim podacima; "
                "patolog to beleži uz HER2 i hormonske receptore.", "warn")
    return (f"Hladna ishemija: {m} min (do {COLD_ISCHAEMIA_MAX} min je u redu). Trajanje fiksacije upisuje "
            "laboratorija.", "ok")


def in_formalin_text(order: dict, now: datetime | None = None) -> str:
    """„U formalinu od 09:40 · 1 h 25 min” while the sample waits for the laboratory."""
    f = _dt(order.get("formalin_at"))
    if f is None or order.get("received_at") or is_fna(order):
        return ""
    mins = max(0, int(((now or datetime.now()) - f).total_seconds() // 60))
    h, m = divmod(mins, 60)
    return f"U formalinu od {f:%H:%M} · " + (f"{h} h {m} min" if h else f"{m} min")


# ---------------------------------------------------------------- the finding
def _finding(report: dict, n) -> dict | None:
    for f in report.get("findings") or []:
        if f.get("n") == n:
            return f
    return None


_SIZE = I.Field("size_mm", "Veličina", "mm3")


def finding_label(report: dict, f: dict) -> str:
    """„Nalaz 1 – masa, desno 10 h, 30 mm od bradavice, 14 × 11 × 12 mm, BI-RADS 4C” (the combo and the cards)."""
    v = f.get("values") or {}
    kind = f.get("kind") or ""
    parts = [kind.lower() or "nalaz"]
    if kind == I.LN_KIND:
        side = {"R": "desno", "L": "levo"}.get(report.get("side"), "")
        if I._filled(v.get("ln_basin")):
            parts.append(f"{side} – {I._lc(v['ln_basin'])}".strip(" –"))
    else:
        place = I.SIDE_ADVERB.get(report.get("side"), "")
        if I._filled(v.get("clock")):
            place += f" {v['clock']}"
        elif I._filled(v.get("quadrant")):
            place += f" {I._short_quadrant(v['quadrant'])}"
        parts.append(place.strip())
        if I._filled(v.get("nipple_mm")):
            parts.append(f"{v['nipple_mm']} mm od bradavice")
    size = I._value(_SIZE, v.get("size_mm"))
    if size:
        parts.append(size)
    k = I.cat_key(v.get("finding_cat"))
    if k:
        parts.append(f"BI-RADS {I.cat_short(k)}")
    return f"Nalaz {f.get('n')} – " + ", ".join(p for p in parts if p)


def orderable(report: dict) -> list[dict]:
    """The findings an order may be made for (all of them; the radiologist decides)."""
    return list(report.get("findings") or [])


def _default_procedure(f: dict) -> str:
    return "Biopsija limfnog čvora (core)" if f.get("kind") == I.LN_KIND else "Iglena biopsija (core)"


def _default_guidance(report: dict) -> str:
    return {"us": "Ultrazvuk", "mg": "Stereotaksija (DM)", "mr": "MR"}.get(report.get("modality"), "Ultrazvuk")


def blank(report: dict, n: int | None = None) -> dict:
    """A new order for finding n of the (saved) report, with what can be taken over from it filled in."""
    f = _finding(report, n) if n is not None else None
    answers = {"o_protocol": PROTOCOL_DEFAULT, "o_fixative": FORMALIN, "o_guidance": _default_guidance(report)}
    if f is not None:
        answers["o_procedure"] = _default_procedure(f)
        answers["o_clinical"] = clinical_default(report, f)
    return {"id": None, "year": None, "seq": None, "patient_id": report.get("patient_id"),
            "report_id": report.get("id"), "finding_n": n, "side": report.get("side"), "status": "open",
            "answers": answers, "finding": finding_label(report, f) if f else "", "finding_text": "",
            "modality": report.get("modality"), "exam_date": report.get("exam_date"),
            "ordered_by": None, "ordered_at": None, "taken_at": None, "formalin_at": None,
            "received_by": None, "received_at": None, "received_count": None, "received_note": None,
            "version": 0}


def clinical_default(report: dict, f: dict) -> str:
    """What the pathologist reads first: the method, the finding and its category (no name, ever)."""
    m = I.MODALITIES.get(report.get("modality"))
    text = I.finding_text(report, f) if m is not None else finding_label(report, f)
    return f"{m.label if m else ''}: {text}".strip(": ")


def protocols_for(order: dict) -> tuple:
    """The protocol suggestions this kind of biopsy may carry."""
    proc = (order.get("answers") or {}).get("o_procedure")
    if proc == FNA:
        return (PROTOCOL_CYTOLOGY,)
    if proc == PROCEDURES[2]:                  # lymph node core
        return PROTOCOLS_BREAST + (PROTOCOL_LN,)
    return PROTOCOLS_BREAST


def order_missing(order: dict) -> list[tuple[str, str]]:
    """What the order must have before it is saved: (key, text)."""
    a = order.get("answers") or {}
    out = []
    if not I.valid_patient_id(order.get("patient_id")):
        out.append(("patient_id", "ID pacijenta (broj od 1 do 999999)"))
    if order.get("report_id") is None:
        out.append(("report_id", "Uputnica se pravi iz sačuvanog BI-RADS izveštaja"))
    if order.get("finding_n") is None:
        out.append(("finding_n", "Nalaz iz izveštaja"))
    if not I._filled(a.get("o_procedure")):
        out.append(("o_procedure", "Vrsta biopsije"))
    if not I._filled(a.get("o_guidance")):
        out.append(("o_guidance", "Navođenje"))
    if a.get("o_procedure") != SURGICAL and not I._filled(a.get("o_needle")):
        out.append(("o_needle", "Igla"))
    if is_fna(order):
        if not (a.get("o_smears") or 0) and not I._filled(a.get("o_rinse")):
            out.append(("o_smears", "Broj razmaza ili ispirak / tečna citologija"))
    else:
        if a.get("o_procedure") != SURGICAL and not (a.get("o_cores") or 0):
            out.append(("o_cores", "Broj uzoraka (cilindara)"))
        if not I._filled(a.get("o_fixative")):
            out.append(("o_fixative", "Fiksativ"))
        elif a.get("o_fixative") != FORMALIN and not I._filled(a.get("o_fixative_other")):
            out.append(("o_fixative_other", "Navedite fiksativ"))
    if not I._filled(a.get("o_protocol")):
        out.append(("o_protocol", "Protokol patologije"))
    elif a.get("o_protocol") not in protocols_for(order):
        out.append(("o_protocol", ("Protokol patologije ne odgovara vrsti biopsije (biopsija dojke: samo CAP "
                                   "protokoli biopsije dojke; limfni čvor: i obrazac limfnog čvora; FNA: citologija)")))
    t, fx = _dt(order.get("taken_at")), _dt(order.get("formalin_at"))
    if order.get("taken_at") and t is None:
        out.append(("taken_at", "Vreme uzimanja uzorka"))
    if t is not None and t > datetime.now() + timedelta(minutes=10):
        out.append(("taken_at", "Vreme uzimanja uzorka je u budućnosti"))
    if fx is not None and t is None:
        out.append(("taken_at", "Upišite i vreme uzimanja uzorka"))
    if fx is not None and t is not None and fx < t:
        out.append(("formalin_at", "Vreme stavljanja u formalin je pre vremena uzimanja uzorka"))
    return out


def _clean(order: dict) -> dict:
    """Only the fields that belong to this kind of order are kept (a core order has no smears, and so on)."""
    a = {k: v for k, v in (order.get("answers") or {}).items() if k in ALL_FIELDS and I._filled(v)}
    drop = CORE_ONLY if is_fna(dict(order, answers=a)) else FNA_ONLY
    for k in drop:
        a.pop(k, None)
    if a.get("o_fixative") == FORMALIN:
        a.pop("o_fixative_other", None)
    return a


# ---------------------------------------------------------------- the paper
def _v(order: dict, key: str) -> str:
    return I._value(ALL_FIELDS[key], (order.get("answers") or {}).get(key))


def order_lines(order: dict, names: dict | None = None) -> list[str]:
    """The lines of the printed order (A4, black on white; the bar code is drawn beside them)."""
    names = names or {}
    a = order.get("answers") or {}
    who = order.get("ordered_by") or ""
    m = I.MODALITIES.get(order.get("modality"))
    side = I.SIDES.get(order.get("side"), "")
    lines = [f"Centar za imidžing dijagnostiku → Patologija          Uputnica {number_text(order) or '(nije sačuvana)'}",
             "",
             f"ID pacijenta: {order.get('patient_id') or '—'}",
             f"Uputio: {names.get(who, who) or '—'}, radiolog          Datum: {when(order.get('ordered_at')) or '—'}",
             ""]
    lines.append(f"{order.get('finding') or 'Nalaz —'}   ({side.lower()} dojka)" if side else order.get("finding") or "")
    if m is not None:
        lines.append(f"BI-RADS izveštaj: {m.label.lower()}, {I.date_label(order.get('exam_date'))}")
    proc = [_v(order, "o_procedure")]
    if a.get("o_guidance"):
        proc.append(f"pod kontrolom: {_v(order, 'o_guidance')}")
    if a.get("o_needle"):
        proc.append(f"igla {a['o_needle']}")
    if is_fna(order):
        if a.get("o_passes"):
            proc.append(f"{a['o_passes']} prolaza")
        if a.get("o_smears"):
            proc.append(f"{a['o_smears']} razmaza")
    else:
        if a.get("o_cores"):
            proc.append(f"{a['o_cores']} cilindara")
        if a.get("o_clip"):
            proc.append("klips postavljen" if a["o_clip"] == "Da" else "bez klipsa")
    text = ", ".join(p for p in proc if p)
    lines.append(text[:1].upper() + text[1:])
    if not is_fna(order) and a.get("o_calc"):
        lines.append(f"Kalcifikati na radiografiji uzoraka: {_v(order, 'o_calc')}")
    if is_fna(order):
        fix = [x for x in (_v(order, "o_smear_fix"), _v(order, "o_rinse")) if x]
        if fix:
            lines.append("Razmazi: " + "; ".join(fix))
        if a.get("o_aspirate"):
            lines.append(f"Izgled aspirata: {_v(order, 'o_aspirate')}")
        lines.append(f"Uzeto: {when(order.get('taken_at')) or '______________'}")
    else:
        fixative = a.get("o_fixative_other") if a.get("o_fixative") != FORMALIN else "10 % NBF"
        lines.append(f"Uzeto: {when(order.get('taken_at')) or '______________'}     U formalinu "
                     f"({fixative or '—'}): {when(order.get('formalin_at')) or '______________'}")
        m_ci = cold_ischaemia(order)
        if m_ci is not None:
            lines.append(f"Hladna ishemija: {m_ci} min")
    lines.append(f"Protokol patologije: {_v(order, 'o_protocol') or '—'}")
    if a.get("o_clinical"):
        lines.append(f"Klinički podaci: {a['o_clinical']}")
    lines.append("")
    if order.get("received_at"):
        rb = order.get("received_by") or ""
        lines.append(f"Primio u laboratoriji: {names.get(rb, rb)}, {when(order.get('received_at'))}, "
                     f"{order.get('received_count') or '—'} posuda/cilindara")
    else:
        lines.append("Primio u laboratoriji: ____________________   kod: ______   vreme: __________")
    return lines


def label_lines(order: dict) -> list[str]:
    """Two short lines of the container sticker under the bar code."""
    a = order.get("answers") or {}
    n = order.get("finding_n")
    side = {"R": "D", "L": "L"}.get(order.get("side"), "")
    first = [number_text(order), side, f"nalaz {n}" if n else ""]
    if is_fna(order):
        first.append(f"{a.get('o_smears')} razm." if a.get("o_smears") else "citologija")
    elif a.get("o_cores"):
        first.append(f"{a['o_cores']} cil.")
    t = order.get("formalin_at") or order.get("taken_at")
    return [" · ".join(x for x in first if x), when(t) or "vreme: __________"]


# ---------------------------------------------------------------- the database
SCHEMA = """
CREATE TABLE IF NOT EXISTS imaging_orders (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    year           INTEGER NOT NULL,              -- IMG-nnnn/yy: counted per year
    seq            INTEGER NOT NULL,
    patient_id     TEXT NOT NULL,                 -- hospital patient ID, 1-999999 (never a name)
    report_id      INTEGER NOT NULL,              -- the BI-RADS report (imaging_reports.id)
    finding_n      INTEGER,                       -- the finding of that report
    side           TEXT,                          -- R | L
    status         TEXT NOT NULL DEFAULT 'open',  -- open | cancelled
    data           TEXT NOT NULL,                 -- JSON: answers, finding label and text, modality, exam date
    ordered_by     TEXT, ordered_at TEXT,
    taken_at       TEXT,                          -- the sample was taken (Biopsirano)
    formalin_at    TEXT,                          -- into formalin (core and surgical biopsies)
    received_by    TEXT, received_at TEXT,        -- the technician who accepted it, with their password
    received_count INTEGER, received_note TEXT,
    cancelled_by   TEXT, cancelled_at TEXT, cancel_reason TEXT,
    updated_by     TEXT, updated_at TEXT,
    version        INTEGER NOT NULL DEFAULT 1,
    hitno          INTEGER NOT NULL DEFAULT 0     -- schema 21: urgent (hitno.py), on top of every list
);
CREATE UNIQUE INDEX IF NOT EXISTS imaging_orders_number ON imaging_orders (year, seq);
CREATE INDEX IF NOT EXISTS imaging_orders_patient ON imaging_orders (patient_id);
CREATE INDEX IF NOT EXISTS imaging_orders_report ON imaging_orders (report_id);
CREATE INDEX IF NOT EXISTS imaging_orders_updated ON imaging_orders (updated_at);    -- stamp(): MAX without a scan
CREATE TABLE IF NOT EXISTS imaging_order_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id  INTEGER NOT NULL,
    at        TEXT NOT NULL,
    user      TEXT,
    action    TEXT NOT NULL,                      -- created | saved | received | cancelled | receipt_undone
    reason    TEXT,
    snapshot  TEXT
);
CREATE INDEX IF NOT EXISTS imaging_order_log_order ON imaging_order_log (order_id);
"""


def _has_table(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


# v0.143.0: every table that gives IMG numbers, with the condition that picks its IMG rows. One series: a new IMG
# number is the largest of all of them plus one. Another order table of the radiologist joins with one line here.
IMG_TABLES: list[tuple[str, str]] = [("imaging_orders", "1=1"), ("orads_orders", "series='IMG'"),
                                     ("lirads_orders", "1=1")]       # v0.145.0: LI-RADS liver biopsy orders


def next_seq(conn, year: int) -> int:
    """The next IMG number of the year, counted over every table of IMG_TABLES (the imaging centre's own orders and,
    since v0.143.0, the radiologist's O-RADS orders; since v0.145.0, the LI-RADS liver biopsy orders), so one IMG
    number is never given twice."""
    n = 0
    for table, cond in IMG_TABLES:
        if _has_table(conn, table):
            n = max(n, conn.execute(f"SELECT COALESCE(MAX(seq), 0) FROM {table} WHERE {cond} AND year=?",
                                    (year,)).fetchone()[0])
    return n + 1


def img_taken_elsewhere(conn, year: int, seq: int, own: str) -> bool:
    """Inside the writer's transaction, after its INSERT: the same IMG number in another table of IMG_TABLES (two
    PCs at the same moment) – the writer rolls back and takes the next number."""
    for table, cond in IMG_TABLES:
        if table != own and _has_table(conn, table) and conn.execute(
                f"SELECT 1 FROM {table} WHERE {cond} AND year=? AND seq=?", (year, seq)).fetchone() is not None:
            return True
    return False


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def may_order(user) -> bool:
    return user is None or user.can("imaging")


def may_receive(user) -> bool:
    return user is None or user.can("imaging_receive")


# Hitno, part B (schema 21): an open order whose sample the laboratory has not received yet may be marked urgent – by
# a pathologist or the Administrator only (hitno.may_set). In mixed lists only those still waiting go up.
_WAITING = "status = 'open' AND received_at IS NULL"
_URGENT = H.order_sql(only_when=_WAITING)
HITNO_REFUSED = "Oznaku „Hitno” stavlja i skida samo patolog ili administrator."


def may_switch_hitno(user, order: dict) -> bool:
    return order.get("stage") in ("ordered", "biopsied") and H.may_set(user)


class OrderStore:
    def __init__(self, conn):
        self.conn = conn
        conn.executescript(SCHEMA)
        self.reports = I.ImagingStore(conn)

    # ---------------------------------------------------------------- reading
    def _row(self, r) -> dict | None:
        if r is None:
            return None
        d = dict(r)
        try:
            data = json.loads(d.pop("data") or "{}")
        except ValueError:
            data = {}
        d["answers"] = data.get("answers") or {}
        for k in ("finding", "finding_text", "modality", "exam_date", "category"):
            d[k] = data.get(k)
        d["number"] = number_text(d)
        d["stage"] = stage(d)
        return d

    def get(self, order_id: int) -> dict | None:
        return self._row(self.conn.execute("SELECT * FROM imaging_orders WHERE id=?", (order_id,)).fetchone())

    def by_number(self, text: str) -> dict | None:
        p = parse_number(text)
        if p is None:
            return None
        return self._row(self.conn.execute("SELECT * FROM imaging_orders WHERE year=? AND seq=?", p).fetchone())

    def of_report(self, report_id: int) -> list[dict]:
        rows = self.conn.execute(f"SELECT * FROM imaging_orders WHERE report_id=? ORDER BY {_URGENT}, year, seq",
                                 (report_id,))
        return [self._row(r) for r in rows]

    def of_patient(self, patient, open_only: bool = False) -> list[dict]:
        sql = "SELECT * FROM imaging_orders WHERE patient_id=?"
        if open_only:
            sql += " AND status='open' AND received_at IS NULL"
        rows = self.conn.execute(sql + f" ORDER BY {_URGENT}, year DESC, seq DESC", (I.patient_id(patient),))
        return [self._row(r) for r in rows]

    def board(self, day: date | None = None, search: str = "") -> dict[str, list[dict]]:
        """The Administrator's three columns: every open order waiting for the biopsy or for the laboratory;
        the received ones of `day` (today), or of one patient / one order number whatever the day."""
        out: dict[str, list[dict]] = {"ordered": [], "biopsied": [], "received": []}
        for r in self.conn.execute("SELECT * FROM imaging_orders WHERE status='open' AND received_at IS NULL "
                                   f"ORDER BY {H.order_sql()}, year, seq"):
            o = self._row(r)
            out[o["stage"]].append(o)
        s = (search or "").strip()
        if s:
            p = parse_number(s)
            if p is not None:
                rows = self.conn.execute("SELECT * FROM imaging_orders WHERE year=? AND seq=? AND received_at IS NOT"
                                         " NULL", p)
            elif I.valid_patient_id(s):
                rows = self.conn.execute("SELECT * FROM imaging_orders WHERE patient_id=? AND received_at IS NOT NULL"
                                         " ORDER BY received_at DESC", (I.patient_id(s),))
            else:
                rows = []
        else:
            d = (day or date.today()).isoformat()
            rows = self.conn.execute("SELECT * FROM imaging_orders WHERE received_at >= ? AND received_at < ? "
                                     "ORDER BY received_at DESC",
                                     (d, (date.fromisoformat(d) + timedelta(days=1)).isoformat()))
        out["received"] = [self._row(r) for r in rows]
        return out

    def stamp(self) -> tuple:
        return tuple(self.conn.execute("SELECT COUNT(*), MAX(updated_at), MAX(id) FROM imaging_orders").fetchone())

    def log(self, order_id: int) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT at, user, action, reason FROM imaging_order_log WHERE order_id=? ORDER BY id", (order_id,))]

    # ---------------------------------------------------------------- writing
    def _log(self, order_id: int, user, action: str, reason: str | None = None) -> None:
        snap = self.get(order_id)
        self.conn.execute("INSERT INTO imaging_order_log (order_id, at, user, action, reason, snapshot) "
                          "VALUES (?,?,?,?,?,?)",
                          (order_id, _now(), user if isinstance(user, str) else getattr(user, "username", None),
                           action, reason, json.dumps(snap, ensure_ascii=False, default=str)))

    def new_for(self, report_id: int, n: int | None = None) -> dict:
        report = self.reports.get(report_id)
        if report is None:
            raise OrderError("Prvo sačuvajte BI-RADS izveštaj.")
        return blank(report, n)

    def save(self, order: dict, user=None) -> dict:
        """A new order (id None: gets the next IMG number of the year) or a change of the version opened."""
        if not may_order(user):
            raise OrderError("Uputnicu za biopsiju piše radiolog (ili administrator).")
        gaps = order_missing(order)
        if gaps:
            raise OrderError("Nedostaje: " + "; ".join(t for _k, t in gaps))
        report = self.reports.get(order["report_id"])
        if report is None:
            raise OrderError("BI-RADS izveštaj ove uputnice više ne postoji.")
        pid = I.patient_id(order.get("patient_id"))
        if report["patient_id"] != pid:
            raise OrderError("ID pacijenta uputnice nije isti kao u BI-RADS izveštaju.")
        f = _finding(report, order.get("finding_n"))
        if f is None:
            raise OrderError(f"U izveštaju nema nalaza {order.get('finding_n')} – izaberite nalaz ponovo.")
        answers = _clean(order)
        data = json.dumps({"answers": answers, "finding": finding_label(report, f),
                           "finding_text": I.finding_text(report, f) if report.get("modality") in I.MODALITIES else "",
                           "modality": report.get("modality"), "exam_date": report.get("exam_date"),
                           "category": I.cat_key((f.get("values") or {}).get("finding_cat"))}, ensure_ascii=False)
        taken = order.get("taken_at") or None
        formalin = None if is_fna(dict(order, answers=answers)) else (order.get("formalin_at") or None)
        now, who = _now(), getattr(user, "username", None)
        if order.get("id") is None:
            year = date.today().year
            for _try in range(5):                       # two PCs at the same moment: the unique number decides
                try:
                    with self.conn:
                        seq = next_seq(self.conn, year)
                        cur = self.conn.execute(
                            "INSERT INTO imaging_orders (year, seq, patient_id, report_id, finding_n, side, status, "
                            "data, ordered_by, ordered_at, taken_at, formalin_at, updated_by, updated_at, version) "
                            "VALUES (?,?,?,?,?,?,'open',?,?,?,?,?,?,?,1)",
                            (year, seq, pid, report["id"], f["n"], report["side"], data, who, now, taken, formalin,
                             who, now))
                        if img_taken_elsewhere(self.conn, year, seq, "imaging_orders"):
                            raise sqlite3.IntegrityError("IMG number taken by an O-RADS order")
                        oid = cur.lastrowid
                        self._log(oid, user, "created")
                    break
                except storage.IntegrityErrors:
                    continue
            else:
                raise OrderError("Broj uputnice nije dodeljen – pokušajte ponovo.")
            return self.get(oid)
        oid = order["id"]
        old = self.get(oid)
        if old is None:
            raise OrderError("Uputnica više ne postoji.")
        if old["stage"] == "cancelled":
            raise OrderConflict("Uputnica je u međuvremenu poništena – izmene nisu sačuvane.")
        if old["stage"] == "received":
            raise OrderConflict("Laboratorija je već primila uzorak – uputnica se više ne menja.")
        if old["version"] != order.get("version"):
            raise OrderConflict(f"Uputnicu je u međuvremenu sačuvao {old.get('updated_by') or 'drugi korisnik'} "
                                f"({old.get('updated_at') or ''}) – vaše izmene nisu sačuvane.")
        with self.conn:
            self.conn.execute("UPDATE imaging_orders SET finding_n=?, data=?, taken_at=?, formalin_at=?, updated_by=?,"
                              " updated_at=?, version=version+1 WHERE id=?",
                              (f["n"], data, taken, formalin, who, now, oid))
            self._log(oid, user, "saved")
        return self.get(oid)

    def receive(self, order_id: int, users, username: str, password: str, count: int, note: str = "",
                case_number: str = "") -> dict:
        """The laboratory accepts the sample: the technician (or the administrator) confirms with their own
        Sinoptik password (users.authenticate counts failed attempts and locks, as at sign-in). case_number (B1):
        the PH number given to the sample – the order is linked to that case (order_links), checked before anything
        is written."""
        from . import order_links as L
        from .auth import AuthError
        o = self.get(order_id)
        if o is None:
            raise OrderError("Uputnica više ne postoji.")
        if o["stage"] == "cancelled":
            raise OrderError("Uputnica je poništena – uzorak se ne prima po njoj.")
        if o["stage"] == "received":
            rb = o.get("received_by")
            raise OrderError(f"Uzorak je već primljen ({rb}, {when(o.get('received_at'))}).")
        if not count or int(count) < 1:
            raise OrderError("Upišite koliko je posuda / cilindara primljeno.")
        try:
            tech = users.authenticate(username, password)
        except AuthError as e:
            raise OrderError(str(e)) from None
        if not may_receive(tech):
            raise OrderError("Biopsiju prima laboratorijski tehničar (ili administrator).")
        number = (case_number or "").strip()
        if number:
            try:
                L.check_link(self.conn, L.IMG, order_id, number)
            except L.LinkError as e:
                raise OrderError(str(e)) from None
        now = _now()
        with self.conn:
            cur = self.conn.execute("UPDATE imaging_orders SET received_by=?, received_at=?, received_count=?, "
                                    "received_note=?, updated_by=?, updated_at=?, version=version+1 "
                                    "WHERE id=? AND received_at IS NULL AND status='open'",
                                    (tech.username, now, int(count), (note or "").strip() or None, tech.username,
                                     now, order_id))
            if cur.rowcount != 1:
                raise OrderError("Uzorak je u međuvremenu primljen ili je uputnica poništena.")
            self._log(order_id, tech, "received", (note or "").strip() or None)
        if number:
            L.link(self.conn, L.IMG, order_id, number, tech)
            if is_fna(o):            # the cytology bench (cyto_bench.py): the smears go to its „Primljeno”
                from . import cyto_bench
                cyto_bench.from_imaging_order(self.conn, o, tech, number, count, note)
        return self.get(order_id)

    def cancel(self, order_id: int, user=None, reason: str = "") -> dict:
        """„Poništi uputnicu” – before the laboratory has the sample; the number is never given again."""
        if not may_order(user):
            raise OrderError("Uputnicu poništava radiolog (ili administrator).")
        o = self.get(order_id)
        if o is None:
            raise OrderError("Uputnica više ne postoji.")
        if o["stage"] == "received":
            raise OrderError("Laboratorija je već primila uzorak – uputnica se ne poništava.")
        if o["stage"] == "cancelled":
            return o
        if not reason.strip():
            raise OrderError("Navedite razlog poništavanja.")
        who, now = getattr(user, "username", None), _now()
        with self.conn:
            self.conn.execute("UPDATE imaging_orders SET status='cancelled', cancelled_by=?, cancelled_at=?, "
                              "cancel_reason=?, updated_by=?, updated_at=?, version=version+1 WHERE id=?",
                              (who, now, reason.strip(), who, now, order_id))
            self._log(order_id, user, "cancelled", reason.strip())
        return self.get(order_id)

    def set_hitno(self, order_id: int, user, on: bool) -> bool:
        """Switches the mark of an order still waiting for the laboratory; written to the order's log with who and
        when. Returns whether it changed (False: it already was so)."""
        o = self.get(order_id)
        if o is None:
            raise OrderError("Uputnica više ne postoji.")
        if o["stage"] not in ("ordered", "biopsied"):
            raise OrderError("Uputnica više ne čeka laboratoriju – uzorak je primljen ili je uputnica poništena.")
        if not H.may_set(user):
            raise OrderError(HITNO_REFUSED)
        if bool(o.get(H.COLUMN)) == bool(on):
            return False
        who, now = getattr(user, "username", None), _now()
        with self.conn:
            cur = self.conn.execute(f"UPDATE imaging_orders SET hitno=?, updated_by=?, updated_at=?, version=version+1"
                                    f" WHERE id=? AND {_WAITING}", (1 if on else 0, who, now, order_id))
            if cur.rowcount != 1:
                raise OrderError("Uzorak je u međuvremenu primljen ili je uputnica poništena.")
            self._log(order_id, user, H.ON_ACTION if on else H.OFF_ACTION)
        return True

    def undo_receive(self, order_id: int, user=None, reason: str = "") -> dict:
        """The Administrator only: a receipt noted on the wrong order goes back (the log keeps it)."""
        if user is not None and not user.can("imaging_board"):
            raise OrderError("Prijem poništava samo administrator.")
        o = self.get(order_id)
        if o is None or o["stage"] != "received":
            raise OrderError("Uzorak po ovoj uputnici nije primljen.")
        if not reason.strip():
            raise OrderError("Navedite razlog.")
        who, now = getattr(user, "username", None), _now()
        with self.conn:
            self.conn.execute("UPDATE imaging_orders SET received_by=NULL, received_at=NULL, received_count=NULL, "
                              "received_note=NULL, updated_by=?, updated_at=?, version=version+1 WHERE id=?",
                              (who, now, order_id))
            self._log(order_id, user, "receipt_undone", reason.strip())
        return self.get(order_id)
