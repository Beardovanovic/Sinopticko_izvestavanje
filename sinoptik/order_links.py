"""The link from an order of a centre to the pathology case that answers it (no Qt here, tested on its own).

Bojan, 2 Dec 2026: "breast biopsies from radiology are linked to CAP breast biopsy protocols exclusively". Until now
an order of the Centar za imidžing dijagnostiku met a case only through the same patient ID; this module records
which case answers which order, and which protocols that case may then have. Design: /mnt/project-files/
nuklearna-medicina/ulazi.md, section 5 (B1), with the coordinator's decisions of the same evening:

- a breast tissue biopsy (core, vacuum, surgical) -> only the two CAP breast biopsy protocols;
- a lymph node core -> the two CAP breast biopsy protocols or a lymph node template (nt_lymph_node,
  heme_lymphoid_bx_res) (Bojan, card 9);
- a breast FNA -> only the Yokohama breast cytology template (cy_breast) (Bojan, card 10; coded once that template
  reached main in v0.97.0, coordinator 5 Dec 2026, task B);
- Nuklearna medicina (source 'nm', thyroid_orders.py, NM-3) -> only the Bethesda thyroid cytology template (cy_thyroid).

One order answers one case; one case (also a range case) may answer several orders: its protocol must then be allowed
by every one of them. A link is made at the laboratory's reception (the PH number typed there; the case may not
exist yet – the link then waits for the first save of a case with that number) or from the reporting window.
The real guard is CaseDB.save (protocol_error): it holds in every window, on every PC.

The table order_cases is made when first needed (like the imaging tables), so no schema version is needed.

Stable API:
    ensure(conn) / allowed_for_order(source, order) / allowed_for_case(conn, case_id, case_number)
    protocol_error(conn, case_id, case_number, protocol_id) / link(conn, source, order_id, case_number, user)
    check_link(conn, source, order_id, case_number) / unlink(conn, source, order_id, user, reason)
    resolve(conn, case_id, case_number) / case_of(conn, source, order_id) / links_of_case(conn, case_id, number)
    link_line(conn, case_id, case_number) / order_case_text(conn, source, order_id)
    B2: signed_report(conn, source, order_id) / keep_released(conn, case_id, user, reason) /
    suggested_protocol(order)

B2 (coordinator, 2 Dec 2026, after Bojan: "Nuklearna medicina sees our whole report when we Finalizuj report" and
"Forward same change to coordinator for Radiology and breast biopsies"): the centre that wrote the order sees the
SIGNED pathology report of the case linked to that order – the report with every signed addendum – read only, and
never a draft. While an amendment is written the last signed version stays visible; a report reopened to be
completed (CaseDB.reopen) is kept in released_reports first, so a released result never disappears. Other cases of
the patient stay hidden.
"""
from __future__ import annotations

from datetime import datetime

from . import casenum

IMG, NM = "img", "nm"
SOURCES = {IMG: "Centar za imidžing dijagnostiku", NM: "Nuklearna medicina"}

BREAST_BX = frozenset({"breast_invasive_bx", "breast_dcis_bx"})
LYMPH_NODE = frozenset({"nt_lymph_node", "heme_lymphoid_bx_res"})
THYROID_CYTOLOGY = frozenset({"cy_thyroid"})
BREAST_CYTOLOGY = frozenset({"cy_breast"})
# imaging_orders.PROCEDURES (kept as text there): what each kind of biopsy may be reported on
LN_CORE = "Biopsija limfnog čvora (core)"
FNA = "Aspiracija tankom iglom (citologija)"

WHAT_ALLOWED = {
    BREAST_BX: "samo CAP protokoli biopsije dojke (invazivni karcinom ili DCIS)",
    BREAST_BX | LYMPH_NODE: "CAP protokoli biopsije dojke ili obrazac limfnog čvora",
    THYROID_CYTOLOGY: "samo Betezda citologija štitaste žlezde",
    BREAST_CYTOLOGY: "samo citologija dojke (Jokohama sistem)",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS order_cases (
    source      TEXT NOT NULL,             -- 'img' = imaging_orders, 'nm' = orders of Nuklearna medicina
    order_id    INTEGER NOT NULL,
    case_number TEXT,                      -- the PH number given at the link (also before the case exists)
    case_id     INTEGER,                   -- the case, once a case with that number is saved
    linked_by   TEXT, linked_at TEXT,
    PRIMARY KEY (source, order_id)         -- one order -> one case; a case may answer several orders
);
CREATE INDEX IF NOT EXISTS order_cases_case ON order_cases (case_id);
CREATE TABLE IF NOT EXISTS released_reports (   -- B2: a signed report as released, kept when the case is reopened
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id     INTEGER NOT NULL,
    version     INTEGER,
    report_text TEXT NOT NULL,                  -- the signed report with its signed addenda (CaseDB.full_report)
    signed_by   TEXT, signed_at TEXT,
    kept_at     TEXT NOT NULL, kept_by TEXT, reason TEXT
);
CREATE INDEX IF NOT EXISTS released_reports_case ON released_reports (case_id);
"""


class LinkError(Exception):
    pass


def ensure(conn) -> None:
    """Makes the tables on first use (executescript commits, so it runs only while one is missing)."""
    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN "
                                       "('order_cases', 'released_reports')")}
    if len(have) < 2:
        conn.executescript(SCHEMA)


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def _who(user) -> str | None:
    return user if isinstance(user, str) else getattr(user, "username", None)


# ---------------------------------------------------------------- the orders
def _order(conn, source: str, order_id: int) -> dict | None:
    if source == IMG:
        from .imaging_orders import OrderStore
        return OrderStore(conn).get(order_id)
    if source == NM:
        from .thyroid_orders import NmOrderStore
        return NmOrderStore(conn).get(order_id)
    return None


def allowed_for_order(source: str, order: dict | None) -> frozenset | None:
    """The protocol ids a case answering this order may have; None = no restriction (an order of another source)."""
    if source == NM:
        return THYROID_CYTOLOGY
    if source != IMG or order is None:
        return None
    proc = (order.get("answers") or {}).get("o_procedure")
    if proc == FNA:
        return BREAST_CYTOLOGY
    if proc == LN_CORE:
        return BREAST_BX | LYMPH_NODE
    return BREAST_BX


def _what(allowed: frozenset) -> str:
    return WHAT_ALLOWED.get(allowed) or "samo: " + ", ".join(sorted(allowed))


def _numbers(case_number: str | None) -> set[tuple[int, int]]:
    k = casenum.parse(case_number or "")
    if k is None or k.last < k.first or k.last - k.first + 1 > casenum.MAX_RANGE:
        return set()
    return {(k.year, n) for n in k.numbers()}


# ---------------------------------------------------------------- reading
def case_of(conn, source: str, order_id: int) -> dict | None:
    ensure(conn)
    r = conn.execute("SELECT * FROM order_cases WHERE source=? AND order_id=?", (source, order_id)).fetchone()
    return dict(r) if r else None


def links_of_case(conn, case_id: int | None, case_number: str | None = None) -> list[dict]:
    """The links of a case: those made to it, and those still waiting for its number (a range case: any of its
    numbers). Each row gets 'order' (the order itself, None when it no longer exists) and 'label' (IMG-0042/26)."""
    ensure(conn)
    rows = []
    if case_id is not None:
        rows += [dict(r) for r in conn.execute("SELECT * FROM order_cases WHERE case_id=? ORDER BY linked_at",
                                               (case_id,))]
    nums = _numbers(case_number)
    if nums:
        for r in conn.execute("SELECT * FROM order_cases WHERE case_id IS NULL ORDER BY linked_at"):
            if _numbers(r["case_number"]) & nums:
                rows.append(dict(r))
    for r in rows:
        r["order"] = _order(conn, r["source"], r["order_id"])
        r["label"] = (r["order"] or {}).get("number") or f"{r['source'].upper()}-{r['order_id']}"
    return rows


def _fna_before_rule(conn, link: dict, case_id: int | None) -> bool:
    """Task B (coordinator, 5 Dec 2026): an existing case is never blocked by the breast cytology rule. A breast FNA
    linked before the rule to a case saved with another protocol keeps that case as it was (save, sign, reopen as
    before, no warning). Every link made from now on already needs cy_breast (check_link), and a link that still waits
    for its number makes the first save cy_breast, so the rule holds for them."""
    if link["source"] != IMG or link["order"] is None or allowed_for_order(IMG, link["order"]) != BREAST_CYTOLOGY:
        return False
    cid = link.get("case_id") if link.get("case_id") is not None else case_id
    if cid is None:
        return False
    row = conn.execute("SELECT protocol_id FROM cases WHERE id=?", (cid,)).fetchone()
    return row is not None and row[0] not in BREAST_CYTOLOGY


def allowed_for_case(conn, case_id: int | None, case_number: str | None = None) -> tuple[frozenset | None, list]:
    """(the protocols the case may have – every linked order must allow them – or None for no restriction, the
    links that restrict it)."""
    allowed: frozenset | None = None
    limiting = []
    for r in links_of_case(conn, case_id, case_number):
        if r["order"] is not None and r["order"].get("status") == "cancelled":
            continue
        if _fna_before_rule(conn, r, case_id):
            continue
        a = allowed_for_order(r["source"], r["order"])
        if a is None:
            continue
        allowed = a if allowed is None else allowed & a
        limiting.append(r)
    return allowed, limiting


def protocol_error(conn, case_id: int | None, case_number: str | None, protocol_id: str) -> str | None:
    """Why a case linked to an order may not be saved with this protocol; None when it may."""
    allowed, limiting = allowed_for_case(conn, case_id, case_number)
    if allowed is None or protocol_id in allowed:
        return None
    labels = ", ".join(r["label"] for r in limiting)
    src = SOURCES.get(limiting[0]["source"], "") if limiting else ""
    if not allowed:
        return (f"Slučaj je povezan sa uputnicama {labels}, koje ne dozvoljavaju isti protokol – administrator treba "
                "da ukloni pogrešnu vezu.")
    return (f"Slučaj je povezan sa uputnicom {labels} ({src}): dozvoljeni su {_what(allowed)}. Izaberite jedan od "
            "tih protokola.")


def link_line(conn, case_id: int | None, case_number: str | None = None) -> str:
    """„Uputnica IMG-0042/26 · Centar za imidžing dijagnostiku · samo CAP protokoli biopsije dojke …” ('' when none)."""
    rows = links_of_case(conn, case_id, case_number)
    if not rows:
        return ""
    allowed, _lim = allowed_for_case(conn, case_id, case_number)
    labels = ", ".join(r["label"] for r in rows)
    src = SOURCES.get(rows[0]["source"], "")
    word = "Uputnica" if len(rows) == 1 else "Uputnice"
    return f"{word} {labels} · {src} · " + (_what(allowed) if allowed else "protokol po izboru patologa")


def order_case_text(conn, source: str, order_id: int) -> str:
    """„povezano sa slučajem 11234/26” / „čeka slučaj 11234/26” / „nije povezano sa slučajem” (order lines)."""
    r = case_of(conn, source, order_id)
    if r is None:
        return "nije povezano sa slučajem"
    if r.get("case_id") is not None:
        c = conn.execute("SELECT case_number FROM cases WHERE id=?", (r["case_id"],)).fetchone()
        return f"povezano sa slučajem {(c[0] if c else None) or r.get('case_number') or '—'}"
    return f"čeka slučaj {r.get('case_number')}"


# ---------------------------------------------------------------- writing
def _case_by_number(conn, case_number: str) -> dict | None:
    """The case that holds the number (a range case holds each of its numbers)."""
    nums = _numbers(case_number)
    if not nums:
        return None
    year, first = min(nums)
    r = conn.execute("SELECT c.id, c.case_number, c.protocol_id, c.status FROM cases c JOIN case_nums n "
                     "ON n.case_id=c.id WHERE n.year=? AND n.num=? ORDER BY c.id LIMIT 1", (year, first)).fetchone()
    return dict(r) if r else None


def check_link(conn, source: str, order_id: int, case_number: str | None) -> dict | None:
    """Raises LinkError when the order may not be linked to that number; returns the existing case (or None)."""
    ensure(conn)
    k, why = casenum.check(case_number or "")
    if k is None:
        raise LinkError(why)
    order = _order(conn, source, order_id)
    if order is None:
        raise LinkError("Uputnica više ne postoji.")
    if order.get("status") == "cancelled":
        raise LinkError(f"Uputnica {order.get('number')} je poništena – ne povezuje se sa slučajem.")
    old = case_of(conn, source, order_id)
    case = _case_by_number(conn, k.text())
    if old is not None:
        same = (case is not None and old.get("case_id") == case["id"]) or \
            (old.get("case_id") is None and _numbers(old.get("case_number")) & _numbers(k.text()))
        if not same:
            raise LinkError(f"Uputnica {order.get('number')} je već povezana ({order_case_text(conn, source, order_id)})"
                            " – vezu menja administrator.")
    if case is not None:
        allowed, _lim = allowed_for_case(conn, case["id"], case["case_number"])
        mine = allowed_for_order(source, order)
        if mine is not None:
            allowed = mine if allowed is None else allowed & mine
        if allowed is not None and case["protocol_id"] not in allowed:
            raise LinkError(f"Slučaj {case['case_number']} ima protokol koji uputnica {order.get('number')} ne "
                            f"dozvoljava ({_what(allowed) if allowed else 'nijedan zajednički protokol'}). Prvo "
                            "promenite protokol slučaja, pa ga povežite.")
    return case


def link(conn, source: str, order_id: int, case_number: str, user=None) -> dict:
    """Links the order to the case with that PH number (or to the number alone, until such a case is saved)."""
    case = check_link(conn, source, order_id, case_number)
    k = casenum.parse(case_number)
    with conn:
        conn.execute("INSERT INTO order_cases (source, order_id, case_number, case_id, linked_by, linked_at) "
                     "VALUES (?,?,?,?,?,?) ON CONFLICT (source, order_id) DO UPDATE SET "
                     "case_id=COALESCE(order_cases.case_id, excluded.case_id)",
                     (source, order_id, k.text(), case["id"] if case else None, _who(user), _now()))
        _order_log(conn, source, order_id, user, "linked", f"slučaj {case['case_number'] if case else k.text()}")
    return case_of(conn, source, order_id)


def unlink(conn, source: str, order_id: int, user=None, reason: str = "") -> None:
    """The Administrator removes a wrong link; the order's log keeps it."""
    if user is not None and getattr(user, "role", None) != "admin":
        raise LinkError("Vezu uputnice i slučaja uklanja samo administrator.")
    if not (reason or "").strip():
        raise LinkError("Navedite razlog.")
    old = case_of(conn, source, order_id)
    if old is None:
        return
    with conn:
        conn.execute("DELETE FROM order_cases WHERE source=? AND order_id=?", (source, order_id))
        _order_log(conn, source, order_id, user, "unlinked",
                   f"{_row_text(conn, old)}; razlog: {reason.strip()}")


def _row_text(conn, row: dict) -> str:
    if row.get("case_id") is not None:
        c = conn.execute("SELECT case_number FROM cases WHERE id=?", (row["case_id"],)).fetchone()
        return f"slučaj {(c[0] if c else None) or row.get('case_number')}"
    return f"slučaj {row.get('case_number')} (čekao)"


def resolve(conn, case_id: int, case_number: str | None) -> int:
    """After a case is saved: the links waiting for one of its numbers now point to it. Returns how many."""
    ensure(conn)
    nums = _numbers(case_number)
    if not nums:
        return 0
    n = 0
    for r in conn.execute("SELECT source, order_id, case_number FROM order_cases WHERE case_id IS NULL").fetchall():
        if _numbers(r["case_number"]) & nums:
            conn.execute("UPDATE order_cases SET case_id=? WHERE source=? AND order_id=? AND case_id IS NULL",
                         (case_id, r["source"], r["order_id"]))
            n += 1
    return n


def _order_log(conn, source: str, order_id: int, user, action: str, reason: str) -> None:
    table = {IMG: "imaging_order_log", NM: "nm_order_log"}.get(source)
    if table:
        conn.execute(f"INSERT INTO {table} (order_id, at, user, action, reason) VALUES (?,?,?,?,?)",
                     (order_id, _now(), _who(user), action, reason))


# ---------------------------------------------------------------- B2: the signed report back at the centre
# imaging_orders.PROTOCOLS (the radiologist's suggestion, kept as text) -> the protocol a new case starts with
SUGGESTED = {
    "Dojka – invazivni karcinom (biopsija)": "breast_invasive_bx",
    "Dojka – DCIS (biopsija)": "breast_dcis_bx",
    "Limfni čvor (netumorski obrazac)": "nt_lymph_node",
    "Citologija (bez CAP protokola)": "cy_breast",          # imaging_orders.PROTOCOL_CYTOLOGY, chosen with an FNA
}


def suggested_protocol(order: dict | None) -> str | None:
    """„Otvori slučaj po uputnici”: the protocol a new case starts with (the pathologist may change it within what
    the order allows). A breast tissue biopsy without a suggestion starts as an invasive carcinoma biopsy, a breast
    FNA always as the breast cytology template."""
    if order is None:
        return None
    pid = SUGGESTED.get((order.get("answers") or {}).get("o_protocol") or "")
    allowed = allowed_for_order(IMG, order)
    if allowed is None:
        return pid
    if pid in allowed:
        return pid
    return "cy_breast" if allowed == BREAST_CYTOLOGY else "breast_invasive_bx"


def keep_released(conn, case_id: int, user=None, reason: str = "") -> None:
    """CaseDB.reopen calls it before a signed case becomes a draft again: the report as released (with its signed
    addenda) is kept, so the centres go on seeing it until the case is signed again. Inside the caller's
    transaction."""
    from .db import compose_report
    ensure(conn)
    c = conn.execute("SELECT status, version, report_text, finalized_by, finalized_at FROM cases WHERE id=?",
                     (case_id,)).fetchone()
    if c is None or c["status"] != "final":
        return
    conn.execute("INSERT INTO released_reports (case_id, version, report_text, signed_by, signed_at, kept_at, "
                 "kept_by, reason) VALUES (?,?,?,?,?,?,?,?)",
                 (case_id, c["version"], compose_report(c["report_text"], _addenda(conn, case_id)),
                  c["finalized_by"], c["finalized_at"], _now(), _who(user), (reason or "").strip() or None))


def case_deleted(conn, case_id: int) -> None:
    """CaseDB.delete (inside its transaction): links to the case wait for a case with their number again."""
    conn.execute("UPDATE order_cases SET case_id=NULL WHERE case_id=?", (case_id,))
    conn.execute("DELETE FROM released_reports WHERE case_id=?", (case_id,))


def _addenda(conn, case_id: int, until: str | None = None) -> list[dict]:
    rows = [dict(r) for r in conn.execute("SELECT * FROM addenda WHERE case_id=? ORDER BY n", (case_id,))]
    return [a for a in rows if until is None or (a.get("created_at") or "") <= until]


def _date(iso: str | None) -> str:
    iso = iso or ""
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}." if len(iso) >= 10 else ""


def _earlier(conn, case_id: int) -> list[dict]:
    """The signed versions replaced by an amended report (report_versions), each with the addenda signed before it
    was replaced: {version, text, signed_by, signed_at, reason, replaced_at}, oldest first."""
    from .db import compose_report
    out = []
    for v in conn.execute("SELECT * FROM report_versions WHERE case_id=? ORDER BY version", (case_id,)):
        out.append({"version": v["version"], "signed_by": v["signed_by"], "signed_at": v["signed_at"],
                    "reason": v["reason"], "replaced_at": v["replaced_at"],
                    "text": compose_report(v["report_text"], _addenda(conn, case_id, v["replaced_at"]))})
    return out


def signed_report(conn, source: str, order_id: int) -> dict:
    """What the centre that wrote the order sees of the pathology report (read only):

    state  'none'      the order is not linked to a case;
           'waiting'   linked to a PH number whose case is not saved yet;
           'work'      the case exists, nothing signed yet – only the stage, never draft text;
           'final'     signed: text = the report with every signed addendum;
           'changing'  being amended or completed after signing: text = the last signed version;
    line   one line for the order list („Patologija: potpisano 05.12.2026., PH 11234/26”);
    text, case_number, version, signed_by, signed_at, earlier (replaced signed versions, oldest first)."""
    from .db import compose_report
    out = {"state": "none", "line": "Patologija: uputnica nije povezana sa slučajem", "text": "", "case_number": "",
           "version": None, "signed_by": None, "signed_at": None, "earlier": [], "note": ""}
    link_row = case_of(conn, source, order_id)
    if link_row is None:
        return out
    out["case_number"] = link_row.get("case_number") or ""
    if link_row.get("case_id") is None:
        out.update(state="waiting", line=f"Patologija: čeka slučaj PH {out['case_number']}")
        return out
    cid = link_row["case_id"]
    c = conn.execute("SELECT * FROM cases WHERE id=?", (cid,)).fetchone()
    if c is None:
        out.update(state="waiting", line=f"Patologija: čeka slučaj PH {out['case_number']}")
        return out
    out["case_number"] = c["case_number"] or out["case_number"]
    earlier = _earlier(conn, cid)
    out["earlier"] = earlier
    ph = f"PH {out['case_number']}"
    if c["status"] == "final":
        out.update(state="final", text=compose_report(c["report_text"], _addenda(conn, cid)), version=c["version"],
                   signed_by=c["finalized_by"], signed_at=c["finalized_at"],
                   line=f"Patologija: potpisano {_date(c['finalized_at'])}, {ph}"
                        + (f" · izmenjen izveštaj (verzija {c['version']})" if (c["version"] or 1) > 1 else ""))
        if (c["version"] or 1) > 1 and c["amend_reason"]:
            out["note"] = f"Izmenjen izveštaj (verzija {c['version']}), razlog: {c['amend_reason']}"
        return out
    # a draft: the newest signed text released before it – a kept reopened report or a replaced version
    kept = conn.execute("SELECT * FROM released_reports WHERE case_id=? ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
    last_v = earlier[-1] if earlier else None
    if kept is not None and (last_v is None or (kept["kept_at"] or "") >= (last_v["replaced_at"] or "")):
        out.update(state="changing", text=kept["report_text"], version=kept["version"], signed_by=kept["signed_by"],
                   signed_at=kept["signed_at"], note="Izveštaj se dopunjuje – nova verzija će biti prikazana po "
                                                     "potpisivanju. Prikazan je poslednji potpisani izveštaj.",
                   line=f"Patologija: potpisano {_date(kept['signed_at'])}, {ph} · izveštaj se dopunjuje")
        return out
    if last_v is not None:
        out.update(state="changing", text=last_v["text"], version=last_v["version"], signed_by=last_v["signed_by"],
                   signed_at=last_v["signed_at"], note="Izveštaj se menja – nova verzija će biti prikazana po "
                                                       "potpisivanju. Prikazan je poslednji potpisani izveštaj.",
                   line=f"Patologija: potpisano {_date(last_v['signed_at'])}, {ph} · izveštaj se menja")
        return out
    out.update(state="work", line=f"Patologija: {ph} · u radu (izveštaj još nije potpisan)")
    return out
