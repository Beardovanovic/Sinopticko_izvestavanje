"""ICD-O-3 topography / morphology and ICD-10 codes suggested from the answers (v0.22).

Data: sinoptik/data/icdo.json, built by tools/icdo/build_icdo.py from ICD-O-3.2 (IACR/WHO) and ICD-O-3 topography,
with NAACCR/SEER additions. Codes are suggestions – the pathologist confirms or corrects them like any other
calculated value.

ICD-10 from ICD-O-3 (behaviour /3 and /2 only, solid tumours):
  /3  -> the topography code, except melanoma of skin (C43), mesothelioma (C45), Kaposi sarcoma (C46);
  /2  -> D00–D09 by site (melanoma in situ D03, skin D04, breast D05 lobular/ductal, cervix D06 …).
  /0, /1 and haematolymphoid neoplasms: no automatic ICD-10 (code it by hand).
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

SECTION_ID = "icd_codes"
ITEMS = ("icdo_topography", "icdo_morphology", "icd10")
_DATA = Path(__file__).parent / "data" / "icdo.json"
TOPO_RE = re.compile(r"^C\d\d\.\d$")
MORPH_RE = re.compile(r"^\d{4}/[0-36]$")
ICD10_RE = re.compile(r"^[CD]\d\d(\.\d{1,2})?$")
SKIP = ("_bmk", "biomarker", "autopsy", "heme_")


@lru_cache(maxsize=1)
def data() -> dict:
    return json.loads(_DATA.read_text(encoding="utf-8"))


def applies(protocol) -> bool:
    if any(s in protocol.id for s in SKIP):
        return False
    d = data()
    return protocol.id in d["topography_default"] or any(k.startswith(protocol.id + ":") for k in d["morphology"])


def _selected(answers: dict, item_id: str) -> list[str]:
    v = answers.get(item_id)
    return [x for x in (v if isinstance(v, list) else [v]) if isinstance(x, str)]


def topography(protocol, answers: dict) -> tuple[str, str] | None:
    d = data()
    codes = []
    for item_id in ("tumor_site", "tumor_location"):
        for opt in _selected(answers, item_id):
            c = d["topography_site"].get(f"{protocol.id}:{item_id}:{opt}")
            if c and c not in codes:
                codes.append(c)
    if len(codes) == 1:
        return codes[0], f"{d['topography_terms'].get(codes[0], '')} (lokalizacija tumora)"
    if len(codes) > 1:
        organ = {c[:3] for c in codes}
        if len(organ) == 1:                      # several subsites of one organ: organ NOS (.8 only for one
            c = f"{codes[0][:3]}.9"              # continuous tumour across the border – the pathologist decides)
            if c in d["topography_terms"]:
                return c, (f"{d['topography_terms'][c]} – više lokalizacija; za jedan tumor koji prelazi granicu "
                           f"podlokalizacija upišite {codes[0][:3]}.8")
        return None
    c = d["topography_default"].get(protocol.id)
    return (c, f"{d['topography_terms'].get(c, '')} (organ protokola; preciznije prema lokalizaciji)") if c else None


def morphology(protocol, answers: dict) -> tuple[str, str] | None:
    d = data()
    found = []
    for it in protocol.items():
        if not it.id.startswith("histologic_type"):
            continue
        for opt in _selected(answers, it.id):
            c = d["morphology"].get(f"{protocol.id}:{it.id}:{opt}")
            if c and c not in found:
                found.append(c)
    if len(found) == 1:
        return found[0], d["morphology_terms"].get(found[0], "")
    return None                                   # none, or several types: the pathologist decides


def _code(answers: dict, item_id: str, suggestion) -> str | None:
    v = answers.get(item_id)
    if isinstance(v, str) and v.strip():
        return v.strip().upper().lstrip("M")
    return suggestion[0] if suggestion else None


_D_INSITU = (  # (topography prefixes, ICD-10)
    (("C00", "C01", "C02", "C03", "C04", "C05", "C06", "C07", "C08", "C09", "C10", "C11", "C12", "C13", "C14"), "D00.0"),
    (("C15",), "D00.1"), (("C16",), "D00.2"), (("C18",), "D01.0"), (("C19",), "D01.1"), (("C20",), "D01.2"),
    (("C21",), "D01.3"), (("C17",), "D01.4"), (("C22", "C23", "C24"), "D01.5"), (("C25", "C26"), "D01.7"),
    (("C32",), "D02.0"), (("C33",), "D02.1"), (("C34",), "D02.2"), (("C30", "C31"), "D02.3"),
    (("C53",), "D06.9"), (("C54",), "D07.0"), (("C51",), "D07.1"), (("C52",), "D07.2"), (("C60",), "D07.4"),
    (("C61",), "D07.5"), (("C67",), "D09.0"), (("C64", "C65", "C66", "C68"), "D09.1"), (("C69",), "D09.2"),
    (("C73", "C74", "C75"), "D09.3"),
)
_SKIN_SUB = {"C44.0": ".0", "C44.1": ".1", "C44.2": ".2", "C44.3": ".3", "C44.4": ".4", "C44.5": ".5",
             "C44.6": ".6", "C44.7": ".7", "C44.8": ".8", "C44.9": ".9"}


def icd10(topo: str | None, morph: str | None) -> tuple[str, str] | None:
    if not topo or not morph or not TOPO_RE.match(topo) or not MORPH_RE.match(morph):
        return None
    hist, beh = int(morph[:4]), morph[-1]
    if hist >= 9590:                               # lymphoma / leukaemia / myeloma: code by hand
        return None
    melanoma = 8720 <= hist <= 8790
    if beh == "3":
        if melanoma and topo.startswith("C44"):
            return "C43" + _SKIN_SUB.get(topo, ".9"), "melanom kože"
        if 9050 <= hist <= 9055:
            sub = {"C38.4": "C45.0", "C48.1": "C45.1", "C48.2": "C45.1", "C38.0": "C45.2"}.get(topo, "C45.7")
            return sub, "mezoteliom"
        if hist == 9140:
            return "C46.9", "Kapošijev sarkom"
        if topo == "C80.9":
            return "C80.9", "nepoznato primarno mesto"
        return topo, "maligni tumor – šifra lokalizacije"
    if beh == "2":
        if melanoma:
            return "D03" + _SKIN_SUB.get(topo, ".9"), "melanom in situ"
        if topo.startswith("C44"):
            return "D04" + _SKIN_SUB.get(topo, ".9"), "karcinom in situ kože"
        if topo.startswith("C50"):
            return ("D05.0", "lobularni karcinom in situ") if hist in (8520, 8519) else \
                   ("D05.1", "intraduktalni karcinom in situ") if 8500 <= hist <= 8509 else ("D05.9", "karcinom in situ dojke")
        for prefixes, code in _D_INSITU:
            if topo.startswith(prefixes):
                return code, "karcinom in situ"
        return "D09.9", "karcinom in situ, ostale lokalizacije"
    return None


def suggest_topography(answers, protocol):
    return topography(protocol, answers)


def suggest_morphology(answers, protocol):
    return morphology(protocol, answers)


def suggest_icd10(answers, protocol):
    return icd10(_code(answers, "icdo_topography", topography(protocol, answers)),
                 _code(answers, "icdo_morphology", morphology(protocol, answers)))


for _f in (suggest_topography, suggest_morphology, suggest_icd10):
    _f.wants_protocol = True


def check_code(item_id: str, value) -> str | None:
    """Warning for a code typed by hand that does not look like / is not an ICD-O-3 code."""
    if not isinstance(value, str) or not value.strip():
        return None
    v = value.strip().upper().lstrip("M")
    d = data()
    if item_id == "icdo_topography":
        if not TOPO_RE.match(v):
            return "Topografija se piše kao C00.0 – C80.9."
        if v not in d["topography_terms"]:
            return f"{v} nije šifra ICD-O-3 topografije."
    elif item_id == "icdo_morphology":
        if not MORPH_RE.match(v):
            return "Morfologija se piše kao 8140/3 (šifra/ponašanje)."
        if v not in d["morphology_terms"]:
            return f"{v} nije u ICD-O-3.2 tabeli – proverite šifru."
    elif item_id == "icd10" and not ICD10_RE.match(v):
        return "MKB-10 šifra se piše kao C18.7 ili D05.1."
    return None


def _checker(item_id):
    def f(answers):
        msg = check_code(item_id, answers.get(item_id))
        return (msg, None) if msg else None
    return f


CHECKS = {i: _checker(i) for i in ITEMS}
SUGGESTERS = {"icdo_topography": suggest_topography, "icdo_morphology": suggest_morphology, "icd10": suggest_icd10}


def apply(protocol, Item, Section) -> None:
    """Adds the 'Šifre' section at the end of every protocol for which codes can be suggested."""
    if not applies(protocol) or any(s.id == SECTION_ID for s in protocol.sections):
        return
    items = [
        Item(id="icdo_topography", label="Topografija (ICD-O-3)", type="text", suggest="icdo_topography",
             check="icdo_topography", hint="npr. C18.7"),
        Item(id="icdo_morphology", label="Morfologija (ICD-O-3)", type="text", suggest="icdo_morphology",
             check="icdo_morphology", hint="npr. 8140/3"),
        Item(id="icd10", label="MKB-10", type="text", suggest="icd10", check="icd10", hint="npr. C18.7"),
    ]
    protocol.sections.append(Section(id=SECTION_ID, title="Šifre (ICD-O-3 / MKB-10)", items=items))
