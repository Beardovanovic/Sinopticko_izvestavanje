"""Literature check of 21 Dec 2026 (thread "Check cytology templates against literature"): cervix (Bethesda 2014,
ASCCP 2019 and its updates to 2025), anal (Bethesda 2014, Darragh 2011, IANS 2024), salivary (Milan 2nd ed. 2023),
urine (Paris 2nd ed. 2022), serous fluids (International System 2020) and the other-fluids template. The papers are
listed in smernice/citologija/INDEX.md; the findings in provera-pravila/citologija-literatura.md."""
import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import cyto  # noqa: E402
from sinoptik.engine import Protocol  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
# every item and option id of the six templates before the check (main da91fa8, v0.151.1)
OLD_IDS = {
    "cy_cervix": {
        "clinical_data": [],
        "lmp": [],
        "history": ["prior_abnormal", "hpv_pos", "iud", "hormones", "radiation", "hysterectomy", "other"],
        "procedure": ["conventional", "lbc", "other"],
        "sampled": ["ecto", "endo", "vagina"],
        "smears": [],
        "adequacy": ["satisfactory", "unsat_rejected", "unsat_examined"],
        "tz_component": ["present", "absent"],
        "quality": ["blood", "inflammation", "drying", "thick", "other"],
        "category": ["unsat", "nilm", "asc_us", "asc_h", "lsil", "hsil", "scc", "agc_nos", "agc_fn", "ais", "adenoca", "other_malignant"],
        "organisms": ["trichomonas", "candida", "bv", "actinomyces", "hsv", "cmv"],
        "reactive": ["inflammation", "lymphocytic", "radiation", "iud", "post_hyst_glandular", "atrophy", "metaplasia", "keratotic", "tubal", "pregnancy", "other"],
        "endometrial_45": ["present"],
        "hsil_invasion": ["yes", "no"],
        "agc_nos_type": ["endocervical", "endometrial", "glandular"],
        "agc_fn_type": ["endocervical", "glandular"],
        "adenoca_type": ["endocervical", "endometrial", "extrauterine", "nos"],
        "micro_description": [],
        "hpv": ["negative", "positive", "hpv16", "hpv18", "other_hr", "not_done"],
        "hpv_method": [],
        "ancillary": ["p16_ki67", "automated", "not_done"],
        "rom_note": [],
        "comment": [],
    },
    "cy_anal": {
        "clinical_data": [],
        "history": ["hiv", "transplant", "prior_hsil", "other"],
        "procedure": ["lbc", "conventional", "other"],
        "smears": [],
        "adequacy": ["satisfactory", "unsat"],
        "tz_component": ["present", "absent"],
        "category": ["unsat", "nilm", "asc_us", "asc_h", "lsil", "hsil", "scc", "other_malignant"],
        "organisms": ["candida", "hsv", "other_org"],
        "micro_description": [],
        "hpv": ["negative", "positive", "hpv16", "not_done"],
        "rom_note": [],
        "comment": [],
    },
    "cy_salivary": {
        "clinical_data": [],
        "imaging_finding": [],
        "procedure": ["fna_us", "fna_palp", "other"],
        "specimen_site": ["parotid_right", "parotid_left", "submandibular_right", "submandibular_left", "minor", "other"],
        "lesion_size": [],
        "passes": [],
        "smears": [],
        "preparations": ["conventional", "lbc", "cytospin", "cell_block", "needle_rinse", "other"],
        "rose": ["yes", "no"],
        "adequacy": ["adequate", "limited", "inadequate"],
        "category": ["i", "ii", "iii", "iva", "ivb", "v", "vi"],
        "sub_ii": ["sialadenitis", "cyst", "lymph_node", "sialadenosis", "other"],
        "sub_iva": ["pa", "warthin", "lipoma", "other"],
        "sub_ivb": ["basaloid", "oncocytic", "clear", "other"],
        "vi_grade": ["low", "high", "nd"],
        "vi_type": [],
        "micro_description": [],
        "ancillary": ["icc", "fish", "molecular", "not_done"],
        "rom_note": [],
        "comment": [],
    },
    "cy_urine": {
        "clinical_data": [],
        "history": ["prior_uc", "bcg", "chemo", "radiation", "stones", "hematuria", "other"],
        "procedure": ["voided", "catheter", "bladder_wash", "upper_wash", "upper_brush", "conduit", "other"],
        "side": ["right", "left"],
        "volume": [],
        "appearance": ["clear", "cloudy", "bloody", "other"],
        "smears": [],
        "preparations": ["conventional", "lbc", "cytospin", "cell_block", "needle_rinse", "other"],
        "adequacy": ["adequate", "limited", "inadequate"],
        "category": ["nd", "nhguc", "auc", "shguc", "hguc", "other_malignant"],
        "sub_nhguc": ["benign", "reactive", "polyoma", "treatment", "stone", "lgun", "squamous", "glandular", "other"],
        "sub_other_malignant": ["primary_scc", "primary_adeno", "small_cell", "metastatic", "other"],
        "micro_description": [],
        "ancillary": ["urovysion", "icc", "not_done"],
        "rom_note": [],
        "comment": [],
    },
    "cy_serous": {
        "clinical_data": [],
        "known_primary": [],
        "specimen_site": ["pleural_right", "pleural_left", "peritoneal", "pericardial", "peritoneal_washing", "pelvic_washing", "other"],
        "volume": [],
        "appearance": ["clear", "cloudy", "bloody", "chylous", "purulent", "other"],
        "smears": [],
        "preparations": ["conventional", "lbc", "cytospin", "cell_block", "needle_rinse", "other"],
        "adequacy": ["adequate", "limited", "inadequate"],
        "category": ["nd", "nfm", "aus", "sfm", "mal"],
        "sub_nd": ["acellular", "degenerated", "obscured", "other"],
        "sub_nfm": ["reactive_meso", "lymphocytic", "neutrophilic", "eosinophilic", "histiocytes", "hemorrhagic", "other"],
        "sub_aus": ["low_grade_serous", "atypical_meso", "atypical_epithelial", "atypical_lymphoid", "other"],
        "sub_sfm": ["carcinoma", "mesothelioma", "lymphoma", "other"],
        "mal_type": ["primary", "secondary"],
        "mal_primary": ["mesothelioma", "pel", "other"],
        "mal_secondary": ["adenocarcinoma", "scc", "neuroendocrine", "melanoma", "lymphoma", "germ_cell", "sarcoma", "other"],
        "probable_primary": [],
        "micro_description": [],
        "ancillary": ["icc", "flow", "molecular", "not_done"],
        "rom_note": [],
        "comment": [],
    },
    "cy_other_fluid": {
        "clinical_data": [],
        "known_primary": [],
        "specimen_site": ["csf", "synovial", "cyst", "bal_other", "other"],
        "volume": [],
        "appearance": ["clear", "cloudy", "bloody", "xanthochromic", "other"],
        "smears": [],
        "preparations": ["conventional", "lbc", "cytospin", "cell_block", "needle_rinse", "other"],
        "adequacy": ["adequate", "limited", "inadequate"],
        "category": ["nd", "negative", "atypical", "suspicious", "malignant"],
        "sub_malignant": ["carcinoma", "lymphoma_leukemia", "melanoma", "primary_cns", "other"],
        "micro_description": [],
        "ancillary": ["icc", "flow", "not_done"],
        "rom_note": [],
        "comment": [],
    },
}

PIDS = ["cy_cervix", "cy_anal", "cy_salivary", "cy_urine", "cy_serous", "cy_other_fluid"]


def _load(pid: str) -> Protocol:
    return Protocol.load(str(ROOT / "protocols" / f"{pid}.json"))


def _raw(pid: str) -> dict:
    return json.loads((ROOT / "protocols" / f"{pid}.json").read_text(encoding="utf-8"))


def _items(pid: str) -> dict:
    return {i["id"]: i for s in _raw(pid)["sections"] for i in s["items"]}


def _opts(pid: str, item: str) -> list[str]:
    return [o["id"] for o in _items(pid)[item].get("options", [])]


@pytest.fixture
def rom_on():
    before = cyto.ENABLED[cyto.ROM_KEY]
    cyto.ENABLED[cyto.ROM_KEY] = True
    yield
    cyto.ENABLED[cyto.ROM_KEY] = before


@pytest.mark.parametrize("pid", PIDS)
def test_templates_load_and_show_if_points_at_real_items(pid):
    _load(pid)
    items = _items(pid)
    for it in items.values():
        cond = it.get("show_if")
        if not cond or "item" not in cond:
            continue
        target = items[cond["item"]]
        for oid in cond.get("in", []) + cond.get("not_in", []):
            assert oid in [o["id"] for o in target["options"]], (pid, it["id"], oid)


@pytest.mark.parametrize("pid", PIDS)
def test_no_option_or_item_id_was_removed(pid):
    # signed reports keep their answers: every id of the template before the check is still there
    new = _items(pid)
    for item, options in OLD_IDS[pid].items():
        assert item in new, (pid, item)
        now = [o["id"] for o in new[item].get("options", [])]
        assert all(o in now for o in options), (pid, item)


def test_cervix_endometrial_cells_and_asccp_advice():
    assert "other_endo" in _opts("cy_cervix", "category")
    e45 = _items("cy_cervix")["endometrial_45"]
    assert "nilm" in e45["show_if"]["in"] and "other_endo" not in e45["show_if"]["in"]
    assert "hpv45" in _opts("cy_cervix", "hpv")
    unsat = cyto.rom_text("cy_cervix", "unsat")
    assert "najkasnije za 4 meseca" in unsat and "2–4" not in unsat
    assert "postmenopauzi" in cyto.rom_text("cy_cervix", "other_endo")
    assert "nisu prihvatljivi" in cyto.rom_text("cy_cervix", "agc_nos")
    endo = cyto.rom_text("cy_cervix", "agc_nos", answers={"agc_nos_type": "endometrial"})
    assert endo.startswith("Preporuka (") and "Najpre biopsija endometrijuma" in endo
    assert cyto.rom_text("cy_cervix", "ais").count("ekscizija") == 1


def test_anal_ians_advice_follows_the_hpv_result():
    assert {"unsat", "unsat_rejected"} <= set(_opts("cy_anal", "adequacy"))
    assert {"pinworm", "amoeba", "cmv"} <= set(_opts("cy_anal", "organisms"))
    assert {"hsil_invasion", "lsil_asch", "quality", "hpv_method"} <= set(_items("cy_anal"))
    assert "hr_non16" in _opts("cy_anal", "hpv")
    a = _raw("cy_anal")["notes"]["A"]["text"]
    assert "ThinPrep" in a and "SurePath" in a and "3–6" in a
    assert "12 meseci" in cyto.rom_text("cy_anal", "nilm")
    assert cyto.rom_text("cy_anal", "nilm", answers={"hpv": "hpv16"}).endswith("Anoskopija visoke rezolucije (HRA).")
    assert "12–24" in cyto.rom_text("cy_anal", "nilm", answers={"hpv": "negative"})
    assert cyto.rom_text("cy_anal", "asc_us", answers={"hpv": "negative"}).endswith("Ponoviti za 12 meseci.")
    for hpv in ("negative", "positive", "hr_non16", "hpv16", "not_done", None):
        for cat in ("asc_h", "hsil"):   # always HRA, whatever the HPV result
            assert "HRA" in cyto.rom_text("cy_anal", cat, answers={"hpv": hpv})


def test_salivary_milan_additions():
    assert "mixed" in _opts("cy_salivary", "sub_ivb")
    items = _items("cy_salivary")
    assert items["sub_v"]["show_if"] == {"item": "category", "in": ["v"]}
    assert set(items["differential"]["show_if"]["in"]) == {"iii", "ivb", "v"}
    assert {"granulomatous", "lymphoepithelial"} <= set(_opts("cy_salivary", "sub_ii"))
    assert "nemucinozni" in _raw("cy_salivary")["notes"]["A"]["text"]
    assert "konzervativna" in cyto.rom_text("cy_salivary", "iva").lower()


def test_urine_rohm_behind_the_setting(rom_on):
    a = _raw("cy_urine")["notes"]["A"]["text"]
    assert "10–20" not in a and "25 mL" in a
    assert {"fragments", "instrumentation", "granuloma", "conduit_changes"} <= set(_opts("cy_urine", "sub_nhguc"))
    assert {"lymphoma", "melanoma", "sarcoma"} <= set(_opts("cy_urine", "sub_other_malignant"))
    assert "atypical_squamous" in _items("cy_urine")
    assert cyto.rom_text("cy_urine", "hguc").startswith("Rizik maligniteta (Pariski sistem 2022") and "76–100 %" in \
        cyto.rom_text("cy_urine", "hguc")
    assert cyto.rom_text("cy_urine", "other_malignant").startswith("Preporuka (")


def test_urine_note_b_has_no_percentage_when_the_setting_is_off():
    before = cyto.ENABLED[cyto.ROM_KEY]
    cyto.ENABLED[cyto.ROM_KEY] = False
    try:
        b = _load("cy_urine").notes["B"]
        assert "%" not in b["text"] and "rizik maligniteta" not in (b["title"] + b["text"]).lower()
        assert b["title"] == "Kategorije i preporuke (Pariski sistem 2022)"
        assert all(len(cyto._cells(r)) == 2 for r in b["text"].splitlines() if r.startswith("|"))
        assert "Degenerisane ćelije" in b["text"]                     # the criteria lines stay
    finally:
        cyto.ENABLED[cyto.ROM_KEY] = before


def test_serous_and_other_fluids():
    assert "sarcoma" in _opts("cy_serous", "sub_sfm")
    assert {"endosalpingiosis", "psammoma"} <= set(_opts("cy_serous", "sub_nfm"))
    serous = _raw("cy_serous")["notes"]
    assert "manja od 1 %" in serous["A"]["text"] and "CDKN2A" in serous["B"]["text"]
    assert "ponovo nakuplja" in cyto.rom_text("cy_serous", "aus")
    labels = {o["id"]: o["label"] for o in _items("cy_other_fluid")["category"]["options"]}
    assert labels["atypical"].endswith("(AUS)") and labels["negative"].endswith("(NFM)")
    assert "likvor" in _items("cy_other_fluid")["volume"]["hint"]
