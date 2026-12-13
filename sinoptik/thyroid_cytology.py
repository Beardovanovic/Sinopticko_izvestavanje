"""Nuklearna medicina and the Betezda thyroid cytology case of its FNA order (no Qt here, tested on its own).

Design: /mnt/project-files/nuklearna-medicina/ulazi.md, section 4.2 (steps 4-6), part NM-4:

- The case linked to an order of Nuklearna medicina may only be the Betezda thyroid cytology template (cy_thyroid);
  the guard is order_links (source NM), the same code as for the imaging centre.
- A case opened from the order starts filled in (prefill): the kind of sample from the guidance, the lobe of the
  nodule, its largest diameter, the ultrasound line (both systems, no risk percentage) and the order's clinical text.
  Only these five fields of the template are written; never the risk of malignancy and never an MKB-10 code
  (Bojan, 2 Dec 2026 20:41: "Don't add ROM and don't add MKB codes").
- Back at Nuklearna medicina (Bojan, 2 Dec 20:45: "Nuklearna medicina sees our whole report when we Finalizuj report"):
  for each order the stage of the case and, once the case is signed, the Betezda category as a badge and the whole
  signed report with its signed addenda (order_links.signed_report), read only. Nothing before signing; while the
  case is amended the last signed text stays. Only the case linked to the department's own order is read, by its
  id – never other cases of the patient (permission nm_cytology_view).
- In the pathology reporting window the tab „Nuklearna medicina” shows the signed thyroid reports of the case's
  patient ID and their orders (thyroid.NmStore, thyroid_orders.NmOrderStore; permission imaging_view, as
  „Radiologija”).

Stable API:
    prefill(order, report) / finding_line(report, f) / cytology(conn, order_id) / cytology_line(info)
    bethesda_text(result) / bethesda_group(result) / management_note(report, nodule, result) / results_of_reports(conn, report_ids) / stamp(conn)
    signed_of_patient(conn, pid) / orders_for_case(conn, report_id) / may_view_cytology(user) / may_view_nm(user)
    order_start(conn, order) / NM_PROTOCOL
"""
from __future__ import annotations

import json

from . import cyto
from . import order_links as L
from . import thyroid as T
from . import thyroid_orders as N

NM_PROTOCOL = N.PROTOCOL_ID                    # cy_thyroid
PERM_CYTOLOGY = "nm_cytology_view"             # Nuklearna medicina reads the signed cytology of its own orders
PERM_NM_VIEW = "imaging_view"                  # the pathologist reads the signed thyroid reports of the patient, as he
                                               # reads the BI-RADS reports of the imaging centre („Radiologija”)

# the order's answers / the nodule -> the ids of protocols/cy_thyroid.json (stable, the cytology thread, 2 Dec)
CY_PROCEDURE = {"Ultrazvuk": "fna_us", "Palpacija": "fna_palp"}
CY_SITE = {"right": "right_lobe", "left": "left_lobe", "isthmus": "isthmus"}
PREFILLED = ("procedure", "specimen_site", "nodule_size", "imaging_finding", "clinical_data", "age_group")

# the colour group of the Betezda badge (theme tokens bt_*): I and III grey-blue, II green, IV and V orange, VI red
BETHESDA_GROUP = {"i": "unsure", "iii": "unsure", "ii": "benign", "iv": "suspicious", "v": "suspicious",
                  "vi": "malignant"}


def may_view_cytology(user) -> bool:
    return user is None or user.can(PERM_CYTOLOGY)


def may_view_nm(user) -> bool:
    return user is None or user.can(PERM_NM_VIEW)


# ---------------------------------------------------------------- the case opened from the order
def _num(x: float) -> str:
    return f"{x:g}"                             # the form keeps numbers with a decimal point: "18", "18.5"


def finding_line(report: dict, f: dict) -> str:
    """„EU-TIRADS 4, ACR TI-RADS TR4 (5 bodova); čvor 2, desni režanj, donja trećina, 18 × 12 × 10 mm”."""
    v = f.get("values") or {}
    where = ", ".join(p for p in (f"čvor {f.get('n')}", T._lc(T.place_text(v)), T.size_text(v.get("size_mm"))) if p)
    return "; ".join(p for p in (", ".join(N._cats(report, f)), where) if p)


def prefill(order: dict, report: dict | None = None) -> dict:
    """The answers a cy_thyroid case opened from this order starts with (only PREFILLED keys, only what is known)."""
    a = order.get("answers") or {}
    out: dict = {}
    proc = CY_PROCEDURE.get(a.get("o_guidance") or "")
    if proc:
        out["procedure"] = proc
    f = N._nodule(report, order.get("nodule_n")) if report else None
    if f is not None:
        v = f.get("values") or {}
        lobes = T.lobes_of(v)                   # v0.124.0: several lobes -> no single site
        site = CY_SITE.get(lobes[0]) if len(lobes) == 1 else None
        if site:
            out["specimen_site"] = site
        mm = T.max_mm(v.get("size_mm"))
        if mm:
            out["nodule_size"] = _num(mm)
        line = finding_line(report, f)
        if line:
            out["imaging_finding"] = line
    clinical = (a.get("o_clinical") or "").strip()
    if clinical:
        out["clinical_data"] = clinical
    if report and T.is_child(report):            # Bojan 13 Dec 2026 (card S3): Bethesda 2023 table for children
        out["age_group"] = ["child"]
    return out


def order_start(conn, order: dict) -> dict:
    """What „Novi slučaj po uputnici” needs: {protocol, answers, case_number} – the number when the laboratory
    already linked the order to one at the reception (the case is not saved yet)."""
    report = None
    if order.get("report_id") is not None:
        report = T.NmStore(conn).get(order["report_id"])
    link = L.case_of(conn, L.NM, order["id"]) if order.get("id") is not None else None
    number = (link.get("case_number") or "") if link and link.get("case_id") is None else ""
    return {"protocol": NM_PROTOCOL, "answers": prefill(order, report), "case_number": number}


# ---------------------------------------------------------------- the result back at Nuklearna medicina
def bethesda_text(result: dict | None) -> str:
    """„Betezda IV – Folikularna neoplazma”."""
    return f"Betezda {result['roman']} – {result['label']}" if result else ""


def bethesda_group(result: dict | None) -> str:
    return BETHESDA_GROUP.get((result or {}).get("category"), "none")


def management_note(report: dict, nodule: dict, result: dict | None, meta: bool = True) -> str:
    """The on-screen line under the Betezda badge of a nodule at Nuklearna medicina (never printed; adults only –
    children keep the paediatric lines P7-P9). Coordinator, 7 Dec 2026 (P4), each line naming its source:
    EU17 "In case of a first benign cytological result, FNA should be repeated within 3 months"; ETA23 repeat FNA "in
    case of a first non-diagnostic sample (excluding the solitary cyst), a Bethesda class III cytology"; ETA23 Table 1
    Bethesda IV "All nodules, regardless of EU-TIRADS class: offer surgery; molecular testing if available", V and VI
    "recommend surgery". No risk percentage, no code. V and VI add Bethesda 2023 Table 1.2 footnote i (META_NOTE)
    unless `meta` is False."""
    if not result or T.is_child(report):
        return ""
    cat, roman = result.get("category"), result.get("roman") or ""
    if cat == "i":
        return "Betezda I (nedijagnostički uzorak): ponoviti punkciju, osim kod solitarne ciste (ETA 2023)."
    if cat == "ii":
        if T.eu_final(nodule or {}) == 5:
            return ("EU-TIRADS 5 i benigna citologija (Betezda II): ponoviti punkciju u roku od 3 meseca "
                    "(EU-TIRADS 2017; ETA 2023).")
        if T.eu_final(nodule or {}) in (3, 4):
            # v0.126.0 (D5), ETA23 Table 1 "EU-TIRADS 3 (>20 mm) and 4 (>15 mm): re-evaluate the nodule in 3-5 years";
            # Fig. 2B "Repeat FNA if significant growth or new worrisome features"
            return BENIGN_EU34
        return ""
    if cat == "iii":
        return "Betezda III: ponoviti punkciju (ETA 2023)."
    size = T.max_mm(((nodule or {}).get("values") or {}).get("size_mm"))
    small = size is not None and 5 <= size <= 10
    if cat == "iv":
        text = ("Betezda IV: bez obzira na kategoriju EU-TIRADS ponuditi operaciju; molekularno testiranje ako je "
                "dostupno (ETA 2023).")
        if small and T.eu_final(nodule or {}) == 5:
            # ETA23 Fig. 2B note 6: "5–10 mm EU-TIRADS 5 nodules ... Bethesda class IV, surveillance may be offered"
            text += " Kod čvora EU-TIRADS 5 od 5–10 mm može se ponuditi i aktivno praćenje (ETA 2023)."
        return text
    if cat in ("v", "vi"):
        text = f"Betezda {roman}: preporučuje se operacija (ETA 2023)."
        # Bethesda 2023 Table 1.2 footnote i: "In the case of “Suspicious for metastatic tumor” or a “Malignant”
        # interpretation indicating metastatic tumor rather than a primary thyroid malignancy, surgery may not be
        # indicated" (the result here carries the category only, so the line names the case in words)
        if meta:                                 # False: a report signed under rules 8 or older (thyroid._rules9)
            text += " " + META_NOTE
        v = (nodule or {}).get("values") or {}
        if small and T.eu_final(nodule or {}) in (3, 4, 5) and not T.suspicious_nodes(report) and not T.ete_of(v):
            limits = T.as_list(v.get("surv_limits"))
            if limits:
                # v0.127.0 (N2): ATA 2025 "active surveillance of posteriorly located tumors may be inappropriate",
                # not for tumours that "invade the recurrent laryngeal nerve, trachea, or esophagus"; ESMO 2019
                # surveillance "for unifocal papillary microcarcinomas"
                why = [w for k, w in (("trachea_nerve", "čvor je uz traheju ili povratni nerv"),
                                      ("multifocal", "postoji više žarišta")) if k in limits]
                text += f" Aktivno praćenje se ne nudi: {' i '.join(why)} (ATA 2025; ESMO 2019)."
            else:
                # ETA23 Fig. 2B note 7: "surveillance or minimally invasive treatment may be offered as alternative
                # options in the absence of suspected lymph node involvement or extra-thyroidal extension"
                text += (" Kod čvora 5–10 mm bez suspektnih limfnih čvorova i bez ekstratireoidnog širenja može se "
                         "ponuditi i aktivno praćenje ili minimalno invazivno lečenje (ETA 2023).")
        if T.pregnant(report):
            text += " " + PREG_SURGERY
        return text
    return ""


META_NOTE = ("Ako citološki nalaz ukazuje na metastazu tumora druge lokalizacije, operacija štitaste žlezde možda nije "
             "indikovana (Betezda 2023).")


TWO_BENIGN = "Dva benigna nalaza (Betezda II): ponovna punkcija nije potrebna (ETA 2023)."
# v0.127.0 (third reading N1c, N1d), ATA 2026 pregnancy guideline: "molecular marker tests of cytologically indeterminate
# thyroid nodules have not been validated for use in pregnancy"; pregnant women with biopsy-suspicious nodules or DTC
# "who do not have a high risk of thyroid cancer progression … may be counseled to delay thyroid surgery until the
# postpartum period"
PREG_SURGERY = ("U trudnoći se operacija može odložiti do posle porođaja ako nema visokog rizika napredovanja bolesti "
                "(ATA 2026).")
PREG_MOLECULAR = "Trudnoća: molekularni testovi neodređenih citoloških nalaza nisu validirani u trudnoći (ATA 2026)."
MOLECULAR = ((", molekularno testiranje ako je dostupno ili ponuditi operaciju", " ili ponuditi operaciju"),
             ("; molekularno testiranje ako je dostupno", ""),
             (" ili molekularno testiranje;", ";"))


def without_molecular(text: str) -> str:
    for old, new in MOLECULAR:
        text = text.replace(old, new)
    return text
BENIGN_EU34 = ("Betezda II (EU-TIRADS 3 ili 4): kontrolni ultrazvuk za 3–5 godina; ponoviti punkciju kod značajnog "
               "rasta ili novih suspektnih obeležja (ETA 2023).")
# v0.126.0 (D4), ETA23 Table 1: Bethesda I "If still non-diagnostic, consider CNB" (EU-TIRADS 4/5 also "molecular
# testing"), then "re-evaluate the nodule within 1 year or offer surgery" (EU 3) / "offer active surveillance or
# surgery" (EU 4/5); Bethesda III "EU-TIRADS 3 (>10 mm), with repeat Bethesda III: re-evaluate the nodule within 1
# year, consider molecular testing if available or offer surgery"; "EU-TIRADS 4 and 5 (>10 mm), with repeat Bethesda
# III: offer surgery or active surveillance; molecular testing if available". ATA15 Rec 10B/C and 15B agree.
SECOND_I = "Ponovo nedijagnostički uzorak (Betezda I): razmotriti biopsiju širokom iglom (CNB)"
SECOND_I_EU3 = SECOND_I + ("; ako je nalaz i dalje nedijagnostički, ponovna procena čvora u roku od godinu dana ili "
                           "ponuditi operaciju (ETA 2023).")
SECOND_I_EU45 = SECOND_I + (" ili molekularno testiranje; ako je nalaz i dalje nedijagnostički, ponuditi aktivno "
                            "praćenje ili operaciju (ETA 2023).")
SECOND_III_EU3 = ("Ponovo Betezda III (EU-TIRADS 3): ponovna procena čvora u roku od godinu dana, molekularno "
                  "testiranje ako je dostupno ili ponuditi operaciju (ETA 2023).")
SECOND_III_EU45 = ("Ponovo Betezda III (EU-TIRADS 4 ili 5): ponuditi operaciju ili aktivno praćenje; molekularno "
                   "testiranje ako je dostupno (ETA 2023).")


def second_note(nodule: dict, cat: str) -> str:
    """The line for a second Betezda I or III result of the same nodule ('' where ETA 2023 gives none)."""
    eu = T.eu_final(nodule or {})
    if cat == "i":
        return SECOND_I_EU3 if eu == 3 else SECOND_I_EU45 if eu in (4, 5) else SECOND_I + " (ETA 2023)."
    if cat == "iii":
        return SECOND_III_EU3 if eu == 3 else SECOND_III_EU45 if eu in (4, 5) else ""
    return ""


def management_notes(report: dict, nodule: dict, results: list[dict]) -> list[str]:
    """Every on-screen line under the Betezda badges of a nodule (management_note per result, once each). v0.125.0
    (RC7): with two signed Betezda II results of this nodule the program can see (its orders in this examination),
    ETA23 Fig. 2B note 3 "No need to repeat the biopsy after two Bethesda class II results." replaces the
    „repeat within 3 months” line; with one result nothing changes."""
    if not results or T.is_child(report):
        return []
    notes = [x for x in dict.fromkeys(management_note(report, nodule, r) for r in results) if x]
    count = {c: sum(1 for r in results if (r or {}).get("category") == c) for c in ("i", "ii", "iii")}
    if count["ii"] >= 2:
        notes = [x for x in notes if not x.startswith("EU-TIRADS 5 i benigna citologija")] + [TWO_BENIGN]
    for cat in ("i", "iii"):
        second = second_note(nodule, cat) if count[cat] >= 2 else ""
        if second:                               # v0.126.0 (D4): the „repeat FNA” line gives way
            first = management_note(report, nodule, {"category": cat, "roman": "I" if cat == "i" else "III"})
            notes = [x for x in notes if x != first] + [second]
    if T.pregnant(report):                       # v0.127.0 (N1c): no molecular testing in pregnancy
        bare = [without_molecular(x) for x in notes]
        if bare != notes:
            notes = bare + [PREG_MOLECULAR]
    return notes


def _answers(conn, order_id: int) -> dict:
    r = conn.execute("SELECT c.answers FROM order_cases o JOIN cases c ON c.id = o.case_id "
                     "WHERE o.source=? AND o.order_id=?", (L.NM, order_id)).fetchone()
    try:
        return json.loads(r[0]) if r and r[0] else {}
    except (TypeError, ValueError):
        return {}


def cytology(conn, order_id: int) -> dict:
    """order_links.signed_report of the order, plus 'bethesda' (only for a signed case: the category of the signed
    answers) and 'cyto_line' (the line under the nodule card)."""
    info = L.signed_report(conn, L.NM, order_id)
    info["bethesda"] = cyto.bethesda_result(_answers(conn, order_id)) if info["state"] == "final" else None
    info["cyto_line"] = cytology_line(info)
    return info


def cytology_line(info: dict) -> str:
    """„Betezda IV – Folikularna neoplazma · potpisano 05.12.2026. · PH 11234/26” / „Citologija u radu (PH …)”."""
    state, ph = info.get("state"), info.get("case_number") or ""
    if state == "final":
        head = bethesda_text(info.get("bethesda")) or "Citologija potpisana"
        return f"{head} · potpisano {L._date(info.get('signed_at'))} · PH {ph}"
    if state == "work":
        return f"Citologija u radu (PH {ph})"
    if state == "waiting":
        return f"Citologija: čeka slučaj PH {ph}"
    if state == "changing":
        return (info.get("line") or "").replace("Patologija:", "Citologija:", 1)
    return ""


def results_of_reports(conn, report_ids) -> dict[int, list[dict]]:
    """{report id: [the Betezda results of its signed cytology cases]} for the list of examinations (one query)."""
    ids = [int(i) for i in report_ids if i is not None]
    if not ids:
        return {}
    N.NmOrderStore(conn)                      # makes the tables when first used
    L.ensure(conn)
    out: dict[int, list[dict]] = {}
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        rows = conn.execute(
            "SELECT o.report_id, c.answers FROM nm_orders o JOIN order_cases l ON l.source=? AND l.order_id=o.id "
            "JOIN cases c ON c.id=l.case_id WHERE c.status='final' AND o.status!='cancelled' AND o.report_id IN "
            f"({','.join('?' * len(part))}) ORDER BY o.report_id, o.nodule_n, o.id", (L.NM, *part)).fetchall()
        for rid, answers in rows:
            try:
                res = cyto.bethesda_result(json.loads(answers or "{}"))
            except (TypeError, ValueError):
                res = None
            if res:
                out.setdefault(rid, []).append(res)
    return out


def stamp(conn) -> tuple:
    """Changes when a case linked to an order of Nuklearna medicina is signed, amended or reopened (the window's
    list timer rereads the Betezda results then)."""
    L.ensure(conn)
    return tuple(conn.execute("SELECT COUNT(*), MAX(c.updated_at), MAX(c.finalized_at) FROM order_cases l JOIN cases c "
                              "ON c.id=l.case_id WHERE l.source=? AND c.status='final'", (L.NM,)).fetchone())


# ---------------------------------------------------------------- the pathologist's tab
def signed_of_patient(conn, pid: str) -> list[dict]:
    """The signed thyroid ultrasound reports of the patient, newest first (drafts are never shown)."""
    return [r for r in T.NmStore(conn).of_patient(pid) if r.get("status") == "final"]


def orders_for_case(conn, report_id: int) -> list[dict]:
    """The orders of a report the pathologist sees (not the cancelled ones), each with 'link' (order_case_text)
    and 'free' (no case saved for it yet: „Novi slučaj po uputnici” may start one)."""
    out = []
    for o in N.NmOrderStore(conn).of_report(report_id):
        if o.get("stage") == "cancelled":
            continue
        row = L.case_of(conn, L.NM, o["id"])
        o["link"] = L.order_case_text(conn, L.NM, o["id"])
        o["free"] = row is None or row.get("case_id") is None
        o["unlinked"] = row is None
        out.append(o)
    return out
