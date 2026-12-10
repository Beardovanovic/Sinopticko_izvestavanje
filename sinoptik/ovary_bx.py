"""„Jajnik – biopsija” (protocols/nt_ovary_bx.json, v0.143.0): the one-line diagnosis suggested from the answers.

The line is put together from the site of the sample, the finding (tumour not found / found / cannot be assessed),
the histological type (WHO 2020 groups; the written text for metastasis, haematolymphoid and mesothelial lesions) and
the grade where it applies; the pathologist confirms or changes it like any other calculated value. This line is
what goes back to the O-RADS window as the short result on the lesion (orads_orders.result_line). No MKB-10 code and
no risk – the template has neither.
"""
from __future__ import annotations

PROTOCOL_ID = "nt_ovary_bx"
GRADES = ("grade_endometrioid", "grade_teratoma", "grade_sl")


def _label(protocol, item_id: str, answers: dict) -> str:
    """The printed text of a choice answer (the „navesti” text for an option that takes one); '' when unanswered
    or hidden."""
    try:
        it = protocol.item(item_id)
    except KeyError:
        return ""
    if not protocol.is_visible(it, answers):
        return ""
    value = answers.get(item_id)
    if it.type == "text":
        return " ".join(str(value or "").split())
    if not isinstance(value, str):
        return ""
    o = it.option(value)
    if o is None:
        return ""
    extra = str(answers.get(f"{item_id}:{value}") or "").strip()          # the engine's key of the „navesti” text
    if o.input and extra:
        return extra
    return o.label


def suggest_dx(answers: dict, protocol):
    """(line, reason) or None while nothing decisive is answered."""
    if protocol is None or protocol.id != PROTOCOL_ID:
        return None
    site = _label(protocol, "site", answers)
    adequacy = answers.get("adequacy")
    tumor = answers.get("tumor")
    if adequacy == "inadequate":
        body = "neadekvatan uzorak za dijagnozu"
    elif tumor == "absent":
        what = _label(protocol, "no_tumor_text", answers)
        body = "bez tumora u uzorku" + (f" ({what})" if what else "")
    elif tumor == "cannot":
        body = "tumor se ne može proceniti u uzorku"
    elif tumor == "present":
        group = answers.get("tumor_group")
        kind = _label(protocol, f"type_{group}", answers) if isinstance(group, str) else ""
        if group == "metastasis" and kind:
            kind = f"metastaza (verovatno primarno sedište: {kind})"
        if not kind:
            kind = {"benign": "benigni tumor", "borderline": "granični tumor", "malignant": "maligni tumor",
                    "cannot": "tumor, ponašanje se ne može odrediti u biopsiji"}.get(answers.get("behaviour"), "")
        if not kind:
            return None
        grade = next((g for g in (_label(protocol, k, answers) for k in GRADES) if g), "")
        body = kind + (f", {grade[0].lower() + grade[1:]}" if grade else "")
    else:
        return None
    line = f"{site}: {body}" if site else body[0].upper() + body[1:]
    if adequacy == "limited":
        line += "; ograničeno adekvatan uzorak"
    return line, "iz mesta uzorka, nalaza, tipa i gradusa"


suggest_dx.wants_protocol = True

SUGGESTERS = {"ovary_bx_dx": suggest_dx}
