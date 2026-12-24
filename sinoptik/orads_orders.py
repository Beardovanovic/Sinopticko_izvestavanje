"""O-RADS: the order to pathology from an O-RADS report (v0.143.0, plan step 8, O-RADS half; no Qt here).

Coordinator's design, 10 Dec 2026 (on the plan Bojan said "Go" to): from a saved O-RADS report (ultrasound or MRI)
the gynaecologist or the radiologist orders, for one lesion or for the fluid,

- a biopsy of the ovary / adnexa (kind BIOPSY) – received at Histolab, reported on the ovary, fallopian tube and
  peritoneum resection template or on the ovarian biopsy template „Jajnik – biopsija”;
- the cyst fluid or the ascites (kind FLUID) – received at the Citologija bench, reported on serous fluid cytology
  or on the cytology of other fluids.

The minimum order flow of thyroid_orders.py (Nuklearna medicina): the number GIN-nnnn/yy for an order written on the
Ginekolog workplace and IMG-nnnn/yy – the series of the Centar za imidžing dijagnostiku, counted together with its
own orders (imaging_orders.next_seq) – for a radiologist's order; stages Popunjeno -> Uzorak uzet -> Primljeno u
laboratoriji, or Poništeno; reception with the technician's own sign-in password and the PH number (the order is
linked to that case, order_links, source ORADS), cancel and undo with a reason, „Hitno” (only a pathologist or the
Administrator sets it), the order's log, the paper order. The source is registered once in order_sources.py.

The signed pathology report comes back read only (order_links.signed_report) with a short result badge on the
lesion and on its marker of the diagram: the case's diagnosis line, no interpretation (result_line).

Only the hospital patient ID and the PH number – never a name or an admission number. No risk percentage, no
MKB-10 code. Tables of the shared database made when first needed (orads_orders, orads_order_log): no schema
version.
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, datetime, timedelta

from . import numbering, storage
from . import hitno as H
from . import imaging as I
from . import orads as O
from . import order_sources as OS

ORADS = "orads"                       # order_cases.source, order_sources key (registered there)
GIN, IMG = "GIN", "IMG"               # the two number series
SERIES = (GIN, IMG)
TITLE = "Uputnica za patologiju (O-RADS)"
PERM_ORDER = "orads_order"
BIOPSY, FLUID = "biopsy", "fluid"
KINDS = {BIOPSY: "Biopsija jajnika / adneksa (Histolab)", FLUID: "Tečnost – sadržaj ciste ili ascites (Citologija)"}
CYST, ASCITES = "Sadržaj ciste", "Ascites"

# the templates a case answering the order may have (order_sources): protocol ids
BIOPSY_PROTOCOL = "nt_ovary_bx"       # „Jajnik – biopsija” (the last commit of this version)
RESECTION_PROTOCOL = "ovary_ft_perit"  # CAP: jajnik, jajovod i primarni peritoneum
BIOPSY_ALLOWED = OS.ORADS_BIOPSY      # the ovarian biopsy template or the CAP ovary / tube / peritoneum protocol
FLUID_ALLOWED = OS.ORADS_FLUID        # serous fluid cytology or the cytology of other fluids
WHAT_ALLOWED = OS.get(ORADS).what_allowed

# ---------------------------------------------------------------- the fields of the order
FORMALIN = "10 % puferisani formalin"
PROCEDURES = ["Iglena biopsija (core)", "Laparoskopska biopsija", "Incizijska biopsija tokom operacije"]
GUIDANCE = ["Transvaginalni ultrazvuk", "Transabdominalni ultrazvuk", "CT", "Laparoskopija"]
NEEDLES = ["14 G", "16 G", "18 G", "20 G"]
BIOPSY_FIELDS = [
    I.Field("o_procedure", "Vrsta biopsije", "combo", tuple(PROCEDURES)),
    I.Field("o_guidance", "Navođenje", "radio", tuple(GUIDANCE)),
    I.Field("o_needle", "Igla", "combo", tuple(NEEDLES)),
    I.Field("o_cores", "Broj uzoraka (cilindara)", "num"),
    I.Field("o_fixative", "Fiksativ", "radio", (FORMALIN, "Drugo (navesti)")),
    I.Field("o_fixative_other", "Drugi fiksativ", "text"),
]
FLUID_FIELDS = [
    I.Field("o_fluid", "Tečnost", "radio", (CYST, ASCITES)),
    I.Field("o_how", "Način uzimanja", "radio", ("Aspiracija vođena ultrazvukom", "Paracenteza", "Tokom operacije")),
    I.Field("o_volume", "Količina (ml)", "text"),        # ascites can be litres: a spin box stops at 50
    I.Field("o_look", "Izgled", "radio", ("Bistra", "Mutna", "Hemoragična", "Mucinozna / gusta")),
]
CLINICAL = [I.Field("o_clinical", "Klinički podaci za patologa", "text")]
FIELDS = {BIOPSY: BIOPSY_FIELDS, FLUID: FLUID_FIELDS}
ALL_FIELDS = {f.key: f for f in BIOPSY_FIELDS + FLUID_FIELDS + CLINICAL}

STAGES = {"ordered": "Popunjeno – čeka uzimanje uzorka", "taken": "Uzorak uzet – čeka prijem u laboratoriji",
          "received": "Primljeno u laboratoriji", "cancelled": "Poništeno"}
WAITING = ("ordered", "taken")


class OrderError(O.OradsError):
    pass


class OrderConflict(OrderError):
    """Someone saved the order since it was opened."""


# ---------------------------------------------------------------- numbers and stages
def number_text(order: dict) -> str:
    """'GIN-0042/26' / 'IMG-0107/26'; '' for an order not saved yet."""
    if not order.get("seq") or not order.get("year"):
        return ""
    return f"{order.get('series') or GIN}-{int(order['seq']):04d}/{int(order['year']) % 100:02d}"


_NUMBER_RE = re.compile(r"\s*(GIN|IMG)\s*-?\s*(\d{1,4})\s*/\s*(\d{2})\s*", re.I)


def parse_number(text: str) -> tuple[str, int, int] | None:
    """'GIN-0042/26', 'gin 42/26' -> ('GIN', 2026, 42); None when it is no order number."""
    m = _NUMBER_RE.fullmatch(text or "")
    if not m or int(m.group(2)) == 0:
        return None
    return m.group(1).upper(), 2000 + int(m.group(3)), int(m.group(2))


def series_for(user, gynecology: bool = False) -> str:
    """GIN for an order written on the Ginekolog workplace (the gynaecologist, or the window opened there), IMG for
    the radiologist's (the series of the Centar za imidžing dijagnostiku)."""
    if gynecology or getattr(user, "role", None) == "gynecologist":
        return GIN
    return IMG


def stage(order: dict) -> str:
    if order.get("status") == "cancelled":
        return "cancelled"
    if order.get("received_at"):
        return "received"
    if order.get("taken_at"):
        return "taken"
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


def stage_line(order: dict) -> str:
    """„GIN-0042/26 · biopsija · Uzorak uzet – čeka prijem u laboratoriji” (under the lesion card)."""
    st = order.get("stage") or stage(order)
    text = f"{order.get('number') or number_text(order)} · {kind_word(order)} · {STAGES.get(st, '')}"
    return f"{H.BADGE} · {text}" if H.is_on(order) and st in WAITING else text


def kind_word(order: dict) -> str:
    if order.get("kind") == FLUID:
        return "ascites" if (order.get("answers") or {}).get("o_fluid") == ASCITES else "sadržaj ciste"
    return "biopsija"


def allowed(order: dict | None) -> frozenset | None:
    """The protocols a case answering the order may have (order_sources)."""
    if order is None:
        return None
    return FLUID_ALLOWED if order.get("kind") == FLUID else BIOPSY_ALLOWED


def suggested(order: dict | None) -> str:
    """The protocol „Novi slučaj po uputnici” starts with: the biopsy template, serous fluid cytology for the
    ascites, the cytology of other fluids for the cyst fluid."""
    if order is None or order.get("kind") != FLUID:
        return BIOPSY_PROTOCOL
    return "cy_serous" if (order.get("answers") or {}).get("o_fluid") == ASCITES else "cy_other_fluid"


# ---------------------------------------------------------------- the lesion and the report
def _lesion(report: dict, n) -> dict | None:
    return next((x for x in report.get("lesions") or [] if x.get("n") == n), None)


def lesion_label(report: dict, x: dict) -> str:
    """„Promena 2 – levo, Multilokularna cista sa solidnom komponentom, 64 mm, O-RADS 5” (the order's combo)."""
    v = x.get("values") or {}
    kind = O.label_of(O.MR_KIND, v.get("mr_kind")) if O.is_mri(report) else O.label_of(O.KIND, v.get("kind"))
    cat = O.final_category(x, report)
    parts = [O.SIDE_WORD.get(v.get("side"), ""), kind, f"{v['size_mm']} mm" if v.get("size_mm") else "",
             O.badge_text(cat, report) if cat is not None else ""]
    return f"Promena {x.get('n')} – " + ", ".join(p for p in parts if p)


def _markers_text(report: dict) -> str:
    from . import thyroid_lab as TL
    rows = [TL.row_text(r) for r in report.get("lab") or [] if isinstance(r, dict)]
    return "; ".join(r for r in rows if r)


def clinical_default(report: dict, x: dict | None, kind: str = BIOPSY, fluid: str = "") -> str:
    """„O-RADS 5; promena 2, levo, multilokularna cista …, 64 mm; postmenopauza; CA-125 48 U/mL (< 35) ↑” – taken over
    from the report (the doctor may change it). The ascites without a lesion: the report's category and the
    peritoneum."""
    parts = []
    if x is not None:
        parts.append(lesion_label(report, x).replace("Promena", "promena", 1).replace(" – ", ", ", 1))
    else:
        cat = O.report_category(report)
        if cat is not None:
            parts.append(f"{O.badge_text(cat, report)} (ukupno)")
    if kind == FLUID and fluid == ASCITES:
        parts.append("ascites")
    meno = (O.mr_meno if O.is_mri(report) else O.meno_class)(report)[0]
    word = O.MENO_WORDS.get(meno or "", "")
    if word:
        parts.append(word)
    markers = _markers_text(report)
    if markers:
        parts.append(markers)
    if O.is_child(report):
        parts.append("pacijentkinja mlađa od 18 godina")
    return "; ".join(p for p in parts if p)


def orderable(report: dict) -> list[dict]:
    return list(report.get("lesions") or [])


def blank(report: dict, n: int | None = None, kind: str = BIOPSY, fluid: str = "") -> dict:
    """A new order of the (saved) report: lesion n (None: the ascites), with what the report gives filled in."""
    x = _lesion(report, n) if n is not None else None
    answers: dict = {}
    if kind == FLUID:
        fluid = fluid or (CYST if x is not None else ASCITES)
        answers["o_fluid"] = fluid
    else:
        answers.update(o_procedure=PROCEDURES[0], o_guidance=GUIDANCE[0], o_fixative=FORMALIN)
    answers["o_clinical"] = clinical_default(report, x, kind, fluid)
    return {"id": None, "series": None, "year": None, "seq": None, "kind": kind,
            "patient_id": report.get("patient_id"), "report_id": report.get("id"), "lesion_n": n, "status": "open",
            "answers": answers, "lesion": lesion_label(report, x) if x else "", "exam_date": report.get("exam_date"),
            "modality": O.modality(report), "ordered_by": None, "ordered_at": None, "taken_at": None,
            "formalin_at": None, "received_by": None, "received_at": None, "received_count": None,
            "received_note": None, "hitno": 0, "version": 0}


def order_missing(order: dict) -> list[tuple[str, str]]:
    a = order.get("answers") or {}
    out = []
    if not I.valid_patient_id(order.get("patient_id")):
        out.append(("patient_id", "ID pacijenta (broj od 1 do 999999)"))
    if order.get("report_id") is None:
        out.append(("report_id", "Uputnica se pravi iz sačuvanog O-RADS nalaza"))
    kind = order.get("kind")
    if kind not in KINDS:
        out.append(("kind", "Vrsta uputnice"))
    elif kind == BIOPSY:
        if order.get("lesion_n") is None:
            out.append(("lesion_n", "Promena iz nalaza"))
        for key, text in (("o_procedure", "Vrsta biopsije"), ("o_guidance", "Navođenje"), ("o_fixative", "Fiksativ")):
            if not I._filled(a.get(key)):
                out.append((key, text))
        if a.get("o_fixative") == "Drugo (navesti)" and not I._filled(a.get("o_fixative_other")):
            out.append(("o_fixative_other", "Drugi fiksativ"))
    else:
        if not I._filled(a.get("o_fluid")):
            out.append(("o_fluid", "Tečnost"))
        elif a.get("o_fluid") == CYST and order.get("lesion_n") is None:
            out.append(("lesion_n", "Promena iz nalaza (sadržaj ciste)"))
    for key, text in (("taken_at", "Vreme uzimanja uzorka"), ("formalin_at", "Vreme stavljanja u fiksativ")):
        t = _dt(order.get(key))
        if order.get(key) and t is None:
            out.append((key, text))
        if t is not None and t > datetime.now() + timedelta(minutes=10):
            out.append((key, f"{text} je u budućnosti"))
    t, f = _dt(order.get("taken_at")), _dt(order.get("formalin_at"))
    if t is not None and f is not None and f < t:
        out.append(("formalin_at", "Fiksativ ne može biti pre uzimanja uzorka"))
    return out


def _clean(order: dict) -> dict:
    keys = {f.key for f in FIELDS.get(order.get("kind"), []) + CLINICAL}
    return {k: v for k, v in (order.get("answers") or {}).items() if k in keys and I._filled(v)}


# ---------------------------------------------------------------- the paper
def _v(order: dict, key: str) -> str:
    return I._value(ALL_FIELDS[key], (order.get("answers") or {}).get(key))


def order_lines(order: dict, names: dict | None = None) -> list[str]:
    """The lines of the printed order (A4, black on white; the order number bar code is drawn beside them)."""
    names = names or {}
    a = order.get("answers") or {}
    who = order.get("ordered_by") or ""
    dest = "Patologija (citologija)" if order.get("kind") == FLUID else "Patologija (Histolab)"
    lines = [f"O-RADS → {dest}          Uputnica {number_text(order) or '(nije sačuvana)'}"]
    if H.is_on(order):
        lines[0] += f"          {H.BADGE}"
    dept = "ginekologija" if order.get("series") == GIN else "radiologija"
    lines += ["",
              f"ID pacijenta: {order.get('patient_id') or '—'}",
              f"Uputio: {names.get(who, who) or '—'}, {dept}          Datum: {when(order.get('ordered_at')) or '—'}",
              "",
              order.get("lesion") or ("Ascites" if a.get("o_fluid") == ASCITES else "Promena —")]
    if order.get("exam_date"):
        lines.append(f"{'O-RADS MR' if order.get('modality') == O.MR else 'O-RADS ultrazvuk'}: "
                     f"{I.date_label(order.get('exam_date'))}")
    if order.get("kind") == FLUID:
        what = [_v(order, "o_fluid")]
        for key in ("o_how", "o_look"):
            if a.get(key):
                what.append(_v(order, key))
        if a.get("o_volume"):
            what.append(f"{a['o_volume']} ml")
        lines.append("Tečnost: " + ", ".join(w for w in what if w))
    else:
        proc = [_v(order, "o_procedure")]
        if a.get("o_guidance"):
            proc.append(f"navođenje: {_v(order, 'o_guidance')}")
        if a.get("o_needle"):
            proc.append(f"igla {a['o_needle']}")
        if a.get("o_cores"):
            proc.append(f"{a['o_cores']} uzoraka")
        line = ", ".join(p for p in proc if p)
        lines.append(line[:1].upper() + line[1:])
        fix = a.get("o_fixative_other") if a.get("o_fixative") == "Drugo (navesti)" else a.get("o_fixative")
        if fix:
            lines.append(f"Fiksativ: {fix}" + (f", od {when(order.get('formalin_at'))}" if order.get("formalin_at")
                                               else ""))
    lines.append(f"Uzorak uzet: {when(order.get('taken_at')) or '______________'}")
    lines.append(f"Šablon patologije: {WHAT_ALLOWED[allowed(order)]}")
    if a.get("o_clinical"):
        lines.append(f"Klinički podaci: {a['o_clinical']}")
    lines.append("")
    if order.get("received_at"):
        rb = order.get("received_by") or ""
        lines.append(f"Primio u laboratoriji: {names.get(rb, rb)}, {when(order.get('received_at'))}, "
                     f"{order.get('received_count') or '—'} posuda/uzoraka")
    else:
        lines.append("Primio u laboratoriji: ____________________   kod: ______   vreme: __________")
    return lines


def label_lines(order: dict) -> list[str]:
    """Two short lines of the sticker (container or tube) under the bar code. The order number
    is printed beneath the code (it is what the code carries, RO5), so the first line begins with the patient ID."""
    n = order.get("lesion_n")
    pid = f"ID {order['patient_id']}" if order.get("patient_id") else ""
    first = [pid, f"promena {n}" if n else "", kind_word(order)]
    return [" · ".join(x for x in first if x), when(order.get("taken_at")) or "vreme: __________"]


# ---------------------------------------------------------------- the database
SCHEMA = """
CREATE TABLE IF NOT EXISTS orads_orders (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    series         TEXT NOT NULL,                 -- GIN (Ginekolog workplace) | IMG (radiologist, shared series)
    year           INTEGER NOT NULL,
    seq            INTEGER NOT NULL,
    kind           TEXT NOT NULL,                 -- biopsy | fluid
    patient_id     TEXT NOT NULL,                 -- hospital patient ID, 1-999999 (never a name)
    report_id      INTEGER NOT NULL,              -- the O-RADS report (orads_reports.id)
    lesion_n       INTEGER,                       -- the lesion of that report (NULL: the ascites)
    status         TEXT NOT NULL DEFAULT 'open',  -- open | cancelled
    data           TEXT NOT NULL,                 -- JSON: answers, lesion label, exam date, modality
    ordered_by     TEXT, ordered_at TEXT,
    taken_at       TEXT, formalin_at TEXT,        -- the sample was taken (Uzorak uzet), put into the fixative
    received_by    TEXT, received_at TEXT,        -- the technician who accepted it, with their password
    received_count INTEGER, received_note TEXT,
    cancelled_by   TEXT, cancelled_at TEXT, cancel_reason TEXT,
    updated_by     TEXT, updated_at TEXT,
    version        INTEGER NOT NULL DEFAULT 1,
    hitno          INTEGER NOT NULL DEFAULT 0     -- urgent (hitno.py), on top of every list
);
CREATE UNIQUE INDEX IF NOT EXISTS orads_orders_number ON orads_orders (series, year, seq);
CREATE INDEX IF NOT EXISTS orads_orders_patient ON orads_orders (patient_id);
CREATE INDEX IF NOT EXISTS orads_orders_report ON orads_orders (report_id);
CREATE INDEX IF NOT EXISTS orads_orders_updated ON orads_orders (updated_at);
CREATE TABLE IF NOT EXISTS orads_order_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id  INTEGER NOT NULL,
    at        TEXT NOT NULL,
    user      TEXT,
    action    TEXT NOT NULL,                      -- created | saved | received | cancelled | receipt_undone | linked
    reason    TEXT,
    snapshot  TEXT
);
CREATE INDEX IF NOT EXISTS orads_order_log_order ON orads_order_log (order_id);
"""


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def may_order(user) -> bool:
    return user is None or user.can(PERM_ORDER)


def may_order_report(user, report: dict | None) -> bool:
    """An O-RADS MRI report: only who may write it (the radiologist, the Administrator)."""
    if not may_order(user):
        return False
    return not O.is_mri(report) or O.may_mri(user)


def may_receive(user, kind: str) -> bool:
    """A biopsy: a laboratory technician of Histolab (or of Imunolab and Histolab) or the Administrator; the fluid:
    the cytology bench (cyto_bench.may_receive)."""
    if user is None:
        return True
    if kind == FLUID:
        from . import cyto_bench
        return cyto_bench.may_receive(user)
    if not user.can("imaging_receive"):
        return False
    from .lab import user_labs
    return user.role == "admin" or "histo" in user_labs(user)


_WAITING = "status = 'open' AND received_at IS NULL"
_URGENT = H.order_sql(only_when=_WAITING)
HITNO_REFUSED = "Oznaku „Hitno” stavlja i skida samo patolog ili administrator."


def may_switch_hitno(user, order: dict) -> bool:
    return (order.get("stage") or stage(order)) in WAITING and H.may_set(user)


def ensure(conn) -> None:
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='orads_order_log'").fetchone() is None:
        conn.executescript(SCHEMA)


class OradsOrderStore:
    def __init__(self, conn):
        self.conn = conn
        ensure(conn)
        self.reports = O.OradsStore(conn)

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
        for k in ("lesion", "exam_date", "modality"):
            d[k] = data.get(k)
        d["number"] = number_text(d)
        d["stage"] = stage(d)
        d["_source"] = ORADS
        return d

    def get(self, order_id: int) -> dict | None:
        return self._row(self.conn.execute("SELECT * FROM orads_orders WHERE id=?", (order_id,)).fetchone())

    def by_number(self, text: str) -> dict | None:
        p = parse_number(text)
        if p is None:
            return None
        return self._row(self.conn.execute("SELECT * FROM orads_orders WHERE series=? AND year=? AND seq=?",
                                           p).fetchone())

    def of_report(self, report_id: int) -> list[dict]:
        rows = self.conn.execute(f"SELECT * FROM orads_orders WHERE report_id=? ORDER BY {_URGENT}, id",
                                 (report_id,))
        return [self._row(r) for r in rows]

    def of_patient(self, patient, open_only: bool = False) -> list[dict]:
        sql = "SELECT * FROM orads_orders WHERE patient_id=?"
        if open_only:
            sql += f" AND {_WAITING}"
        rows = self.conn.execute(sql + f" ORDER BY {_URGENT}, id DESC", (I.patient_id(patient),))
        return [self._row(r) for r in rows]

    def waiting(self, kinds=(BIOPSY, FLUID)) -> list[dict]:
        """Every order whose sample the laboratory has not received yet, urgent first (the receptions)."""
        marks = ",".join("?" * len(kinds))
        rows = self.conn.execute(f"SELECT * FROM orads_orders WHERE {_WAITING} AND kind IN ({marks}) "
                                 f"ORDER BY {H.order_sql()}, id", tuple(kinds))
        return [self._row(r) for r in rows]

    def stamp(self) -> tuple:
        return tuple(self.conn.execute("SELECT COUNT(*), MAX(updated_at), MAX(id) FROM orads_orders").fetchone())

    def log(self, order_id: int) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT at, user, action, reason FROM orads_order_log WHERE order_id=? ORDER BY id", (order_id,))]

    # ---------------------------------------------------------------- writing
    def _log(self, order_id: int, user, action: str, reason: str | None = None) -> None:
        snap = self.get(order_id)
        self.conn.execute("INSERT INTO orads_order_log (order_id, at, user, action, reason, snapshot) "
                          "VALUES (?,?,?,?,?,?)",
                          (order_id, _now(), user if isinstance(user, str) else getattr(user, "username", None),
                           action, reason, json.dumps(snap, ensure_ascii=False, default=str)))

    def new_for(self, report_id: int, n: int | None = None, kind: str = BIOPSY, fluid: str = "") -> dict:
        report = self.reports.get(report_id)
        if report is None:
            raise OrderError("Prvo sačuvajte O-RADS nalaz.")
        return blank(report, n, kind, fluid)

    def _next_seq(self, series: str, year: int) -> int:
        if series == IMG:                          # one series with the imaging centre's own orders
            from .imaging_orders import next_seq
            return next_seq(self.conn, year)
        return self.conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM orads_orders WHERE series=? AND year=?",
                                 (series, year)).fetchone()[0]

    def save(self, order: dict, user=None, hitno: bool | None = None, series: str | None = None) -> dict:
        """A new order (id None: gets the next number of its series – GIN or IMG, series_for) or a change of the
        version opened. hitno: the mark ticked when the order is made (a pathologist or the Administrator only)."""
        if not may_order(user):
            raise OrderError("Uputnicu piše ginekolog ili radiolog (ili administrator).")
        gaps = order_missing(order)
        if gaps:
            raise OrderError("Nedostaje: " + "; ".join(t for _k, t in gaps))
        report = self.reports.get(order["report_id"])
        if report is None:
            raise OrderError("Nalaz ove uputnice više ne postoji.")
        if not may_order_report(user, report):
            raise OrderError("Uputnicu iz O-RADS MR nalaza piše radiolog (ili administrator).")
        pid = I.patient_id(order.get("patient_id"))
        if report["patient_id"] != pid:
            raise OrderError("ID pacijenta uputnice nije isti kao u nalazu.")
        n = order.get("lesion_n")
        x = _lesion(report, n) if n is not None else None
        if n is not None and x is None:
            raise OrderError(f"U nalazu nema promene {n} – izaberite promenu ponovo.")
        if hitno and not H.may_set(user):
            raise OrderError(HITNO_REFUSED)
        data = json.dumps({"answers": _clean(order), "lesion": lesion_label(report, x) if x else "",
                           "exam_date": report.get("exam_date"), "modality": O.modality(report)}, ensure_ascii=False)
        taken = order.get("taken_at") or None
        formalin = (order.get("formalin_at") or None) if order.get("kind") == BIOPSY else None
        now, who = _now(), getattr(user, "username", None)
        if order.get("id") is None:
            series = series if series in SERIES else series_for(user)
            year = date.today().year
            for _try in range(5):                       # two PCs at the same moment: the unique number decides
                try:
                    with numbering.write_lock(self.conn):     # fix group 7: number read under the lock
                        seq = self._next_seq(series, year)
                        cur = self.conn.execute(
                            "INSERT INTO orads_orders (series, year, seq, kind, patient_id, report_id, lesion_n, "
                            "status, data, ordered_by, ordered_at, taken_at, formalin_at, updated_by, updated_at, "
                            "version, hitno) VALUES (?,?,?,?,?,?,?,'open',?,?,?,?,?,?,?,1,?)",
                            (series, year, seq, order["kind"], pid, report["id"], n, data, who, now, taken, formalin,
                             who, now, 1 if hitno else 0))
                        if series == IMG:
                            from .imaging_orders import img_taken_elsewhere
                            if img_taken_elsewhere(self.conn, year, seq, "orads_orders"):
                                raise sqlite3.IntegrityError("IMG number taken by an imaging order")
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
        if order.get("kind") != old["kind"]:
            raise OrderError("Vrsta uputnice se ne menja – poništite je i napišite novu.")
        with self.conn:
            cur = self.conn.execute(
                "UPDATE orads_orders SET lesion_n=?, data=?, taken_at=?, formalin_at=?, "
                "updated_by=?, updated_at=?, version=version+1 "
                "WHERE id=? AND version=? AND status='open' AND received_at IS NULL",
                (n, data, taken, formalin, who, now, oid, order.get("version")))
            if cur.rowcount != 1:              # C42: another PC saved, received or cancelled it at the same moment
                from .order_reception import changed_text
                raise OrderConflict(changed_text(self.get(oid)))
            self._log(oid, user, "saved")
        return self.get(oid)

    def receive(self, order_id: int, users, username: str, password: str, count: int, note: str = "",
                case_number: str = "") -> dict:
        """The laboratory accepts the sample: a biopsy at Histolab, the fluid at the Citologija bench. The technician
        (or the Administrator) confirms with their own sign-in password; case_number: the PH number the sample gets
        (required) – the order is linked to that case (order_links, only the templates the order allows), checked
        before anything is written. The fluid gets its card in „Primljeno” on the Citologija board."""
        from . import cyto_bench
        from . import order_links as L
        from .auth import AuthError
        o = self.get(order_id)
        if o is None:
            raise OrderError("Uputnica više ne postoji.")
        if o["stage"] == "cancelled":
            raise OrderError("Uputnica je poništena – uzorak se ne prima po njoj.")
        if o["stage"] == "received":
            raise OrderError(f"Uzorak je već primljen ({o.get('received_by')}, {when(o.get('received_at'))}).")
        if not count or int(count) < 1:
            raise OrderError("Upišite koliko je posuda / uzoraka primljeno.")
        try:
            tech = users.authenticate(username, password)
        except AuthError as e:
            raise OrderError(str(e)) from None
        if not may_receive(tech, o["kind"]):
            raise OrderError("Tečnost prima laboratorijski tehničar citologije (ili administrator)."
                             if o["kind"] == FLUID else "Biopsiju prima laboratorijski tehničar Histolaba (ili administrator).")
        number = (case_number or "").strip()
        if not number:
            raise OrderError("Upišite broj slučaja (PH) koji uzorak dobija.")
        try:
            L.check_link(self.conn, ORADS, order_id, number)
        except L.LinkError as e:
            raise OrderError(str(e)) from None
        from . import order_reception as R

        def card(tx):
            return cyto_bench.receive(tx, tech, number=number, source=ORADS, material="fluid",
                                      patient_id=str(o.get("patient_id") or ""), order_ref=o["number"],
                                      note=" · ".join(x for x in (kind_word(o), (note or "").strip()) if x),
                                      hitno=H.is_on(o), check_user=False)

        R.receive(self.conn, table="orads_orders", order_id=order_id, tech=tech, count=count, note=note, log=self._log,
                  error=OrderError, source=ORADS, number=number, card=card if o["kind"] == FLUID else None)
        return self.get(order_id)

    def cancel(self, order_id: int, user=None, reason: str = "") -> dict:
        """„Poništi uputnicu” – before the laboratory has the sample; the number is never given again."""
        if not may_order(user):
            raise OrderError("Uputnicu poništava ginekolog ili radiolog (ili administrator).")
        o = self.get(order_id)
        if o is None:
            raise OrderError("Uputnica više ne postoji.")
        if o["stage"] == "received":
            raise OrderError("Laboratorija je već primila uzorak – uputnica se ne poništava.")
        if o["stage"] == "cancelled":
            return o
        if not reason.strip():
            raise OrderError("Navedite razlog poništavanja.")
        from . import order_reception as R
        R.cancel(self.conn, table="orads_orders", order_id=order_id, user=user, reason=reason, log=self._log,
                 error=OrderError,
                 received="Laboratorija je u međuvremenu primila uzorak – uputnica se ne poništava.")
        return self.get(order_id)

    def set_hitno(self, order_id: int, user, on: bool) -> bool:
        o = self.get(order_id)
        if o is None:
            raise OrderError("Uputnica više ne postoji.")
        if o["stage"] not in WAITING:
            raise OrderError("Uputnica više ne čeka laboratoriju – uzorak je primljen ili je uputnica poništena.")
        if not H.may_set(user):
            raise OrderError(HITNO_REFUSED)
        if bool(o.get(H.COLUMN)) == bool(on):
            return False
        who, now = getattr(user, "username", None), _now()
        with self.conn:
            cur = self.conn.execute(f"UPDATE orads_orders SET hitno=?, updated_by=?, updated_at=?, version=version+1"
                                    f" WHERE id=? AND {_WAITING}", (1 if on else 0, who, now, order_id))
            if cur.rowcount != 1:
                raise OrderError("Uzorak je u međuvremenu primljen ili je uputnica poništena.")
            self._log(order_id, user, H.ON_ACTION if on else H.OFF_ACTION)
        return True

    def undo_receive(self, order_id: int, user=None, reason: str = "") -> dict:
        """The Administrator only: a receipt noted on the wrong order goes back (the log keeps it), with its link."""
        if user is not None and getattr(user, "role", None) != "admin":
            raise OrderError("Prijem poništava samo administrator.")
        o = self.get(order_id)
        if o is None or o["stage"] != "received":
            raise OrderError("Uzorak po ovoj uputnici nije primljen.")
        if not reason.strip():
            raise OrderError("Navedite razlog.")
        from . import order_reception as R
        R.undo(self.conn, table="orads_orders", source=ORADS, order_id=order_id, user=user, reason=reason,
               log=self._log, error=OrderError, order_ref=o.get("number") or "")
        return self.get(order_id)


# ---------------------------------------------------------------- the result back at the O-RADS window
RESULT_MAX = 90


CHANGING_TEXT = "izveštaj se menja – dijagnoza će biti prikazana po potpisivanju"


def result_line(conn, order_id: int, protocols: dict | None = None) -> str:
    """The short result badge of a signed case linked to the order: the case's diagnosis line as printed (no
    interpretation, cut at RESULT_MAX characters); '' until the case is signed; while a signed report is being
    changed only CHANGING_TEXT (the answers are a draft then)."""
    from . import amendments
    from . import order_links as L
    info = L.signed_report(conn, ORADS, order_id)
    if info["state"] == "changing":        # C45: never the diagnosis of a draft – only that a change is in progress
        return f"PH {info['case_number']}: " + CHANGING_TEXT
    if info["state"] != "final":
        return ""
    row = conn.execute("SELECT c.protocol_id, c.answers FROM order_cases l JOIN cases c ON c.id=l.case_id "
                       "WHERE l.source=? AND l.order_id=?", (ORADS, order_id)).fetchone()
    line = ""
    if row is not None and protocols:
        try:
            answers = json.loads(row[1] or "{}")
        except (TypeError, ValueError):
            answers = {}
        lines = amendments.diagnosis_lines(protocols.get(row[0]), answers)
        if lines:
            line = lines[0].split(": ", 1)[-1] if ": " in lines[0] else lines[0]
    line = " ".join(line.split()) or "nalaz potpisan"
    if len(line) > RESULT_MAX:
        line = line[:RESULT_MAX - 1].rstrip() + "…"
    return f"PH {info['case_number']}: {line}"


def results_of_report(conn, report_id: int, protocols: dict | None = None) -> dict:
    """{lesion n (None: the ascites): [result lines of the signed cases]} of one report's orders."""
    out: dict = {}
    for o in OradsOrderStore(conn).of_report(report_id):
        if o["stage"] == "cancelled":
            continue
        line = result_line(conn, o["id"], protocols)
        if line:
            out.setdefault(o.get("lesion_n"), []).append(line)
    return out


def stamp(conn) -> tuple:
    """Changes when a case linked to an O-RADS order is signed, amended or reopened."""
    from . import order_links as L
    L.ensure(conn)
    return tuple(conn.execute("SELECT COUNT(*), MAX(c.updated_at), MAX(c.finalized_at) FROM order_cases l JOIN cases c "
                              "ON c.id=l.case_id WHERE l.source=?", (ORADS,)).fetchone())


# ---------------------------------------------------------------- order_sources
def start(conn, order: dict) -> dict:
    """„Novi slučaj po uputnici”: the suggested template, the clinical text in its clinical field, and the PH number
    the laboratory gave at the reception."""
    from . import order_links as L
    row = L.case_of(conn, ORADS, order["id"]) if order.get("id") is not None else None
    pid = suggested(order)
    clinical = (order.get("answers") or {}).get("o_clinical") or ""
    answers = {"clinical_data": f"Uputnica {order.get('number') or number_text(order)}: {clinical}".strip(": ")} \
        if clinical else {}
    return {"protocol": pid, "answers": answers, "case_number": (row or {}).get("case_number") or ""}


def fixation(order: dict) -> dict | None:
    """removed_at / formalin_in of a biopsy (never of the fluid)."""
    if order.get("kind") != BIOPSY:
        return None
    out = {k: v for k, v in (("removed_at", order.get("taken_at")), ("formalin_in", order.get("formalin_at"))) if v}
    return out or None
