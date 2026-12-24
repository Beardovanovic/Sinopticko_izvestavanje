"""The sources of orders that a pathology case can answer – one registry (no Qt here, tested on its own).

Coordinator's plan for O-RADS and LI-RADS (/mnt/project-files/rads/plan-integracije.md, step 1, Bojan "Go" 10 Dec
2026): until now the link between an order of a centre and the pathology case that answers it knew only two sources
by name – the Centar za imidžing dijagnostiku ('img', imaging_orders.py) and Nuklearna medicina ('nm',
thyroid_orders.py) – in branches spread over order_links, MainWindow, hitno, dbmerge, cyto_bench and fixation. This
module holds what each source is, once; those places read it. A new kind of report that sends orders to pathology
registers one Source here and needs no new branch in the guard of CaseDB.save.

Nothing changes for the user: 'img' and 'nm' below do exactly what the branches did.

A Source carries:
    key           'img' – order_cases.source, the order's '_source' in the windows
    name          the centre's name in the lines under a case („Centar za imidžing dijagnostiku”)
    order_table   its table of orders (gets the „Hitno” column, hitno.tables())
    store         store(conn) -> an object whose get(order_id) returns the order dict (or None)
    log_table     the order's log (order_id, at, user, action, reason), None = no log
    allowed       allowed(order) -> the protocol ids a case answering the order may have; None = no restriction
    what_allowed  {frozenset of protocol ids: the Serbian words for it} (order_links.what_allowed)
    tab           the read-only tab of the reporting window where the order is linked by hand
    start         start(conn, order) -> {protocol, answers, case_number} for „Novi slučaj po uputnici”
    exempt        exempt(conn, link, case_id) -> True when an old link does not restrict the case (or None)
    fixation      fixation(order) -> {removed_at, formalin_in} the order gives a case (or None)
    hitno         True: its order table gets the „Hitno” column
    labels        {table: the words of the local-DB import report} (dbmerge.labels())
    cyto_rank     its place in the list of the cytology bench's reception (None = not a cytology source)
    prefixes      the letters its order numbers start with ('IMG' of IMG-0042/26); casenum.order_number reads them so
                  an order number is never taken for a PH case number (RO5a, code review 2)

Stable API: get(key) / all_sources() / register(source) / unregister(key) / names() / what_allowed_texts() /
order_tables() / table_labels() / cyto_sources() / order_prefixes(); the protocol sets and rules of the two first
sources stay importable here and from order_links.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

IMG, NM = "img", "nm"

# ---------------------------------------------------------------- what the two first sources allow
BREAST_BX = frozenset({"breast_invasive_bx", "breast_dcis_bx"})
LYMPH_NODE = frozenset({"nt_lymph_node", "heme_lymphoid_bx_res"})
THYROID_CYTOLOGY = frozenset({"cy_thyroid"})
BREAST_CYTOLOGY = frozenset({"cy_breast"})
# imaging_orders.PROCEDURES (kept as text there): what each kind of biopsy may be reported on
LN_CORE = "Biopsija limfnog čvora (core)"
FNA = "Aspiracija tankom iglom (citologija)"


@dataclass(frozen=True)
class Source:
    key: str
    name: str
    order_table: str
    store: Callable
    log_table: str | None = None
    allowed: Callable | None = None
    what_allowed: dict = field(default_factory=dict)
    tab: str = "Radiologija"
    start: Callable | None = None
    exempt: Callable | None = None
    fixation: Callable | None = None
    hitno: bool = True
    labels: dict = field(default_factory=dict)
    cyto_rank: int | None = None
    prefixes: tuple[str, ...] = ()


_REGISTRY: dict[str, Source] = {}


def register(source: Source) -> Source:
    """Adds a source (or replaces the one with the same key). Returns it."""
    if not source.key or not source.order_table:
        raise ValueError("A source needs a key and an order table.")
    _REGISTRY[source.key] = source
    return source


def unregister(key: str) -> None:
    """Removes a source (tests)."""
    if key in (IMG, NM):
        raise ValueError("The built-in sources stay.")
    _REGISTRY.pop(key, None)


def get(key: str | None) -> Source | None:
    return _REGISTRY.get(key or "")


def all_sources() -> list[Source]:
    """In the order they were registered."""
    return list(_REGISTRY.values())


def names() -> dict[str, str]:
    """{key: the centre's name} – order_links.SOURCES."""
    return {s.key: s.name for s in _REGISTRY.values()}


def what_allowed_texts() -> dict:
    """{frozenset of protocol ids: Serbian words} of every source – order_links.WHAT_ALLOWED."""
    out: dict = {}
    for s in _REGISTRY.values():
        out.update(s.what_allowed)
    return out


def order_tables(only_hitno: bool = False) -> tuple[str, ...]:
    return tuple(s.order_table for s in _REGISTRY.values() if s.hitno or not only_hitno)


def table_labels() -> dict[str, str]:
    """{table: label} for the local-DB import report (dbmerge)."""
    out: dict[str, str] = {}
    for s in _REGISTRY.values():
        out.update(s.labels)
    return out


def order_prefixes() -> tuple[str, ...]:
    """The letters of every source's order numbers ('IMG', 'NM', 'GIN'), each once, upper case."""
    out: list[str] = []
    for s in _REGISTRY.values():
        for p in s.prefixes:
            p = (p or "").strip().upper()
            if p and p not in out:
                out.append(p)
    return tuple(out)


def cyto_sources() -> dict[str, str]:
    """{key: name} of the sources whose samples the cytology bench receives, in the order of its list."""
    rows = sorted((s for s in _REGISTRY.values() if s.cyto_rank is not None), key=lambda s: s.cyto_rank)
    return {s.key: s.name for s in rows}


# ================================================================ 'img': Centar za imidžing dijagnostiku
def _img_store(conn):
    from .imaging_orders import OrderStore
    return OrderStore(conn)


def img_allowed(order: dict | None) -> frozenset | None:
    """A breast FNA -> breast cytology only; a lymph node core -> breast biopsy or lymph node; else breast biopsy."""
    if order is None:
        return None
    proc = (order.get("answers") or {}).get("o_procedure")
    if proc == FNA:
        return BREAST_CYTOLOGY
    if proc == LN_CORE:
        return BREAST_BX | LYMPH_NODE
    return BREAST_BX


# imaging_orders.PROTOCOLS (the radiologist's suggestion, kept as text) -> the protocol a new case starts with
SUGGESTED = {
    "Dojka – invazivni karcinom (biopsija)": "breast_invasive_bx",
    "Dojka – DCIS (biopsija)": "breast_dcis_bx",
    "Limfni čvor (netumorski obrazac)": "nt_lymph_node",
    "Citologija (bez CAP protokola)": "cy_breast",          # imaging_orders.PROTOCOL_CYTOLOGY, chosen with an FNA
}


def img_suggested(order: dict | None) -> str | None:
    """„Otvori slučaj po uputnici”: the protocol a new case starts with (the pathologist may change it within what
    the order allows). A breast tissue biopsy without a suggestion starts as an invasive carcinoma biopsy, a breast
    FNA always as the breast cytology template."""
    if order is None:
        return None
    pid = SUGGESTED.get((order.get("answers") or {}).get("o_protocol") or "")
    allowed = img_allowed(order)
    if allowed is None:
        return pid
    if pid in allowed:
        return pid
    return "cy_breast" if allowed == BREAST_CYTOLOGY else "breast_invasive_bx"


def _img_start(conn, order: dict) -> dict:
    return {"protocol": img_suggested(order), "answers": {}, "case_number": ""}


def img_fna_before_rule(conn, link: dict, case_id: int | None) -> bool:
    """Task B (coordinator, 5 Dec 2026): an existing case is never blocked by the breast cytology rule. A breast FNA
    linked before the rule to a case saved with another protocol keeps that case as it was (save, sign, reopen as
    before, no warning). Every link made from now on already needs cy_breast (check_link), and a link that still waits
    for its number makes the first save cy_breast, so the rule holds for them."""
    if link["source"] != IMG or link["order"] is None or img_allowed(link["order"]) != BREAST_CYTOLOGY:
        return False
    cid = link.get("case_id") if link.get("case_id") is not None else case_id
    if cid is None:
        return False
    row = conn.execute("SELECT protocol_id FROM cases WHERE id=?", (cid,)).fetchone()
    return row is not None and row[0] not in BREAST_CYTOLOGY


def _img_fixation(order: dict) -> dict | None:
    """removed_at / formalin_in of a tissue biopsy (never of an FNA)."""
    from .imaging_orders import is_fna
    if is_fna(order):
        return None
    if order.get("taken_at") or order.get("formalin_at"):
        return {k: v for k, v in (("removed_at", order.get("taken_at")), ("formalin_in", order.get("formalin_at")))
                if v}
    return None


register(Source(
    key=IMG, name="Centar za imidžing dijagnostiku", order_table="imaging_orders", store=_img_store,
    log_table="imaging_order_log", allowed=img_allowed,
    what_allowed={
        BREAST_BX: "samo CAP protokoli biopsije dojke (invazivni karcinom ili DCIS)",
        BREAST_BX | LYMPH_NODE: "CAP protokoli biopsije dojke ili obrazac limfnog čvora",
        BREAST_CYTOLOGY: "samo citologija dojke (sistem SZO)",
    },
    tab="Radiologija", start=_img_start, exempt=img_fna_before_rule, fixation=_img_fixation,
    labels={"imaging_reports": "nalazi imidžinga", "imaging_orders": "uputi imidžinga",
            "imaging_log": "nalazi imidžinga", "imaging_order_log": "uputi imidžinga"},
    cyto_rank=1, prefixes=("IMG",)))


# ================================================================ 'nm': Nuklearna medicina
def _nm_store(conn):
    from .thyroid_orders import NmOrderStore
    return NmOrderStore(conn)


def _nm_allowed(order: dict | None) -> frozenset:
    return THYROID_CYTOLOGY


def _nm_start(conn, order: dict) -> dict:
    """NM-4: a Betezda thyroid cytology case with five fields filled in from the order and its nodule, and the PH
    number the laboratory gave at the reception (without the database: the fields from the order alone)."""
    from . import storage, thyroid_cytology
    try:
        return thyroid_cytology.order_start(conn, order)
    except (storage.StorageError, *storage.Errors):
        return {"protocol": thyroid_cytology.NM_PROTOCOL, "answers": thyroid_cytology.prefill(order),
                "case_number": ""}


register(Source(
    key=NM, name="Nuklearna medicina", order_table="nm_orders", store=_nm_store, log_table="nm_order_log",
    allowed=_nm_allowed, what_allowed={THYROID_CYTOLOGY: "samo Betezda citologija štitaste žlezde"},
    tab="Nuklearna medicina", start=_nm_start,
    labels={"nm_reports": "nalazi nuklearne medicine", "nm_orders": "uputi nuklearne medicine",
            "nm_log": "nuklearna medicina", "nm_order_log": "nuklearna medicina"},
    cyto_rank=0, prefixes=("NM",)))


# ================================================================ 'orads': O-RADS (ginekologija i radiologija)
def _orads_store(conn):
    from .orads_orders import OradsOrderStore
    return OradsOrderStore(conn)


def _orads_allowed(order: dict | None) -> frozenset | None:
    from .orads_orders import allowed
    return allowed(order)


def _orads_start(conn, order: dict) -> dict:
    from .orads_orders import start
    return start(conn, order)


def _orads_fixation(order: dict) -> dict | None:
    from .orads_orders import fixation
    return fixation(order)


# v0.143.0 (plan step 8): a biopsy of the ovary / adnexa (Histolab) or the cyst fluid / ascites (Citologija) ordered
# from an O-RADS report; numbers GIN-nnnn/yy (Ginekolog) or IMG-nnnn/yy (radiologist, the imaging centre's series)
ORADS_BIOPSY = frozenset({"nt_ovary_bx", "ovary_ft_perit"})
ORADS_FLUID = frozenset({"cy_serous", "cy_other_fluid"})
register(Source(
    key="orads", name="O-RADS (ginekologija i radiologija)", order_table="orads_orders", store=_orads_store,
    log_table="orads_order_log", allowed=_orads_allowed,
    what_allowed={ORADS_BIOPSY: "šablon „Jajnik – biopsija” ili CAP protokol jajnika, jajovoda i peritoneuma",
                  ORADS_FLUID: "citologija seroznih tečnosti ili citologija drugih tečnosti"},
    tab="Radiologija", start=_orads_start, fixation=_orads_fixation,
    labels={"orads_orders": "O-RADS uputi", "orads_order_log": "O-RADS uputi"},
    cyto_rank=2, prefixes=("GIN", "IMG")))


# ================================================================ 'lirads': LI-RADS (radiologija, biopsija jetre)
def _lirads_store(conn):
    from .lirads_orders import LiradsOrderStore
    return LiradsOrderStore(conn)


def _lirads_allowed(order: dict | None) -> frozenset | None:
    from .lirads_orders import allowed
    return allowed(order)


def _lirads_start(conn, order: dict) -> dict:
    from .lirads_orders import start
    return start(conn, order)


def _lirads_fixation(order: dict) -> dict | None:
    from .lirads_orders import fixation
    return fixation(order)


# v0.145.0 (plan step 8): a liver needle biopsy of a LI-RADS observation, received at Histolab; numbers IMG-nnnn/yy
# (the imaging centre's series). The case: the liver needle biopsy template, CAP HCC or CAP intrahepatic bile ducts.
LIRADS_BIOPSY = frozenset({"nt_liver_bx", "liver_hcc", "bileductih"})
register(Source(
    key="lirads", name="LI-RADS (radiologija)", order_table="lirads_orders", store=_lirads_store,
    log_table="lirads_order_log", allowed=_lirads_allowed,
    what_allowed={LIRADS_BIOPSY: "šablon „Jetra – iglena biopsija”, CAP protokol hepatocelularnog karcinoma ili "
                                 "CAP protokol intrahepatičnih žučnih vodova"},
    tab="Radiologija", start=_lirads_start, fixation=_lirads_fixation,
    labels={"lirads_orders": "LI-RADS uputi", "lirads_order_log": "LI-RADS uputi"}, prefixes=("IMG",)))
