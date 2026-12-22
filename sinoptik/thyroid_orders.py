"""Nuklearna medicina: the order for a fine-needle aspiration (FNA) of a thyroid nodule to cytology (no Qt here).

Bojan, 2 Dec 2026: "how it communicates with Lab" and "Linked reporting for it is Bethesda Thyroid reporting system
exclusively". Design: /mnt/project-files/nuklearna-medicina/ulazi.md, section 4.2 (steps 1-3), part NM-3:

- One order is one nodule of a saved thyroid ultrasound report (thyroid.py). The order gets its own number
  NM-nnnn/yy, counted per year (the same pattern as IMG-nnnn/yy of the imaging centre). The doctor of Nuklearna
  medicina does the aspiration and makes the smears (Bojan's card, 2 Dec), so the order carries the cytology
  fields: guidance, needle, passes, smears, their fixation, rinse / liquid-based cytology / cell block and the look
  of the aspirate, with the clinical text filled from the nodule.
- The pathology protocol is fixed: the Bethesda thyroid cytology template (cy_thyroid), not a choice; the case the
  order is linked to may have only that protocol (order_links, source NM).
- Stages: Popunjeno -> Punktirano (the time of the aspiration is written) -> Primljeno u laboratoriji, or Poništeno.
  The technician of the cytology bench who accepts the smears confirms with their own sign-in password and types the
  PH number of the case – the order is linked to it (order_links) and the smears get their card in „Primljeno” on
  the Citologija board (cyto_bench.receive, source "nm"). Only the cytology bench receives them.
- „Hitno” (hitno.py): the table carries the column from the start; only a pathologist or the Administrator sets it.
- Bojan, 2 Dec 20:41 Belgrade: "Don't add ROM and don't add MKB codes" – none on the order either.

Only a specialist of Nuklearna medicina or the Administrator writes the order (permission nm_order): it goes with the
smears on paper, and residents print nothing. Like the reports, the orders live in tables of the shared database made
when first needed (nm_orders, nm_order_log), so no schema version is needed. Only the hospital patient ID, never a
name.

Stable API:
    NmOrderStore(conn): new_for(report_id, n) / save(order, user) / get(id) / by_number(text) / of_report(id)
                        / of_patient(pid, open_only) / receive(id, users, username, password, smears, note,
                        case_number) / cancel(id, user, reason) / set_hitno(id, user, on) / undo_receive(id, user,
                        reason) / stamp() / log(id)
    number_text(order) / parse_number(text) / stage(order) / blank(report, n) / order_missing(order)
    nodule_label(report, f) / clinical_default(report, f) / order_lines(order, names) / label_lines(order)
    stage_line(order)
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta

from . import storage
from . import hitno as H
from . import imaging as I
from . import thyroid as T

ORDER_PREFIX = "NM"
TITLE = "Uputnica za punkciju (FNA) – citologija"
PROTOCOL_ID = "cy_thyroid"
PROTOCOL_TEXT = "Štitasta žlezda – citologija (Betezda 2023)"     # the title of protocols/cy_thyroid.json
PERM_ORDER = "nm_order"

# ---------------------------------------------------------------- the fields of the order (ulazi.md 4.2, step 1)
GUIDANCE = ["Ultrazvuk", "Palpacija"]
NEEDLES = ["22 G", "23 G", "25 G", "27 G"]
WHAT = [
    I.Field("o_guidance", "Navođenje", "radio", tuple(GUIDANCE)),
    I.Field("o_needle", "Igla", "combo", tuple(NEEDLES)),
    I.Field("o_passes", "Broj prolaza (punkcija)", "num"),
    I.Field("o_smears", "Broj razmaza (pločica)", "num"),
    I.Field("o_smear_fix", "Fiksacija razmaza", "check", ("Osušeni na vazduhu", "Alkohol 95 %", "Sprej fiksativ")),
    I.Field("o_rinse", "Ispirak igle / tečna citologija / ćelijski blok", "check",
            ("Ispirak igle", "Tečna citologija", "Ćelijski blok")),
    I.Field("o_aspirate", "Izgled aspirata", "radio", ("Bistra tečnost", "Koloidna", "Krvav", "Bez tečnosti")),
]
CLINICAL = [I.Field("o_clinical", "Klinički podaci za patologa", "text")]
ALL_FIELDS = {f.key: f for f in WHAT + CLINICAL}

STAGES = {"ordered": "Popunjeno – čeka punkciju", "punctured": "Punktirano – čeka prijem u laboratoriji",
          "received": "Primljeno u laboratoriji", "cancelled": "Poništeno"}
STEPS = ("Popunjeno", "Punktirano", "Primljeno u lab.")


class OrderError(T.ThyroidError):
    pass


class OrderConflict(OrderError):
    """Someone saved the order since it was opened."""


def number_text(order: dict) -> str:
    """'NM-0042/26'; '' for an order not saved yet."""
    if not order.get("seq") or not order.get("year"):
        return ""
    return f"{ORDER_PREFIX}-{int(order['seq']):04d}/{int(order['year']) % 100:02d}"


_NUMBER_RE = re.compile(rf"\s*{ORDER_PREFIX}\s*-?\s*(\d{{1,4}})\s*/\s*(\d{{2}})\s*", re.I)


def parse_number(text: str) -> tuple[int, int] | None:
    """'NM-0042/26', 'nm 42/26' -> (2026, 42); None when it is no order number."""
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
        return "punctured"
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
    """„NM-0042/26 · Punktirano – čeka prijem u laboratoriji” (the nodule card and the patient list)."""
    st = order.get("stage") or stage(order)
    text = f"{order.get('number') or number_text(order)} · {STAGES.get(st, '')}"
    return f"{H.BADGE} · {text}" if H.is_on(order) and st in ("ordered", "punctured") else text


# ---------------------------------------------------------------- the nodule
def _nodule(report: dict, n) -> dict | None:
    for f in report.get("nodules") or []:
        if f.get("n") == n:
            return f
    return None


def _cats(report: dict, f: dict, ev: dict | None = None) -> list[str]:
    """['EU-TIRADS 4', 'ACR TI-RADS TR4 (5 bodova)'] – both systems, whatever the report prints (the pathologist
    reads both; no risk percentage)."""
    e = ev if ev is not None else T.evaluate(report).get(f.get("n"), {})
    out = []
    if e.get("eu"):
        out.append(f"EU-TIRADS {e['eu']}")
    if e.get("acr"):
        total = e.get("acr_total")
        out.append(f"ACR TI-RADS TR{e['acr']}" + (f" ({total} {T.bodova(total)})" if total is not None else ""))
    return out


def nodule_label(report: dict, f: dict) -> str:
    """„Čvor 2 – desni režanj, donja trećina, 18 × 12 × 10 mm, EU-TIRADS 4” (the combo of the order dialog)."""
    v = f.get("values") or {}
    parts = [T.place_text(v), T.size_text(v.get("size_mm"))]
    e = T.evaluate(report).get(f.get("n"), {})
    if e.get("eu"):
        parts.append(f"EU-TIRADS {e['eu']}")
    if e.get("acr"):
        parts.append(f"TR{e['acr']}")
    return f"Čvor {f.get('n')} – " + ", ".join(p for p in parts if p)


def clinical_default(report: dict, f: dict) -> str:
    """„EU-TIRADS 4, ACR TI-RADS TR4 (5 bodova); čvor 2, desni režanj, donja trećina, 18 × 12 × 10 mm” (ulazi.md 4.2)."""
    v = f.get("values") or {}
    where = ", ".join(p for p in (f"čvor {f.get('n')}", T._lc(T.place_text(v)), T.size_text(v.get("size_mm"))) if p)
    text = "; ".join(p for p in (", ".join(_cats(report, f)), where) if p)
    if T.is_child(report):
        text += f". Pacijent mlađi od {T.CHILD_AGE} godina ({T.CHILD_TAG})"
    return text


def orderable(report: dict) -> list[dict]:
    """The nodules an order may be made for (all of them; the doctor decides)."""
    return list(report.get("nodules") or [])


def first_nodule(report: dict) -> int | None:
    """The nodule a new order starts with: the most suspicious one (thyroid.target_nodule), else the first."""
    t = T.target_nodule(report)
    if t is not None:
        return t.get("n")
    fs = orderable(report)
    return fs[0].get("n") if fs else None


def blank(report: dict, n: int | None = None) -> dict:
    """A new order for nodule n of the (saved) report, with what can be taken over from it filled in."""
    f = _nodule(report, n) if n is not None else None
    answers = {"o_guidance": GUIDANCE[0]}
    if f is not None:
        answers["o_clinical"] = clinical_default(report, f)
    return {"id": None, "year": None, "seq": None, "patient_id": report.get("patient_id"),
            "report_id": report.get("id"), "nodule_n": n, "status": "open", "answers": answers,
            "nodule": nodule_label(report, f) if f else "", "exam_date": report.get("exam_date"),
            "ordered_by": None, "ordered_at": None, "taken_at": None,
            "received_by": None, "received_at": None, "received_count": None, "received_note": None,
            "hitno": 0, "version": 0}


def order_missing(order: dict) -> list[tuple[str, str]]:
    """What the order must have before it is saved: (key, text)."""
    a = order.get("answers") or {}
    out = []
    if not I.valid_patient_id(order.get("patient_id")):
        out.append(("patient_id", "ID pacijenta (broj od 1 do 999999)"))
    if order.get("report_id") is None:
        out.append(("report_id", "Uputnica se pravi iz sačuvanog nalaza ultrazvuka štitaste žlezde"))
    if order.get("nodule_n") is None:
        out.append(("nodule_n", "Čvor iz nalaza"))
    if not I._filled(a.get("o_guidance")):
        out.append(("o_guidance", "Navođenje"))
    if not I._filled(a.get("o_needle")):
        out.append(("o_needle", "Igla"))
    if not (a.get("o_smears") or 0) and not I._filled(a.get("o_rinse")):
        out.append(("o_smears", "Broj razmaza ili ispirak / tečna citologija"))
    t = _dt(order.get("taken_at"))
    if order.get("taken_at") and t is None:
        out.append(("taken_at", "Vreme punkcije"))
    if t is not None and t > datetime.now() + timedelta(minutes=10):
        out.append(("taken_at", "Vreme punkcije je u budućnosti"))
    return out


def _clean(order: dict) -> dict:
    return {k: v for k, v in (order.get("answers") or {}).items() if k in ALL_FIELDS and I._filled(v)}


# ---------------------------------------------------------------- the paper
def _v(order: dict, key: str) -> str:
    return I._value(ALL_FIELDS[key], (order.get("answers") or {}).get(key))


def order_lines(order: dict, names: dict | None = None) -> list[str]:
    """The lines of the printed order (A4, black on white; the bar code is drawn beside them)."""
    names = names or {}
    a = order.get("answers") or {}
    who = order.get("ordered_by") or ""
    lines = [f"{T.TITLE} → Patologija (citologija)          Uputnica {number_text(order) or '(nije sačuvana)'}"]
    if H.is_on(order):
        lines[0] += f"          {H.BADGE}"
    lines += ["",
              f"ID pacijenta: {order.get('patient_id') or '—'}",
              f"Uputio: {names.get(who, who) or '—'}, nuklearna medicina          "
              f"Datum: {when(order.get('ordered_at')) or '—'}",
              "",
              order.get("nodule") or "Čvor —"]
    if order.get("exam_date"):
        lines.append(f"Ultrazvuk štitaste žlezde: {I.date_label(order.get('exam_date'))}")
    proc = ["Aspiracija tankom iglom"]
    if a.get("o_guidance"):
        proc.append(f"pod kontrolom: {_v(order, 'o_guidance')}")
    if a.get("o_needle"):
        proc.append(f"igla {a['o_needle']}")
    if a.get("o_passes"):
        proc.append(f"{a['o_passes']} prolaza")
    if a.get("o_smears"):
        proc.append(f"{a['o_smears']} razmaza")
    lines.append(", ".join(proc))
    fix = [x for x in (_v(order, "o_smear_fix"), _v(order, "o_rinse")) if x]
    if fix:
        lines.append("Razmazi: " + "; ".join(fix))
    if a.get("o_aspirate"):
        lines.append(f"Izgled aspirata: {_v(order, 'o_aspirate')}")
    lines.append(f"Punktirano: {when(order.get('taken_at')) or '______________'}")
    lines.append(f"Protokol patologije: {PROTOCOL_TEXT}")
    if a.get("o_clinical"):
        lines.append(f"Klinički podaci: {a['o_clinical']}")
    lines.append("")
    if order.get("received_at"):
        rb = order.get("received_by") or ""
        lines.append(f"Primio u laboratoriji: {names.get(rb, rb)}, {when(order.get('received_at'))}, "
                     f"{order.get('received_count') or '—'} razmaza/posuda")
    else:
        lines.append("Primio u laboratoriji: ____________________   kod: ______   vreme: __________")
    return lines


def label_lines(order: dict) -> list[str]:
    """Two short lines of the sticker (smear box or tube) under the bar code."""
    a = order.get("answers") or {}
    n = order.get("nodule_n")
    first = [number_text(order), f"čvor {n}" if n else "",
             f"{a.get('o_smears')} razm." if a.get("o_smears") else "citologija"]
    return [" · ".join(x for x in first if x), when(order.get("taken_at")) or "vreme: __________"]


# ---------------------------------------------------------------- the database
SCHEMA = """
CREATE TABLE IF NOT EXISTS nm_orders (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    year           INTEGER NOT NULL,              -- NM-nnnn/yy: counted per year
    seq            INTEGER NOT NULL,
    patient_id     TEXT NOT NULL,                 -- hospital patient ID, 1-999999 (never a name)
    report_id      INTEGER NOT NULL,              -- the thyroid ultrasound report (nm_reports.id)
    nodule_n       INTEGER,                       -- the nodule of that report
    status         TEXT NOT NULL DEFAULT 'open',  -- open | cancelled
    data           TEXT NOT NULL,                 -- JSON: answers, nodule label, exam date
    ordered_by     TEXT, ordered_at TEXT,
    taken_at       TEXT,                          -- the aspiration was done (Punktirano)
    received_by    TEXT, received_at TEXT,        -- the technician who accepted it, with their password
    received_count INTEGER, received_note TEXT,
    cancelled_by   TEXT, cancelled_at TEXT, cancel_reason TEXT,
    updated_by     TEXT, updated_at TEXT,
    version        INTEGER NOT NULL DEFAULT 1,
    hitno          INTEGER NOT NULL DEFAULT 0     -- urgent (hitno.py), on top of every list
);
CREATE UNIQUE INDEX IF NOT EXISTS nm_orders_number ON nm_orders (year, seq);
CREATE INDEX IF NOT EXISTS nm_orders_patient ON nm_orders (patient_id);
CREATE INDEX IF NOT EXISTS nm_orders_report ON nm_orders (report_id);
CREATE INDEX IF NOT EXISTS nm_orders_updated ON nm_orders (updated_at);    -- stamp(): MAX without a scan
CREATE TABLE IF NOT EXISTS nm_order_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id  INTEGER NOT NULL,
    at        TEXT NOT NULL,
    user      TEXT,
    action    TEXT NOT NULL,                      -- created | saved | received | cancelled | receipt_undone | linked
    reason    TEXT,
    snapshot  TEXT
);
CREATE INDEX IF NOT EXISTS nm_order_log_order ON nm_order_log (order_id);
"""


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def may_order(user) -> bool:
    return user is None or user.can(PERM_ORDER)


def may_receive(user) -> bool:
    """Only the cytology bench receives the smears (coordinator, 3 Dec 2026): a laboratory technician of the bench
    „Citologija” (or of every bench) and the Administrator (cyto_bench.may_receive)."""
    from . import cyto_bench
    return user is None or cyto_bench.may_receive(user)


_WAITING = "status = 'open' AND received_at IS NULL"
_URGENT = H.order_sql(only_when=_WAITING)
HITNO_REFUSED = "Oznaku „Hitno” stavlja i skida samo patolog ili administrator."


def may_switch_hitno(user, order: dict) -> bool:
    return (order.get("stage") or stage(order)) in ("ordered", "punctured") and H.may_set(user)


class NmOrderStore:
    def __init__(self, conn):
        self.conn = conn
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='nm_order_log'").fetchone() is None:
            conn.executescript(SCHEMA)          # commits, so only while the tables are missing
        # tables of an older version: the stamp's index (a no-op once it exists, so nothing is written then)
        conn.execute("CREATE INDEX IF NOT EXISTS nm_orders_updated ON nm_orders (updated_at)")
        self.reports = T.NmStore(conn)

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
        for k in ("nodule", "exam_date"):
            d[k] = data.get(k)
        d["number"] = number_text(d)
        d["stage"] = stage(d)
        return d

    def get(self, order_id: int) -> dict | None:
        return self._row(self.conn.execute("SELECT * FROM nm_orders WHERE id=?", (order_id,)).fetchone())

    def by_number(self, text: str) -> dict | None:
        p = parse_number(text)
        if p is None:
            return None
        return self._row(self.conn.execute("SELECT * FROM nm_orders WHERE year=? AND seq=?", p).fetchone())

    def of_report(self, report_id: int) -> list[dict]:
        rows = self.conn.execute(f"SELECT * FROM nm_orders WHERE report_id=? ORDER BY {_URGENT}, year, seq",
                                 (report_id,))
        return [self._row(r) for r in rows]

    def of_patient(self, patient, open_only: bool = False) -> list[dict]:
        sql = "SELECT * FROM nm_orders WHERE patient_id=?"
        if open_only:
            sql += f" AND {_WAITING}"
        rows = self.conn.execute(sql + f" ORDER BY {_URGENT}, year DESC, seq DESC", (I.patient_id(patient),))
        return [self._row(r) for r in rows]

    def waiting(self) -> list[dict]:
        """Every order whose smears the laboratory has not received yet, urgent first (the cytology bench)."""
        rows = self.conn.execute(f"SELECT * FROM nm_orders WHERE {_WAITING} ORDER BY {H.order_sql()}, year, seq")
        return [self._row(r) for r in rows]

    def stamp(self) -> tuple:
        return tuple(self.conn.execute("SELECT COUNT(*), MAX(updated_at), MAX(id) FROM nm_orders").fetchone())

    def log(self, order_id: int) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT at, user, action, reason FROM nm_order_log WHERE order_id=? ORDER BY id", (order_id,))]

    # ---------------------------------------------------------------- writing
    def _log(self, order_id: int, user, action: str, reason: str | None = None) -> None:
        snap = self.get(order_id)
        self.conn.execute("INSERT INTO nm_order_log (order_id, at, user, action, reason, snapshot) "
                          "VALUES (?,?,?,?,?,?)",
                          (order_id, _now(), user if isinstance(user, str) else getattr(user, "username", None),
                           action, reason, json.dumps(snap, ensure_ascii=False, default=str)))

    def new_for(self, report_id: int, n: int | None = None) -> dict:
        report = self.reports.get(report_id)
        if report is None:
            raise OrderError("Prvo sačuvajte nalaz ultrazvuka štitaste žlezde.")
        return blank(report, n if n is not None else first_nodule(report))

    def save(self, order: dict, user=None, hitno: bool | None = None) -> dict:
        """A new order (id None: gets the next NM number of the year) or a change of the version opened. hitno: the
        mark ticked when the order is made (a pathologist or the Administrator only); later through set_hitno."""
        if not may_order(user):
            raise OrderError("Uputnicu za punkciju piše specijalista nuklearne medicine (ili administrator).")
        gaps = order_missing(order)
        if gaps:
            raise OrderError("Nedostaje: " + "; ".join(t for _k, t in gaps))
        report = self.reports.get(order["report_id"])
        if report is None:
            raise OrderError("Nalaz ove uputnice više ne postoji.")
        pid = I.patient_id(order.get("patient_id"))
        if report["patient_id"] != pid:
            raise OrderError("ID pacijenta uputnice nije isti kao u nalazu.")
        f = _nodule(report, order.get("nodule_n"))
        if f is None:
            raise OrderError(f"U nalazu nema čvora {order.get('nodule_n')} – izaberite čvor ponovo.")
        if hitno and not H.may_set(user):
            raise OrderError(HITNO_REFUSED)
        data = json.dumps({"answers": _clean(order), "nodule": nodule_label(report, f),
                           "exam_date": report.get("exam_date")}, ensure_ascii=False)
        taken = order.get("taken_at") or None
        now, who = _now(), getattr(user, "username", None)
        if order.get("id") is None:
            year = date.today().year
            for _try in range(5):                       # two PCs at the same moment: the unique number decides
                try:
                    with self.conn:
                        seq = self.conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM nm_orders WHERE year=?",
                                                (year,)).fetchone()[0]
                        cur = self.conn.execute(
                            "INSERT INTO nm_orders (year, seq, patient_id, report_id, nodule_n, status, data, "
                            "ordered_by, ordered_at, taken_at, updated_by, updated_at, version, hitno) "
                            "VALUES (?,?,?,?,?,'open',?,?,?,?,?,?,1,?)",
                            (year, seq, pid, report["id"], f["n"], data, who, now, taken, who, now,
                             1 if hitno else 0))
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
            raise OrderConflict("Laboratorija je već primila razmaze – uputnica se više ne menja.")
        if old["version"] != order.get("version"):
            raise OrderConflict(f"Uputnicu je u međuvremenu sačuvao {old.get('updated_by') or 'drugi korisnik'} "
                                f"({old.get('updated_at') or ''}) – vaše izmene nisu sačuvane.")
        with self.conn:
            self.conn.execute("UPDATE nm_orders SET nodule_n=?, data=?, taken_at=?, updated_by=?, updated_at=?, "
                              "version=version+1 WHERE id=?", (f["n"], data, taken, who, now, oid))
            self._log(oid, user, "saved")
        return self.get(oid)

    def receive(self, order_id: int, users, username: str, password: str, smears: int, note: str = "",
                case_number: str = "") -> dict:
        """The cytology bench accepts the smears: its technician (or the administrator) confirms with their own
        sign-in password (users.authenticate counts failed attempts and locks, as at sign-in). case_number: the PH
        number given to the sample (required) – the order is linked to that case (order_links, only cy_thyroid),
        checked before anything is written – and the smears get their card in „Primljeno” on the Citologija board
        (cyto_bench.receive, source "nm")."""
        from . import cyto_bench
        from . import order_links as L
        from .auth import AuthError
        o = self.get(order_id)
        if o is None:
            raise OrderError("Uputnica više ne postoji.")
        if o["stage"] == "cancelled":
            raise OrderError("Uputnica je poništena – razmazi se ne primaju po njoj.")
        if o["stage"] == "received":
            raise OrderError(f"Razmazi su već primljeni ({o.get('received_by')}, {when(o.get('received_at'))}).")
        if not smears or int(smears) < 1:
            raise OrderError("Upišite koliko je razmaza (pločica) ili posuda primljeno.")
        try:
            tech = users.authenticate(username, password)
        except AuthError as e:
            raise OrderError(str(e)) from None
        if not may_receive(tech):
            raise OrderError("Razmaze prima laboratorijski tehničar citologije (ili administrator).")
        number = (case_number or "").strip()
        if not number:
            raise OrderError("Upišite broj slučaja (PH) koji razmazi dobijaju.")
        try:
            L.check_link(self.conn, L.NM, order_id, number)
        except L.LinkError as e:
            raise OrderError(str(e)) from None
        now = _now()
        with self.conn:
            cur = self.conn.execute("UPDATE nm_orders SET received_by=?, received_at=?, received_count=?, "
                                    f"received_note=?, updated_by=?, updated_at=?, version=version+1 "
                                    f"WHERE id=? AND {_WAITING}",
                                    (tech.username, now, int(smears), (note or "").strip() or None, tech.username,
                                     now, order_id))
            if cur.rowcount != 1:
                raise OrderError("Razmazi su u međuvremenu primljeni ili je uputnica poništena.")
            self._log(order_id, tech, "received", (note or "").strip() or None)
        L.link(self.conn, L.NM, order_id, number, tech)
        cyto_bench.receive(self.conn, tech, number=number, source="nm", material="smears", smears=int(smears),
                           patient_id=str(o.get("patient_id") or ""), order_ref=o["number"],
                           note=(note or "").strip(), hitno=H.is_on(o), check_user=False)
        return self.get(order_id)

    def cancel(self, order_id: int, user=None, reason: str = "") -> dict:
        """„Poništi uputnicu” – before the laboratory has the smears; the number is never given again."""
        if not may_order(user):
            raise OrderError("Uputnicu poništava specijalista nuklearne medicine (ili administrator).")
        o = self.get(order_id)
        if o is None:
            raise OrderError("Uputnica više ne postoji.")
        if o["stage"] == "received":
            raise OrderError("Laboratorija je već primila razmaze – uputnica se ne poništava.")
        if o["stage"] == "cancelled":
            return o
        if not reason.strip():
            raise OrderError("Navedite razlog poništavanja.")
        who, now = getattr(user, "username", None), _now()
        with self.conn:
            self.conn.execute("UPDATE nm_orders SET status='cancelled', cancelled_by=?, cancelled_at=?, "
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
        if o["stage"] not in ("ordered", "punctured"):
            raise OrderError("Uputnica više ne čeka laboratoriju – razmazi su primljeni ili je uputnica poništena.")
        if not H.may_set(user):
            raise OrderError(HITNO_REFUSED)
        if bool(o.get(H.COLUMN)) == bool(on):
            return False
        who, now = getattr(user, "username", None), _now()
        with self.conn:
            cur = self.conn.execute(f"UPDATE nm_orders SET hitno=?, updated_by=?, updated_at=?, version=version+1"
                                    f" WHERE id=? AND {_WAITING}", (1 if on else 0, who, now, order_id))
            if cur.rowcount != 1:
                raise OrderError("Razmazi su u međuvremenu primljeni ili je uputnica poništena.")
            self._log(order_id, user, H.ON_ACTION if on else H.OFF_ACTION)
        return True

    def undo_receive(self, order_id: int, user=None, reason: str = "") -> dict:
        """The Administrator only: a receipt noted on the wrong order goes back (the log keeps it)."""
        if user is not None and getattr(user, "role", None) != "admin":
            raise OrderError("Prijem poništava samo administrator.")
        o = self.get(order_id)
        if o is None or o["stage"] != "received":
            raise OrderError("Razmazi po ovoj uputnici nisu primljeni.")
        if not reason.strip():
            raise OrderError("Navedite razlog.")
        who, now = getattr(user, "username", None), _now()
        with self.conn:
            self.conn.execute("UPDATE nm_orders SET received_by=NULL, received_at=NULL, received_count=NULL, "
                              "received_note=NULL, updated_by=?, updated_at=?, version=version+1 WHERE id=?",
                              (who, now, order_id))
            self._log(order_id, user, "receipt_undone", reason.strip())
        from . import order_links as L
        L.unlink(self.conn, L.NM, order_id, user, reason)     # the PH number went with the wrong order too
        return self.get(order_id)
