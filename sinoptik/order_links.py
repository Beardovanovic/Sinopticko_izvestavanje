"""The link from an order of a centre to the pathology case that answers it (no Qt here, tested on its own).

Bojan, 2 Dec 2026: "breast biopsies from radiology are linked to CAP breast biopsy protocols exclusively". Until now
an order of the Centar za imidžing dijagnostiku met a case only through the same patient ID; this module records
which case answers which order, and which protocols that case may then have. Design: /mnt/project-files/
nuklearna-medicina/ulazi.md, section 5 (B1), with the coordinator's decisions of the same evening:

- a breast tissue biopsy (core, vacuum, surgical) -> only the two CAP breast biopsy protocols;
- a lymph node core -> the two CAP breast biopsy protocols or a lymph node template (nt_lymph_node,
  heme_lymphoid_bx_res) (Bojan, card 9);
- a breast FNA -> no restriction yet; it goes to the Yokohama breast cytology template once that template is on main
  (Bojan, card 10);
- Nuklearna medicina (source 'nm', later parts) -> only the Bethesda thyroid cytology template (cy_thyroid).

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
"""
from __future__ import annotations

from datetime import datetime

from . import casenum

IMG, NM = "img", "nm"
SOURCES = {IMG: "Centar za imidžing dijagnostiku", NM: "Nuklearna medicina"}

BREAST_BX = frozenset({"breast_invasive_bx", "breast_dcis_bx"})
LYMPH_NODE = frozenset({"nt_lymph_node", "heme_lymphoid_bx_res"})
THYROID_CYTOLOGY = frozenset({"cy_thyroid"})
# imaging_orders.PROCEDURES (kept as text there): what each kind of biopsy may be reported on
LN_CORE = "Biopsija limfnog čvora (core)"
FNA = "Aspiracija tankom iglom (citologija)"

WHAT_ALLOWED = {
    BREAST_BX: "samo CAP protokoli biopsije dojke (invazivni karcinom ili DCIS)",
    BREAST_BX | LYMPH_NODE: "CAP protokoli biopsije dojke ili obrazac limfnog čvora",
    THYROID_CYTOLOGY: "samo Bethesda citologija štitaste žlezde",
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
"""


class LinkError(Exception):
    pass


def ensure(conn) -> None:
    """Makes the table on first use (executescript commits, so it runs only while the table is missing)."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='order_cases'").fetchone() is None:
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
    return None                            # Nuklearna medicina orders come with part NM-3


def allowed_for_order(source: str, order: dict | None) -> frozenset | None:
    """The protocol ids a case answering this order may have; None = no restriction (a breast FNA until the breast
    cytology template is on main)."""
    if source == NM:
        return THYROID_CYTOLOGY
    if source != IMG or order is None:
        return None
    proc = (order.get("answers") or {}).get("o_procedure")
    if proc == FNA:
        return None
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


def allowed_for_case(conn, case_id: int | None, case_number: str | None = None) -> tuple[frozenset | None, list]:
    """(the protocols the case may have – every linked order must allow them – or None for no restriction, the
    links that restrict it)."""
    allowed: frozenset | None = None
    limiting = []
    for r in links_of_case(conn, case_id, case_number):
        if r["order"] is not None and r["order"].get("status") == "cancelled":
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
    if source == IMG:
        conn.execute("INSERT INTO imaging_order_log (order_id, at, user, action, reason) VALUES (?,?,?,?,?)",
                     (order_id, _now(), _who(user), action, reason))
