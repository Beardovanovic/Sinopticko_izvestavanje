"""Non-tumour templates with MKB-10 / SNOMED CT suggestions (v0.36)."""
from pathlib import Path

import pytest

from sinoptik import nt_codes
from sinoptik.engine import load_all

ROOT = Path(__file__).resolve().parents[1]
NT = ("nt_stomach_bx", "nt_colon_bx", "nt_gallbladder", "nt_appendix", "nt_cervix_bx", "nt_endometrium",
      "nt_skin", "nt_prostate_bx", "nt_lymph_node")


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def test_templates_load(protocols):
    for pid in NT:
        p = protocols[pid]
        assert p.category == nt_codes.CATEGORY
        assert p.sections[-1].id == nt_codes.SECTION_ID
        assert not any(s.id == "icd_codes" for s in p.sections)     # no ICD-O section on non-tumour templates
        assert p.render_text({}).startswith("PATOHISTOLOŠKI NALAZ")


def test_all_codes_well_formed(protocols):
    for pid in NT:
        p = protocols[pid]
        for it in p.items():
            for o in it.options:
                if o.icd10:
                    assert nt_codes.ICD10_RE.match(o.icd10), (pid, it.id, o.id, o.icd10)
                if o.snomed:
                    assert o.snomed[-3:-1] == "00", (pid, o.id, o.snomed)   # International Edition only
                    assert nt_codes.verhoeff_ok(o.snomed), (pid, o.id, o.snomed)
        for rule in p.code_rules:
            for code in list(rule.get("icd10", {}).values()):
                assert nt_codes.ICD10_RE.match(code), (pid, code)


def test_stomach_codes(protocols):
    p = protocols["nt_stomach_bx"]
    s = p.suggestions({"site": ["antrum"], "diagnosis": ["chronic_active"], "hp": "present", "dysplasia": "none"})
    assert s["icd10"][0] == "K29.5, B98.0"


def test_colon_site_rules(protocols):
    p = protocols["nt_colon_bx"]
    assert p.suggestions({"site": "rectum", "polyp_type": "hyperplastic"})["icd10"][0] == "K62.1"
    assert p.suggestions({"site": "sigmoid", "polyp_type": "hyperplastic"})["icd10"][0] == "K63.5"
    assert p.suggestions({"site": "caecum", "polyp_type": "tubular"})["icd10"][0] == "D12.0"
    assert p.suggestions({"site": "ileum", "polyp_type": "none", "diagnosis": ["crohn"]})["icd10"][0] == "K50.0"


def test_gallbladder_stones(protocols):
    p = protocols["nt_gallbladder"]
    a = {"diagnosis": ["chronic", "cholesterolosis"], "dysplasia": "none"}
    assert p.suggestions({**a, "stones": "absent"})["icd10"][0] == "K81.1, K82.4"
    assert p.suggestions({**a, "stones": "present"})["icd10"][0] == "K80.1, K82.4"


def test_skin_site_and_no_code(protocols):
    p = protocols["nt_skin"]
    assert p.suggestions({"site": "trunk", "diagnosis": ["nevus"]})["icd10"][0] == "D22.5"
    assert "icd10" not in p.suggestions({"site": "trunk", "diagnosis": ["other"]})


def test_code_checks():
    assert nt_codes.check_codes("icd10", "K29.5, B98.0") is None
    assert nt_codes.check_codes("icd10", "K295") is not None
    assert nt_codes.check_codes("snomed", "8493009") is None
    assert nt_codes.check_codes("snomed", "8493008") is not None   # wrong check digit


def test_hidden_answers_give_no_code(protocols):
    p = protocols["nt_gallbladder"]
    # cystic duct node answer is irrelevant; a hidden follow-up (stones_desc) never adds codes
    s = p.suggestions({"diagnosis": ["normal"], "stones": "absent", "dysplasia": "none"})
    assert "icd10" not in s
