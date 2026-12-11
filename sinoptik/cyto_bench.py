"""Citologija – the third laboratory bench (cytology), beside Imunolab and Histolab.

Coordinator's design, 3 Dec 2026 (after Bojan: "start cytology bench"): cytology material – thyroid FNA smears from
Nuklearna medicina, fine-needle aspirations from the Centar za imidžing dijagnostiku and cytology entered at the
laboratory's reception – lands on its own board, built the same way as the other two: the same three columns, the
same cards, the same accounts (a laboratory technician of the bench „Citologija”, auth.USER_LABS). Until now such
material went through the ordinary reception only.

A received sample is one card (a lab_orders row, kind ORDER_KIND, lab LAB, no analysis of the doctors' menu), in the
same way as Spoljašnji materijal (external.py): written in one transaction with its lab_log row, so every board
reloads. Its life is the one every card has:

    Primljeno (ordered)  ->  Bojenje – u radu (working, „Preuzmi”)  ->  Predato patologu (done, „Završeno i predato”)

What came is kept on the card itself (lab_orders.request): where from, what (smears, fluid, rinse), how many smears
and the number of the order it came with – so no table and no schema version are needed.

Ways in:
- the Centar za imidžing dijagnostiku: imaging_orders.OrderStore.receive makes the card by itself when an FNA order
  is received with a PH number;
- „Prijem citološkog uzorka…” on the Citologija board: Nuklearna medicina's smears (until its own reception calls
  receive() with source "nm") and cytology brought to the reception from anywhere else.

The doctors order further cytology work (a cell block, more staining) from the bench like from any laboratory: those
are ordinary analyses of the laboratory „cyto” (lab.SEED_CYTO).

No Qt here, so it can be tested on its own.
"""
from __future__ import annotations

from datetime import datetime

from . import casenum
from . import hitno as H

LAB = "cyto"                          # lab_orders.lab, lab_services.lab, users.lab
TITLE = "Citologija"
SERVICE = "Citološki uzorak – obrada i bojenje"     # the analysis as the card names it
ORDER_KIND = "cytology"               # lab_orders.kind of a received sample
OTHER = {"other": "Prijem (drugo odeljenje)"}     # cytology brought to the reception from anywhere else


def sources() -> dict[str, str]:
    """{key: name} of where a sample comes from: the order sources that send cytology (order_sources.cyto_sources,
    Nuklearna medicina and the imaging centre), then „drugo odeljenje”."""
    from . import order_sources
    return {**order_sources.cyto_sources(), **OTHER}


def __getattr__(name):
    """SOURCES: sources() at the time of use, so a source registered later is in it too."""
    if name == "SOURCES":
        return sources()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


MATERIALS = {"smears": "razmazi", "fluid": "tečnost", "rinse": "ispirak igle / tečna citologija", "other": "drugo"}
# the bench's own names of the three columns – the statuses are those of every card
COLUMN_TITLES = {"ordered": "Primljeno", "working": "Bojenje – u radu", "done": "Predato patologu"}
MAX_SMEARS = 100
MAX_TEXT = 120                        # the order number, a short note
MAX_PATIENT_ID = 40
RECEIVED_ACTION = "citološki uzorak primljen"
# an analysis the doctors order from the bench names a smear where the other laboratories name a block (kalup)
BLOCK_WORD = {LAB: "Razmaz"}
BLOCK_HINT = {LAB: "Oznaka razmaza, ili više njih (npr. R1, R2)"}


def block_word(lab: str | None) -> str:
    """„Kalup” on the order form and the card – „Razmaz” for an analysis of the cytology bench."""
    return BLOCK_WORD.get(lab or "", "Kalup")


class CytoError(Exception):
    pass


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _line(text) -> str:
    return " ".join(str(text or "").split())


def may_receive(user) -> bool:
    """A laboratory technician of the bench (or of every bench) and the administrator; None = tests, no sign-in."""
    if user is None:
        return True
    if user.role == "admin":
        return True
    from .lab import user_labs
    return LAB in user_labs(user)


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def smears_text(n: int) -> str:
    """„1 razmaz”, „3 razmaza”, „5 razmaza”."""
    return f"{n} {_plural(n, 'razmaz', 'razmaza', 'razmaza')}"


def request_text(source: str, material: str, smears: int = 0, order_ref: str = "", note: str = "") -> str:
    """What the card says came: „Nuklearna medicina · razmazi, 3 razmaza · NM-12/26 · desni režanj”."""
    what = MATERIALS.get(material, material)
    if smears:
        what += f", {smears_text(smears)}"
    return " · ".join(p for p in (sources().get(source, source), what, _line(order_ref), _line(note)) if p)


def receive(conn, user, *, number: str, source: str, material: str = "smears", smears: int = 0,
            patient_id: str = "", order_ref: str = "", note: str = "", organ: str = "",
            pathologist: str = "", hitno: bool = False, check_user: bool = True) -> int:
    """A cytology sample is received: its card goes to „Primljeno” on the Citologija board. number: the PH number
    given to it (nnnn/yy, or a range). order_ref: the number of the order it came with (IMG-…, NM-…). Returns the
    card's id (lab_orders.id). The card and its lab_log row are written together, or nothing is.
    hitno: the order the sample came with is urgent – the card carries the same red mark (hitno.py).
    check_user=False: the caller has checked who receives (the imaging reception, imaging_orders.may_receive)."""
    if check_user and not may_receive(user):
        raise CytoError("Citološki uzorak prima laboratorijski tehničar citologije (ili administrator).")
    k = casenum.parse(_line(number))
    if k is None:
        raise CytoError("Upišite PH broj uzorka (npr. 1234/26).")
    known = sources()
    if source not in known:
        raise CytoError("Izaberite odakle je uzorak: " + ", ".join(known.values()) + ".")
    if material not in MATERIALS:
        raise CytoError("Izaberite vrstu materijala: " + ", ".join(MATERIALS.values()) + ".")
    try:
        smears = int(smears or 0)
    except (TypeError, ValueError):
        raise CytoError("Broj razmaza nije ispravan.") from None
    if not 0 <= smears <= MAX_SMEARS:
        raise CytoError(f"Broj razmaza mora biti od 0 do {MAX_SMEARS}.")
    if material == "smears" and not smears:
        raise CytoError("Upišite koliko je razmaza primljeno.")
    order_ref, note, patient_id = _line(order_ref), _line(note), _line(patient_id)
    for text, what in ((order_ref, "Broj uputnice"), (note, "Napomena")):
        if len(text) > MAX_TEXT:
            raise CytoError(f"{what} može imati najviše {MAX_TEXT} znakova.")
    if len(patient_id) > MAX_PATIENT_ID:
        raise CytoError(f"ID pacijenta može imati najviše {MAX_PATIENT_ID} znakova.")
    now = _now()
    who = (getattr(user, "username", None), getattr(user, "display", None))
    request = request_text(source, material, smears, order_ref, note)
    with conn:
        cur = conn.execute(
            "INSERT INTO lab_orders (case_id, patient_id, case_number, pathologist, pathologist_user, organ, block,"
            " service_id, service, kind, lab, status, ordered_by, ordered_name, ordered_at, request, hitno)"
            " VALUES (NULL,?,?,?,NULL,?,NULL,NULL,?,?,?,'ordered',?,?,?,?,?)",
            (patient_id, k.text(), _line(pathologist) or None, _line(organ) or None, SERVICE, ORDER_KIND, LAB,
             *who, now, request, 1 if hitno else 0))
        order_id = cur.lastrowid
        # the boards refresh on a new lab_log row (live.LAB)
        conn.execute("INSERT INTO lab_log (order_id, at, action, user, name, detail) VALUES (?,?,?,?,?,?)",
                     (order_id, now, RECEIVED_ACTION, *who, request))
        if hitno:
            conn.execute("INSERT INTO lab_log (order_id, at, action, user, name, detail) VALUES (?,?,?,?,?,?)",
                         (order_id, now, H.ON_ACTION, *who, "uputnica je hitna"))
    return order_id


def from_imaging_order(conn, order: dict, user, case_number: str, count: int = 0, note: str = "") -> int:
    """The card of an FNA order of the Centar za imidžing dijagnostiku that the laboratory has just received
    (imaging_orders.OrderStore.receive). count: what the technician counted at the reception (smears)."""
    from . import imaging_orders as O
    rinse = (order.get("answers") or {}).get("o_rinse") or ()
    material = "smears" if count else ("rinse" if rinse else "other")
    return receive(conn, user, number=case_number, source="img", material=material, smears=int(count or 0),
                   patient_id=str(order.get("patient_id") or ""), order_ref=O.number_text(order), note=note,
                   hitno=H.is_on(order), check_user=False)
