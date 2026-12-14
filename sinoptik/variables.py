"""Variable dictionary: maps every protocol question to one canonical variable, so that the same
(or a very similar) question is the same column in every protocol, wherever it sits in the form.

Rules, in order:
1. pT / pN / pM questions are found by their option codes, whatever their id.
2. Known synonyms are merged (CANONICAL below), e.g. lymphovascular_invasion = lvi.
3. Otherwise the variable is the question id without a numeric suffix (tumor_size_2 -> tumor_size),
   with wording synonyms removed ("total_number_of_" -> "number_of_").
4. Generic follow-up ids (specify_in_millimeters, other, exact_distance ...) mean different things in
   different places, so they are named after the question they follow (closest_margin__specify_in_mm).

The dictionary is data: OVERRIDES_FILE (JSON, {"protocol_id:item_id": "variable"}) in the user's data
folder can re-map any question without a program update, and export_csv() writes the whole mapping
for review by a pathologist.
"""
from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .engine import CHOICE, HEADER, MULTI, NUMBER, TEXT, Item, Protocol, excluded_items

OVERRIDES_FILE = "variable_overrides.json"

CANONICAL = {
    # lymphovascular / perineural invasion
    "lymphatic_and_or_vascular_invasion": "lvi", "lymphovascular_invasion": "lvi", "lvi": "lvi",
    "lymphatic_and_vascular_invasion": "lvi",
    "perineural_invasion": "pni", "pni": "pni",
    # grade
    "histologic_grade": "grade", "grade": "grade", "overall_grade": "grade",
    # tumour
    "histologic_type": "histologic_type", "tumor_size": "tumor_size", "tumor_site": "tumor_site",
    "tumor_focality": "tumor_focality", "procedure": "procedure", "specimen_laterality": "laterality",
    "tumor_laterality": "laterality", "laterality": "laterality",
    "tumor_extent": "tumor_extent", "treatment_effect": "treatment_effect",
    "tumor_deposits": "tumor_deposits",
    # lymph nodes
    "number_of_lymph_nodes_examined": "ln_examined", "ln_examined": "ln_examined", "ln_total": "ln_examined",
    "number_of_lymph_nodes_with_tumor": "ln_positive", "ln_positive": "ln_positive",
    "number_of_nodes_with_tumor": "ln_positive",
    "regional_lymph_node_status": "ln_status", "ln_status": "ln_status",
    # margins
    "margin_status_for_invasive_carcinoma": "margin_invasive", "margin_invasive": "margin_invasive",
    # biomarkers
    "ki67": "ki67", "ki_67_proliferative_index": "ki67",
    "mlh1": "mlh1", "mlh1_result": "mlh1", "pms2": "pms2", "pms2_result": "pms2",
    "msh2": "msh2", "msh2_result": "msh2", "msh6": "msh6", "msh6_result": "msh6",
    "her2_ihc": "her2_ihc", "her2_by_immunohistochemistry_status": "her2_ihc",
    "her2_ish": "her2_ish", "estrogen_receptor_status": "er_status", "progesterone_receptor_status": "pr_status",
}

# Questions whose id says something else than what they hold (CAP conversion kept the ids, saved cases use
# them): "protocol_id:item_id" -> variable. User overrides (OVERRIDES_FILE) still win.
ITEM_VARIABLES = {
    # Wilms: "tumor_extent" holds the post-therapy histologic classification (COG/SIOP), "chemotherapy" the SIOP stage
    "kidney_wilms:tumor_extent": "post_therapy_classification",
    "kidney_wilms:chemotherapy": "siop_stage",
    # hepatoblastoma: the histologic type and treatment effect answers sit under header items of those names
    "liver_hepatoblastoma:ancillary_studies_may_be_performed_to_cl": "histologic_type",
    "liver_hepatoblastoma:ancillary_studies_may_be_performed_to_cl_2": "post_treatment_histologic_type",
    "liver_hepatoblastoma:to_include_necrosis_fibrosis_and_other_t": "treatment_effect",
    "liver_hepatoblastoma_bx:ancillary_studies_may_be_performed_to_cl": "histologic_type",
    # Ewing: the treatment effect answer sits under a header named treatment_effect
    "pnet_ewing:treatment_effect_includes_necrosis_fibro": "treatment_effect",
}

GENERIC = re.compile(r"^(specify.*|exact.*|other|other_specify|cannot_be_determined|distance.*|"
                     r"greater_than.*|less_than.*|number|percentage|comment)$")

GROUPS = [("Stadijum (pTNM)", r"^(pt|pn|pm|figo|stage|t_suffix|modified_classification|modifier)"),
          ("Limfni čvorovi", r"(^ln_|lymph_node|nodal|node|_ene|extranodal)"),
          ("Margine", r"margin"),
          ("Biomarkeri", r"(ki67|her2|estrogen|progesterone|^er_|^pr_|mlh1|msh|pms2|mmr|pd_l1|biomarker|braf|kras|egfr|alk|ros1)"),
          ("Tumor", r"(tumor|histolog|grade|lvi|pni|invasion|extent|size|focality|site|necrosis|mitot|budding|treatment)"),
          ("Uzorak", r"(procedure|specimen|laterality)")]

_SYNONYMS = [("total_number_of_", "number_of_"), ("lymphatic_and_or_vascular", "lymphovascular"),
             ("_in_centimeters", "_cm"), ("_in_millimeters", "_mm"),
             ("specify_cm", "specify_length"), ("specify_mm", "specify_length")]   # lengths are stored in mm


@dataclass
class Variable:
    name: str
    label: str                       # Serbian label of the first question mapped to it
    label_en: str = ""
    vtype: str = "category"          # category | number | text
    unit: str | None = None          # mm, g, %, ... (lengths always in mm)
    group: str = "Ostalo"
    sources: list[str] = field(default_factory=list)   # "protocol_id:item_id"


def base_id(item_id: str) -> str:
    b = re.sub(r"_\d+$", "", item_id)
    for a, z in _SYNONYMS:
        b = b.replace(a, z)
    return b


def _codes(it: Item) -> set[str]:
    return {(o.code or "")[:2] for o in it.options if o.code}


def variable_for(p: Protocol, it: Item, previous: str | None, overrides: dict | None = None) -> str:
    key = f"{p.id}:{it.id}"
    if overrides and key in overrides:
        return overrides[key]
    if key in ITEM_VARIABLES:
        return ITEM_VARIABLES[key]
    codes = _codes(it)
    for prefix, name in (("pT", "pt"), ("pN", "pn"), ("pM", "pm")):
        if codes and codes <= {prefix, ""} | ({"yp", "rp"} if prefix == "pT" else set()) and prefix in codes:
            return name
    b = base_id(it.id)
    if b in CANONICAL:
        return CANONICAL[b]
    if GENERIC.match(b) and previous:
        return f"{previous}__{b}"
    return b


def group_of(name: str) -> str:
    for g, rx in GROUPS:
        if re.search(rx, name):
            return g
    return "Ostalo"


def _length_unit(it: Item, opt_id: str | None = None, opt_unit: str | None = None) -> str | None:
    if opt_unit:
        return opt_unit
    if opt_id is None and it.unit:      # v0.57: the template's unit counts (ids still say "centimet" where CAP had cm)
        return it.unit
    s = f"{opt_id or ''} {it.id} {it.label_en or ''} {it.unit or ''}".lower()
    if "millimet" in s or re.search(r"\(mm\)|\bmm\b", s):
        return "mm"
    if "centimet" in s or re.search(r"\(cm\)|\bcm\b", s):
        return "cm"
    return it.unit


def to_base_unit(value: float, unit: str | None) -> tuple[float, str | None]:
    """Lengths are stored in mm, everything else as entered."""
    if unit == "cm":
        return value * 10, "mm"
    return value, unit


def build(protocols: dict[str, Protocol], overrides: dict | None = None
          ) -> tuple[dict[str, Variable], dict[tuple[str, str], str]]:
    """Returns (variables by name, {(protocol_id, item_id): variable})."""
    variables: dict[str, Variable] = {}
    mapping: dict[tuple[str, str], str] = {}
    for p in protocols.values():
        for sec in p.sections:
            previous = None
            for it in sec.items:
                if it.type == HEADER:
                    continue
                name = variable_for(p, it, previous, overrides)
                mapping[(p.id, it.id)] = name
                if not GENERIC.match(base_id(it.id)):
                    previous = name
                v = variables.get(name)
                if v is None:
                    numeric = it.type == NUMBER or any(o.input in ("number", "integer") for o in it.options)
                    vtype = "number" if numeric and it.type != MULTI else "text" if it.type == TEXT else "category"
                    unit = None
                    if numeric:
                        num_opt = next((o for o in it.options if o.input in ("number", "integer")), None)
                        unit = _length_unit(it, num_opt.id if num_opt else None, num_opt.unit if num_opt else None)
                        unit = "mm" if unit == "cm" else unit
                    v = variables[name] = Variable(name, it.label, it.label_en or "", vtype, unit, group_of(name))
                v.sources.append(f"{p.id}:{it.id}")
    return variables, mapping


def extract(p: Protocol, answers: dict, mapping: dict[tuple[str, str], str]) -> list[dict]:
    """One row per answered, visible, reported question (one per selected option for multi-select):
    variable, item_id, rep, code (option id or code), text (as printed), num (normalized), unit."""
    rows = []
    excluded = excluded_items(answers)
    for _sec, it in p.visible_items(answers):
        if it.type == HEADER or it.id in excluded:
            continue
        val = answers.get(it.id)
        if val in (None, "", []):
            continue
        var = mapping.get((p.id, it.id), base_id(it.id))
        if it.type in (CHOICE, MULTI):
            for rep, opt_id in enumerate(val if isinstance(val, list) else [val]):
                opt = it.option(opt_id)
                if opt is None:
                    continue
                extra = answers.get(f"{it.id}:{opt_id}")
                num = unit = None
                text = opt.label
                if opt.input in ("number", "integer") and extra not in (None, ""):
                    try:
                        num, unit = to_base_unit(float(str(extra).replace(",", ".")),
                                                 _length_unit(it, opt.id, opt.unit))
                    except ValueError:
                        pass
                    text = f"{opt.label}: {extra}"
                elif opt.input and extra not in (None, ""):
                    text = f"{opt.label}: {extra}"
                rows.append(dict(variable=var, item_id=it.id, rep=rep, code=opt.code or opt.id,
                                 text=text, num=num, unit=unit))
        elif it.type == NUMBER:
            try:
                num, unit = to_base_unit(float(str(val).replace(",", ".")), _length_unit(it))
            except ValueError:
                num, unit = None, it.unit
            rows.append(dict(variable=var, item_id=it.id, rep=0, code=None, text=str(val), num=num, unit=unit))
        else:
            rows.append(dict(variable=var, item_id=it.id, rep=0, code=None, text=str(val).strip(),
                             num=None, unit=None))
    return rows


def load_overrides(data_dir: str | Path | None) -> dict:
    if not data_dir:
        return {}
    f = Path(data_dir) / OVERRIDES_FILE
    try:
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except (OSError, ValueError):
        return {}


def export_csv(variables: dict[str, Variable], path: str | Path) -> None:
    """Review sheet: one row per variable with every question mapped to it."""
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["variable", "grupa", "tip", "jedinica", "naziv (sr)", "label (en)", "broj protokola",
                    "pitanja (protokol:pitanje)", "odluka (OK / razdvojiti / spojiti sa …)"])
        for v in sorted(variables.values(), key=lambda v: (v.group, -len({s.split(':')[0] for s in v.sources}), v.name)):
            w.writerow([v.name, v.group, v.vtype, v.unit or "", v.label, v.label_en,
                        len({s.split(":")[0] for s in v.sources}), " | ".join(v.sources), ""])
