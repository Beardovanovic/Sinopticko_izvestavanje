"""Serous fluid cytology (cy_serous) -> fluid field of the CAP gynaecological protocols (sinoptik/cyto_link.py)."""
import os
from pathlib import Path

import pytest

from sinoptik import cyto_link
from sinoptik.engine import load_all

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def _case(number, category, site="peritoneal", status="final", sub=None, protocol_id="cy_serous"):
    a = {"specimen_site": site, "category": category}
    if sub:
        a["sub_aus"] = sub
    return {"id": 1, "case_number": number, "protocol_id": protocol_id, "status": status,
            "finalized_at": "2026-12-01T10:00:00", "created_at": "2026-11-30T09:00:00", "answers": a}


def test_targets_get_the_suggester(protocols):
    for pid, item_id in cyto_link.TARGETS.items():
        it = protocols[pid].item(item_id)
        assert it.suggest == "serous_fluid"
        options = {o.id for o in it.options}
        assert {v for v in cyto_link.MAP[pid].values() if v} <= options, pid


def test_mapping_every_result(protocols):
    p = protocols["ovary_ft_perit"]
    item = cyto_link.TARGETS["ovary_ft_perit"]
    for cat, sub, want in (("nd", None, "cannot_be_determined"), ("nfm", None, "negative_for_malignant_cells"),
                           ("aus", "low_grade_serous", "atypical_neoplastic_cells_pres"), ("aus", None, "atypical_other"),
                           ("sfm", None, "suspicious"), ("mal", None, "malignant_cells_present")):
        rec = cyto_link.record(_case("1234/26", cat, sub=sub))
        got, why = p.suggestions({cyto_link.FLUID_KEY: rec})[item]
        assert got == want, cat
        assert "1234/26" in why
    rec = cyto_link.record(_case("1234/26", "mal", status="draft"))
    assert p.suggestions({cyto_link.FLUID_KEY: rec})[item][0] == "results_pending"


def test_endometrium_has_no_answer_for_non_diagnostic(protocols):
    p = protocols["uterus"]
    item = cyto_link.TARGETS["uterus"]
    assert item not in p.suggestions({cyto_link.FLUID_KEY: cyto_link.record(_case("1/26", "nd"))})
    assert p.suggestions({cyto_link.FLUID_KEY: cyto_link.record(_case("1/26", "sfm"))})[item][0] == \
        "suspicious_for_malignancy"
    s = protocols["uterus_sarc"]
    assert s.suggestions({cyto_link.FLUID_KEY: cyto_link.record(_case("1/26", "nfm"))})[
        cyto_link.TARGETS["uterus_sarc"]][0] == "malignant_cells_not_identified"


def test_malignant_fluid_chains_into_pt1c3(protocols):
    p = protocols["ovary_ft_perit"]
    a = {"tumor_site": "right_ovary", cyto_link.FLUID_KEY: cyto_link.record(_case("9/26", "mal"))}
    item = cyto_link.TARGETS["ovary_ft_perit"]
    a[item] = p.suggestions(a)[item][0]               # the pathologist accepts the suggestion
    assert p.suggestions(a).get("pt_category", ("", ""))[0].startswith("pt1c3") or \
        "pT1c3" in str(p.suggestions(a).get("pt_category"))


def test_only_peritoneal_serous_cases_count():
    pleural = _case("5/26", "mal", site="pleural_left")
    thyroid = _case("6/26", "vi", protocol_id="cy_thyroid")
    wash = _case("7/26", "nfm", site="pelvic_washing")
    assert cyto_link.peritoneal_case([pleural, thyroid, wash])["case_number"] == "7/26"
    assert cyto_link.peritoneal_case([pleural, thyroid]) is None


def test_form_button_only_stores_the_result(protocols):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from sinoptik.ui.form import ProtocolForm
    QApplication.instance() or QApplication([])
    p = protocols["ovary_ft_perit"]
    answers = {}
    form = ProtocolForm(p, answers)
    item = cyto_link.TARGETS["ovary_ft_perit"]
    form.case_lookup = lambda: []
    assert not form.take_cytology() and cyto_link.FLUID_KEY not in answers
    form.case_lookup = lambda: [_case("1234/26", "sfm")]
    assert form.take_cytology()
    assert answers[cyto_link.FLUID_KEY]["case"] == "1234/26"
    assert item not in answers                         # a suggestion only, never a silent fill
    assert not form.widgets[item].sugg.isHidden()
    form.widgets[item]._apply_suggestion()             # the pathologist presses „Primeni”
    assert answers[item] == "suspicious"
    form.deleteLater()
    assert not hasattr(ProtocolForm(protocols["cy_thyroid"], {}), "cyto_button")
