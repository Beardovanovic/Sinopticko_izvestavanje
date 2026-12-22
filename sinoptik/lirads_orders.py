"""LI-RADS: the order to pathology from a LI-RADS observation (v0.145.0, plan step 8, LI-RADS half; no Qt here).

Coordinator's design, 10 Dec 2026 (on the plan Bojan said "Go" to): from a saved LI-RADS report (CT/MR, ultrasound
surveillance or treatment response) the radiologist orders a liver needle biopsy of one observation, received at
Histolab. Built like the O-RADS orders (orads_orders.py, v0.143.0) and the minimum flow of thyroid_orders.py:

- the number IMG-nnnn/yy – the series of the Centar za imidžing dijagnostiku, counted together with its own orders
  and the radiologist's O-RADS orders (imaging_orders.IMG_TABLES / next_seq / img_taken_elsewhere);
- stages Popunjeno -> Uzorak uzet -> Primljeno u laboratoriji, or Poništeno; reception at Histolab with the
  technician's own sign-in password and the PH number (the order is linked to that case, order_links, source
  LIRADS); cancel and undo with a reason; „Hitno” (only a pathologist or the Administrator sets it); the order's log;
  the paper order and the container sticker;
- the case answering the order may have only the liver needle biopsy template „Jetra – iglena biopsija”
  (nt_liver_bx), the CAP hepatocellular carcinoma template or the CAP intrahepatic bile duct template;
- the signed pathology report comes back read only (order_links.signed_report) with a short result badge on the
  observation and on its marker of the liver diagram: the case's diagnosis line, no interpretation (result_line).

Only the hospital patient ID and the PH number – never a name or an admission number. No risk percentage, no MKB-10
code. Tables of the shared database made when first needed (lirads_orders, lirads_order_log): no schema version.
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, datetime, timedelta

from . import storage
from . import hitno as H
from . import imaging as I
from . import lirads as LR
from . import order_sources as OS

LIRADS = "lirads"                     # order_cases.source, order_sources key (registered there)
SERIES = "IMG"                        # the imaging centre's series (radiologists only write LI-RADS)
TABLE = "lirads_orders"
TITLE = "Uputnica za biopsiju jetre (LI-RADS)"
PERM_ORDER = "lirads_order"

# the templates a case answering the order may have (order_sources): protocol ids
BIOPSY_PROTOCOL = "nt_liver_bx"       # „Jetra – iglena biopsija” (the last commit of this version)
ALLOWED = OS.LIRADS_BIOPSY            # the liver biopsy template, CAP HCC, CAP intrahepatic bile ducts
WHAT_ALLOWED = OS.get(LIRADS).what_allowed

# ---------------------------------------------------------------- the fields of the order
FORMALIN = "10 % puferisani formalin"
OTHER_FIX = "Drugo (navesti)"
PROCEDURES = ["Perkutana iglena biopsija (core)", "Transjugularna biopsija", "Laparoskopska / hirurška biopsija"]
GUIDANCE = ["Ultrazvuk", "CT", "Bez navođenja slikom (transjugularno)"]
TARGETS = ["Opservacija (fokalna lezija)", "Opservacija i posebno pozadinska jetra"]
NEEDLES = ["14 G", "16 G", "18 G", "20 G"]
FIELDS = [
    I.Field("o_procedure", "Vrsta biopsije", "combo", tuple(PROCEDURES)),
    I.Field("o_target", "Šta se uzima", "radio", tuple(TARGETS)),
    I.Field("o_guidance", "Navođenje", "radio", tuple(GUIDANCE)),
    I.Field("o_needle", "Igla", "combo", tuple(NEEDLES)),
    I.Field("o_cores", "Broj cilindara iz opservacije", "num"),
    I.Field("o_bg_cores", "Broj cilindara pozadinske jetre", "num"),
    I.Field("o_fixative", "Fiksativ", "radio", (FORMALIN, OTHER_FIX)),
    I.Field("o_fixative_other", "Drugi fiksativ", "text"),
]
CLINICAL = [I.Field("o_clinical", "Klinički podaci za patologa", "text")]
ALL_FIELDS = {f.key: f for f in FIELDS + CLINICAL}

STAGES = {"ordered": "Popunjeno – čeka uzimanje uzorka", "taken": "Uzorak uzet – čeka prijem u laboratoriji",
          "received": "Primljeno u laboratoriji", "cancelled": "Poništeno"}
WAITING = ("ordered", "taken")


class OrderError(LR.LiradsError):
    pass


class OrderConflict(OrderError):
    """Someone saved the order since it was opened."""


# ---------------------------------------------------------------- numbers and stages
def number_text(order: dict) -> str:
    """'IMG-0107/26'; '' for an order not saved yet."""
    if not order.get("seq") or not order.get("year"):
        return ""
    return f"{SERIES}-{int(order['seq']):04d}/{int(order['year']) % 100:02d}"


_NUMBER_RE = re.compile(r"\s*IMG\s*-?\s*(\d{1,4})\s*/\s*(\d{2})\s*", re.I)


def parse_number(text: str) -> tuple[int, int] | None:
    """'IMG-0107/26', 'img 107/26' -> (2026, 107); None when it is no IMG number."""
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
    """„IMG-0107/26 · biopsija jetre · Uzorak uzet – čeka prijem u laboratoriji” (under the observation card)."""
    st = order.get("stage") or stage(order)
    text = f"{order.get('number') or number_text(order)} · biopsija jetre · {STAGES.get(st, '')}"
    return f"{H.BADGE} · {text}" if H.is_on(order) and st in WAITING else text


def allowed(order: dict | None) -> frozenset | None:
    """The protocols a case answering the order may have (order_sources)."""
    return None if order is None else ALLOWED


# ---------------------------------------------------------------- the observation and the report
def _obs(report: dict, n) -> dict | None:
    return next((o for o in report.get("observations") or [] if o.get("n") == n), None)


def obs_category(report: dict, o: dict, ev: dict | None = None) -> str | None:
    """The category the observation has in the report: the final one (CT/MR, treatment response) or what it adds to
    the examination's category (ultrasound surveillance)."""
    ev = ev if ev is not None else LR.evaluate(report)
    if LR.kind_of(report) == LR.KIND_US:
        cw = (ev.get("obs") or {}).get(o.get("n"))
        return cw[0] if cw else None
    e = ev.get(o.get("n"))
    return e.get("final") if isinstance(e, dict) else None


def obs_label(report: dict, o: dict, ev: dict | None = None) -> str:
    """„Opservacija 2 – segment VII, 24 mm, LR-5” (the order's combo and the paper)."""
    v = o.get("values") or {}
    size = v.get("size_mm") or v.get("mass_mm") or v.get("pre_size_mm")
    cat = obs_category(report, o, ev)
    parts = [LR.segments_text(v), f"{size} mm" if size else "", cat or ""]
    return f"Opservacija {o.get('n')} – " + ", ".join(p for p in parts if p) if any(parts) \
        else f"Opservacija {o.get('n')}"


def clinical_default(report: dict, o: dict | None, ev: dict | None = None) -> str:
    """„LR-5; opservacija 2, segment VII, 24 mm; CT/MR jetre 10.12.2026; ciroza, hronični hepatitis B; AFP 48 ng/mL”
    – taken over from the report (the doctor may change it)."""
    ev = ev if ev is not None else LR.evaluate(report)
    parts = []
    if o is not None:
        cat = obs_category(report, o, ev)
        label = obs_label(report, o, ev).replace("Opservacija", "opservacija", 1).replace(" – ", ", ", 1)
        if cat:
            label = f"{cat}; " + label.replace(f", {cat}", "")
        parts.append(label)
        v = o.get("values") or {}
        if LR.kind_of(report) == LR.KIND_TRA and v.get("treatment"):
            treat = LR.label_of(LR.TRA_TREATMENT, v.get("treatment")).lower()
            parts.append(f"lečeno: {treat}" + (f" {LR.date_label(v['treat_date'])}" if v.get("treat_date") else ""))
    parts.append(f"{LR.KIND_LABELS.get(LR.kind_of(report), 'LI-RADS')} {LR.date_label(report.get('exam_date'))}")
    a = report.get("answers") or {}
    risk = [LR.label_of(LR.RISK, x) for x in LR.as_list(a.get("risk"))]
    risk = [r for r in risk if r]
    if risk:
        parts.append(", ".join(r[:1].lower() + r[1:] for r in risk))
    afp = LR.afp_line(report).rstrip(".")
    if afp:
        parts.append(afp.replace("AFP: ", "AFP ", 1))
    return "; ".join(p for p in parts if p)


def orderable(report: dict) -> list[dict]:
    return list(report.get("observations") or [])


def blank(report: dict, n: int | None = None) -> dict:
    """A new order of the (saved) report for observation n, with what the report gives filled in."""
    if n is None:
        n = (orderable(report) or [{}])[0].get("n")
    o = _obs(report, n) if n is not None else None
    ev = LR.evaluate(report)
    answers = {"o_procedure": PROCEDURES[0], "o_target": TARGETS[0], "o_guidance": GUIDANCE[0],
               "o_fixative": FORMALIN, "o_clinical": clinical_default(report, o, ev)}
    return {"id": None, "year": None, "seq": None, "patient_id": report.get("patient_id"),
            "report_id": report.get("id"), "obs_n": n, "status": "open", "answers": answers,
            "obs": obs_label(report, o, ev) if o else "", "exam_date": report.get("exam_date"),
            "report_kind": LR.kind_of(report), "ordered_by": None, "ordered_at": None, "taken_at": None,
            "formalin_at": None, "received_by": None, "received_at": None, "received_count": None,
            "received_note": None, "hitno": 0, "version": 0}


def order_missing(order: dict) -> list[tuple[str, str]]:
    a = order.get("answers") or {}
    out = []
    if not I.valid_patient_id(order.get("patient_id")):
        out.append(("patient_id", "ID pacijenta (broj od 1 do 999999)"))
    if order.get("report_id") is None:
        out.append(("report_id", "Uputnica se pravi iz sačuvanog LI-RADS izveštaja"))
    if order.get("obs_n") is None:
        out.append(("obs_n", "Opservacija iz izveštaja"))
    for key, text in (("o_procedure", "Vrsta biopsije"), ("o_target", "Šta se uzima"), ("o_guidance", "Navođenje"),
                      ("o_fixative", "Fiksativ")):
        if not I._filled(a.get(key)):
            out.append((key, text))
    if a.get("o_fixative") == OTHER_FIX and not I._filled(a.get("o_fixative_other")):
        out.append(("o_fixative_other", "Drugi fiksativ"))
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
    a = order.get("answers") or {}
    out = {k: v for k, v in a.items() if k in ALL_FIELDS and I._filled(v)}
    for k in ("o_cores", "o_bg_cores"):                 # an empty spin box gives 0: not a count
        if str(out.get(k, "")).strip() in ("0", ""):
            out.pop(k, None)
    if out.get("o_target") != TARGETS[1]:
        out.pop("o_bg_cores", None)
    if out.get("o_fixative") != OTHER_FIX:
        out.pop("o_fixative_other", None)
    return out


# ---------------------------------------------------------------- the paper
def _v(order: dict, key: str) -> str:
    return I._value(ALL_FIELDS[key], (order.get("answers") or {}).get(key))


def order_lines(order: dict, names: dict | None = None) -> list[str]:
    """The lines of the printed order (A4, black on white; the patient ID bar code is drawn beside them)."""
    names = names or {}
    a = order.get("answers") or {}
    who = order.get("ordered_by") or ""
    lines = [f"LI-RADS → Patologija (Histolab)          Uputnica {number_text(order) or '(nije sačuvana)'}"]
    if H.is_on(order):
        lines[0] += f"          {H.BADGE}"
    lines += ["",
              f"ID pacijenta: {order.get('patient_id') or '—'}",
              f"Uputio: {names.get(who, who) or '—'}, radiologija          Datum: {when(order.get('ordered_at')) or '—'}",
              "",
              order.get("obs") or "Opservacija —"]
    if order.get("exam_date"):
        lines.append(f"{LR.KIND_LABELS.get(order.get('report_kind') or LR.KIND_CTMR, 'LI-RADS')}: "
                     f"{I.date_label(order.get('exam_date'))}")
    proc = [_v(order, "o_procedure")]
    if a.get("o_guidance"):
        proc.append(f"navođenje: {_v(order, 'o_guidance')}")
    if a.get("o_needle"):
        proc.append(f"igla {a['o_needle']}")
    line = ", ".join(p for p in proc if p)
    lines.append(line[:1].upper() + line[1:])
    take = [f"Uzima se: {_v(order, 'o_target').lower()}"]
    if a.get("o_cores"):
        take.append(f"cilindara iz opservacije: {a['o_cores']}")
    if a.get("o_bg_cores") and a.get("o_target") == TARGETS[1]:
        take.append(f"cilindara pozadinske jetre (posebna posuda): {a['o_bg_cores']}")
    lines.append("; ".join(t for t in take if t))
    fix = a.get("o_fixative_other") if a.get("o_fixative") == OTHER_FIX else a.get("o_fixative")
    if fix:
        lines.append(f"Fiksativ: {fix}" + (f", od {when(order.get('formalin_at'))}" if order.get("formalin_at")
                                           else ""))
    lines.append(f"Uzorak uzet: {when(order.get('taken_at')) or '______________'}")
    lines.append(f"Šablon patologije: {WHAT_ALLOWED[ALLOWED]}")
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
    """Two short lines of the sticker (container) under the bar code."""
    n = order.get("obs_n")
    first = [number_text(order), f"opservacija {n}" if n else "", "jetra"]
    return [" · ".join(x for x in first if x), when(order.get("taken_at")) or "vreme: __________"]


# ---------------------------------------------------------------- the database
SCHEMA = """
CREATE TABLE IF NOT EXISTS lirads_orders (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    year           INTEGER NOT NULL,
    seq            INTEGER NOT NULL,              -- IMG-seq/yy, one series with the imaging centre's orders
    patient_id     TEXT NOT NULL,                 -- hospital patient ID, 1-999999 (never a name)
    report_id      INTEGER NOT NULL,              -- the LI-RADS report (lirads_reports.id)
    obs_n          INTEGER NOT NULL,              -- the observation of that report
    status         TEXT NOT NULL DEFAULT 'open',  -- open | cancelled
    data           TEXT NOT NULL,                 -- JSON: answers, observation label, exam date, report kind
    ordered_by     TEXT, ordered_at TEXT,
    taken_at       TEXT, formalin_at TEXT,        -- the sample was taken (Uzorak uzet), put into the fixative
    received_by    TEXT, received_at TEXT,        -- the technician who accepted it, with their password
    received_count INTEGER, received_note TEXT,
    cancelled_by   TEXT, cancelled_at TEXT, cancel_reason TEXT,
    updated_by     TEXT, updated_at TEXT,
    version        INTEGER NOT NULL DEFAULT 1,
    hitno          INTEGER NOT NULL DEFAULT 0     -- urgent (hitno.py), on top of every list
);
CREATE UNIQUE INDEX IF NOT EXISTS lirads_orders_number ON lirads_orders (year, seq);
CREATE INDEX IF NOT EXISTS lirads_orders_patient ON lirads_orders (patient_id);
CREATE INDEX IF NOT EXISTS lirads_orders_report ON lirads_orders (report_id);
CREATE INDEX IF NOT EXISTS lirads_orders_updated ON lirads_orders (updated_at);
CREATE TABLE IF NOT EXISTS lirads_order_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id  INTEGER NOT NULL,
    at        TEXT NOT NULL,
    user      TEXT,
    action    TEXT NOT NULL,                      -- created | saved | received | cancelled | receipt_undone | hitno
    reason    TEXT,
    snapshot  TEXT
);
CREATE INDEX IF NOT EXISTS lirads_order_log_order ON lirads_order_log (order_id);
"""


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def may_order(user) -> bool:
    return user is None or user.can(PERM_ORDER)


def may_receive(user) -> bool:
    """A laboratory technician of Histolab (or of Imunolab and Histolab) or the Administrator."""
    if user is None:
        return True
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
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='lirads_order_log'").fetchone() is None:
        conn.executescript(SCHEMA)


class LiradsOrderStore:
    def __init__(self, conn):
        self.conn = conn
        ensure(conn)
        self.reports = LR.LiradsStore(conn)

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
        for k in ("obs", "exam_date", "report_kind", "category"):
            d[k] = data.get(k)
        d["segments"] = data.get("segments") or []
        d["series"] = SERIES
        d["number"] = number_text(d)
        d["stage"] = stage(d)
        d["_source"] = LIRADS
        return d

    def get(self, order_id: int) -> dict | None:
        return self._row(self.conn.execute("SELECT * FROM lirads_orders WHERE id=?", (order_id,)).fetchone())

    def by_number(self, text: str) -> dict | None:
        p = parse_number(text)
        if p is None:
            return None
        return self._row(self.conn.execute("SELECT * FROM lirads_orders WHERE year=? AND seq=?", p).fetchone())

    def of_report(self, report_id: int) -> list[dict]:
        rows = self.conn.execute(f"SELECT * FROM lirads_orders WHERE report_id=? ORDER BY {_URGENT}, id",
                                 (report_id,))
        return [self._row(r) for r in rows]

    def of_patient(self, patient, open_only: bool = False) -> list[dict]:
        sql = "SELECT * FROM lirads_orders WHERE patient_id=?"
        if open_only:
            sql += f" AND {_WAITING}"
        rows = self.conn.execute(sql + f" ORDER BY {_URGENT}, id DESC", (I.patient_id(patient),))
        return [self._row(r) for r in rows]

    def waiting(self) -> list[dict]:
        """Every order whose sample Histolab has not received yet, urgent first (the reception)."""
        rows = self.conn.execute(f"SELECT * FROM lirads_orders WHERE {_WAITING} ORDER BY {H.order_sql()}, id")
        return [self._row(r) for r in rows]

    def stamp(self) -> tuple:
        return tuple(self.conn.execute("SELECT COUNT(*), MAX(updated_at), MAX(id) FROM lirads_orders").fetchone())

    def log(self, order_id: int) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT at, user, action, reason FROM lirads_order_log WHERE order_id=? ORDER BY id", (order_id,))]

    # ---------------------------------------------------------------- writing
    def _log(self, order_id: int, user, action: str, reason: str | None = None) -> None:
        snap = self.get(order_id)
        self.conn.execute("INSERT INTO lirads_order_log (order_id, at, user, action, reason, snapshot) "
                          "VALUES (?,?,?,?,?,?)",
                          (order_id, _now(), user if isinstance(user, str) else getattr(user, "username", None),
                           action, reason, json.dumps(snap, ensure_ascii=False, default=str)))

    def new_for(self, report_id: int, n: int | None = None) -> dict:
        report = self.reports.get(report_id)
        if report is None:
            raise OrderError("Prvo sačuvajte LI-RADS izveštaj.")
        return blank(report, n)

    def save(self, order: dict, user=None, hitno: bool | None = None) -> dict:
        """A new order (id None: gets the next IMG number) or a change of the version opened. hitno: the mark ticked
        when the order is made (a pathologist or the Administrator only)."""
        from .imaging_orders import img_taken_elsewhere, next_seq
        if not may_order(user):
            raise OrderError("Uputnicu za biopsiju jetre piše radiolog specijalista (ili administrator).")
        gaps = order_missing(order)
        if gaps:
            raise OrderError("Nedostaje: " + "; ".join(t for _k, t in gaps))
        report = self.reports.get(order["report_id"])
        if report is None:
            raise OrderError("Izveštaj ove uputnice više ne postoji.")
        pid = I.patient_id(order.get("patient_id"))
        if report["patient_id"] != pid:
            raise OrderError("ID pacijenta uputnice nije isti kao u izveštaju.")
        n = order.get("obs_n")
        o = _obs(report, n)
        if o is None:
            raise OrderError(f"U izveštaju nema opservacije {n} – izaberite opservaciju ponovo.")
        if hitno and not H.may_set(user):
            raise OrderError(HITNO_REFUSED)
        data = json.dumps({"answers": _clean(order), "obs": obs_label(report, o), "exam_date": report.get("exam_date"),
                           "report_kind": LR.kind_of(report), "category": obs_category(report, o),
                           "segments": LR.as_list((o.get("values") or {}).get("segments"))}, ensure_ascii=False)
        taken = order.get("taken_at") or None
        formalin = order.get("formalin_at") or None
        now, who = _now(), getattr(user, "username", None)
        if order.get("id") is None:
            year = date.today().year
            for _try in range(5):                       # two PCs at the same moment: the unique number decides
                try:
                    with self.conn:
                        seq = next_seq(self.conn, year)
                        cur = self.conn.execute(
                            "INSERT INTO lirads_orders (year, seq, patient_id, report_id, obs_n, status, data, "
                            "ordered_by, ordered_at, taken_at, formalin_at, updated_by, updated_at, version, hitno) "
                            "VALUES (?,?,?,?,?,'open',?,?,?,?,?,?,?,1,?)",
                            (year, seq, pid, report["id"], n, data, who, now, taken, formalin, who, now,
                             1 if hitno else 0))
                        if img_taken_elsewhere(self.conn, year, seq, TABLE):
                            raise sqlite3.IntegrityError("IMG number taken by another order table")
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
            self.conn.execute("UPDATE lirads_orders SET obs_n=?, data=?, taken_at=?, formalin_at=?, updated_by=?, "
                              "updated_at=?, version=version+1 WHERE id=?", (n, data, taken, formalin, who, now, oid))
            self._log(oid, user, "saved")
        return self.get(oid)

    def receive(self, order_id: int, users, username: str, password: str, count: int, note: str = "",
                case_number: str = "") -> dict:
        """Histolab accepts the sample. The technician (or the Administrator) confirms with their own sign-in
        password; case_number: the PH number the sample gets (required) – the order is linked to that case
        (order_links, only the templates the order allows), checked before anything is written."""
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
        if not may_receive(tech):
            raise OrderError("Biopsiju jetre prima laboratorijski tehničar Histolaba (ili administrator).")
        number = (case_number or "").strip()
        if not number:
            raise OrderError("Upišite broj slučaja (PH) koji uzorak dobija.")
        try:
            L.check_link(self.conn, LIRADS, order_id, number)
        except L.LinkError as e:
            raise OrderError(str(e)) from None
        now = _now()
        with self.conn:
            cur = self.conn.execute("UPDATE lirads_orders SET received_by=?, received_at=?, received_count=?, "
                                    "received_note=?, updated_by=?, updated_at=?, version=version+1 "
                                    f"WHERE id=? AND {_WAITING}",
                                    (tech.username, now, int(count), (note or "").strip() or None, tech.username,
                                     now, order_id))
            if cur.rowcount != 1:
                raise OrderError("Uzorak je u međuvremenu primljen ili je uputnica poništena.")
            self._log(order_id, tech, "received", (note or "").strip() or None)
        L.link(self.conn, LIRADS, order_id, number, tech)
        return self.get(order_id)

    def cancel(self, order_id: int, user=None, reason: str = "") -> dict:
        """„Poništi uputnicu” – before the laboratory has the sample; the number is never given again."""
        if not may_order(user):
            raise OrderError("Uputnicu poništava radiolog specijalista (ili administrator).")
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
            self.conn.execute("UPDATE lirads_orders SET status='cancelled', cancelled_by=?, cancelled_at=?, "
                              "cancel_reason=?, updated_by=?, updated_at=?, version=version+1 WHERE id=?",
                              (who, now, reason.strip(), who, now, order_id))
            self._log(order_id, user, "cancelled", reason.strip())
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
            cur = self.conn.execute(f"UPDATE lirads_orders SET hitno=?, updated_by=?, updated_at=?, version=version+1"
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
        who, now = getattr(user, "username", None), _now()
        with self.conn:
            self.conn.execute("UPDATE lirads_orders SET received_by=NULL, received_at=NULL, received_count=NULL, "
                              "received_note=NULL, updated_by=?, updated_at=?, version=version+1 WHERE id=?",
                              (who, now, order_id))
            self._log(order_id, user, "receipt_undone", reason.strip())
        from . import order_links as L
        L.unlink(self.conn, LIRADS, order_id, user, reason)
        return self.get(order_id)


# ---------------------------------------------------------------- the result back at the LI-RADS window
RESULT_MAX = 90


def result_line(conn, order_id: int, protocols: dict | None = None) -> str:
    """The short result badge of a signed case linked to the order: the case's diagnosis line as printed (no
    interpretation, cut at RESULT_MAX characters); '' until the case is signed."""
    from . import amendments
    from . import order_links as L
    info = L.signed_report(conn, LIRADS, order_id)
    if info["state"] not in ("final", "changing"):
        return ""
    row = conn.execute("SELECT c.protocol_id, c.answers FROM order_cases l JOIN cases c ON c.id=l.case_id "
                       "WHERE l.source=? AND l.order_id=?", (LIRADS, order_id)).fetchone()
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
    """{observation n: [result lines of the signed cases]} of one report's orders."""
    out: dict = {}
    for o in LiradsOrderStore(conn).of_report(report_id):
        if o["stage"] == "cancelled":
            continue
        line = result_line(conn, o["id"], protocols)
        if line:
            out.setdefault(o.get("obs_n"), []).append(line)
    return out


def stamp(conn) -> tuple:
    """Changes when a case linked to a LI-RADS order is signed, amended or reopened."""
    from . import order_links as L
    L.ensure(conn)
    return tuple(conn.execute("SELECT COUNT(*), MAX(c.updated_at), MAX(c.finalized_at) FROM order_cases l JOIN cases c "
                              "ON c.id=l.case_id WHERE l.source=?", (LIRADS,)).fetchone())


# ---------------------------------------------------------------- order_sources
START_BX_TYPE = {TARGETS[0]: "targeted", TARGETS[1]: "both"}
START_PROCEDURE = {"Ultrazvuk": "perc_us", "CT": "perc_ct"}


def start(conn, order: dict) -> dict:
    """„Novi slučaj po uputnici”: the liver biopsy template with what the order gives – the clinical text, the link
    line (order number, observation, segment, category), the kind of biopsy, the way it was taken and the segments –
    and the PH number the laboratory gave at the reception."""
    from . import order_links as L
    row = L.case_of(conn, LIRADS, order["id"]) if order.get("id") is not None else None
    a = order.get("answers") or {}
    number = order.get("number") or number_text(order)
    answers: dict = {}
    if a.get("o_clinical"):
        answers["clinical_data"] = f"Uputnica {number}: {a['o_clinical']}"
    ref = [number, order.get("obs") or ""]
    answers["lirads_ref"] = " · ".join(x for x in ref if x)
    if a.get("o_target") in START_BX_TYPE:
        answers["bx_type"] = START_BX_TYPE[a["o_target"]]
    if a.get("o_procedure") == PROCEDURES[1]:
        answers["procedure"] = "transjugular"
    elif a.get("o_procedure") == PROCEDURES[2]:
        answers["procedure"] = "surgical"
    elif a.get("o_guidance") in START_PROCEDURE:
        answers["procedure"] = START_PROCEDURE[a["o_guidance"]]
    if order.get("segments"):
        answers["segment"] = list(order["segments"])
    if a.get("o_cores"):
        answers["cores_lesion"] = str(a["o_cores"])
    if a.get("o_bg_cores") and a.get("o_target") == TARGETS[1]:
        answers["cores_bg"] = str(a["o_bg_cores"])
    return {"protocol": BIOPSY_PROTOCOL, "answers": answers, "case_number": (row or {}).get("case_number") or ""}


def fixation(order: dict) -> dict | None:
    """removed_at / formalin_in of the biopsy."""
    out = {k: v for k, v in (("removed_at", order.get("taken_at")), ("formalin_in", order.get("formalin_at"))) if v}
    return out or None
