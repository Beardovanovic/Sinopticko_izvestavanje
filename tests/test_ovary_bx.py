"""„Jajnik – biopsija” (v0.143.0): the ovarian / adnexal biopsy template from the item list checked by Bojan
(rads/jajnik-biopsija-stavke.md): WHO 2020 groups, grade only where it exists, adequacy, IHC, the one-line diagnosis
that goes back to the O-RADS window. No MKB-10 code, no risk, no CAP text."""
import json
from pathlib import Path

import pytest

from sinoptik import amendments
from sinoptik import calculators as C
from sinoptik import orads_orders as R
from sinoptik.engine import load_all

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def p():
    return load_all(ROOT / "protocols")["nt_ovary_bx"]


def test_template_loads_as_a_gynaecological_biopsy(p):
    assert p.title == "Jajnik – biopsija" and p.category == "Ginekologija" and p.kind == "Biopsija"
    assert [s.id for s in p.sections if s.id != "gross"] == ["clinical", "specimen", "adequacy_sec", "finding", "ancillary", "diagnosis",
                                          "micro", "comment"]
    assert p.item("clinical_data").type == "text"                  # the order's clinical text goes here
    assert R.BIOPSY_PROTOCOL == p.id and p.id in R.BIOPSY_ALLOWED
    raw = (ROOT / "protocols" / "nt_ovary_bx.json").read_text(encoding="utf-8")
    assert "icd10" not in raw and "MKB" not in raw and "rizik maligniteta" not in raw.lower() and "ROM" not in raw
    assert "CAP" not in json.loads(raw)["source"]


def test_required_items_and_what_shows_when(p):
    assert {it.id for it in p.items() if it.required} >= {"procedure", "site", "cores", "adequacy", "tumor", "ihc",
                                                         "diagnosis_line"}
    a = {"tumor": "absent"}
    assert p.is_visible(p.item("no_tumor_text"), a) and not p.is_visible(p.item("tumor_group"), a)
    a = {"tumor": "present", "tumor_group": "serous", "type_serous": "hgsc"}
    assert p.is_visible(p.item("type_serous"), a) and not p.is_visible(p.item("type_mucinous"), a)
    for g in ("grade_endometrioid", "grade_teratoma", "grade_sl"):            # serous: the grade is part of the type
        assert not p.is_visible(p.item(g), a)
    assert p.is_visible(p.item("grade_endometrioid"), {"tumor": "present", "tumor_group": "endometrioid",
                                                       "type_endometrioid": "carcinoma"})
    assert p.is_visible(p.item("grade_teratoma"), {"tumor": "present", "tumor_group": "germ",
                                                   "type_germ": "immature_teratoma"})
    assert not p.is_visible(p.item("grade_endometrioid"), {"tumor": "present", "tumor_group": "mucinous",
                                                           "type_mucinous": "carcinoma"})     # mucinous: no grade
    assert p.is_visible(p.item("adequacy_reason"), {"adequacy": "inadequate"})
    assert not p.is_visible(p.item("adequacy_reason"), {"adequacy": "adequate"})
    assert p.item("tumor_cells").unit == "%"
    nos = p.item("type_other_ca").option("nos")
    assert nos.label == "Karcinom, tip se ne može odrediti u biopsiji"


def test_the_diagnosis_line_is_suggested_and_goes_back(p):
    fn = C.SUGGESTERS["ovary_bx_dx"]
    a = {"site": "left_ovary", "adequacy": "adequate", "tumor": "present", "behaviour": "malignant",
         "tumor_group": "endometrioid", "type_endometrioid": "carcinoma", "grade_endometrioid": "g2"}
    assert fn(a, p)[0] == "Levi jajnik: Endometrioidni karcinom, gradus 2"
    assert fn({"site": "other", "site:other": "Douglasov prostor", "adequacy": "limited", "tumor": "absent",
               "no_tumor_text": "fibrozno tkivo"}, p)[0] == \
        "Douglasov prostor: bez tumora u uzorku (fibrozno tkivo); ograničeno adekvatan uzorak"
    assert fn({"site": "right_ovary", "tumor": "present", "tumor_group": "metastasis",
               "type_metastasis": "debelo crevo"}, p)[0] == "Desni jajnik: metastaza (verovatno primarno sedište: debelo crevo)"
    assert fn({"site": "right_ovary", "tumor": "present", "behaviour": "borderline"}, p)[0] == "Desni jajnik: granični tumor"
    assert fn({"adequacy": "inadequate"}, p)[0] == "Neadekvatan uzorak za dijagnozu"
    assert fn({}, p) is None
    a["diagnosis_line"] = fn(a, p)[0]
    assert amendments.diagnosis_lines(p, a) == ["Dijagnoza: Levi jajnik: Endometrioidni karcinom, gradus 2"]
    text = p.render_text(a)
    assert "Gradus (FIGO): Gradus 2" in text and "DIJAGNOZA" in text
