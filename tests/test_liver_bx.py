"""„Jetra – iglena biopsija” (v0.145.0): the liver needle biopsy template from the item list sent for Bojan's check
(rads/jetra-biopsija-stavke.md): the common sample part with adequacy, the focal lesion (tumour type and grade,
metastasis with the likely origin, benign lesions, IHC), the non-tumour liver (activity and fibrosis with the scoring
system named, steatosis, iron) and the one-line conclusion that goes back to the LI-RADS window. No MKB-10 code, no
risk figure, no CAP text."""
import json
from pathlib import Path

import pytest

from sinoptik import amendments
from sinoptik import calculators as C
from sinoptik import lirads_orders as R
from sinoptik.engine import load_all

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def p():
    return load_all(ROOT / "protocols")["nt_liver_bx"]


def test_template_loads_as_a_liver_biopsy(p):
    assert p.title == "Jetra – iglena biopsija" and p.category == "Gastrointestinalni trakt" and p.kind == "Biopsija"
    assert [s.id for s in p.sections if s.id != "gross"] == ["clinical", "specimen", "lesion", "ancillary",
                                                             "background_sec", "nontumour", "diagnosis", "micro",
                                                             "comment"]
    assert p.item("clinical_data").type == "text"                  # the order's clinical text goes here
    assert R.BIOPSY_PROTOCOL == p.id and p.id in R.ALLOWED
    raw = (ROOT / "protocols" / "nt_liver_bx.json").read_text(encoding="utf-8")
    assert "icd10" not in raw and "MKB" not in raw and "rizik maligniteta" not in raw.lower() and "ROM" not in raw
    assert "CAP" not in json.loads(raw)["source"]


def test_sections_show_by_the_kind_of_biopsy(p):
    lesion = next(s for s in p.sections if s.id == "lesion")
    nt = next(s for s in p.sections if s.id == "nontumour")
    bg = next(s for s in p.sections if s.id == "background_sec")
    a = {"bx_type": "targeted"}
    assert p.is_visible(lesion, a) and not p.is_visible(nt, a) and p.is_visible(bg, a)
    assert p.is_visible(nt, dict(a, background="full"))             # the background liver described in part II
    a = {"bx_type": "nontargeted"}
    assert not p.is_visible(lesion, a) and p.is_visible(nt, a) and not p.is_visible(bg, a)
    a = {"bx_type": "both"}
    assert p.is_visible(lesion, a) and p.is_visible(nt, a)
    assert {it.id for it in p.items() if it.required} >= {"bx_type", "adequacy", "lesion_present", "finding",
                                                         "mal_type", "ihc", "score_system", "diagnosis_line"}


def test_what_shows_when(p):
    a = {"bx_type": "targeted", "lesion_present": "yes", "finding": "malignant", "mal_type": "hcc"}
    assert p.is_visible(p.item("hcc_grade"), a) and p.is_visible(p.item("hcc_subtype"), a)
    assert not p.is_visible(p.item("icc_grade"), a) and not p.is_visible(p.item("met_origin"), a)
    a["mal_type"] = "chcc"
    assert p.is_visible(p.item("hcc_grade"), a) and p.is_visible(p.item("icc_grade"), a)
    a["mal_type"] = "nen"
    assert p.is_visible(p.item("nen_grade"), a) and p.is_visible(p.item("ki67"), a)
    a = {"bx_type": "targeted", "lesion_present": "yes", "finding": "benign", "ben_type": "hca"}
    assert p.is_visible(p.item("hca_subtype"), a) and not p.is_visible(p.item("mal_type"), a)
    n = {"bx_type": "nontargeted", "score_system": "metavir"}
    assert p.is_visible(p.item("grade_metavir"), n) and p.is_visible(p.item("stage_metavir"), n)
    assert not p.is_visible(p.item("stage_ishak"), n) and not p.is_visible(p.item("nas"), n)
    n["score_system"] = "nash_crn"
    assert p.is_visible(p.item("stage_nash"), n) and p.is_visible(p.item("nas"), n)
    assert p.is_visible(p.item("ballooning"), n) and p.is_visible(p.item("lobular_inflammation"), n)
    assert [o.id for o in p.item("stage_nash").options] == ["0", "1a", "1b", "1c", "2", "3", "4"]
    assert [o.label for o in p.item("steatosis_grade").options] == ["< 5 % (0)", "5–33 % (1)", "34–66 % (2)",
                                                                    "> 66 % (3)"]
    assert len(p.item("iron_grade").options) == 5
    assert p.is_visible(p.item("adequacy_reason"), {"adequacy": "limited"})
    assert not p.is_visible(p.item("adequacy_reason"), {"adequacy": "adequate"})


def test_adequacy_and_nas_are_suggested(p):
    ad = C.SUGGESTERS["liver_bx_adequacy"]
    # RCPath G064 p.8: the TOTAL core length (> 20 / 10-20 / < 10 mm); rules audit 11 Dec 2026
    assert ad({"length_total": "22"})[0] == "adequate" and ad({"length_max": "22"})[0] == "adequate"
    assert ad({"length_total": "15"})[0] == "limited" and ad({"length_total": "8"})[0] == "inadequate"
    assert ad({"length_max": "15"}) is None                   # the total is unknown and may be longer
    why = ad({"length_total": "25", "portal_tracts": "7", "bx_type": "nontargeted"})[1]
    assert "potcenjene" in why and ad({}) is None
    nas = C.SUGGESTERS["liver_bx_nas"]
    assert nas({"steatosis_grade": "s2", "lobular_inflammation": "1", "ballooning": "2"})[0] == "5"
    assert nas({"steatosis_grade": "s2"}) is None
    sug = p.suggestions({"bx_type": "nontargeted", "score_system": "nash_crn", "steatosis_grade": "s1",
                         "lobular_inflammation": "2", "ballooning": "1", "length_total": "18"})
    assert sug["nas"][0] == "4" and sug["adequacy"][0] == "limited"


def test_the_conclusion_is_suggested_and_goes_back(p):
    fn = C.SUGGESTERS["liver_bx_dx"]
    a = {"bx_type": "targeted", "segment": ["VII"], "adequacy": "adequate", "lesion_present": "yes",
         "finding": "malignant", "mal_type": "hcc", "hcc_grade": "moderate", "background": "short",
         "background_short": ["cirrhosis"]}
    line = fn(a, p)[0]
    assert line == "Jetra, segment VII, iglena biopsija: hepatocelularni karcinom, srednje diferentovan; " \
                   "pozadinska jetra: ciroza"
    assert fn({"bx_type": "targeted", "lesion_present": "yes", "finding": "malignant", "mal_type": "met",
               "met_origin": "colorectal"}, p)[0] == \
        "Jetra, iglena biopsija: metastaza (verovatno poreklo: debelo crevo / rektum)"
    assert fn({"bx_type": "targeted", "lesion_present": "yes", "finding": "benign", "ben_type": "fnh",
               "adequacy": "limited"}, p)[0] == \
        "Jetra, iglena biopsija: fokalna nodularna hiperplazija; ograničeno adekvatan uzorak"
    nt = {"bx_type": "nontargeted", "etiology": ["hcv"], "score_system": "metavir", "grade_metavir": "A2",
          "stage_metavir": "F3", "steatosis_grade": "s1"}
    assert fn(nt, p)[0] == "Jetra, iglena biopsija: hronični hepatitis C; aktivnost A2, fibroza F3 (METAVIR); " \
                           "steatoza 5–33 % (1)"
    assert fn({"adequacy": "inadequate"}, p)[0] == "Iglena biopsija jetre: neadekvatan uzorak za dijagnozu"
    assert fn({}, p) is None
    a["diagnosis_line"] = line
    assert amendments.diagnosis_lines(p, a) == [f"Zaključak: {line}"]
    assert "%" not in line


def test_a_case_from_the_lirads_order_starts_filled(p):
    order = {"id": None, "year": 2026, "seq": 107, "obs": "Opservacija 2 – segment VII, 24 mm, LR-5",
             "segments": ["VII"], "answers": {"o_clinical": "LR-5; ciroza", "o_target": R.TARGETS[1],
                                              "o_guidance": "Ultrazvuk", "o_procedure": R.PROCEDURES[0],
                                              "o_cores": "2", "o_bg_cores": "1"}}
    st = R.start(None, order)
    a = st["answers"]
    assert st["protocol"] == "nt_liver_bx"
    assert a["clinical_data"] == "Uputnica IMG-0107/26: LR-5; ciroza"
    assert a["lirads_ref"] == "IMG-0107/26 · Opservacija 2 – segment VII, 24 mm, LR-5"
    assert a["bx_type"] == "both" and a["procedure"] == "perc_us" and a["segment"] == ["VII"]
    assert a["cores_lesion"] == "2" and a["cores_bg"] == "1"
    for k, v in a.items():                                           # every value is one the template knows
        it = p.item(k)
        if it.type == "choice":
            assert it.option(v) is not None, k
        elif it.type == "multi":
            assert all(it.option(x) is not None for x in v), k
