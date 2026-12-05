"""Serous fluid cytology result -> the fluid field of the CAP gynaecological protocols.

The International System for Reporting Serous Fluid Cytopathology (template cy_serous) answers the same question
that three CAP protocols ask about the peritoneal fluid or washings:

    ovary_ft_perit  peritoneal_ascitic_fluid_involvement      (required; „malignant” also suggests pT1c3)
    uterus          peritoneal_pelvic_washings_ascitic_fluid  (optional; does not change the stage)
    uterus_sarc     peritoneal_ascitic_fluid_involvement      (optional)

The pathologist takes the result from the patient's cytology case with „Preuzmi iz citologije” beside the field
(sinoptik/ui/form.py). The button only stores what the cytology case says under the reserved key FLUID_KEY;
the field itself gets a suggestion, which like every suggestion is applied only when the pathologist accepts it.
No Qt in this module.
"""
from __future__ import annotations

SEROUS = "cy_serous"
FLUID_KEY = "_cyto_fluid"            # {"case", "status", "date", "category", "sub"} of the cytology case taken
PERITONEAL = ("peritoneal", "peritoneal_washing", "pelvic_washing")

TARGETS = {
    "ovary_ft_perit": "peritoneal_ascitic_fluid_involvement",
    "uterus": "peritoneal_pelvic_washings_ascitic_fluid",
    "uterus_sarc": "peritoneal_ascitic_fluid_involvement",
}

# TIS result -> option id of the CAP field (None: the field has no matching answer, nothing is suggested)
MAP = {
    "ovary_ft_perit": {"nd": "cannot_be_determined", "nfm": "negative_for_malignant_cells",
                       "aus_lgs": "atypical_neoplastic_cells_pres", "aus": "atypical_other",
                       "sfm": "suspicious", "mal": "malignant_cells_present", "pending": "results_pending"},
    "uterus": {"nd": None, "nfm": "negative_for_malignant_cells", "aus_lgs": "atypical", "aus": "atypical",
               "sfm": "suspicious_for_malignancy", "mal": "malignant_cells_present", "pending": "results_pending"},
    "uterus_sarc": {"nd": "cannot_be_determined", "nfm": "malignant_cells_not_identified", "aus_lgs": "atypical",
                    "aus": "atypical", "sfm": "suspicious", "mal": "malignant_cells_present",
                    "pending": "results_pending"},
}

CATEGORY_LABEL = {"nd": "Nedijagnostički (ND)", "nfm": "Negativno na malignitet (NFM)",
                  "aus": "Atipija neodređenog značaja (AUS)", "sfm": "Suspektno na malignitet (SFM)",
                  "mal": "Maligno (MAL)"}


def is_target(protocol_id: str, item_id: str) -> bool:
    return TARGETS.get(protocol_id) == item_id


def apply(protocol) -> None:
    """Gives the fluid field of the three CAP protocols the suggestion „serous_fluid”."""
    item_id = TARGETS.get(protocol.id)
    if not item_id:
        return
    try:
        it = protocol.item(item_id)
    except KeyError:
        return
    if not it.suggest:
        it.suggest = "serous_fluid"


def peritoneal_case(cases: list[dict]) -> dict | None:
    """The newest serous fluid cytology case of the patient taken from the peritoneum (ascites or washing).
    `cases` are rows with „answers” loaded, newest first (as db.patient_cases + db.get give them)."""
    for c in cases:
        if c.get("protocol_id") != SEROUS:
            continue
        a = c.get("answers") or {}
        if a.get("specimen_site") in PERITONEAL:
            return c
    return None


def record(case: dict) -> dict:
    """What is kept under FLUID_KEY in the gynaecological case."""
    a = case.get("answers") or {}
    return {"case": case.get("case_number") or "", "status": case.get("status") or "",
            "date": (case.get("finalized_at") or case.get("created_at") or "")[:10],
            "category": a.get("category"), "sub": a.get("sub_aus")}


def result_key(rec: dict) -> str | None:
    if rec.get("status") != "final":
        return "pending"
    cat = rec.get("category")
    if cat == "aus" and rec.get("sub") == "low_grade_serous":
        return "aus_lgs"
    return cat if cat in CATEGORY_LABEL else None


def suggest_fluid(answers: dict, protocol):
    rec = answers.get(FLUID_KEY)
    if not isinstance(rec, dict) or protocol.id not in MAP:
        return None
    key = result_key(rec)
    opt = MAP[protocol.id].get(key) if key else None
    if not opt:
        return None
    if key == "pending":
        why = f"citološki nalaz {rec.get('case', '')} još nije potpisan"
    else:
        d = rec.get("date") or ""
        when = f" (potpisano {d[8:10]}.{d[5:7]}.{d[:4]}.)" if len(d) == 10 else ""
        why = f"citologija {rec.get('case', '')}{when}: {CATEGORY_LABEL[rec['category']]}"
    return opt, why


suggest_fluid.wants_protocol = True

SUGGESTERS = {"serous_fluid": suggest_fluid}
