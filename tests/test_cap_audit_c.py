"""CAP template audit, third C (14 Dec 2026): 38 CAP templates + the two CAP autopsy protocols checked item by item
against the CAP PDFs in /mnt/project-files/smernice/cap/ (report /mnt/project-files/provera-pravila/cap-c.md).
Each section below covers one reading batch; decision paths of the CAP protocols are written as executable checks."""
from pathlib import Path
import itertools
import json
import pytest
import re
import sys

from sinoptik.engine import load_all

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def P():
    return load_all(ROOT / "protocols")


# ====================================================================================================
# thorax_thyroid
# ====================================================================================================

_tt_IDS = ("lung", "lung_bmk", "pleurapericard", "thymus", "thyroid", "cp_biomarker_thyroid_2016_v1001")
_tt_FILES = {"lung": "cap_lung.json", "lung_bmk": "cap_lung_bmk.json", "pleurapericard": "cap_pleurapericard.json",
         "thymus": "cap_thymus.json", "thyroid": "cap_thyroid.json",
         "cp_biomarker_thyroid_2016_v1001": "cap_biomarker_thyroid_2016_v1001.json"}
_tt_VERSIONS = {"lung": "5.1.0.0-sr2", "lung_bmk": "2.2.0.0-sr2", "pleurapericard": "5.0.1.0-sr2",
            "thymus": "5.0.0.0-sr2", "thyroid": "4.4.0.0-sr2", "cp_biomarker_thyroid_2016_v1001": "1.0.0.1-sr2"}
_tt_LN_ALL = ["regional_lymph_nodes_present_a", "regional_lymph_nodes_present_t",
          "regional_lymph_nodes_present_o", "regional_lymph_nodes_present_c"]


def _tt_raw(pid):
    return json.loads((ROOT / "protocols" / _tt_FILES[pid]).read_text(encoding="utf-8"))


def _tt_ids(p):
    return {it.id for s in p.sections for it in s.items}


def _tt_opts(p, iid):
    return [o.id for o in p.item(iid).options]


def _tt_codes(p, iid):
    return [o.code for o in p.item(iid).options]


def _tt_missing(p, a):
    return {it.id for it in p.missing_required(a)}


def _tt_section(p, sid):
    return next(s for s in p.sections if s.id == sid)


# ------------------------------------------------------------------ all six
@pytest.mark.parametrize("pid", _tt_IDS)
def test_tt_reviewed_version_and_file_format(P, pid):
    d = _tt_raw(pid)
    assert d["version"] == _tt_VERSIONS[pid] and d["auto_converted"] is False
    text = (ROOT / "protocols" / _tt_FILES[pid]).read_text(encoding="utf-8")
    assert not text.endswith("\n")
    assert text == json.dumps(d, ensure_ascii=False, indent=1)
    assert pid in P


@pytest.mark.parametrize("pid", _tt_IDS)
def test_tt_comment_is_optional(P, pid):
    assert P[pid].item("comment").required is False


@pytest.mark.parametrize("pid", ["lung", "pleurapericard", "thymus", "thyroid"])
def test_tt_if_applicable_staging_items_are_optional(P, pid):
    p = P[pid]
    for iid in ("modified_classification", "t_suffix", "pm_category", "distant_site_involved_if_applicable"):
        assert p.item(iid).required is False, iid
    if pid != "thyroid":
        assert p.item("n_suffix").required is False
    assert p.item("distant_site_involved_if_applicable").hint


@pytest.mark.parametrize("pid,letter", [("lung", "J"), ("pleurapericard", "H"), ("thymus", "C"), ("thyroid", "N")])
def test_tt_ptnm_section_points_to_cap_note(P, pid, letter):
    p = P[pid]
    assert _tt_section(p, "ptnm").note == letter
    assert letter in p.notes


@pytest.mark.parametrize("pid", _tt_IDS)
def test_tt_every_note_letter_exists(P, pid):
    p = P[pid]
    used = {it.note for s in p.sections for it in s.items if it.note} | {s.note for s in p.sections if s.note}
    assert used <= set(p.notes)


# ------------------------------------------------------------------ lung
def test_tt_lung_pt_pn_pm_codes(P):
    p = P["lung"]
    assert _tt_codes(p, "pt_category") == [None, "pT0", "pTis", "pT1mi", "pT1a", "pT1b", "pT1c", "pT1", "pT2a", "pT2b",
                                       "pT2", "pT3", "pT4"]
    assert _tt_codes(p, "pn_category") == [None, None, "pN0", "pN1", "pN2a", "pN2b", "pN2", "pN3"]
    assert _tt_codes(p, "pm_category") == [None, "pM1a", "pM1b", "pM1c1", "pM1c2", "pM1c", "pM1"]


def test_tt_lung_tumor_size_fixes(P):
    p = P["lung"]
    inv = p.item("invasive_tumor_size")
    assert inv.required is False and "nelepidične" in inv.hint
    assert inv.options[1].id == "greatest_dimension_in_centimet" and inv.options[1].unit == "mm"
    tot = p.item("component_is_present")
    assert tot.label == "Ukupna veličina tumora" and tot.label_en == "Total Tumor Size" and not tot.required
    assert "lepidičnom" in tot.hint
    assert p.item("total_tumor_size_required_only_if_invasi").label_en.endswith("lepidic component is present)")
    insitu = p.item("size_of_in_situ_carcinoma_in_centimeters")
    assert insitu.required is False and "in situ" in insitu.hint
    assert "cm" not in _tt_ids(p)
    for iid in ("percentage_of_total_tumor_size_that_is_i", "percentage_of_residual_viable_tumor",
                "percentage_of_necrosis", "percentage_of_stroma"):
        assert p.item(iid).option("specify_percentage").unit == "%"


def test_tt_lung_tumor_size_not_forced(P):
    p = P["lung"]
    m = _tt_missing(p, {})
    assert not {"invasive_tumor_size", "component_is_present", "size_of_in_situ_carcinoma_in_centimeters",
                "synchronous_tumors"} & m
    assert {"histologic_type", "tumor_site", "pt_category", "pn_category"} <= m


def test_tt_lung_carcinosarcoma_specify_types_only_for_carcinosarcoma(P):
    p = P["lung"]
    for iid in ("specify_histologic_type", "specify_histologic_type_2"):
        it = p.item(iid)
        assert not p.is_visible(it, {"histologic_type": "invasive_acinar_adenocarcinoma"})
        assert p.is_visible(it, {"histologic_type": "carcinosarcoma"})
    assert "specify_histologic_type" not in _tt_missing(p, {"histologic_type": "invasive_acinar_adenocarcinoma"})
    assert {"specify_histologic_type", "specify_histologic_type_2"} <= _tt_missing(p, {"histologic_type": "carcinosarcoma"})


def test_tt_lung_histologic_patterns_split_from_comment(P):
    p = P["lung"]
    assert _tt_opts(p, "histologic_type_comment") == ["specify"]
    assert p.item("histologic_type_comment").required is False
    hp = p.item("histologic_patterns")
    assert hp.type == "multi" and hp.required
    assert _tt_opts(p, "histologic_patterns") == ["not_applicable", "acinar", "papillary", "lepidic", "solid",
                                              "micropapillary", "complex_glands", "other"]
    assert hp.option("acinar").unit == "%" and hp.option("other").input == "text"
    for t in ("invasive_acinar_adenocarcinoma", "minimally_invasive_adenocarcin", "mixed_invasive_mucinous_and_no"):
        assert "histologic_patterns" in _tt_missing(p, {"histologic_type": t})
    for t in ("invasive_squamous_cell_carcino", "invasive_mucinous_adenocarcino", "small_cell_carcinoma"):
        assert not p.is_visible(hp, {"histologic_type": t})
    a = {"histologic_type": "invasive_acinar_adenocarcinoma", "histologic_patterns": ["acinar", "solid"],
         "histologic_patterns:acinar": "70", "histologic_patterns:solid": "30"}
    assert "histologic_patterns" not in _tt_missing(p, a)


def test_tt_lung_grade_and_margin_distance(P):
    p = P["lung"]
    assert "kribriformni" in p.item("histologic_grade").hint and not p.item("histologic_grade").required
    m = p.item("specify_in_centimeters")
    assert m.label_en == "Distance from Invasive Tumor to Closest Margin" and "mm" in m.hint
    assert [m.option(x).unit for x in ("exact_distance", "greater_than", "at_least", "less_than")] == ["mm"] * 4


def test_tt_lung_nodal_stations_are_select_all(P):
    p = P["lung"]
    for iid in ("right_nodal_stations_involved", "central_nodal_stations_involved", "left_nodal_stations_involved",
                "right_nodal_stations_examined", "central_nodal_stations_examined", "left_nodal_stations_examined"):
        assert p.item(iid).type == "multi" and p.item(iid).required is False, iid
    for iid in ("right_nodal_stations_involved", "right_nodal_stations_examined"):
        o = _tt_opts(p, iid)
        assert o.index("12r_14r_any_station") == o.index("12r_14r_intrapulmonary_12r_lob") - 1
    for iid in ("left_nodal_stations_involved", "left_nodal_stations_examined"):
        assert "12l_14l_any_station" in _tt_opts(p, iid)
    assert "Izabrati sve" in p.item("nodal_site_with_tumor").hint


def test_tt_lung_nodal_sites_examined_follow_ln_status(P):
    p = P["lung"]
    for st in _tt_LN_ALL:
        a = {"regional_lymph_node_status": st, "number_of_lymph_nodes_examined": "exact_number"}
        assert p.is_visible(p.item("right_nodal_stations_examined"), a)
        assert p.is_visible(p.item("nodal_site_examined"), a)
    assert not p.is_visible(p.item("left_nodal_stations_examined"), {"regional_lymph_node_status": "not_applicable"})


def test_tt_lung_pn_suggestion_with_multi_stations(P):
    p = P["lung"]
    base = {"specimen_laterality": "right", "regional_lymph_node_status": "regional_lymph_nodes_present_t",
            "number_of_lymph_nodes_with_tumor": "exact_number", "number_of_lymph_nodes_with_tumor:exact_number": "3"}
    s = p.suggestions({**base, "right_nodal_stations_involved": ["4r_lower_paratracheal", "2r_upper_paratracheal"]})
    assert p.item("pn_category").option(s["pn_category"][0]).code == "pN2b"
    s = p.suggestions({**base, "right_nodal_stations_involved": ["10r_hilar", "12r_14r_any_station"]})
    assert p.item("pn_category").option(s["pn_category"][0]).code == "pN1"
    s = p.suggestions({**base, "central_nodal_stations_involved": ["7_subcarinal"]})
    assert p.item("pn_category").option(s["pn_category"][0]).code == "pN2a"


def test_tt_lung_pt_threshold_still_from_invasive_size(P):
    p = P["lung"]
    s = p.suggestions({"invasive_tumor_size": "greatest_dimension_in_centimet",
                       "invasive_tumor_size:greatest_dimension_in_centimet": "25"})
    assert p.item("pt_category").option(s["pt_category"][0]).code == "pT1c"


# ------------------------------------------------------------------ lung biomarkers
_tt_PDL1 = (("", "pd_l1_22c3_ihc_interpretation", "item"), ("_2", "pd_l1_28_8_ihc_interpretation", "item_3"),
        ("_3", "pd_l1_sp142_ihc_interpretation", "item_5"), ("_4", "pd_l1_sp263_ihc_interpretation", "item_7"))


def test_tt_lung_bmk_pdl1_scores_shown_for_any_result(P):
    p = P["lung_bmk"]
    for suf, interp, cps in _tt_PDL1:
        for iid in (f"specify_percentage_of_tumor_cells_with_s{suf}", cps,
                    f"specify_percentage_of_tumor_associated_i{suf}", f"specify_percentage_of_tumor_area_occupie{suf}"):
            it = p.item(iid)
            assert not p.is_visible(it, {})
            for res in ("positive", "negative", "cannot_be_determined"):
                assert p.is_visible(it, {interp: res}), (iid, res)
        c = p.item(cps)
        assert c.label_en.endswith("(CPS)") and c.label.startswith("Navesti kombinovani") and not c.required
        assert f"specify_combined_number_of_tumor_and_imm{suf}" not in _tt_ids(p)
    for iid in ("item_2", "item_4", "item_6"):
        assert iid not in _tt_ids(p)
    assert not _tt_missing(p, {"pd_l1_22c3_ihc_interpretation": "positive"})


def test_tt_lung_bmk_hints(P):
    p = P["lung_bmk"]
    assert "originalni laboratorijski izveštaj" in p.item("adequacy_of_sample_for_testing").hint
    assert "terapij" in p.item("specimen_type").hint


# ------------------------------------------------------------------ pleura / pericardium
def test_tt_pleura_codes(P):
    p = P["pleurapericard"]
    assert _tt_codes(p, "pt_category") == [None, None, "pT0", "pT1", "pT2", "pT3", "pT4"]
    assert _tt_codes(p, "pn_category") == [None, None, None, "pN0", "pN1", "pN2"]
    assert _tt_codes(p, "pm_category") == [None, "pM1"]
    assert "difuzni" in p.item("pt_category").hint


def test_tt_pleura_grade_only_for_epithelioid(P):
    p = P["pleurapericard"]
    g = p.item("histologic_grade")
    assert g.required
    assert "histologic_grade" in _tt_missing(p, {"histologic_type": "epithelioid_mesothelioma"})
    assert not p.is_visible(g, {"histologic_type": "sarcomatoid_mesothelioma"})
    assert "histologic_grade" not in _tt_missing(p, {"histologic_type": "biphasic_mesothelioma"})
    for iid in ("nuclear_atypia_score", "mitotic_count_score", "nuclear_grade"):
        assert "epiteloidnog" in p.item(iid).hint and not p.item(iid).required
    assert "#" not in p.item("nuclear_grade").label_en


def test_tt_pleura_percent_units(P):
    p = P["pleurapericard"]
    ap = p.item("architectural_pattern")
    assert [o.unit for o in ap.options] == ["%"] * 5 + [None]
    assert p.item("percentage_of_sarcomatoid_pattern").option("specify_percentage").unit == "%"
    assert p.item("percentage_of_residual_viable_tumor").option("specify_percentage").unit == "%"


def test_tt_pleura_pt_suggestion_still_runs(P):
    p = P["pleurapericard"]
    assert isinstance(p.suggestions({"tumor_extent": ["all_ipsilateral_pleural_surfac"]}), dict)


# ------------------------------------------------------------------ thymus
def test_tt_thymus_codes(P):
    p = P["thymus"]
    assert _tt_codes(p, "pt_category") == [None, "pT0", "pT1a", "pT1b", "pT1", "pT2", "pT3", "pT4"]
    assert _tt_codes(p, "pn_category") == [None, None, "pN0", "pN1", "pN2"]
    assert [c for c in _tt_codes(p, "pm_category") if c] == ["pM1a", "pM1b", "pM1"]
    assert "mikroskopski" in p.item("pt_category").hint


_tt_GROUPS = ("thymoma", "squamous_carcinomas", "adenocarcinomas", "adenosquamous_carcinomas", "nut_carcinomas",
          "salivary_gland_like_carcinomas", "undifferentiated_carcinomas", "thymic_carcinomas",
          "neuroendocrine_tumors", "neuroendocrine_carcinomas", "other")


def test_tt_thymus_histologic_type_selector(P):
    """CAP has ONE Histologic Type question with group sub-headings; the converter made 11 group questions. A required
    group selector comes first; each group question is shown, and required, only when its group is ticked."""
    p = P["thymus"]
    sel = p.item("histologic_type_group")
    assert sel.type == "multi" and sel.required and [o.id for o in sel.options] == list(_tt_GROUPS)
    m = _tt_missing(p, {})
    assert "histologic_type_group" in m and not set(_tt_GROUPS) & m
    for g in _tt_GROUPS:
        assert p.item(g).required and p.item(g).show_if == {"item": "histologic_type_group", "in": [g]}
        assert g in _tt_missing(p, {"histologic_type_group": [g]})
    a = {"histologic_type_group": ["thymoma"], "thymoma": "type_ab_thymoma"}
    assert not ({"histologic_type_group"} | set(_tt_GROUPS)) & _tt_missing(p, a)
    # an old draft with a group answer but no selector opens and prints, and asks for the selector once
    old = {"thymoma": "type_ab_thymoma"}
    assert "histologic_type_group" in _tt_missing(p, old)
    p.render_text(old)
    assert "AB" in p.render_text({**old, "histologic_type_group": ["thymoma"]})


def test_tt_thymus_patterns_and_margin(P):
    p = P["thymus"]
    hp = p.item("histological_patterns_present")
    assert [o.unit for o in hp.options] == ["%"] * 4 + [None]
    assert p.item("percentage_of_residual_viable_tumor").option("specify_percentage").unit == "%"
    m = p.item("specify_in_millimeters")
    assert m.label_en == "Distance from Tumor to Closest Margin" and "mm" in m.hint


def test_tt_thymus_pt_suggestion_unchanged(P):
    p = P["thymus"]
    s = p.suggestions({"site_involved_by_direct_tumor_invasion": ["lung_involved"]})
    assert p.item("pt_category").option(s["pt_category"][0]).code == "pT2"


# ------------------------------------------------------------------ thyroid
def test_tt_thyroid_codes(P):
    p = P["thyroid"]
    assert _tt_codes(p, "there_is_no_category_of_carcinoma_in_sit") == [
        None, "pT0", "pT1a", "pT1b", "pT1", "pT2", "pT3a", "pT3b", "pT3", "pT4a", "pT4b", "pT4"]
    assert _tt_codes(p, "pt_category_3") == [
        None, "pT0", "pT1a", "pT1b", "pT1", "pT2", "pT3a", "pT3b", "pT3", "pT4a", "pT4b", "pT4"]
    assert _tt_codes(p, "pn_category") == [None, None, "pN0a", "pN0", "pN1a", "pN1b", "pN1"]
    assert "carotid_artery_or_mediastinal_vessels" not in _tt_ids(p)
    assert p.item("pt_category_3").option("pt4b_very_advanced_disease_tum").label_en.endswith(
        "encasing the carotid artery or mediastinal vessels")
    assert "N0b" in p.item("pn_category").hint
    assert "pljuvačnih" in p.item("pt_category").hint


def test_tt_thyroid_medullary_pt4_reachable(P):
    p = P["thyroid"]
    a = {"pt_category": "for_medullary_thyroid_carcinom", "pt_category_3": "pt4"}
    assert p.is_visible(p.item("pt_category_3"), a)
    assert "pt_category_3" not in _tt_missing(p, a)
    assert not p.is_visible(p.item("pt_category_3"), {"pt_category": "for_malignant_follicular_cell"})


def test_tt_thyroid_pt_suggestion_unchanged(P):
    p = P["thyroid"]
    s = p.suggestions({"pt_category": "for_malignant_follicular_cell", "tumor_size": "greatest_dimension_in_centimet",
                       "tumor_size:greatest_dimension_in_centimet": "15", "extrathyroidal_extension": "not_identified"})
    it = "there_is_no_category_of_carcinoma_in_sit"
    assert p.item(it).option(s[it][0]).code == "pT1b"


def test_tt_thyroid_tumor_identifier_only_for_multifocal(P):
    p = P["thyroid"]
    t = p.item("tumor_identifier")
    assert t.required
    assert "tumor_identifier" in _tt_missing(p, {"tumor_focality": "multifocal"})
    assert not p.is_visible(t, {"tumor_focality": "unifocal"})
    assert "medularni" in p.item("tumor_characteristics").hint


def test_tt_thyroid_ki67_and_hints(P):
    p = P["thyroid"]
    k = p.item("ki_67_labeling_index")
    assert not k.required and "medularn" in k.hint and k.option("specify_percent").unit == "%"
    assert "lobektomije" in p.item("procedure").hint
    assert "sudova" in p.item("angioinvasion").hint
    assert "mikrokarcinom" in p.item("histologic_tumor_types_and_subtypes").hint


def test_tt_thyroid_margin_distance_optional(P):
    p = P["thyroid"]
    m = p.item("specify_in_millimeters")
    assert not m.required and m.label_en == "Distance from Invasive Carcinoma to Closest Margin"
    assert "specify_in_millimeters" not in _tt_missing(p, {"margin_status": "all_margins_negative_for_carci"})


_tt_LEVELS = ["level_vi_pretracheal_paratrach", "level_vii"] + \
         [f"{s}_lateral_level_{r}" for s in ("right", "left") for r in ("i", "ii", "iii", "iv", "v")] + \
         ["other", "cannot_be_determined"]


def test_tt_thyroid_nodal_levels_rebuilt(P):
    p = P["thyroid"]
    for iid in ("nodal_level_involved", "nodal_level_examined"):
        assert _tt_opts(p, iid) == _tt_LEVELS
        vi = p.item(iid).option("level_vi_pretracheal_paratrach")
        assert vi.label_en.endswith("(central compartment dissection)")
        assert vi.label.endswith("(disekcija centralnog kompartmana)")
        assert p.item(iid).option("other").input == "text"
    assert not {"compartment_dissection", "compartment_dissection_2"} & _tt_ids(p)
    ex = p.item("nodal_level_examined")
    for st in _tt_LN_ALL:
        assert p.is_visible(ex, {"regional_lymph_node_status": st, "number_of_lymph_nodes_examined": "exact_number"})
    assert not p.is_visible(ex, {"regional_lymph_node_status": "not_applicable"})
    dep = p.item("specify_in_centimeters")
    assert dep.label_en == "Size of Largest Metastatic Deposit" and "mm" in dep.hint


def test_tt_thyroid_pn_suggestion_with_lateral_level(P):
    p = P["thyroid"]
    base = {"regional_lymph_node_status": "regional_lymph_nodes_present_t"}
    s = p.suggestions({**base, "nodal_level_involved": ["level_vi_pretracheal_paratrach"]})
    assert p.item("pn_category").option(s["pn_category"][0]).code == "pN1a"
    s = p.suggestions({**base, "nodal_level_involved": ["level_vi_pretracheal_paratrach", "right_lateral_level_iii"]})
    assert p.item("pn_category").option(s["pn_category"][0]).code == "pN1b"


# ------------------------------------------------------------------ thyroid biomarkers
def test_tt_thyroid_bmk_plain_mutation_identified(P):
    p = P["cp_biomarker_thyroid_2016_v1001"]
    for iid in ("braf_mutational_analysis", "tert_mutational_analysis", "nras_mutational_analysis",
                "hras_mutational_analysis", "kras_mutational_analysis", "akt1_mutational_analysis",
                "pik3ca_mutational_analysis", "ctnnb1_mutational_analysis", "ret_mutational_analysis"):
        assert _tt_opts(p, iid)[:2] == ["no_mutation_detected", "mutation_identified"], iid
    for iid in ("alk_rearrangement", "ntrk1_rearrangement", "ntrk3_rearrangement", "ret_rearrangement",
                "ppar_gamma_rearrangement"):
        assert _tt_opts(p, iid)[:2] == ["no_rearrangement_detected", "rearrangement_identified"], iid


@pytest.mark.parametrize("iid,new,other,en_new", [
    ("kras_mutational_analysis", "mutation_identified_p_g12d_c_35g_a", "p_g12d_c_35g_a_other_kras_muta", "p.G12D"),
    ("pik3ca_mutational_analysis", "mutation_identified_p_h1047r_c_3140a_g", "p_h1047r_c_3140a_g_other_pik3c",
     "p.H1047R"),
    ("ret_mutational_analysis", "mutation_identified_p_m918t_c_2753t_c", "p_m918t_c_2753t_c_other_ret_mu", "p.M918T"),
    ("ntrk1_rearrangement", "rearrangement_identified_ntrk1_tfg", "ntrk1_tfg_other_ntrk1_rearrang", "NTRK1/TFG"),
    ("ntrk3_rearrangement", "rearrangement_identified_ntrk3_etv6", "ntrk3_etv6_other_ntrk3_rearran", "NTRK3/ETV6"),
    ("ret_rearrangement", "rearrangement_identified_ret_ptc3", "ret_ptc3_other_ret_rearrangeme", "RET/PTC3"),
    ("ppar_gamma_rearrangement", "rearrangement_identified_creb3l2_pparg", "creb3l2_ppar_gamma_other_ppar",
     "CREB3L2/PPAR gamma"),
])
def test_tt_thyroid_bmk_merged_options_split(P, iid, new, other, en_new):
    it = P["cp_biomarker_thyroid_2016_v1001"].item(iid)
    o_new, o_other = it.option(new), it.option(other)
    assert en_new in o_new.label_en and o_new.input is None
    assert "other" in o_other.label_en and "(specify)" in o_other.label_en and o_other.input == "text"
    assert en_new not in o_other.label_en


def test_tt_thyroid_bmk_ret_mutation_type(P):
    p = P["cp_biomarker_thyroid_2016_v1001"]
    mt = p.item("mutation_type")
    for o in ("mutation_identified", "mutation_identified_p_m918t_c_2753t_c", "p_m918t_c_2753t_c_other_ret_mu"):
        assert p.is_visible(mt, {"ret_mutational_analysis": o})
    assert not p.is_visible(mt, {"ret_mutational_analysis": "no_mutation_detected"})
    maf = p.item("indicate_mutant_allele_frequency")
    assert p.is_visible(maf, {"braf_mutational_analysis": "mutation_identified"})


def test_tt_thyroid_bmk_dissection_methods(P):
    p = P["cp_biomarker_thyroid_2016_v1001"]
    assert _tt_opts(p, "dissection_method") == ["laser_capture_microdissection", "manual_under_microscopic_obser",
                                            "manual_without_microscopic_obs", "cored_from_block",
                                            "whole_tissue_section"]
    pairs = (("specify_test_name", "laser_capture_microdissection"),
             ("specify_test_name_2", "manual_under_microscopic_obser"),
             ("specify_test_name_3", "manual_without_microscopic_obs"),
             ("specify_test_name_4", "cored_from_block"), ("specify_test_name_5", "whole_tissue_section"))
    for iid, m in pairs:
        it = p.item(iid)
        assert it.label_en == "Specify test name"
        if it.type == "choice":
            assert _tt_opts(p, iid) == ["specify"]
        assert p.is_visible(it, {"dissection_method": [m]})
        assert not p.is_visible(it, {"dissection_method": ["something_else"]})


def test_tt_thyroid_bmk_methods(P):
    p = P["cp_biomarker_thyroid_2016_v1001"]
    assert _tt_opts(p, "alk_rearrangement_testing_method") == [
        "in_situ_hybridization", "reverse_transcriptase_polymera", "immunohistochemistry", "alk_5a4_clone",
        "alk_d5f3_clone", "alk_d5f3_clone_other", "next_generation_sequencing"]
    for meth, clone in (("ppar_gamma_rearrangement_testing_method", "clone"),
                        ("ret_ptc1_ret_ptc3_ntrk1_and_ntrk3_rearra", "clone_2")):
        assert _tt_opts(p, meth)[-1] == "next_generation_sequencing"
        assert _tt_opts(p, clone) == ["specify"]
        assert p.is_visible(p.item(clone), {meth: "immunohistochemistry"})
        assert not p.is_visible(p.item(clone), {meth: "in_situ_hybridization"})
    assert p.item("braf_mutational_analysis_testing_method").option("ve1_clone_other").label_en == \
        "Immunohistochemistry – other clone (specify)"
    assert p.item("sensitivity_limit_of_mutation_detection").option("other").unit == "%"


def test_tt_thyroid_bmk_all_optional(P):
    p = P["cp_biomarker_thyroid_2016_v1001"]
    assert not p.missing_required({})
    assert "fiksac" in p.item("comment").hint


# ====================================================================================================
# heme
# ====================================================================================================

def _hm_opts(p, iid):
    return [o.id for o in p.item(iid).options]


def _hm_missing(p, answers):
    return {it.id for it in p.missing_required(answers)}


# ------------------------------------------------------------------ common
@pytest.mark.parametrize("pid,ver", [("heme_lymphoid_bx_res", "1.0.0.2-sr2"),
                                     ("heme_myeloid_mixed_amb_bx_res", "1.1.0.2-sr2"),
                                     ("heme_plasmacell_immuno_bx_res", "1.0.0.1-sr2"),
                                     ("ihc_bmk", "1.2.0.0-sr2")])
def test_hm_version_and_comment_optional(P, pid, ver):
    p = P[pid]
    assert p.version == ver and not p.auto_converted
    assert p.item("comment").required is False


@pytest.mark.parametrize("pid", ["heme_lymphoid_bx_res", "heme_myeloid_mixed_amb_bx_res",
                                 "heme_plasmacell_immuno_bx_res"])
def test_hm_notes_exist(P, pid):
    p = P[pid]
    for it in p.items():
        if it.note:
            assert it.note in p.notes


# ------------------------------------------------------------------ plasma cell
def test_hm_plasma_percent_items(P):
    p = P["heme_plasmacell_immuno_bx_res"]
    for iid, site in (("specify_percent_involvement_of_clonal_ce", "bone_marrow"),
                      ("specify_percent_involvement_of_clonal_ce_2", "blood")):
        it = p.item(iid)
        assert it.type == "number" and it.unit == "%" and it.required is False and it.hint
        assert not p.is_visible(it, {})
        assert p.is_visible(it, {"site_of_tumor_involvement_in_sample": [site]})


def test_hm_plasma_diagnosis_options(P):
    p = P["heme_plasmacell_immuno_bx_res"]
    o = _hm_opts(p, "plasma_cell_neoplasms_and_other_diseases")
    assert len(o) == 16
    assert p.item("plasma_cell_neoplasms_and_other_diseases").option("plasma_cell_neoplasms_other_pl").input == "text"
    assert len(_hm_opts(p, "fluorescence_in_situ_hybridization")) == 15
    assert p.item("molecular_alterations_detected").required is False
    assert p.item("specify_molecular_alterations_assayed").required is False


def test_hm_plasma_required_core(P):
    p = P["heme_plasmacell_immuno_bx_res"]
    m = _hm_missing(p, {})
    assert {"site_of_tumor_involvement_in_sample", "plasma_cell_neoplasms_and_other_diseases",
            "immunoglobulin_depositions", "immunohistochemistry", "flow_cytometry", "conventional_cytogenetics",
            "fluorescence_in_situ_hybridization"} <= m
    assert "comment" not in m and "molecular_alterations_detected" not in m


# ------------------------------------------------------------------ lymphoid
_hm_LY = "heme_lymphoid_bx_res"


def test_hm_lymphoid_site_percent_units(P):
    p = P[_hm_LY]
    it = p.item("site_of_tumor_involvement_in_sample")
    for oid in ("bone_marrow", "blood"):
        assert it.option(oid).input == "number" and it.option(oid).unit == "%"


def test_hm_lymphoid_artefacts_removed(P):
    p = P[_hm_LY]
    for iid in ("possible", "10_9_l", "possible_2"):
        with pytest.raises(KeyError):
            p.item(iid)


def test_hm_lymphoid_mbl_options(P):
    p = P[_hm_LY]
    it = p.item("pre_neoplastic_lymphoid_proliferations")
    assert [o.id for o in it.options] == ["monoclonal_b_cell_lymphocytosi", "monoclonal_b_cell_lymphocytosi_2",
                                         "monoclonal_b_cell_lymphocytosi_3"]
    for o in it.options:
        assert o.input == "number" and o.unit == "× 10⁹/L"
    assert "non-CLL" in it.options[2].label_en and "low-count" in it.options[0].label_en


_hm_MATURE_B_GROUPS = {"pre_neoplastic": "pre_neoplastic_lymphoid_proliferations", "cll_sll": "cll_sll",
                   "follicular": "follicular_neoplasms", "mantle_cell": "mantle_cell_neoplasms",
                   "lymphoplasmacytic": "lymphoplasmacytic_lymphoma", "marginal_zone": "marginal_zone_lymphomas",
                   "splenic": "splenic_b_cell_lymphomas_leukemias", "large_b_cell": "large_b_cell_lymphomas",
                   "kshv_hhv8": "kshv_hhv8_associated_b_cell_lymphoid_pro", "hodgkin": "hodgkin_lymphomas",
                   "other_mature_b": "other_mature_b_cell_neoplasm"}
_hm_MATURE_T_GROUPS = {"t_nk_leukemias": "mature_t_cell_and_nk_cell_leukemias",
                   "primary_cutaneous_t": "primary_cutaneous_t_cell_lymphoid_prolif",
                   "intestinal_t_nk": "intestinal_t_cell_and_nk_cell_lymphoid_p",
                   "hepatosplenic_t": "hepatosplenic_t_cell_lymphoma", "alcl": "anaplastic_large_cell_lymphomas",
                   "nodal_tfh": "nodal_t_follicular_helper_cell_lymphomas",
                   "other_ptcl": "other_peripheral_t_cell_lymphoma", "ebv_nk_t": "ebv_positive_nk_t_cell_lymphomas",
                   "ebv_childhood": "ebv_positive_t_cell_and_nk_cell_lymphoid",
                   "other_mature_t_nk": "other_mature_t_or_nk_cell_neoplasm"}


def test_hm_lymphoid_option_counts(P):
    p = P[_hm_LY]
    counts = {"b_lymphoblastic_leukemia_lymphomas": 13, "follicular_neoplasms": 8, "mantle_cell_neoplasms": 3,
              "marginal_zone_lymphomas": 4, "splenic_b_cell_lymphomas_leukemias": 4, "large_b_cell_lymphomas": 19,
              "kshv_hhv8_associated_b_cell_lymphoid_pro": 3, "hodgkin_lymphomas": 2,
              "mature_t_cell_and_nk_cell_leukemias": 6, "primary_cutaneous_t_cell_lymphoid_prolif": 9,
              "intestinal_t_cell_and_nk_cell_lymphoid_p": 5, "anaplastic_large_cell_lymphomas": 3,
              "nodal_t_follicular_helper_cell_lymphomas": 3, "ebv_positive_nk_t_cell_lymphomas": 3,
              "ebv_positive_t_cell_and_nk_cell_lymphoid": 4, "final_integrated_diagnosis": 11,
              "molecular_alterations_detected": 68}
    for iid, n in counts.items():
        assert len(_hm_opts(p, iid)) == n, iid


@pytest.mark.parametrize("grp", sorted(_hm_MATURE_B_GROUPS))
def test_hm_lymphoid_mature_b_group_shows_only_its_item(P, grp):
    p = P[_hm_LY]
    a = {"final_integrated_diagnosis": "mature_b_cell_neoplasms", "mature_b_cell_neoplasm_group": grp}
    for g, iid in _hm_MATURE_B_GROUPS.items():
        assert p.is_visible(p.item(iid), a) == (g == grp), (grp, iid)
    m = _hm_missing(p, a)
    assert _hm_MATURE_B_GROUPS[grp] in m
    assert not (set(_hm_MATURE_B_GROUPS.values()) - {_hm_MATURE_B_GROUPS[grp]}) & m


@pytest.mark.parametrize("grp", sorted(_hm_MATURE_T_GROUPS))
def test_hm_lymphoid_mature_t_group_shows_only_its_item(P, grp):
    p = P[_hm_LY]
    a = {"final_integrated_diagnosis": "mature_t_cell_and_nk_cell_neop", "mature_t_nk_cell_neoplasm_group": grp}
    for g, iid in _hm_MATURE_T_GROUPS.items():
        assert p.is_visible(p.item(iid), a) == (g == grp)
    assert _hm_MATURE_T_GROUPS[grp] in _hm_missing(p, a)


def test_hm_lymphoid_group_needed_first(P):
    p = P[_hm_LY]
    a = {"final_integrated_diagnosis": "mature_b_cell_neoplasms"}
    m = _hm_missing(p, a)
    assert "mature_b_cell_neoplasm_group" in m
    assert not set(_hm_MATURE_B_GROUPS.values()) & m
    assert not p.is_visible(p.item("mature_b_cell_neoplasm_group"), {"final_integrated_diagnosis": "precursor_b_cell_neoplasms"})


def test_hm_lymphoid_precursor_b(P):
    p = P[_hm_LY]
    a = {"final_integrated_diagnosis": "precursor_b_cell_neoplasms"}
    assert "precursor_b_cell_neoplasm_group" in _hm_missing(p, a)
    a["precursor_b_cell_neoplasm_group"] = "other_precursor_b"
    m = _hm_missing(p, a)
    assert "other_precursor_b_cell_neoplasm" in m and "b_lymphoblastic_leukemia_lymphomas" not in m
    a["precursor_b_cell_neoplasm_group"] = "b_lymphoblastic"
    m = _hm_missing(p, a)
    assert "b_lymphoblastic_leukemia_lymphomas" in m and "other_precursor_b_cell_neoplasm" not in m


def test_hm_lymphoid_complete_case_follicular(P):
    p = P[_hm_LY]
    a = {"site_of_tumor_involvement_in_sample": ["lymph_node"],
         "final_integrated_diagnosis": "mature_b_cell_neoplasms", "mature_b_cell_neoplasm_group": "follicular",
         "follicular_neoplasms": "follicular_lymphoma_classic_ty", "immunohistochemistry": "not_performed",
         "flow_cytometry": "not_performed", "conventional_cytogenetics": "not_performed",
         "fluorescence_in_situ_hybridization": ["not_performed"], "molecular_alterations_detected": ["not_performed"]}
    assert _hm_missing(p, a) == set()


def test_hm_lymphoid_mbl_needs_count(P):
    p = P[_hm_LY]
    a = {"final_integrated_diagnosis": "mature_b_cell_neoplasms", "mature_b_cell_neoplasm_group": "pre_neoplastic",
         "pre_neoplastic_lymphoid_proliferations": "monoclonal_b_cell_lymphocytosi_3"}
    assert "pre_neoplastic_lymphoid_proliferations" in _hm_missing(p, a)
    a["pre_neoplastic_lymphoid_proliferations:monoclonal_b_cell_lymphocytosi_3"] = "0.3"
    assert "pre_neoplastic_lymphoid_proliferations" not in _hm_missing(p, a)


def test_hm_lymphoid_idd_specify_items(P):
    p = P[_hm_LY]
    for iid in ("specify_name_of_lesion", "specify_virus_status", "specify_type_of_immunodeficiency"):
        it = p.item(iid)
        assert it.required is False
        assert p.is_visible(it, {"final_integrated_diagnosis": "lymphoid_proliferations_and_ly_4"})
        assert not p.is_visible(it, {"final_integrated_diagnosis": "mature_b_cell_neoplasms"})
    assert p.item("possible_transformation_from_indolent_ly").required is False
    assert p.item("specify_molecular_alterations_assayed").required is False
    assert p.item("molecular_alterations_detected").required is True and p.item("molecular_alterations_detected").hint


# ------------------------------------------------------------------ myeloid
_hm_MY = "heme_myeloid_mixed_amb_bx_res"


def test_hm_myeloid_site_percent(P):
    p = P[_hm_MY]
    for iid, site in (("specify_percent_blasts_blast_equivalents", "bone_marrow"),
                      ("specify_percent_marrow_cellularity", "bone_marrow"),
                      ("specify_percent_blasts_blast_equivalents_2", "blood")):
        it = p.item(iid)
        assert it.type == "number" and it.unit == "%" and it.required
        assert p.is_visible(it, {"site_of_tumor_involvement_in_sample": site})
        assert not p.is_visible(it, {"site_of_tumor_involvement_in_sample": "lymph_node"})
    assert p.item("site_of_tumor_involvement_in_sample").type == "choice"


_hm_MDS = {"mds_genetic": "myelodysplastic_neoplasms_with_defining",
       "mds_morphologic": "myelodysplastic_neoplasms_morphologicall",
       "mds_childhood": "myelodysplastic_neoplasms_of_childhood",
       "mds_mpn": "myelodysplastic_myeloproliferative_neopl"}
_hm_AML = {"aml_genetic": "acute_myeloid_leukemias_with_defining_ge",
       "aml_differentiation": "acute_myeloid_leukemias_defined_by_diffe", "myeloid_sarcoma": "myeloid_sarcoma"}


@pytest.mark.parametrize("parent,gate,groups", [("myelodysplastic_neoplasms", "myelodysplastic_neoplasm_group", _hm_MDS),
                                                ("acute_myeloid_leukemias", "acute_myeloid_leukemia_group", _hm_AML)])
def test_hm_myeloid_groups(P, parent, gate, groups):
    p = P[_hm_MY]
    a = {"final_integrated_diagnosis": parent}
    m = _hm_missing(p, a)
    assert gate in m and not set(groups.values()) & m
    for grp, iid in groups.items():
        a[gate] = grp
        for g2, i2 in groups.items():
            assert p.is_visible(p.item(i2), a) == (g2 == grp)
        assert iid in _hm_missing(p, a)
    assert not p.is_visible(p.item(gate), {"final_integrated_diagnosis": "myeloid_lymphoid_neoplasms"})


def test_hm_myeloid_option_counts(P):
    p = P[_hm_MY]
    counts = {"final_integrated_diagnosis": 41, "myelodysplastic_neoplasms_with_defining": 3,
              "myelodysplastic_neoplasms_morphologicall": 6, "myelodysplastic_neoplasms_of_childhood": 3,
              "myelodysplastic_myeloproliferative_neopl": 8, "acute_myeloid_leukemias_with_defining_ge": 13,
              "acute_myeloid_leukemias_defined_by_diffe": 9, "myeloid_sarcoma": 1,
              "myeloid_lymphoid_neoplasms_with_eosinoph": 8, "dysplasia": 6, "ring_sideroblasts_iron_stain": 5,
              "bone_marrow_fibrosis_grade": 5, "molecular_alterations_detected": 68}
    for iid, n in counts.items():
        assert len(_hm_opts(p, iid)) == n, iid


def test_hm_myeloid_complete_case(P):
    p = P[_hm_MY]
    a = {"site_of_tumor_involvement_in_sample": "bone_marrow", "specify_percent_blasts_blast_equivalents": "35",
         "specify_percent_marrow_cellularity": "80", "final_integrated_diagnosis": "acute_myeloid_leukemias",
         "acute_myeloid_leukemia_group": "aml_genetic",
         "acute_myeloid_leukemias_with_defining_ge": "acute_myeloid_leukemia_with_np",
         "dysplasia": ["absent"], "ring_sideroblasts_iron_stain": "not_applicable_not_performed",
         "bone_marrow_fibrosis_grade": "mf_0", "flow_cytometry": "not_performed",
         "conventional_cytogenetics": "not_performed", "fluorescence_in_situ_hybridization": ["not_performed"],
         "molecular_alterations_detected": ["not_performed"]}
    assert _hm_missing(p, a) == set()
    assert p.item("dysplasia").hint and p.item("final_integrated_diagnosis").hint


# ------------------------------------------------------------------ IHC biomarkers
_hm_IHC = "ihc_bmk"
_hm_BLOCKS = {"pd_l1_ihc": ["pd_l1_ihc_results", "interpretation", "specify_percentage_of_tumor_cells_with_s", "item",
                        "pd_l1_ihc_methods", "antibody", "controls"],
          "mmr_ihc": ["mmr_ihc_results", "interpretation_2", "nuclear_mlh1_staining", "nuclear_msh6_staining",
                      "mmr_ihc_methods", "controls_2"],
          "her2_ihc": ["her2_ihc_results", "interpretation_3", "score", "membranous_staining_intensity",
                       "her2_ihc_methods", "antibody_2", "controls_3"],
          "estrogen_receptor_ihc": ["estrogen_receptor_ihc_results", "interpretation_4",
                                    "specify_tumor_cell_percent_positive", "antibody_3"],
          "progesterone_receptor_ihc": ["progesterone_receptor_ihc_results", "interpretation_5",
                                        "specify_tumor_cell_percent_positive_2", "antibody_4"],
          "ki_67_ihc": ["ki_67_ihc_results", "specify_tumor_cell_percent_positive_3", "ki_67_ihc_methods",
                        "antibody_5", "controls_6", "specify_assay_information"]}


def test_hm_ihc_biomarkers_assessed(P):
    p = P[_hm_IHC]
    assert _hm_opts(p, "biomarker_assessed") == list(_hm_BLOCKS)
    for mid in ("pd_l1_ihc_methods", "mmr_ihc_methods", "her2_ihc_methods", "estrogen_receptor_ihc_methods",
                "progesterone_receptor_ihc_methods"):
        assert p.item(mid).type == "header"
    with pytest.raises(KeyError):
        p.item("specify_combined_number_of_tumor_and_imm")


@pytest.mark.parametrize("bmk", sorted(_hm_BLOCKS))
def test_hm_ihc_block_visibility(P, bmk):
    p = P[_hm_IHC]
    for b, ids in _hm_BLOCKS.items():
        for iid in ids:
            assert p.is_visible(p.item(iid), {}), iid                       # nothing selected: all shown
            assert p.is_visible(p.item(iid), {"biomarker_assessed": [bmk]}) == (b == bmk), (bmk, iid)
    assert p.is_visible(p.item("specify_biomarker"), {"biomarker_assessed": [bmk]})   # "other biomarker" block


def test_hm_ihc_all_optional(P):
    p = P[_hm_IHC]
    assert _hm_missing(p, {}) == set()
    assert _hm_missing(p, {"biomarker_assessed": list(_hm_BLOCKS)}) == set()
    for it in p.items():
        if it.type != "header":
            assert it.required is False, it.id


def test_hm_ihc_numbers(P):
    p = P[_hm_IHC]
    for iid in ("specify_percentage_of_tumor_cells_with_s", "specify_percentage_of_tumor_associated_i",
                "specify_percentage_of_tumor_area_occupie", "specify_percentage_of_cells_with_complet",
                "specify_tumor_cell_percent_positive", "specify_tumor_cell_percent_positive_2",
                "specify_tumor_cell_percent_positive_3", "tumor_cell_staining_intensity_3"):
        assert p.item(iid).type == "number" and p.item(iid).unit == "%", iid
    cps = p.item("item")
    assert cps.type == "number" and "CPS" in cps.label and cps.label_en.startswith("Specify Combined Number")
    assert p.item("cold_ischemia_time").option("specify_in_minutes").input == "number"
    assert p.item("fixation_time").option("specify_in_hours").input == "number"
    assert p.item("controls_3").type == "choice" and p.item("controls").type == "multi"
    assert _hm_opts(p, "score") == ["0", "1", "2", "3", "other"]


# ====================================================================================================
# bone_soft
# ====================================================================================================

_bs_IDS = ("bone_bx", "bone", "soft_tissue_bx", "soft_tissue")


def _bs_opts(p, iid):
    return [o.id for o in p.item(iid).options]


def _bs_codes(p, iid):
    return [o.code for o in p.item(iid).options]


def _bs_missing(p, a):
    return {i.id for i in p.missing_required(a)}


# ---------------------------------------------------------------- common to all four
@pytest.mark.parametrize("pid", _bs_IDS)
def test_bs_reviewed_version(P, pid):
    p = P[pid]
    assert p.version == "4.2.0.0-sr2" and p.auto_converted is False


@pytest.mark.parametrize("pid", _bs_IDS)
def test_bs_comment_optional(P, pid):
    assert P[pid].item("comment").required is False


@pytest.mark.parametrize("pid", _bs_IDS)
def test_bs_mitotic_rate_numeric_inputs(P, pid):
    it = P[pid].item("mitotic_rate")
    assert it.option("specify_mitotic_rate_per_mm2").input == "number"
    assert it.option("specify_mitotic_rate_per_10_hi").input == "number"
    assert it.option("cannot_be_determined").input == "text"
    # core in soft tissue (no "+"), optional in bone ("+Mitotic Rate")
    assert it.required is pid.startswith("soft_tissue")


@pytest.mark.parametrize("pid", _bs_IDS)
def test_bs_extent_of_necrosis_percent(P, pid):
    p = P[pid]
    it = p.item("extent_of_necrosis")
    assert it.required and it.option("specify_percentage").unit == "%"
    nec = "necrosis_in_the_absence_of_neoadjuvant_t" if pid == "bone" else "necrosis"
    assert not p.is_visible(it, {nec: "not_identified"})
    assert p.is_visible(it, {nec: "present"})
    assert "extent_of_necrosis" in _bs_missing(p, {nec: "present"})


@pytest.mark.parametrize("pid", _bs_IDS)
def test_bs_histologic_type_labels(P, pid):
    it = P[pid].item("histologic_type")
    assert it.required and it.hint
    for o in it.options:
        assert " – Sarkom" not in o.label and " – Tumor " not in o.label, o.id
        assert "(napomena" not in o.label, o.id
        for bad in ("– ewing", "– langerhans", "– kaposi"):
            assert bad not in o.label_en, o.id


@pytest.mark.parametrize("pid", _bs_IDS)
def test_bs_special_studies_core(P, pid):
    for iid in ("immunohistochemistry", "cytogenetics", "molecular_studies"):
        it = P[pid].item(iid)
        assert it.required and _bs_opts(P[pid], iid) == ["specify_results", "pending", "not_performed",
                                                     "not_applicable", "other"]


# ---------------------------------------------------------------- bone (biopsy + resection)
@pytest.mark.parametrize("pid", ("bone_bx", "bone"))
def test_bs_bone_core_and_optional(P, pid):
    p = P[pid]
    for iid in ("procedure", "tumor_site", "tumor_laterality", "tumor_location_and_extent", "histologic_type",
                "histologic_grade", "lymphatic_and_or_vascular_invasion"):
        assert p.item(iid).required, iid
    for iid in ("associated_syndrome", "radiologic_findings", "other_clinical_findings", "decalcification_procedure",
                "histologic_type_comment", "tumor_comment", "additional_findings"):
        assert p.item(iid).required is False, iid
    ms = p.item("multiple_sites")         # "(required only if applicable)" -> optional + hint
    assert ms.required is False and ms.hint
    assert _bs_opts(p, "tumor_site") == ["appendicular_skeleton_trunk_sk", "spine", "pelvis", "not_specified"]
    assert _bs_opts(p, "histologic_grade") == ["g1_well_differentiated_low_gra", "g2_moderately_differentiated_h",
                                           "g3_poorly_differentiated_high", "gx_cannot_be_assessed",
                                           "ungraded_tumor_not_applicable"]
    assert len(p.item("histologic_type").options) == 45


@pytest.mark.parametrize("pid", ("bone_bx", "bone"))
def test_bs_bone_histotype_subquestions(P, pid):
    p = P[pid]
    pf = p.item("precipitating_factor_for_secondary_osteo")
    si = p.item("system_involvement")
    assert not p.is_visible(pf, {"histologic_type": "osteogenic_tumors_conventional"})
    assert p.is_visible(pf, {"histologic_type": "osteogenic_tumors_secondary_os"})
    assert p.is_visible(si, {"histologic_type": "fibrogenic_fibrohistiocytic_hi_5"})
    assert not p.is_visible(si, {"histologic_type": "fibrogenic_fibrohistiocytic_hi_4"})


def test_bs_bone_bx_tumor_size_optional(P):
    it = P["bone_bx"].item("tumor_size")
    assert it.required is False and it.option("greatest_dimension_in_centimet").unit == "mm"


def test_bs_bone_treatment_effect(P):
    p = P["bone"]
    te = p.item("treatment_effect")
    assert te.required and te.hint
    assert _bs_opts(p, "treatment_effect") == ["no_known_presurgical_therapy", "not_identified", "present",
                                           "cannot_be_determined"]
    pr = te.option("present")
    assert pr.input == "number" and pr.unit == "%"
    assert "treatment_effect" in _bs_missing(p, {"treatment_effect": "present"})          # % is core
    assert "treatment_effect" not in _bs_missing(p, {"treatment_effect": "present", "treatment_effect:present": "95"})
    f = p.item("treatment_effect_features")
    assert f.type == "multi" and f.required is False
    assert _bs_opts(p, "treatment_effect_features") == ["geographic_necrosis", "fibrosis", "hyalinization", "hemorrhage",
                                                    "cystic_change", "histiocytic_response", "inflammation", "other"]
    assert f.option("other").input == "text"
    assert p.is_visible(f, {"treatment_effect": "present"})
    assert not p.is_visible(f, {"treatment_effect": "not_identified"})


def test_bs_bone_necrosis_without_neoadjuvant(P):
    p = P["bone"]
    it = p.item("necrosis_in_the_absence_of_neoadjuvant_t")
    assert it.required
    assert p.is_visible(it, {"treatment_effect": "no_known_presurgical_therapy"})
    assert p.is_visible(it, {})
    assert not p.is_visible(it, {"treatment_effect": "present"})
    assert not p.is_visible(it, {"treatment_effect": "not_identified"})
    assert it.id in _bs_missing(p, {"treatment_effect": "no_known_presurgical_therapy"})
    assert it.id not in _bs_missing(p, {"treatment_effect": "not_identified"})


def test_bs_bone_margins(P):
    p = P["bone"]
    neg = {"margin_status": "all_margins_negative_for_tumor"}
    pos = {"margin_status": "tumor_present_at_margin"}
    m = _bs_missing(p, neg)
    assert {"closest_margin_to_tumor", "specify_in_centimeters"} <= m and "margin_involved_by_tumor" not in m
    assert p.item("other_close_margin_to_tumor").required is False
    assert "(less than 2 mm)" in p.item("other_close_margin_to_tumor").label_en
    assert "other" in _bs_opts(p, "specify_in_centimeters")
    assert "margin_involved_by_tumor" in _bs_missing(p, pos) and "closest_margin_to_tumor" not in _bs_missing(p, pos)


@pytest.mark.parametrize("pid", ("bone", "soft_tissue"))
def test_bs_lymph_nodes(P, pid):
    p = P[pid]
    m = _bs_missing(p, {"regional_lymph_node_status": "regional_lymph_nodes_present_t"})
    assert {"number_of_lymph_nodes_with_tumor", "number_of_lymph_nodes_examined"} <= m
    m = _bs_missing(p, {"regional_lymph_node_status": "regional_lymph_nodes_present_a"})
    assert "number_of_lymph_nodes_examined" in m and "number_of_lymph_nodes_with_tumor" not in m
    m = _bs_missing(p, {"regional_lymph_node_status": "not_applicable"})
    assert "number_of_lymph_nodes_examined" not in m
    if pid == "soft_tissue":
        assert "nodal_site_with_tumor" in _bs_missing(p, {"regional_lymph_node_status": "regional_lymph_nodes_present_t"})


@pytest.mark.parametrize("pid,note", (("bone", "L"), ("soft_tissue", "F")))
def test_bs_ptnm_conditional(P, pid, note):
    p = P[pid]
    assert next(s for s in p.sections if s.id == "ptnm").note == note
    for iid in ("ptnm_classification_2", "modified_classification", "t_suffix", "pm_category"):
        assert p.item(iid).required is False and p.item(iid).hint, iid
    st = {"ptnm_classification_2": "histologic_type_appropriate_fo"}
    m = _bs_missing(p, st)
    assert {"pt_category", "pn_category"} <= m
    m = _bs_missing(p, {"ptnm_classification_2": "not_applicable"})
    assert not {"pt_category", "pn_category"} & m
    assert not p.is_visible(p.item("pn_category"), {})
    # pNX is not used for bone / soft tissue tumors (CAP notes K / F)
    assert _bs_codes(p, "pn_category") == [None, None, "pN0", "pN1"]


def test_bs_bone_pt_by_site(P):
    p = P["bone"]
    st = {"ptnm_classification_2": "histologic_type_appropriate_fo"}
    assert _bs_opts(p, "pt_category") == ["appendicular_skeleton_trunk_sk", "spine", "pelvis"]
    site = {"appendicular_skeleton_trunk_sk": "pt_category_2", "spine": "pt_category_3", "pelvis": "pt_category_4"}
    for s, iid in site.items():
        a = {**st, "pt_category": s}
        for other in site.values():
            assert p.is_visible(p.item(other), a) is (other == iid)
        assert iid in _bs_missing(p, a)
    assert _bs_codes(p, "pt_category_2") == [None, "pT0", "pT1", "pT2", "pT3"]
    assert _bs_codes(p, "pt_category_3") == [None, "pT0", "pT1", "pT2", "pT3", "pT4a", "pT4b", "pT4"]
    assert _bs_codes(p, "pt_category_4") == [None, "pT0", "pT1a", "pT1b", "pT1", "pT2a", "pT2b", "pT2",
                                         "pT3a", "pT3b", "pT3", "pT4a", "pT4b", "pT4"]
    pv = p.item("pt_category_4")
    assert "one pelvic segment with no extraosseous extension" in pv.option("pt1a_tumor_less_than_or_equal").label_en
    assert "two pelvic segments with extraosseous extension" in pv.option("pt3b_tumor_greater_than_8_cm_i").label_en
    assert "80 mm" in p.item("pt_category_2").option("pt1_tumor_less_than_or_equal_t").label_en
    assert _bs_codes(p, "pm_category") == [None, "pM1a", "pM1b", "pM1"]
    assert _bs_opts(p, "t_suffix") == ["not_applicable", "multiple_primary_synchronous_t"]
    assert _bs_opts(p, "distant_site_involved_if_applicable") == ["not_applicable", "lung", "bone", "other",
                                                              "cannot_be_determined"]


# ---------------------------------------------------------------- soft tissue
@pytest.mark.parametrize("pid", ("soft_tissue_bx", "soft_tissue"))
def test_bs_soft_tissue_core_and_optional(P, pid):
    p = P[pid]
    for iid in ("procedure", "tumor_site", "histologic_type", "histologic_grade", "mitotic_rate", "necrosis",
                "lymphatic_and_or_vascular_invasion"):
        assert p.item(iid).required, iid
    for iid in ("associated_syndrome", "radiologic_findings", "tumor_laterality", "tumor_extent_and_depth_of_invasion",
                "percentage_of_hypercellular_areas", "histologic_type_comment", "tumor_comment", "additional_findings"):
        assert p.item(iid).required is False, iid
    assert len(p.item("histologic_type").options) == 100
    assert _bs_opts(p, "tumor_site") == ["head_and_neck", "trunk_extremities_joint_intra", "abdominal_visceral_organs",
                                     "thoracic_visceral_organs", "retroperitoneum", "orbit", "not_specified", "other"]
    hc = p.item("percentage_of_hypercellular_areas")
    assert hc.option("specify_percentage").unit == "%"
    assert p.is_visible(hc, {"histologic_type": "adipocytic_tumors_myxoid_lipos"})
    assert not p.is_visible(hc, {"histologic_type": "adipocytic_tumors_dedifferenti"})


@pytest.mark.parametrize("pid", ("soft_tissue_bx", "soft_tissue"))
def test_bs_fnclcc_grade(P, pid):
    p = P[pid]
    g = p.item("histologic_grade")
    assert "FNCLCC" in g.label_en
    assert [o.label_en.split(",")[0] for o in g.options] == ["G1", "G2", "G3", "GX", "Ungraded sarcoma / not applicable for this tumor type"]
    assert "score 2 or 3" in g.options[0].label_en and "score 4 or 5" in g.options[1].label_en
    assert "6, 7, or 8" in g.options[2].label_en
    # FNCLCC: differentiation + mitotic score + necrosis score (CAP tables: 0-5 / 6-11 / >11 per mm2)
    base = {"fnclcc_differentiation": "2", "necrosis": "not_identified", "mitotic_rate": "specify_mitotic_rate_per_mm2"}
    sug = lambda a: p.suggestions(a).get("histologic_grade", (None,))[0]
    assert sug({**base, "mitotic_rate:specify_mitotic_rate_per_mm2": "5"}).startswith("g1")      # 2+1+0
    assert sug({**base, "mitotic_rate:specify_mitotic_rate_per_mm2": "6"}).startswith("g2")      # 2+2+0
    assert sug({**base, "mitotic_rate:specify_mitotic_rate_per_mm2": "12", "necrosis": "present",
                "extent_of_necrosis": "specify_percentage", "extent_of_necrosis:specify_percentage": "60"}
               ).startswith("g3")                                                               # 2+3+2


def test_bs_soft_tissue_treatment_effect(P):
    p = P["soft_tissue"]
    te = p.item("treatment_effect")
    assert te.required and te.option("present").unit == "%"
    assert _bs_opts(p, "treatment_effect") == ["no_known_presurgical_therapy", "not_identified", "present",
                                           "cannot_be_determined"]
    f = p.item("treatment_effect_features")
    assert f.required is False and p.is_visible(f, {"treatment_effect": "present"})
    assert not p.is_visible(f, {"treatment_effect": "no_known_presurgical_therapy"})


def test_bs_soft_tissue_margins(P):
    p = P["soft_tissue"]
    neg = {"margin_status": "all_margins_negative_for_tumor"}
    m = _bs_missing(p, neg)
    assert {"closest_margin_to_tumor", "specify_in_centimeters"} <= m
    for iid in ("intact_fascial_envelope_fibrous_pseudoca", "other_close_margin_to_tumor"):
        assert p.item(iid).required is False and p.is_visible(p.item(iid), neg)
        assert not p.is_visible(p.item(iid), {"margin_status": "tumor_present_at_margin"})
    assert "(less than 5 mm)" in p.item("other_close_margin_to_tumor").label_en
    assert "other" not in _bs_opts(p, "specify_in_centimeters")
    assert "margin_involved_by_tumor" in _bs_missing(p, {"margin_status": "tumor_present_at_margin"})


def test_bs_soft_tissue_core_resection(P):
    p = P["soft_tissue"]
    for iid in ("tumor_focality", "tumor_size", "treatment_effect", "margin_status", "regional_lymph_node_status",
                "distant_site_involved_if_applicable"):
        assert p.item(iid).required, iid
    assert p.item("tumor_size").note == "C"


def test_bs_soft_tissue_pt_by_site(P):
    p = P["soft_tissue"]
    st = {"ptnm_classification_2": "histologic_type_appropriate_fo"}
    assert _bs_opts(p, "pt_category") == ["head_and_neck", "trunk_and_extremities", "abdomen_and_thoracic_visceral",
                                      "retroperitoneum", "orbit"]
    assert p.item("pt_category").hint
    site = {"head_and_neck": "pt_category_2", "trunk_and_extremities": "pt_category_3",
            "abdomen_and_thoracic_visceral": "pt_category_4", "retroperitoneum": "pt_category_5",
            "orbit": "pt_category_6"}
    for s, iid in site.items():
        a = {**st, "pt_category": s}
        for other in site.values():
            assert p.is_visible(p.item(other), a) is (other == iid)
        assert iid in _bs_missing(p, a)
    assert _bs_codes(p, "pt_category_2") == [None, "pT1", "pT2", "pT3", "pT4a", "pT4b", "pT4"]
    assert _bs_codes(p, "pt_category_3") == [None, "pT0", "pT1", "pT2", "pT3", "pT4"]
    assert _bs_codes(p, "pt_category_4") == [None, "pT1", "pT2a", "pT2b", "pT2", "pT3", "pT4a", "pT4b", "pT4c", "pT4"]
    assert _bs_codes(p, "pt_category_5") == [None, "pT0", "pT1", "pT2", "pT3", "pT4"]
    assert _bs_codes(p, "pt_category_6") == [None, "pT0", "pT1", "pT2", "pT3", "pT4"]
    assert p.item("pt_category_4").hint
    assert "20 mm" in p.item("pt_category_2").option("pt1_tumor_less_than_or_equal_t").label_en
    assert "150 mm" in p.item("pt_category_3").option("pt4_tumor_more_than_15_cm_in_g").label_en
    assert _bs_codes(p, "pm_category") == [None, "pM1"]
    assert _bs_opts(p, "distant_site_involved_if_applicable") == ["not_applicable", "lung", "other", "cannot_be_determined"]


def test_bs_soft_tissue_bx_has_no_resection_elements(P):
    ids = {i.id for i in P["soft_tissue_bx"].items()}
    assert not ids & {"margin_status", "pn_category", "pt_category", "treatment_effect", "tumor_focality"}
    assert P["soft_tissue_bx"].item("tumor_size").required is False


def test_bs_sft_note_units(P):
    for pid, k in (("soft_tissue_bx", "E"), ("soft_tissue", "F")):
        t = P[pid].notes[k]["text"]
        assert "50 do < 100 mm = 1, 100 do < 150 mm = 2, ≥ 150 mm = 3" in t


# ====================================================================================================
# skin_eye
# ====================================================================================================

def _se_opts(p, iid):
    return [o.id for o in p.item(iid).options]


def _se_codes(p, iid):
    return [o.code for o in p.item(iid).options if o.code]


def _se_ids(items):
    return {i.id for i in items}


_se_MINE = ["skin_inv_melanoma_bx", "skin_inv_melanoma_res", "skin_merkel",
        "cp_skin_melanoma_15biomarker_1002", "uvea_mel", "retinoblastoma"]


@pytest.mark.parametrize("pid,ver", [("skin_inv_melanoma_bx", "1.1.0.0-sr2"), ("skin_inv_melanoma_res", "1.2.0.0-sr2"),
                                     ("skin_merkel", "4.2.0.0-sr2"), ("cp_skin_melanoma_15biomarker_1002", "1.0.0.2-sr2"),
                                     ("uvea_mel", "4.2.0.0-sr2"), ("retinoblastoma", "4.2.0.0-sr2")])
def test_se_reviewed_version(P, pid, ver):
    p = P[pid]
    assert p.version == ver
    assert P[pid].item("comment").required is False


def test_se_files_written_without_trailing_newline():
    for f in ("skin_inv_melanoma_bx", "skin_inv_melanoma_res", "skin_merkel", "skin_melanoma_15biomarker_1002",
              "uvea_mel", "retinoblastoma"):
        txt = (ROOT / "protocols" / f"cap_{f}.json").read_text(encoding="utf-8")
        assert not txt.endswith("\n")
        assert '"auto_converted": false' in txt


# ------------------------------------------------------------------ melanoma biopsy / resection
@pytest.mark.parametrize("pid", ["skin_inv_melanoma_bx", "skin_inv_melanoma_res"])
def test_se_melanoma_common(P, pid):
    p = P[pid]
    site = _se_opts(p, "tumor_site")
    assert site.index("penis") < site.index("penis_prepuce")
    assert site.index("vulva") < site.index("vulva_labium_majus")
    assert p.item("tumor_site").option("penis").input == "text"
    assert p.item("multiple_primary_sites").required is False
    assert p.item("histologic_type").required is False
    assert p.item("ulceration").note == "E"
    assert p.item("ulceration").required is True
    for o in ("at_least_level_ii", "at_least_level_iii", "at_least_level_iv"):
        assert p.item("anatomic_level").option(o).input == "text"
    # satellite margin only when satellites are present
    sat = "macroscopic_satellite_lesions" if pid.endswith("bx") else "macroscopic_satellite_lesion"
    m = p.item("margin_involvement_by_satellite_present")
    assert m.label_en == "Margin Involvement by Satellite(s)"
    assert not p.is_visible(m, {sat: "not_identified", "microsatellite": "not_identified"})
    assert p.is_visible(m, {sat: "present"})
    assert p.is_visible(m, {"microsatellite": "present"})
    assert "margin_involvement_by_satellite_present" in _se_ids(p.missing_required({"microsatellite": "present"}))
    assert "margin_involvement_by_satellite_present" not in _se_ids(p.missing_required({"microsatellite": "not_identified"}))
    # regression margin only when regression is present
    r = p.item("margin_involvement_by_tumor_regression")
    assert not p.is_visible(r, {"tumor_regression": "not_identified"})
    assert p.is_visible(r, {"tumor_regression": "present"})
    assert "margin_involvement_by_tumor_regression" in _se_ids(p.missing_required({"tumor_regression": "present"}))


def test_se_melanoma_bx_optional(P):
    p = P["skin_inv_melanoma_bx"]
    for i in ("macroscopic_satellite_lesions", "lymphatic_and_or_vascular_invasion", "neurotropism"):
        assert p.item(i).required is False, i
    assert p.item("microsatellite").required is False


def test_se_melanoma_res_required_flags(P):
    p = P["skin_inv_melanoma_res"]
    for i in ("macroscopic_satellite_lesion", "t_suffix", "modified_classification", "pm_category",
              "distant_site_involved_if_applicable", "number_of_sentinel_lymph_nodes_with_tumo",
              "size_of_largest_sentinel_node_metastatic", "size_of_largest_non_sentinel_node_metast",
              "specify_in_millimeters", "specify_in_millimeters_2"):
        assert p.item(i).required is False, i
    for i in ("lymphatic_and_or_vascular_invasion", "neurotropism", "microsatellite", "pt_category", "pn_category"):
        assert p.item(i).required is True, i
    assert p.item("specify_in_millimeters").report_label
    assert p.item("specify_in_millimeters_2").report_label
    a = {"regional_lymph_node_status": "regional_lymph_nodes_present_t"}
    miss = _se_ids(p.missing_required(a))
    assert "total_number_of_lymph_nodes_with_tumor" in miss
    assert "specify_in_millimeters" not in miss and "number_of_sentinel_lymph_nodes_with_tumo" not in miss


def test_se_melanoma_res_tnm_codes(P):
    p = P["skin_inv_melanoma_res"]
    assert _se_codes(p, "pt_category") == ["pT0", "pT1a", "pT1b", "pT1", "pT2a", "pT2b", "pT2", "pT3a", "pT3b",
                                       "pT3", "pT4a", "pT4b", "pT4"]
    assert _se_codes(p, "pn_category") == ["pN0", "pN1a", "pN1b", "pN1c", "pN1", "pN2a", "pN2b", "pN2c",
                                       "pN2", "pN3a", "pN3b", "pN3c", "pN3"]
    assert _se_codes(p, "pm_category") == ["pM1a", "pM1b", "pM1c", "pM1d", "pM1"]
    # pT a/b split by ulceration (CAP): a = without, b = with ulceration
    for o in p.item("pt_category").options:
        if o.code in ("pT2a", "pT3a", "pT4a"):
            assert "without ulceration" in o.label_en, o.id
        if o.code in ("pT2b", "pT3b", "pT4b"):
            assert "with ulceration" in o.label_en and "without" not in o.label_en, o.id
    t1a = p.item("pt_category").option("pt1a_melanoma_less_than_0_8_mm")
    assert t1a is None or "0.8" in t1a.label_en


def test_se_melanoma_res_pt_thresholds_in_labels(P):
    lab = {o.code: o.label_en for o in P["skin_inv_melanoma_res"].item("pt_category").options if o.code}
    assert "less than 0.8 mm" in lab["pT1a"]
    assert "1.0 mm" in lab["pT1b"]
    assert "1.0 mm" in lab["pT2a"] and "2.0 mm" in lab["pT2a"]
    assert "2.0 mm" in lab["pT3a"] and "4.0 mm" in lab["pT3a"]
    assert "4.0 mm" in lab["pT4a"]


# ------------------------------------------------------------------ Merkel cell carcinoma
def test_se_merkel(P):
    p = P["skin_merkel"]
    mm = p.item("method_of_measurement")
    assert p.is_visible(mm, {"maximum_tumor_dimension_in_centimeters": "exact_dimension"})
    assert p.is_visible(mm, {"maximum_tumor_dimension_in_centimeters": "at_least"})
    assert not p.is_visible(mm, {"maximum_tumor_dimension_in_centimeters": "cannot_be_determined"})
    assert p.item("specify_mitotic_rate").type == "number"
    with pytest.raises(KeyError):
        p.item("second_malignancy")
    sm = p.item("combined_merkel_cell_carcinoma_does_not")
    assert sm.label_en == "Second Malignancy" and sm.required is False and sm.note == "L"
    ms = p.item("margin_involvement_by_merkel_cell_carcin")
    assert ms.type == "multi" and ms.label_en == "Margin Status" and ms.required is True
    for i in ("margin_status", "number_of_sentinel_lymph_nodes_with_tumo", "total_number_of_sentinel_lymph_node_exam",
              "size_of_largest_sentinel_node_metastatic", "size_of_largest_non_sentinel_node_metast",
              "specify_in_millimeters", "specify_in_millimeters_2", "distant_site_involved", "modified_classification",
              "t_suffix", "n_suffix", "pm_category"):
        assert p.item(i).required is False, i
    det = p.item("method_of_detection_3")
    assert p.is_visible(det, {"merkel_cell_polyoma_virus": "performed"})
    assert not p.is_visible(det, {"merkel_cell_polyoma_virus": "not_performed"})
    assert "method_of_detection_3" in _se_ids(p.missing_required({"merkel_cell_polyoma_virus": "performed"}))
    assert _se_codes(p, "pt_category") == ["pT0", "pTis", "pT1", "pT2", "pT3", "pT4"]
    assert _se_codes(p, "pn_category") == ["pN0", "pN1a(sn)", "pN1a", "pN1b", "pN1", "pN2", "pN3"]
    assert _se_codes(p, "pm_category") == ["pM1a", "pM1b", "pM1c", "pM1"]
    assert [s.note for s in p.sections if s.id == "ptnm"] == ["P"]


# ------------------------------------------------------------------ melanoma biomarkers
def test_se_melanoma_biomarkers(P):
    p = P["cp_skin_melanoma_15biomarker_1002"]
    for gene in ("braf", "nras", "kit"):
        o = _se_opts(p, f"{gene}_mutational_analysis_testing_method")
        assert "next_generation_sequencing" in o
        assert o.index("next_generation_sequencing") + 1 == o.index("next_generation_sequencing_amp")
        assert p.item(f"{gene}_assay_sensitivity").hint
    c = p.item("comment")
    assert c.label_en == "Comment(s)" and c.required is False


# ------------------------------------------------------------------ uveal melanoma
def test_se_uvea_optional_measurements(P):
    p = P["uvea_mel"]
    for i in ("specify_in_millimeters", "specify_in_millimeters_2", "specify_in_millimeters_4",
              "specify_in_millimeters_6", "distant_site_involved_if_applicable", "modified_classification",
              "t_suffix", "pm_category"):
        assert p.item(i).required is False, i
    for i in ("specify_in_millimeters_3", "specify_in_millimeters_5", "specify_in_millimeters_7",
              "specify_in_millimeters_8"):
        assert p.item(i).required is True and p.item(i).report_label, i
    a = {"tumor_size_after_sectioning": "size_can_be_determined"}
    miss = _se_ids(p.missing_required(a))
    assert {"specify_in_millimeters_3", "specify_in_millimeters_5"} <= miss
    assert "specify_in_millimeters_4" not in miss and "specify_in_millimeters_6" not in miss


def test_se_uvea_pt_groups(P):
    p = P["uvea_mel"]
    assert _se_codes(p, "pt_category") == ["pT0"]
    assert _se_codes(p, "iris") == ["pT1a", "pT1b", "pT1c", "pT1", "pT2a", "pT2b", "pT2c", "pT2", "pT3", "pT4a", "pT4b",
                                "pT4"]
    assert _se_codes(p, "ciliary_body_and_choroid") == ["pT1a", "pT1b", "pT1c", "pT1d", "pT1", "pT2a", "pT2b", "pT2c",
                                                    "pT2d", "pT2", "pT3a", "pT3b", "pT3c", "pT3d", "pT3", "pT4a",
                                                    "pT4b", "pT4c", "pT4d", "pT4e", "pT4"]
    assert _se_codes(p, "pn_category") == ["pN0", "pN1a", "pN1b", "pN1"]
    pt, iris, cb = p.item("pt_category"), p.item("iris"), p.item("ciliary_body_and_choroid")
    assert iris.required is False and cb.required is False and pt.required is True
    # nothing answered: generic pT is required
    assert "pt_category" in _se_ids(p.missing_required({}))
    # iris melanoma: generic pT and ciliary body group hidden
    a = {"iris": "pt1"}
    assert not p.is_visible(pt, a) and not p.is_visible(cb, a)
    assert "pt_category" not in _se_ids(p.missing_required(a))
    # ciliary body / choroid melanoma
    a = {"ciliary_body_and_choroid": "pt1"}
    assert not p.is_visible(pt, a) and p.is_visible(cb, a) and p.is_visible(iris, a)
    assert "pt_category" not in _se_ids(p.missing_required(a))
    assert [s.note for s in p.sections if s.id == "ptnm"] == ["F"]


# ------------------------------------------------------------------ retinoblastoma
def test_se_retinoblastoma_items(P):
    p = P["retinoblastoma"]
    for gone in ("measurement_should_include_optic_nerve_a", "anaplasia_grade"):
        with pytest.raises(KeyError):
            p.item(gone)
    assert p.item("specify_in_millimeters").hint and p.item("specify_in_millimeters").required is True
    for i in ("specify_in_millimeters_3", "specify_in_millimeters_5", "percentage_of_vitreous_cavity_occupied_b",
              "distant_site_involved_if_applicable", "modified_classification", "t_suffix", "pm_category",
              "histopathologic_features_suggesting_mycn", "histologic_grade_comment", "tumor_comment",
              "additional_findings", "rb1_gene_testing", "other_studies"):
        assert p.item(i).required is False, i
    for i in ("specify_in_millimeters_2", "specify_in_millimeters_4", "histologic_grade",
              "other_ocular_structures_involved_by_tumo", "extent_of_optic_nerve_invasion", "heritable_trait_status",
              "margin_status", "pt_category", "pn_category"):
        assert p.item(i).required is True, i
    an = p.item("grade_based_on_the_highest_level_of_anap")
    assert an.label_en == "Anaplasia Grade" and an.required is False and "30%" in an.hint
    assert _se_opts(p, "grade_based_on_the_highest_level_of_anap") == ["mild", "moderate", "severe", "cannot_be_determined"]
    assert p.item("histopathologic_features_suggesting_mycn").hint
    assert p.item("percentage_of_vitreous_cavity_occupied_b").option("specify_percentage").unit == "%"
    a = {"tumor_size_after_sectioning": "size_can_be_determined"}
    miss = _se_ids(p.missing_required(a))
    assert {"specify_in_millimeters_2", "specify_in_millimeters_4"} <= miss
    assert "specify_in_millimeters_3" not in miss and "specify_in_millimeters_5" not in miss
    assert not p.is_visible(p.item("specify_in_millimeters_2"), {"tumor_size_after_sectioning": "cannot_be_determined"})


def test_se_retinoblastoma_tnm(P):
    p = P["retinoblastoma"]
    assert _se_codes(p, "pt_category") == ["pT0", "pT1", "pT2a", "pT2b", "pT2", "pT3a", "pT3b", "pT3c", "pT3d",
                                       "pT3", "pT4"]
    assert _se_codes(p, "pn_category") == ["pN0", "pN1"]
    assert _se_codes(p, "pm_category") == ["pM1a", "pM1b", "pM1"]
    assert "pT1" in p.item("pt_category").hint
    assert [s.note for s in p.sections if s.id == "ptnm"] == ["K"]
    struct = _se_opts(p, "other_ocular_structures_involved_by_tumo")
    assert len(struct) == 21
    assert {"choroid_minimal", "choroid_massive", "sclera", "sclera_2", "sclera_3", "sclera_4", "vortex_vein",
            "orbit"} <= set(struct)
    assert _se_opts(p, "extent_of_optic_nerve_invasion") == [
        "none_identified", "anterior_to_lamina_cribrosa", "within_lamina_cribrosa", "posterior_to_lamina_cribrosa_b",
        "to_cut_end_of_optic_nerve", "other", "cannot_be_determined"]
    assert _se_opts(p, "heritable_trait_status") == ["hx_unknown_or_insufficient_evi", "h0_normal_rb1_alleles_in_blood",
                                                 "h1_bilateral_retinoblastoma_an"]


@pytest.mark.parametrize("pid", _se_MINE)
def test_se_notes_exist(P, pid):
    p = P[pid]
    for s in p.sections:
        if s.note:
            assert s.note in p.notes, (pid, s.id, s.note)
        for it in s.items:
            if it.note:
                assert it.note in p.notes, (pid, it.id, it.note)


# ====================================================================================================
# paed1
# ====================================================================================================

_p1_PAED1 = {"kidney_wilms_bx": "5.0.0.1", "kidney_wilms": "4.4.1.0", "liver_hepatoblastoma_bx": "5.0.0.1",
         "liver_hepatoblastoma": "5.0.0.1", "neuroblastoma_bx": "5.0.0.1", "neuroblastoma": "5.0.0.1"}


def _p1_ids(item):
    return [o.id for o in item.options]


def _p1_vis(p, iid, answers):
    return p.is_visible(p.item(iid), answers)


def _p1_missing(p, answers):
    return {it.id for it in p.missing_required(answers)}


# ------------------------------------------------------------------ common
@pytest.mark.parametrize("pid", sorted(_p1_PAED1))
def test_p1_reviewed_version_and_comment_optional(P, pid):
    p = P[pid]
    assert p.version == f"{_p1_PAED1[pid]}-sr2"
    assert p.auto_converted is False
    assert p.item("comment").required is False
    assert p.item("expert_consultation").required is False          # "+" in CAP
    for it in p.items():
        if it.note:
            assert it.note in p.notes, (pid, it.id, it.note)


# ------------------------------------------------------------------ Wilms biopsy
def test_p1_wilms_bx_elements(P):
    p = P["kidney_wilms_bx"]
    assert _p1_ids(p.item("procedure")) == ["core_biopsy", "incisional_biopsy", "other", "not_specified"]
    lat = p.item("specimen_laterality")
    assert lat.type == "multi" and lat.required and "obostranih" in lat.hint
    assert _p1_ids(p.item("histologic_type")) == [
        "wilms_tumor_favorable_histolog", "wilms_tumor_diffuse_anaplasia", "congenital_mesoblastic_nephrom",
        "clear_cell_sarcoma_of_kidney", "rhabdoid_tumor", "other", "malignant_neoplasm_type_cannot"]
    for iid in ("histologic_type_comment", "relevant_immunohistochemistry", "ancillary_studies", "additional_findings"):
        assert p.item(iid).required is False
    assert p.item("ancillary_studies").type == "multi"
    assert {it.id for it in p.items() if it.required} == {"procedure", "specimen_laterality", "histologic_type"}


def test_p1_wilms_bx_minimal_complete(P):
    p = P["kidney_wilms_bx"]
    a = {"procedure": "core_biopsy", "specimen_laterality": ["left"], "histologic_type": "rhabdoid_tumor"}
    assert _p1_missing(p, a) == set()
    a["histologic_type"] = "other"                                   # "Other (specify)" needs its text
    assert "histologic_type" in _p1_missing(p, a)


# ------------------------------------------------------------------ Wilms resection
def _p1_order(p):
    return [it.id for it in p.items()]


def test_p1_wilms_posttherapy_classification_replaces_tumor_extent_choice(P):
    p = P["kidney_wilms"]
    hdr = p.item("tumor_extent_header")
    assert hdr.type == "header" and hdr.note == "E" and hdr.label_en == "Tumor Extent"
    pt = p.item("tumor_extent")
    assert pt.label_en == "Posttherapy Histologic Classification of Wilms Tumor"
    assert pt.required and _p1_ids(pt) == ["cog", "siop"] and pt.note is None
    o = _p1_order(p)
    assert o.index("tumor_extent_header") < o.index("gross_or_microscopic_evidence_of_tumor_d")
    assert o.index("direct_extension_into_adjacent_organs_by") < o.index("tumor_extent") \
        < o.index("children_s_oncology_group_classification")
    assert _p1_vis(p, "children_s_oncology_group_classification", {"tumor_extent": "cog"})
    assert not _p1_vis(p, "international_society_of_pediatric_oncol", {"tumor_extent": "cog"})
    assert _p1_vis(p, "international_society_of_pediatric_oncol", {"tumor_extent": "siop"})
    assert not _p1_vis(p, "children_s_oncology_group_classification", {})
    assert "not_applicable" in _p1_ids(p.item("children_s_oncology_group_classification"))
    assert "high_risk_with_diffuse_anaplas" in _p1_ids(p.item("international_society_of_pediatric_oncol"))


def test_p1_wilms_additional_tumours_only_when_multifocal(P):
    p = P["kidney_wilms"]
    for iid in ("greatest_dimension_of_additional_tumors", "tumor_identifier",
                "greatest_dimension_of_additional_tumor_i"):
        assert not _p1_vis(p, iid, {"tumor_size": "cannot_be_determined"})
        assert not _p1_vis(p, iid, {"tumor_focality": "unifocal"})
        assert _p1_vis(p, iid, {"tumor_focality": "multifocal"})
    m = _p1_missing(p, {"tumor_focality": "multifocal"})
    assert {"tumor_identifier", "greatest_dimension_of_additional_tumor_i",
            "number_of_tumors_in_specimen_or_submitte"} <= m
    assert not {"tumor_identifier", "greatest_dimension_of_additional_tumor_i"} & _p1_missing(p, {"tumor_focality": "unifocal"})
    assert p.item("greatest_dimension_of_additional_tumor_i").unit == "mm"


def test_p1_wilms_margins_and_nodes(P):
    p = P["kidney_wilms"]
    neg = {"margin_status": "all_margins_negative_for_viabl"}
    pos = {"margin_status": "tumor_present_at_margin"}
    assert _p1_vis(p, "closest_margin_to_tumor", neg) and _p1_vis(p, "specify_in_centimeters", neg)
    assert not _p1_vis(p, "margin_involved_by_viable_or_non_viable", neg)
    assert _p1_vis(p, "margin_involved_by_viable_or_non_viable", pos) and not _p1_vis(p, "closest_margin_to_tumor", pos)
    assert p.item("specify_in_centimeters").report_label == "Udaljenost tumora od najbliže margine"
    assert "less_than_0_1_cm" in _p1_ids(p.item("specify_in_centimeters"))
    ln = {"regional_lymph_node_status": "regional_lymph_nodes_present_t"}
    assert _p1_vis(p, "number_of_lymph_nodes_with_tumor", ln) and _p1_vis(p, "number_of_lymph_nodes_examined", ln)
    assert not _p1_vis(p, "number_of_lymph_nodes_examined", {"regional_lymph_node_status": "not_applicable"})
    d = p.item("distant_site_involved_by_viable_or_non_v")
    assert d.type == "multi" and d.required and "hematogene" in d.hint


_p1_COG = "children_s_oncology_group_staging_system"
_p1_SIOP = "chemotherapy"


def test_p1_wilms_cog_staging(P):
    p = P["kidney_wilms"]
    assert "international_society_of_pediatric_oncol_2" not in _p1_order(p)   # truncated header artefact removed
    cog = {"staging_system": "cog"}
    assert _p1_vis(p, _p1_COG, cog) and not _p1_vis(p, _p1_SIOP, cog)
    assert "local_stage_ii" in _p1_ids(p.item(_p1_COG)) and "local_stage_iii" in _p1_ids(p.item(_p1_COG))
    # Stage II / III: "Select all that apply" criteria
    c2, c3 = p.item("cog_local_stage_ii_criteria"), p.item("cog_local_stage_iii_criteria")
    assert c2.type == c3.type == "multi" and c2.required and c3.required
    assert len(c2.options) == 5 and len(c3.options) == 7
    assert not _p1_vis(p, "cog_local_stage_ii_criteria", {**cog, _p1_COG: "local_stage_i_tumor_limited_to"})
    a = {**cog, _p1_COG: "local_stage_ii"}
    assert _p1_vis(p, "cog_local_stage_ii_criteria", a) and not _p1_vis(p, "cog_local_stage_iii_criteria", a)
    assert "cog_local_stage_ii_criteria" in _p1_missing(p, a)
    a = {**cog, _p1_COG: "local_stage_iii"}
    assert _p1_vis(p, "cog_local_stage_iii_criteria", a)
    # right / left kidney stage only for stage V
    for st in ("local_stage_i_tumor_limited_to", "stage_iv_metastatic_disease", "local_stage_ii"):
        for iid in ("right_kidney_stage", "left_kidney_stage", "specify"):
            assert not _p1_vis(p, iid, {**cog, _p1_COG: st})
    a = {**cog, _p1_COG: "stage_v_bilateral_renal_involv"}
    assert _p1_vis(p, "right_kidney_stage", a) and _p1_vis(p, "left_kidney_stage", a)
    assert {"right_kidney_stage", "left_kidney_stage"} <= _p1_missing(p, a)
    assert not _p1_vis(p, "right_kidney_stage_2", a)
    assert "Svaku stranu" in p.item("specify").hint
    assert "Lokalni stadijum I zahteva" in p.item(_p1_COG).hint


def test_p1_wilms_siop_staging(P):
    p = P["kidney_wilms"]
    s = p.item(_p1_SIOP)
    assert s.label_en == ("International Society of Pediatric Oncology Staging for Wilms Tumor Treated with "
                          "Preoperative Chemotherapy")
    assert {"stage_ii", "stage_iii", "stage_iv"} <= set(_p1_ids(s))
    siop = {"staging_system": "siop"}
    assert _p1_vis(p, _p1_SIOP, siop) and not _p1_vis(p, _p1_COG, siop)
    for st, crit, n in (("stage_ii", "siop_stage_ii_criteria", 4), ("stage_iii", "siop_stage_iii_criteria", 8),
                        ("stage_iv", "siop_stage_iv_criteria", 2)):
        it = p.item(crit)
        assert it.type == "multi" and it.required and len(it.options) == n
        assert _p1_vis(p, crit, {**siop, _p1_SIOP: st})
        assert not _p1_vis(p, crit, {**siop, _p1_SIOP: "stage_i_tumor_is_limited_to_th"})
        assert not _p1_vis(p, crit, {"staging_system": "cog", _p1_SIOP: st})
    a = {**siop, _p1_SIOP: "stage_v_bilateral_renal_involv"}
    for iid in ("right_kidney_stage_2", "left_kidney_stage_2", "specify_2", "each_side_should_be_staged_separately_in"):
        assert _p1_vis(p, iid, a)
        assert not _p1_vis(p, iid, {**siop, _p1_SIOP: "stage_iv"})
    assert not _p1_vis(p, "right_kidney_stage", a)


def test_p1_wilms_resection_complete_case(P):
    p = P["kidney_wilms"]
    a = {"procedure": "radical_nephrectomy", "other_tissue_received": ["not_applicable"],
         "nephrectomy_weight": "specify_in_grams", "nephrectomy_weight:specify_in_grams": "350",
         "specimen_laterality": ["right"], "histologic_type": "wilms_tumor_favorable_non_anap",
         "tumor_size": "greatest_dimension_in_centimet", "tumor_size:greatest_dimension_in_centimet": "95",
         "tumor_focality": "unifocal", "gross_or_microscopic_evidence_of_tumor_d": "not_identified",
         "renal_sinus_involvement_by_viable_tumor": "not_identified",
         "extra_renal_vascular_involvement": "not_identified",
         "extension_beyond_renal_capsule_by_viable": "not_identified",
         "direct_extension_into_adjacent_organs_by": "not_identified",
         "tumor_extent": "cog", "children_s_oncology_group_classification": "not_applicable",
         "margin_status": "all_margins_negative_for_viabl", "closest_margin_to_tumor": ["ureteral"],
         "closest_margin_to_tumor:ureteral": "distalni ureter",
         "specify_in_centimeters": "exact_distance", "specify_in_centimeters:exact_distance": "12",
         "regional_lymph_node_status": "regional_lymph_nodes_present_a",
         "number_of_lymph_nodes_examined": "exact_number", "number_of_lymph_nodes_examined:exact_number": "3",
         "distant_site_involved_by_viable_or_non_v": ["not_applicable"],
         "staging_system": "cog", _p1_COG: "local_stage_i_tumor_limited_to"}
    assert _p1_missing(p, a) == set()


# ------------------------------------------------------------------ hepatoblastoma
_p1_HB = ["liver_hepatoblastoma_bx", "liver_hepatoblastoma"]


@pytest.mark.parametrize("pid", _p1_HB)
def test_p1_hb_histologic_type_afp_ini1(P, pid):
    p = P[pid]
    ht = p.item("ancillary_studies_may_be_performed_to_cl")
    assert ht.label_en == "Histologic Type" and ht.required and ht.note == "C"
    assert "dodatne analize" in ht.hint
    assert len(ht.options) == 10 and _p1_ids(ht)[-1] == "hepatocellular_neoplasm_nos"
    afp = p.item("level_at_time_of_diagnosis_may_be_progno")
    assert afp.label_en == "Serum Alpha-Fetoprotein (AFP) Level at Diagnosis" and afp.required
    assert _p1_ids(afp) == ["less_than_100_ng_ml", "100_ng_ml_1_2_million_ng_ml", "greater_than_1_2_million_ng_ml",
                        "not_known"]
    assert "serum_alpha_fetoprotein_level_at_diagnos" not in [it.id for it in p.items()]
    ini = p.item("ini_1_ihc")
    assert ini.required and ini.label_en == "INI-1 IHC"
    assert _p1_ids(ini) == ["not_performed", "pending", "expression_retained", "expression_lost", "cannot_be_determined"]
    assert ini.option("cannot_be_determined").input == "text"
    assert "ini_1_ihc" not in [s.id for s in p.sections]               # artefact section gone
    sec = next(s for s in p.sections if any(i.id == "ini_1_ihc" for i in s.items))
    ordered = [i.id for i in sec.items]
    assert sec.id == "special_studies"
    assert ordered.index("beta_catenin_ihc") < ordered.index("glypican_3_ihc") < ordered.index("ini_1_ihc") \
        < ordered.index("other_ancillary_studies")
    assert p.item("beta_catenin_ihc").required and not p.item("glypican_3_ihc").required
    assert not _p1_vis(p, "pattern_of_glypican_3_ihc_staining", {"glypican_3_ihc": "negative"})
    assert _p1_vis(p, "pattern_of_glypican_3_ihc_staining", {"glypican_3_ihc": "positive"})
    assert "ini_1_ihc" in _p1_missing(p, {})


def test_p1_hb_resection_post_treatment_type(P):
    p = P["liver_hepatoblastoma"]
    pt = p.item("ancillary_studies_may_be_performed_to_cl_2")
    assert pt.label_en == "Post Treatment Histologic Type" and pt.required and pt.note == "D"
    assert _p1_ids(pt)[0] == "not_applicable" and _p1_ids(pt)[-1] == "no_viable_tumor"
    for v in ("no_known_preoperative_therapy", "not_specified"):
        assert not _p1_vis(p, "ancillary_studies_may_be_performed_to_cl_2", {"preoperative_treatment": v})
        assert "ancillary_studies_may_be_performed_to_cl_2" not in _p1_missing(p, {"preoperative_treatment": v})
    a = {"preoperative_treatment": "preoperative_therapy_given"}
    assert _p1_vis(p, "ancillary_studies_may_be_performed_to_cl_2", a) and _p1_vis(p, "post_treatment_histologic_type", a)
    assert "ancillary_studies_may_be_performed_to_cl_2" in _p1_missing(p, a)


def test_p1_hb_resection_treatment_effect_margins_metastasis(P):
    p = P["liver_hepatoblastoma"]
    te = p.item("to_include_necrosis_fibrosis_and_other_t")
    assert te.label_en == "Treatment Effect" and te.required is False and "nekrozu" in te.hint
    assert not p.item("treatment_effect").required
    assert p.item("percentage_of_treatment_effect").option("specify_percentage").unit == "%"
    assert _p1_vis(p, "percentage_of_treatment_effect", {"to_include_necrosis_fibrosis_and_other_t": "present"})
    for it in ("macroscopic_extent_of_tumor", "macroscopic_vascular_invasion", "microscopic_lymphatic_and_or_vascular_in",
               "histologic_type_comment", "tumor_comment", "margin_comment"):
        assert p.item(it).required is False
    ms = p.item("resection_margin_status")
    assert _p1_ids(ms)[:4] == ["all_resection_margins_negative", "tumor_present_at_margin",
                           "tumor_present_at_resection_mar", "tumor_present_at_resection_mar_2"]
    for v in ("tumor_present_at_margin", "tumor_present_at_resection_mar", "tumor_present_at_resection_mar_2"):
        assert _p1_vis(p, "resection_margin_involved_by_tumor", {"resection_margin_status": v})
        assert not _p1_vis(p, "closest_resection_margin_to_tumor", {"resection_margin_status": v})
    neg = {"resection_margin_status": "all_resection_margins_negative"}
    assert _p1_vis(p, "closest_resection_margin_to_tumor", neg) and _p1_vis(p, "specify_in_centimeters", neg)
    assert p.item("capsular_surface_status").required
    d = "distant_site_involved_if_applicable"
    for v in (["not_applicable"], ["cannot_be_determined"], []):
        assert not _p1_vis(p, "histologic_type_present_in_distant_metas", {d: v})
    for v in (["inferior_phrenic_lymph_node"], ["caval_region_lymph_node", "other"]):
        assert _p1_vis(p, "histologic_type_present_in_distant_metas", {d: v})
    assert not p.item("histologic_type_present_in_distant_metas").required
    assert _p1_vis(p, "histologic_type_present_in_involved_node",
               {"regional_lymph_node_status": "regional_lymph_nodes_present_t"})


# ------------------------------------------------------------------ neuroblastoma
_p1_NB = ["neuroblastoma_bx", "neuroblastoma"]
_p1_AGES = ["less_than_18_months", "greater_than_or_equal_to_18_mo", "greater_than_or_equal_to_5_yea"]


@pytest.mark.parametrize("pid", _p1_NB)
def test_p1_nb_differentiation_mki_mycn(P, pid):
    p = P[pid]
    assert _p1_ids(p.item("patient_age")) == _p1_AGES and p.item("patient_age").required
    dd = p.item("report_neuroblastic_component_if_not_pre")
    assert dd.label_en.startswith("Degree of Differentiation") and dd.required and "nije prethodno lečen" in dd.hint
    assert {"undifferentiated", "poorly_differentiated", "differentiating", "not_applicable"} <= set(_p1_ids(dd))
    mki = p.item("report_neuroblastic_component_if_not_pre_2")
    assert mki.label_en == "Mitotic-Karyorrhectic Index (MKI)" and mki.required
    assert {"low", "intermediate", "high", "not_applicable", "cannot_be_determined"} == set(_p1_ids(mki))
    assert "mycn_amplification_status" not in [it.id for it in p.items()]
    my = p.item("results_of_mycn_amplification_informatio")
    assert my.label_en == "MYCN Amplification Status" and my.required
    assert _p1_vis(p, "results_of_mycn_amplification_informatio", {})
    assert _p1_vis(p, "results_of_mycn_amplification_informatio", {"histologic_type": "neuroblastoma"})
    assert not _p1_vis(p, "results_of_mycn_amplification_informatio", {"histologic_type": "ganglioneuroma"})
    assert "results_of_mycn_amplification_informatio" not in _p1_missing(p, {"histologic_type": "ganglioneuroma"})
    assert "results_of_mycn_amplification_informatio" in _p1_missing(p, {"histologic_type": "neuroblastoma"})
    gnb = {"histologic_type": "ganglioneuroblastoma_nodular_s"}
    assert _p1_vis(p, "number_of_nodules", gnb) and _p1_vis(p, "nodular_subtype", gnb)
    assert not _p1_vis(p, "number_of_nodules", {"histologic_type": "neuroblastoma"})
    assert "najnepovoljnijeg" in p.item("number_of_nodules").hint
    assert "koštane srži" in p.item("international_neuroblastoma_pathology_cl").hint
    for iid in ("tissue_allocation", "molecular_genetic_studies", "method_for_molecular_genetic_studies",
                "other_ancillary_studies", "additional_findings", "histologic_type_comment", "tumor_comment"):
        assert p.item(iid).required is False


def test_p1_nb_resection_specific(P):
    p = P["neuroblastoma"]
    for gn in ("ganglioneuroma_maturing", "ganglioneuroma_mature"):
        assert not _p1_vis(p, "results_of_mycn_amplification_informatio", {"histologic_type": gn})
    assert "treated_neuroblastoma_neurobla" in _p1_ids(p.item("histologic_type"))
    te = p.item("treatment_effect")
    assert not te.required and "sazrevanje" in te.hint
    for iid in ("percentage_of_treatment_effect", "percentage_of_therapy_induced_maturation"):
        assert p.item(iid).option("specify_percentage").unit == "%"
        assert _p1_vis(p, iid, {"treatment_effect": "present"}) and not _p1_vis(p, iid, {"treatment_effect": "not_identified"})
    assert _p1_ids(p.item("international_neuroblastoma_pathology_cl"))[0] == "not_applicable"
    assert "not_applicable" in _p1_ids(p.item("results_of_mycn_amplification_informatio"))


# --- INPC (Note G / H, table 1): age-linked favourable / unfavourable histology ---------------------------------
def _p1_inpc_favourable(diff, mki, age):
    """INPC for neuroblastoma (and the neuroblastic nodule of nodular ganglioneuroblastoma)."""
    if diff == "undifferentiated":
        return False
    if age == "<18m":
        return mki in ("low", "intermediate")
    if age == "18m-5y":
        return diff == "differentiating" and mki == "low"
    return False                                       # >= 5 years: any subtype, any MKI


def _p1_parse_inpc(label_en):
    head, _, body = label_en.partition(" – ")
    fav = head.startswith("Favorable")
    b = body.lower()
    kind = ("gnb_nodular" if b.startswith("ganglioneuroblastoma, nodular") else
            "gnb_intermixed" if b.startswith("ganglioneuroblastoma, intermixed") else
            "gn" if b.startswith("ganglioneuroma") else "nb")
    diffs = {d for d in ("undifferentiated", "poorly differentiated", "differentiating") if d in b}
    diffs = {d.replace("poorly differentiated", "poorly_differentiated") for d in diffs} or None
    if "any mki" in b or "mki" not in b:
        mkis = {"low", "intermediate", "high"}
    else:
        m = re.search(r"(low or intermediate|low|intermediate|high) mki", b).group(1)
        mkis = {"low or intermediate": {"low", "intermediate"}}.get(m, {m})
    if "any age" in b or "old" not in b and "month" not in b and "year" not in b:
        ages = {"<18m", "18m-5y", ">=5y"}
    elif "less than 18 months" in b:
        ages = {"<18m"}
    elif "less than 5 years" in b:
        ages = {"<18m", "18m-5y"}
    elif re.search(r"greater than (or equal to )?18 months", b):
        ages = {"18m-5y", ">=5y"}                        # CAP writes both "> 18" and ">= 18"; age bands are <18 / >=18
    elif re.search(r"greater than (or equal to )?5 years", b):
        ages = {">=5y"}
    else:
        raise AssertionError(label_en)
    return fav, kind, diffs, mkis, ages


@pytest.mark.parametrize("pid", _p1_NB)
def test_p1_nb_inpc_options_cover_every_combination_once(P, pid):
    p = P[pid]
    it = p.item("international_neuroblastoma_pathology_cl")
    parsed = {o.id: _p1_parse_inpc(o.label_en) for o in it.options if " – " in o.label_en}
    assert len(parsed) == 20
    for kind in ("nb", "gnb_nodular"):
        for diff, mki, age in itertools.product(("undifferentiated", "poorly_differentiated", "differentiating"),
                                                ("low", "intermediate", "high"), ("<18m", "18m-5y", ">=5y")):
            hits = [oid for oid, (fav, k, ds, ms, ag) in parsed.items()
                    if k == kind and diff in ds and mki in ms and age in ag]
            assert len(hits) == 1, (pid, kind, diff, mki, age, hits)
            assert parsed[hits[0]][0] == _p1_inpc_favourable(diff, mki, age), (pid, kind, diff, mki, age, hits)
    for kind in ("gnb_intermixed", "gn"):                # favourable at any age
        hits = [oid for oid, v in parsed.items() if v[1] == kind]
        assert len(hits) == 1 and parsed[hits[0]][0] is True and parsed[hits[0]][4] == {"<18m", "18m-5y", ">=5y"}
    assert it.required


def test_p1_nb_bx_inpc_insufficient_material(P):
    it = P["neuroblastoma_bx"].item("international_neuroblastoma_pathology_cl")
    assert _p1_ids(it)[-1] == "cannot_be_determined_secondary"
    assert all(o.label_en.endswith(", as sampled") or ", as sampled – " in o.label_en
               for o in it.options if " – " in o.label_en)


# ====================================================================================================
# paed2
# ====================================================================================================

_p2_IDS = ["pnet_ewing_bx", "pnet_ewing", "rhabdomyosarcoma_bx", "rhabdomyosarcoma", "exgonad_gct_bx", "exgonad_gct"]


def _p2_opts(p, iid):
    return [o.id for o in p.item(iid).options]


def _p2_missing(p, answers):
    return {it.id for it in p.missing_required(answers)}


def _p2_visible(p, iid, answers):
    return p.is_visible(p.item(iid), answers)


# ------------------------------------------------------------------ all six
@pytest.mark.parametrize("pid", _p2_IDS)
def test_p2_reviewed_version_and_comment_optional(P, pid):
    p = P[pid]
    assert p.version == "5.0.0.1-sr2" and not p.auto_converted
    assert p.item("comment").required is False


@pytest.mark.parametrize("pid", _p2_IDS)
def test_p2_no_tnm_codes(P, pid):
    # none of these pediatric protocols uses AJCC pT/pN/pM categories (IRS/COG/Moran-Suster instead)
    assert not [o.id for it in P[pid].items() for o in it.options if o.code]


@pytest.mark.parametrize("pid", _p2_IDS)
def test_p2_notes_exist(P, pid):
    p = P[pid]
    for it in p.items():
        if it.note:
            assert it.note in p.notes, (pid, it.id)


@pytest.mark.parametrize("pid", _p2_IDS)
def test_p2_expert_consultation_optional(P, pid):
    assert P[pid].item("expert_consultation").required is False


@pytest.mark.parametrize("pid", ["pnet_ewing_bx", "pnet_ewing", "rhabdomyosarcoma_bx", "rhabdomyosarcoma",
                                 "exgonad_gct"])
def test_p2_distance_choice_reported_as_distance(P, pid):
    it = P[pid].item("specify_in_centimeters")
    assert it.report_label == "Udaljenost tumora od najbliže margine"
    assert P[pid].item("specify_in_centimeters").option("exact_distance").unit == "mm"


# ------------------------------------------------------------------ Ewing sarcoma
def test_p2_pnet_bx_margins_flow(P):
    p = P["pnet_ewing_bx"]
    neg = {"margin_status": "all_margins_negative_for_tumor"}
    assert _p2_visible(p, "closest_margin_to_tumor", neg) and _p2_visible(p, "specify_in_centimeters", neg)
    assert not _p2_visible(p, "margin_involved_by_tumor", neg)
    pos = {"margin_status": "tumor_present_at_margin"}
    assert _p2_visible(p, "margin_involved_by_tumor", pos) and not _p2_visible(p, "closest_margin_to_tumor", pos)
    na = {"margin_status": "not_applicable"}
    assert not {"closest_margin_to_tumor", "specify_in_centimeters", "margin_involved_by_tumor"} & _p2_missing(p, na)
    assert {"closest_margin_to_tumor", "specify_in_centimeters"} <= _p2_missing(p, neg)


def test_p2_pnet_bx_core_elements(P):
    p = P["pnet_ewing_bx"]
    for iid in ("procedure", "tumor_site", "tumor_size", "lymphatic_and_or_vascular_invasion", "margin_status",
                "cytogenetic_findings", "method_for_cytogenetic_studies"):
        assert p.item(iid).required, iid
    for iid in ("immunohistochemistry", "additional_findings", "margin_comment", "additional_dimension_in_centimeters"):
        assert not p.item(iid).required, iid
    assert not _p2_visible(p, "additional_dimension_in_centimeters", {"tumor_size": "not_applicable"})
    assert _p2_visible(p, "additional_dimension_in_centimeters", {"tumor_size": "greatest_dimension_in_centimet"})


def test_p2_pnet_resection_treatment_effect(P):
    p = P["pnet_ewing"]
    te = p.item("treatment_effect_includes_necrosis_fibro")
    assert te.label == "Efekat terapije" and te.required and te.note == "E" and "nekrozu" in te.hint
    assert _p2_opts(p, "treatment_effect_includes_necrosis_fibro") == [
        "not_applicable", "not_identified", "present", "cannot_be_determined"]
    pct = p.item("percentage_of_treatment_effect")
    assert pct.option("specify_percentage").unit == "%"
    assert not _p2_visible(p, "percentage_of_treatment_effect", {"treatment_effect_includes_necrosis_fibro": "not_identified"})
    a = {"treatment_effect_includes_necrosis_fibro": "present"}
    assert _p2_visible(p, "percentage_of_treatment_effect", a) and "percentage_of_treatment_effect" in _p2_missing(p, a)


def test_p2_pnet_resection_fixes(P):
    p = P["pnet_ewing"]
    assert "poseban protokol" in p.item("multiple_primary_sites").hint
    assert p.item("number_of_lymph_nodes_examined").option("number_cannot_be_determined").input == "text"
    hdr = p.item("ptnm_ajcc_optional")
    assert hdr.type == "header" and hdr.note == "G" and not hdr.required
    assert p.item("site_involved_by_direct_tumor_extension").type == "multi"
    assert p.item("preresection_treatment").type == "multi" and p.item("preresection_treatment").required


def test_p2_pnet_resection_lymph_nodes(P):
    p = P["pnet_ewing"]
    assert not _p2_visible(p, "number_of_lymph_nodes_examined", {"regional_lymph_node_status": "not_applicable"})
    a = {"regional_lymph_node_status": "regional_lymph_nodes_present_t"}
    assert {"number_of_lymph_nodes_with_tumor", "number_of_lymph_nodes_examined"} <= _p2_missing(p, a)
    b = {"regional_lymph_node_status": "regional_lymph_nodes_present_a"}
    assert _p2_visible(p, "number_of_lymph_nodes_examined", b) and not _p2_visible(p, "number_of_lymph_nodes_with_tumor", b)


# ------------------------------------------------------------------ rhabdomyosarcoma
@pytest.mark.parametrize("proc,shown", [("core_needle_biopsy", False), ("incisional_biopsy", False),
                                        ("excisional_biopsy", True), ("other", True)])
def test_p2_rms_bx_size_and_margins_only_for_excision(P, proc, shown):
    p = P["rhabdomyosarcoma_bx"]
    a = {"procedure": proc}
    for iid in ("tumor_size", "margin_status"):
        assert p.item(iid).required
        assert _p2_visible(p, iid, a) is shown
        assert (iid in _p2_missing(p, a)) is shown


def test_p2_rms_bx_margin_children_collapse_for_core_biopsy(P):
    p = P["rhabdomyosarcoma_bx"]
    a = {"procedure": "core_needle_biopsy", "margin_status": "all_margins_negative_for_tumor"}
    assert not _p2_visible(p, "specify_in_centimeters", a) and not _p2_visible(p, "closest_margin_to_tumor", a)
    a["procedure"] = "excisional_biopsy"
    assert _p2_visible(p, "specify_in_centimeters", a) and _p2_visible(p, "closest_margin_to_tumor", a)
    assert "less_than_1_cm" in _p2_opts(p, "specify_in_centimeters")


@pytest.mark.parametrize("pid", ["rhabdomyosarcoma_bx", "rhabdomyosarcoma"])
def test_p2_rms_gene_fusion_method_always_asked(P, pid):
    p = P[pid]
    for ans in ("not_performed", "no_foxo1_rearrangement", "foxo1_rearrangement_present_fo", "other"):
        a = {"gene_fusion_studies": ans}
        assert _p2_visible(p, "method_for_gene_fusion_studies", a)
        assert "method_for_gene_fusion_studies" in _p2_missing(p, a)
    assert p.item("method_for_gene_fusion_studies").options[0].id == "not_applicable"
    gf = p.item("gene_fusion_studies")
    assert gf.option("foxo1_rearrangement_present_fo").label.endswith("rearanžiranje gena FOXO1-PAX3")


@pytest.mark.parametrize("pid", ["rhabdomyosarcoma_bx", "rhabdomyosarcoma"])
def test_p2_rms_molecular_method_follows_results(P, pid):
    p = P[pid]
    assert not p.item("molecular_genetic_studies").required
    assert not p.item("method_for_molecular_genetic_studies").required
    assert not _p2_visible(p, "method_for_molecular_genetic_studies", {"molecular_genetic_studies": ["not_performed"]})
    assert not _p2_visible(p, "method_for_molecular_genetic_studies", {"molecular_genetic_studies": ["pending"]})
    assert _p2_visible(p, "method_for_molecular_genetic_studies", {"molecular_genetic_studies": ["dicer1_mutation"]})
    assert _p2_visible(p, "method_for_molecular_genetic_studies", {"molecular_genetic_studies": ["other"]})


def test_p2_rms_resection_irs_clinical_group_is_one_question(P):
    p = P["rhabdomyosarcoma"]
    irs = p.item("the_intergroup_rhabdomyosarcoma_study_po")
    assert irs.required and irs.note == "H" and "pre lečenja" in irs.hint
    assert _p2_opts(p, "the_intergroup_rhabdomyosarcoma_study_po") == [
        "not_applicable", "cannot_be_assessed",
        "group_ia_localized_tumor_confi", "group_ib_localized_tumor_infil",
        "group_iia_localized_tumor_gros", "group_iib_locally_extensive_tu", "group_iic_locally_extensive_tu",
        "group_iiia_localized_or_locall", "group_iiib_localized_or_locall", "group_iv_any_size_primary_tumo"]
    ids = {it.id for it in p.items()}
    assert not {"group_i", "group_ii", "group_iii", "group_iv"} & ids
    m = _p2_missing(p, {"the_intergroup_rhabdomyosarcoma_study_po": "group_iia_localized_tumor_gros"})
    assert "the_intergroup_rhabdomyosarcoma_study_po" not in m


def test_p2_rms_resection_modified_stage(P):
    p = P["rhabdomyosarcoma"]
    st = p.item("modified_site_size_metastasis_staging_fo")
    assert st.required and st.hint
    assert _p2_opts(p, "modified_site_size_metastasis_staging_fo") == [
        "not_applicable", "cannot_be_assessed", "stage_i_and_tumor_metastatic_t", "stage_ii_and_tumor_size_less_t",
        "stage_iii", "stage_iv"]
    assert "50 mm" in st.option("stage_ii_and_tumor_size_less_t").label
    assert not _p2_visible(p, "stage_iii_findings", {"modified_site_size_metastasis_staging_fo": "stage_iv"})
    a = {"modified_site_size_metastasis_staging_fo": "stage_iii"}
    assert _p2_visible(p, "stage_iii_findings", a) and "stage_iii_findings" in _p2_missing(p, a)


def test_p2_rms_resection_treatment_effect_optional(P):
    p = P["rhabdomyosarcoma"]
    assert not p.item("treatment_effect").required
    for iid in ("percentage_of_treatment_effect", "percentage_of_therapy_induced_cytodiffer"):
        assert not p.item(iid).required
        assert p.item(iid).option("specify_percentage").unit == "%"
        assert not _p2_visible(p, iid, {"treatment_effect": "not_identified"})
        assert _p2_visible(p, iid, {"treatment_effect": "present"})


def test_p2_rms_resection_core(P):
    p = P["rhabdomyosarcoma"]
    for iid in ("preoperative_treatment", "procedure", "tumor_site", "tumor_size", "histologic_type", "anaplasia",
                "margin_status", "regional_lymph_node_status", "distant_site_involved_if_applicable",
                "gene_fusion_studies"):
        assert p.item(iid).required, iid
    assert _p2_opts(p, "tumor_site") == _p2_opts(P["rhabdomyosarcoma_bx"], "tumor_site")


# ------------------------------------------------------------------ extragonadal germ cell tumour
@pytest.mark.parametrize("pid", ["exgonad_gct_bx", "exgonad_gct"])
def test_p2_gct_histologic_type_selector(P, pid):
    """CAP Histologic Type is one answer; the converter split it into a teratoma and a malignant germ cell question,
    both required. A required group selector comes first; each group question is required only when ticked."""
    p = P[pid]
    sel = p.item("histologic_type_group")
    assert sel.required and [o.id for o in sel.options] == ["teratoma", "malignant_germ_cell"]
    m = _p2_missing(p, {})
    assert "histologic_type_group" in m and not {"teratoma", "malignant_germ_cell"} & m
    a = {"histologic_type_group": ["teratoma"]}
    assert "teratoma" in _p2_missing(p, a) and not _p2_visible(p, "malignant_germ_cell", a)
    a["teratoma"] = "mature_teratoma"
    assert not {"histologic_type_group", "teratoma", "malignant_germ_cell"} & _p2_missing(p, a)
    b = {"histologic_type_group": ["malignant_germ_cell"], "malignant_germ_cell": "yolk_sac_tumor"}
    assert not _p2_visible(p, "teratoma", b) and not {"teratoma", "malignant_germ_cell"} & _p2_missing(p, b)
    assert "cannot_be_determined" in _p2_opts(p, "malignant_germ_cell")
    # old draft (answer under a group id, no selector): opens, prints, asks for the selector once
    old = {"malignant_germ_cell": "yolk_sac_tumor"}
    assert "histologic_type_group" in _p2_missing(p, old)
    p.render_text(old)


@pytest.mark.parametrize("pid", ["exgonad_gct_bx", "exgonad_gct"])
def test_p2_gct_immature_teratoma_percentage(P, pid):
    p = P[pid]
    it = p.item("percentage_of_teratoma_composed_of_immat")
    assert it.required and it.option("specify_percentage").unit == "%"
    g = {"histologic_type_group": ["teratoma"]}
    assert not _p2_visible(p, it.id, {**g, "teratoma": "mature_teratoma"})
    a = {**g, "teratoma": "immature_teratoma"}
    assert _p2_visible(p, it.id, a) and it.id in _p2_missing(p, a)
    assert p.item("histologic_grade").required
    assert _p2_opts(p, "histologic_grade") == ["not_applicable", "1", "2", "3", "cannot_be_determined"]


@pytest.mark.parametrize("pid,cyto,markers", [("exgonad_gct_bx", "G", "H"), ("exgonad_gct", "K", "L")])
def test_p2_gct_special_studies_notes_and_optional(P, pid, cyto, markers):
    p = P[pid]
    assert p.item("cytogenetic_studies").note == cyto
    assert p.item("immunohistochemistry").note == markers and p.item("serologic_markers").note == markers
    for iid in ("sall4_ihc", "oct3_4_ihc", "cd30_ihc", "afp_ihc", "glypican_3_ihc", "beta_hcg_ihc", "lin28_ihc",
                "cd117_ihc", "d2_40_ihc", "results_of_cytogenetic_studies", "serologic_marker_testing",
                "associated_syndrome", "germ_cell_associated_hematologic_maligna", "lymphatic_and_or_vascular_invasion",
                "perineural_invasion"):
        assert not p.item(iid).required, iid
    assert _p2_opts(p, "patient_age") == ["congenital_neonatal", "childhood_pre_pubertal", "post_pubertal_adult"]
    assert p.item("patient_age").required


def test_p2_gct_resection_treatment_effect(P):
    p = P["exgonad_gct"]
    te = p.item("to_include_necrosis_fibrosis_and_other_t")
    assert te.label == "Efekat terapije" and not te.required and te.note == "G" and "nekrozu" in te.hint
    assert not p.item("treatment_history").required
    pcts = ("percentage_of_residual_viable_tumor", "percentage_of_necrosis", "percentage_of_stroma")
    for iid in pcts:
        assert p.item(iid).option("specify_percentage").unit == "%"
        assert not _p2_visible(p, iid, {"to_include_necrosis_fibrosis_and_other_t": "not_identified"})
    a = {"to_include_necrosis_fibrosis_and_other_t": "present"}
    m = _p2_missing(p, a)
    assert "percentage_of_residual_viable_tumor" in m           # core inside the optional element
    assert not {"percentage_of_necrosis", "percentage_of_stroma"} & m
    assert not {"to_include_necrosis_fibrosis_and_other_t"} & _p2_missing(p, {})


def test_p2_gct_resection_margins_optional_children(P):
    p = P["exgonad_gct"]
    a = {"margin_status": "all_margins_negative_for_tumor"}
    assert _p2_visible(p, "specify_in_centimeters", a) and _p2_visible(p, "closest_margin_to_tumor", a)
    assert not {"specify_in_centimeters", "closest_margin_to_tumor"} & _p2_missing(p, a)
    assert "less_than_0_1_cm" in _p2_opts(p, "specify_in_centimeters")
    assert _p2_opts(p, "margin_status")[-1] == "not_applicable"


@pytest.mark.parametrize("sites,shown", [(["liver"], True), (["intrathoracic_organ_or_site"], True),
                                         (["other_extrathoracic_organ_or_s"], True), (["not_applicable"], False),
                                         (["cannot_be_determined"], False)])
def test_p2_gct_resection_distant_metastasis_details(P, sites, shown):
    p = P["exgonad_gct"]
    a = {"distant_site_involved_if_applicable": sites}
    for iid in ("size_of_largest_distant_metastasis", "histologic_type_present_in_distant_metas"):
        assert _p2_visible(p, iid, a) is shown
        assert not p.item(iid).required


def test_p2_gct_resection_nodes_and_staging(P):
    p = P["exgonad_gct"]
    a = {"regional_lymph_node_status": "regional_lymph_nodes_present_t"}
    m = _p2_missing(p, a)
    assert {"number_of_lymph_nodes_with_tumor", "nodal_site_with_tumor_if_known", "number_of_lymph_nodes_examined"} <= m
    assert "histologic_type_present_in_involved_node" not in m
    cog = p.item("children_s_oncology_group_staging_for_an")
    ms = p.item("moran_and_suster_proposed_clinical_stagi")
    assert not cog.required and cog.hint and not ms.required and "postpubertet" in ms.hint
    assert _p2_opts(p, "children_s_oncology_group_staging_for_an")[-1] == "staging_not_assigned"
    assert _p2_opts(p, "moran_and_suster_proposed_clinical_stagi") == [
        "stage_i_well_circumscribed_tum", "stage_ii_tumor_confined_to_the", "stage_iii_tumor_with_metastase",
        "stage_iiia_with_metastases_to", "stage_iiib_with_extrathoracic", "staging_not_assigned"]
    for iid in ("microscopic_coccyx_involvement", "tumor_size", "procedure"):
        assert p.item(iid).required
    assert not p.item("tumor_extent").required


# ====================================================================================================
# endo_cns_autopsy
# ====================================================================================================

_ea_IDS = {"tumor_bx": "1.0.1.0", "tumor": "1.1.0.0", "autopsy_adult_cns": "1.0.0.0", "adrenal": "4.3.1.0",
       "paragang_pheochrom": "1.0.0.0", "pituitary_net": "1.0.0.0", "centralnervoussystem_bx_res": "1.0.0.1",
       "autopsy_adult": "1.0.0.0"}


def _ea_raw(pid):
    return json.loads((ROOT / "protocols" / f"cap_{pid}.json").read_text(encoding="utf-8"))


def _ea_ids(p):
    return {it.id for it in p.items()}


def _ea_opts(p, iid):
    return [o.id for o in p.item(iid).options]


def _ea_codes(p, iid):
    return [o.code for o in p.item(iid).options if o.code]


def _ea_visible(p, iid, answers):
    return p.is_visible(p.item(iid), answers)


# ------------------------------------------------------------------ all eight
@pytest.mark.parametrize("pid", list(_ea_IDS))
def test_ea_checked_whole_version_and_format(P, pid):
    d = _ea_raw(pid)
    assert d["version"] == _ea_IDS[pid] + "-sr2" and d["auto_converted"] is False
    text = (ROOT / "protocols" / f"cap_{pid}.json").read_text(encoding="utf-8")
    assert text == json.dumps(d, ensure_ascii=False, indent=1)          # house format, no trailing newline
    assert P[pid].item("comment").required is False
    for it in P[pid].items():                                            # every note letter has a summary
        if it.note:
            for letter in it.note.replace(",", " ").split():
                assert letter in P[pid].notes, (pid, it.id, letter)


# ------------------------------------------------------------------ tumor_bx / tumor
@pytest.mark.parametrize("pid", ["tumor_bx", "tumor"])
def test_ea_biomarker_results_follow_the_biomarker(P, pid):
    p = P[pid]
    assert "u toku" in p.item("biomarkers_tested").hint
    for iid in ("results", "testing_method"):
        assert not _ea_visible(p, iid, {})
        assert _ea_visible(p, iid, {"biomarker_tested": "PD-L1"})


def test_ea_tumor_ene_and_margin_distance(P):
    p = P["tumor"]
    ene = p.item("extranodal_extension")
    assert ene.show_if == {"item": "regional_lymph_node_status", "in": ["regional_lymph_nodes_present_t"]}
    assert _ea_visible(p, "extranodal_extension", {"regional_lymph_node_status": "regional_lymph_nodes_present_t"})
    assert not _ea_visible(p, "extranodal_extension", {"regional_lymph_node_status": "regional_lymph_nodes_present_a"})
    assert p.item("specify_in_millimeters").required is False


# ------------------------------------------------------------------ autopsy_adult_cns
def test_ea_autopsy_cns_restored_hints_and_labels(P):
    p = P["autopsy_adult_cns"]
    assert "fuziformna" in p.item("circle_of_willis").hint
    assert "CAP Organ and Weight Tables" in p.item("brain_weight_in_grams").hint
    cb = {o.id: o.label for o in p.item("cerebellum").options}
    assert cb["asymmetric"].startswith("Asimetričan") and cb["atrophic"] == "Atrofičan" \
        and cb["edematous"] == "Edematozan"
    assert p.item("ventricles").options[[o.id for o in p.item("ventricles").options].index("dilated")].label \
        .startswith("Dilatirane")
    assert sum(1 for it in p.items() for o in it.options if o.define) == 8


# ------------------------------------------------------------------ adrenal
def test_ea_adrenal_staging_codes(P):
    p = P["adrenal"]
    assert _ea_codes(p, "there_is_no_category_of_carcinoma_in_sit") == ["pT0", "pT1", "pT2", "pT3", "pT4"]
    assert _ea_codes(p, "pn_category") == ["pN0", "pN1"]
    assert _ea_codes(p, "category") == ["pM1"]
    assert p.item("category").label == "pM kategorija" and p.item("category").label_en == "pM Category"


def test_ea_adrenal_ki67_and_cortical_origin_biomarkers(P):
    p = P["adrenal"]
    assert _ea_opts(p, "ki_67_labeling_index") == ["specify_percentage", "other", "pending"]
    pct = p.item("ki_67_labeling_index").options[0]
    assert pct.input == "number" and pct.unit == "%"
    bio = p.item("biomarkers_confirming_adrenal_cortical_origin")
    assert bio.type == "multi" and bio.required is True and "nefunkcionalne" in bio.hint
    assert [o.id for o in bio.options] == ["not_applicable", "sf1", "melan_a", "calretinin", "alpha_inhibin",
                                           "synaptophysin", "other"]
    assert bio.options[-1].input == "text"
    assert "biomarkers_confirming_adrenal_cortical_origin" in {it.id for it in p.missing_required({})}


def test_ea_adrenal_grade_margin_and_notes(P):
    p = P["adrenal"]
    g = p.item("mitotic_tumor_grade")
    assert g.note == "D" and "odrasle" in g.hint
    assert p.item("specify_in_millimeters").required is False
    assert set("ABCDEFGHIJKL") <= set(p.notes)


# ------------------------------------------------------------------ paraganglioma / pheochromocytoma
def test_ea_paragang_staging_codes(P):
    p = P["paragang_pheochrom"]
    assert _ea_codes(p, "pt_category") == ["pT1", "pT2", "pT3"]          # CAP/AJCC: no pT0
    assert _ea_codes(p, "pn_category") == ["pN0", "pN1"]
    assert _ea_codes(p, "pm_category") == ["pM1a", "pM1b", "pM1c", "pM1"]
    assert "pt_category" in _ea_ids(p) and p.item("pt_category").hint


def test_ea_paragang_functional_status_profile(P):
    p = P["paragang_pheochrom"]
    fs = _ea_opts(p, "functional_status")
    assert "biochemically_functioning" in fs and "biochemically_functioning_meta" in fs   # old ids kept
    prof = p.item("biochemically_functioning_profile")
    assert prof.type == "multi" and prof.required is True
    assert [o.id for o in prof.options] == ["metanephrine", "normetanephrine", "methoxytyramine", "other"]
    assert not _ea_visible(p, "biochemically_functioning_profile", {"functional_status": "nonfunctional"})
    a = {"functional_status": "biochemically_functioning"}
    assert _ea_visible(p, "biochemically_functioning_profile", a)
    assert "biochemically_functioning_profile" in {it.id for it in p.missing_required(a)}
    a["biochemically_functioning_profile"] = ["normetanephrine"]
    assert "biochemically_functioning_profile" not in {it.id for it in p.missing_required(a)}


def test_ea_paragang_second_tumor_and_additional_types_only_when_multifocal(P):
    p = P["paragang_pheochrom"]
    assert "cm" not in _ea_ids(p)
    img = {"tumor_size_from_imaging_studies": "greatest_dimension_of_tumor_si"}
    assert not _ea_visible(p, "item", {**img, "tumor_number": "unifocal"})
    assert _ea_visible(p, "item", {**img, "tumor_number": "multifocal"})
    assert p.item("item").unit == "mm" and "drugog dominantnog" in p.item("item").label
    path = {"tumor_size": "greatest_dimension_in_centimet"}
    assert not _ea_visible(p, "greatest_dimension_of_second_dominant_tu_2", {**path, "tumor_number": "unifocal"})
    assert _ea_visible(p, "greatest_dimension_of_second_dominant_tu_2", {**path, "tumor_number": "multifocal"})
    assert p.item("greatest_dimension_of_second_dominant_tu").required is False
    assert not _ea_visible(p, "histologic_type_of_additional_tumors", {"tumor_number": "unifocal"})
    assert _ea_visible(p, "histologic_type_of_additional_tumors", {"tumor_number": "multifocal"})


def test_ea_paragang_ki67_markers_and_margin(P):
    p = P["paragang_pheochrom"]
    ki = p.item("microscopic_examination_is_not_allowed")
    assert ki.label_en == "Ki-67 Labeling Index" and "IARC" in ki.hint
    assert ki.options[0].id == "specify_ki_67_percentage" and ki.options[0].unit == "%"
    assert p.item("specify_in_millimeters").required is False
    assert p.item("other_markers").required is False
    assert not _ea_visible(p, "specify_results", {})
    assert _ea_visible(p, "specify_results", {"other_marker": "GATA3"})
    assert set("ABCDEFGH") <= set(p.notes)


# ------------------------------------------------------------------ pituitary NET
def test_ea_pituitary_artefacts_removed_and_hint(P):
    p = P["pituitary_net"]
    for gone in ("cm", "for_multiple_pituitary_neuroendocrine_tu", "neuroendocrine_tumor_tumor_types_and_sub",
                 "invasion_histochemical_features_and_immu"):
        assert gone not in _ea_ids(p)
    assert "10" in p.item("tumor_characteristics").hint


def test_ea_pituitary_p53_and_low_molecular_weight_keratins(P):
    p = P["pituitary_net"]
    assert _ea_opts(p, "p53") == ["abnormal", "wild_type", "other"]
    k = p.item("low_molecular_weight_keratins")
    assert k.type == "choice" and k.required is True and "PIT1" in k.hint
    assert [o.id for o in k.options] == ["not_applicable", "positive", "negative", "other"]
    assert k.options[1].input == "text"
    for iid in ("extent_of_reactivity", "pattern_of_reactivity"):
        assert not _ea_visible(p, iid, {"low_molecular_weight_keratins": "negative"})
        assert _ea_visible(p, iid, {"low_molecular_weight_keratins": "positive"})
    a = {"low_molecular_weight_keratins": "positive"}
    assert {"extent_of_reactivity", "pattern_of_reactivity"} <= {it.id for it in p.missing_required(a)}


def test_ea_pituitary_ki67_and_other_markers(P):
    p = P["pituitary_net"]
    ki = p.item("ki_67_labeling_index")
    assert "IARC" in ki.hint
    pct = next(o for o in ki.options if o.id == "specify_ki_67_percentage")
    assert pct.unit == "%"
    assert p.item("other_markers").required is False
    assert _ea_visible(p, "specify_results", {"other_marker": "SSTR2"}) and not _ea_visible(p, "specify_results", {})
    assert set("ABCDEFGHI") <= set(p.notes)


# ------------------------------------------------------------------ CNS biopsy / resection
def test_ea_cns_prior_therapy_plain_answer(P):
    p = P["centralnervoussystem_bx_res"]
    assert "administered" in _ea_opts(p, "history_of_prior_therapy_for_this_neopla")
    t = p.item("administered_therapy_type")
    assert t.type == "multi" and t.required is False
    assert not _ea_visible(p, "administered_therapy_type", {"history_of_prior_therapy_for_this_neopla": "not_known"})
    assert _ea_visible(p, "administered_therapy_type", {"history_of_prior_therapy_for_this_neopla": "administered"})


_ea_SUBGROUPS = ["adult_type_diffuse_gliomas", "pediatric_type_diffuse_low_grade_gliomas",
             "pediatric_type_diffuse_high_grade_glioma", "circumscribed_astrocytic_gliomas",
             "glioneuronal_and_neuronal_tumors", "ependymal_tumors", "fibroblastic_and_myofibroblastic_tumors",
             "vascular_tumors", "skeletal_muscle_tumors", "tumors_of_uncertain_differentiation",
             "chondrogenic_tumors", "notochordal_tumors", "diffuse_meningeal_melanocytic_neoplasms",
             "circumscribed_meningeal_melanocytic_neop", "cns_lymphomas", "miscellaneous_rare_lymphomas_in_the_cns",
             "histiocytic_tumors"]


def test_ea_cns_integrated_diagnosis_subgroups_are_one_of(P):
    p = P["centralnervoussystem_bx_res"]
    for iid in _ea_SUBGROUPS:
        assert p.item(iid).required is False, iid
    a = {"integrated_diagnosis": "gliomas_glioneuronal_tumors_an", "adult_type_diffuse_gliomas":
         "glioblastoma_idh_wildtype"}
    miss = {it.id for it in p.missing_required(a)}
    assert not (set(_ea_SUBGROUPS) & miss)
    assert _ea_visible(p, "adult_type_diffuse_gliomas", a)
    assert not _ea_visible(p, "cns_lymphomas", a)


def test_ea_cns_specimen_size_and_necrosis(P):
    p = P["centralnervoussystem_bx_res"]
    assert p.item("specimen_size_gross_description").required is False
    s = p.item("for_fragmented_tissue_an_aggregate_size")
    assert s.label_en == "Specimen Size, Gross Description" and "zbirna" in s.hint
    n = p.item("specify_percentage_of_tumor_that_is_necr")
    assert n.type == "number" and n.unit == "%"
    assert set("ABCDEFGHIJ") <= set(p.notes)


# ------------------------------------------------------------------ adult autopsy
def test_ea_autopsy_privacy_kept(P):
    p = P["autopsy_adult"]
    assert not {"patient_name", "name_of_consenter", "medical_record_number"} & _ea_ids(p)
    uid = _ea_opts(p, "unique_patient_identifiers_reviewed")
    assert "patient_name" not in uid and "medical_record_number" not in uid
    assert "relationship_to_the_deceased" in _ea_ids(p)


def test_ea_autopsy_specify_inputs(P):
    p = P["autopsy_adult"]
    o = {x.id: x for x in p.item("evidence_of_medical_intervention").options}
    for oid in ("single_lumen_intravascular_cat", "triple_lumen_intravascular_cat", "implantable_cardiac_device"):
        assert o[oid].input == "text", oid
    assert o["electrocardiogram_pad"].input == "number"
    cab = next(x for x in p.item("coronary_artery_procedures").options if x.id == "coronary_artery_bypass_graft_n")
    assert cab.input == "text"
    hem = next(x for x in p.item("left_adrenal_gland").options if x.id == "hemorrhagic")
    assert hem.input == "text"
    age = p.item("age").options[0]
    assert age.id == "appearance_consistent_with_sta" and age.unit == "godina"


_ea_OPTIONAL_IF_APPLICABLE = ["heart_weight_in_grams", "right_lung_weight_in_grams", "left_lung_weight_in_grams",
                          "liver_weight_in_grams", "right_kidney_weight_in_grams", "left_kidney_weight_in_grams",
                          "thyroid_gland_weight_in_grams", "spleen_weight_in_grams",
                          "left_ventricular_free_wall_in_centimeter", "right_ventricular_ventricular_free_wall",
                          "intraventricular_septum_in_centimeters", "right_kidney_cortex_thickness_in_centime",
                          "left_kidney_cortex_thickness_in_centimet", "small_bowel_contents", "large_bowel_contents",
                          "gallbladder_contents"]


def test_ea_autopsy_required_only_if_applicable(P):
    p = P["autopsy_adult"]
    miss = {it.id for it in p.missing_required({})}
    for iid in _ea_OPTIONAL_IF_APPLICABLE:
        it = p.item(iid)
        assert it.required is False and "primenljivo" in it.hint, iid
        assert iid not in miss
    for iid in ("heart_weight_in_grams", "liver_weight_in_grams", "spleen_weight_in_grams",
                "right_kidney_weight_in_grams"):
        assert "CAP Organ and Weight Tables" in p.item(iid).hint
    assert "kapsule" in p.item("right_kidney_weight_in_grams").hint
    # items with their own "not applicable" answer stay core
    for iid in ("organ_or_tissue_donation", "funerary_preparation", "coronary_artery_procedures", "brain",
                "spinal_cord", "male_reproductive_organs", "female_reproductive_organs"):
        assert p.item(iid).required is True and iid in miss, iid
    assert "gastric_contents" in miss


def test_ea_autopsy_restored_instructions(P):
    p = P["autopsy_adult"]
    assert "RUL" in p.item("right_pleural_surface").hint and "LLL" in p.item("left_pleural_surface").hint
    assert "periferno" in p.item("right_lung_parenchyma").hint and "LUL" in p.item("left_lung_parenchyma").hint
    assert "fuziformna" in p.item("circle_of_willis").hint
    assert "0,454" in p.item("body_weight_in_kilograms").hint
    assert "(m)" in p.item("body_mass_index").hint
    assert "CNS" in p.item("brain").hint and "CAP Organ" in p.item("brain_weight_in_grams").hint
    assert "menopauzi" in p.item("vagina").hint


def test_ea_autopsy_labels(P):
    p = P["autopsy_adult"]

    def lab(iid, oid):
        return next(o.label for o in p.item(iid).options if o.id == oid)

    assert lab("right_pleural_cavity", "smooth") == lab("left_pleural_cavity", "smooth") == "Glatka"
    assert lab("endocardium", "thickened") == "Zadebljao"
    for iid in ("leaflets", "leaflets_2", "leaflets_3", "leaflets_4"):
        assert lab(iid, "disrupted").startswith("Narušeni")
    for iid in ("gallbladder", "prostate", "uterus", "vagina", "right_adrenal_gland", "left_adrenal_gland", "spleen"):
        assert lab(iid, "surgically_absent") == "Hirurški odstranjena", iid
    assert lab("appendix", "surgically_absent") == "Hirurški odstranjen"
    assert lab("small_bowel", "dilated").startswith("Dilatirano")
    assert lab("bladder", "dilated").startswith("Dilatirana")
    assert lab("right_kidney_calyces", "dilated").startswith("Dilatirane")
    assert lab("pancreas", "indurated").startswith("Induriran ")
    assert lab("right_testis", "enlarged").startswith("Uvećan ") and lab("lymph_nodes", "enlarged").startswith("Uvećani")
    assert lab("cerebellum", "atrophic") == "Atrofičan" and lab("ventricles", "dilated").startswith("Dilatirane")


def test_ea_autopsy_units_and_defines_kept(P):
    p = P["autopsy_adult"]
    assert p.item("body_length_in_centimeters").unit == "cm"                    # whole-body stays cm
    assert p.item("greatest_abdominal_panniculus_thickness").unit == "cm"
    assert p.item("left_ventricular_free_wall_in_centimeter").unit == "mm"
    defined = [o for it in p.items() for o in it.options if o.define]
    assert len(defined) == 82                                                     # vagina's goes in a hint
    assert all(o.define_en for o in defined)


def test_ea_autopsy_napomene(P):
    p = P["autopsy_adult"]
    assert set("ABCDEFGH") <= set(p.notes)
    d = json.loads((ROOT / "protocols" / "napomene" / "autopsy_adult.json").read_text(encoding="utf-8"))
    assert "nekoliko desetina mm" in d["notes"]["D"]["text"] and "nekoliko mm." not in d["notes"]["D"]["text"]


def test_ea_autopsy_visibility_paths(P):
    p = P["autopsy_adult"]
    assert not _ea_visible(p, "prostate", {"male_reproductive_organs": "not_applicable"})
    assert _ea_visible(p, "prostate", {"male_reproductive_organs": "present"})
    assert not _ea_visible(p, "uterus", {"female_reproductive_organs": "not_applicable"})
    assert not _ea_visible(p, "cerebellum", {"brain": "not_applicable"})
    assert _ea_visible(p, "cerebellum", {"brain": "examined_fresh"})
    a = {"brain": "examined_post_formalin_fixatio"}
    assert "brain_weight_in_grams" in {it.id for it in p.missing_required(a)}


# ====================================================================================================
# conventions shared by the three thirds (coordinator, 14 Dec 2026) and old drafts
# ====================================================================================================

THIRD_C = ("adrenal", "autopsy_adult", "autopsy_adult_cns", "bone", "bone_bx", "centralnervoussystem_bx_res",
           "cp_biomarker_thyroid_2016_v1001", "cp_skin_melanoma_15biomarker_1002", "exgonad_gct", "exgonad_gct_bx",
           "heme_lymphoid_bx_res", "heme_myeloid_mixed_amb_bx_res", "heme_plasmacell_immuno_bx_res", "ihc_bmk",
           "kidney_wilms", "kidney_wilms_bx", "liver_hepatoblastoma", "liver_hepatoblastoma_bx", "lung", "lung_bmk",
           "neuroblastoma", "neuroblastoma_bx", "paragang_pheochrom", "pituitary_net", "pleurapericard", "pnet_ewing",
           "pnet_ewing_bx", "retinoblastoma", "rhabdomyosarcoma", "rhabdomyosarcoma_bx", "skin_inv_melanoma_bx",
           "skin_inv_melanoma_res", "skin_merkel", "soft_tissue", "soft_tissue_bx", "thymus", "thyroid", "tumor",
           "tumor_bx", "uvea_mel")


@pytest.mark.parametrize("pid", THIRD_C)
def test_c_checked_template_is_marked_reviewed(P, pid):
    """Read whole and checked item by item -> "<CAP version>-sr2", no longer marked auto-converted."""
    p = P[pid]
    assert p.version.endswith("-sr2") and not p.auto_converted


@pytest.mark.parametrize("pid", THIRD_C)
def test_c_comment_is_never_required(P, pid):
    """CAP does not make Comment(s) a core element."""
    for it in P[pid].items():
        if it.id == "comment" or it.id.endswith("_comment") or (it.label_en or "").strip().lower() == "comment(s)":
            assert not it.required, (pid, it.id)


@pytest.mark.parametrize("pid", THIRD_C)
def test_c_not_assigned_has_no_x_code(P, pid):
    """The current CAP protocols say "pT/pN not assigned" and list no pTX / pNX answer: no X code is printed."""
    for it in P[pid].items():
        for o in it.options:
            if "not assigned" in (o.label_en or "").lower():
                assert not o.code, (pid, it.id, o.id, o.code)


# Answers that old drafts may hold under ids the audit removed (the converter had put options under the wrong
# question, or split one CAP question into several): item id -> (old type, removed option ids or None).
REMOVED = {
    "adrenal": [["ki_67_labeling_index", "choice", ["not_applicable", "sf1", "melan_a", "calretinin", "alpha_inhibin", "synaptophysin", "other_2"]]],
    "bone": [["treatment_effect", "choice", ["present_geographic_necrosis", "present_fibrosis", "present_hyalinization", "present_hemorrhage", "present_cystic_change", "present_histiocytic_response", "present_inflammation", "present_other"]]],
    "cp_biomarker_thyroid_2016_v1001": [["specify_test_name", "choice", ["manual_under_microscopic_obser"]], ["specify_test_name_2", "choice", ["manual_without_microscopic_obs"]], ["specify_test_name_3", "choice", ["cored_from_block"]], ["specify_test_name_4", "choice", ["whole_tissue_section"]], ["clone", "choice", ["next_generation_sequencing"]], ["clone_2", "choice", ["next_generation_sequencing"]]],
    "heme_lymphoid_bx_res": [["possible", "choice", ["specify"]], ["10_9_l", "choice", ["specify"]], ["possible_2", "text", None]],
    "ihc_bmk": [["pd_l1_ihc_methods", "choice", ["mmr_ihc"]], ["mmr_ihc_methods", "choice", ["her2_ihc"]], ["her2_ihc_methods", "choice", ["estrogen_receptor_ihc"]], ["estrogen_receptor_ihc_methods", "choice", ["progesterone_receptor_ihc"]], ["progesterone_receptor_ihc_methods", "choice", ["ki_67_ihc"]]],
    "lung": [["histologic_type_comment", "choice", ["not_applicable", "acinar", "papillary", "lepidic", "solid", "micropapillary", "complex_glands", "other"]]],
    "pituitary_net": [["p53", "choice", ["not_applicable", "positive", "negative", "other_2"]]],
    "rhabdomyosarcoma": [["group_i", "choice", ["group_ia_localized_tumor_confi"]], ["group_ii", "choice", ["group_iia_localized_tumor_gros"]], ["group_iii", "choice", ["group_iiia_localized_or_locall"]], ["group_iv", "choice", ["group_iv_any_size_primary_tumo"]]],
    "soft_tissue": [["treatment_effect", "choice", ["present_geographic_necrosis", "present_fibrosis", "present_hyalinization", "present_hemorrhage", "present_cystic_change", "present_histiocytic_response", "present_inflammation", "present_other"]]],
    "thyroid": [["compartment_dissection", "choice", ["level_vii"]], ["compartment_dissection_2", "choice", ["level_vii"]], ["carotid_artery_or_mediastinal_vessels", "choice", ["pt4"]]],
}
# items that are headers now (their old answers were biomarkers in the wrong place): not listed by orphan_answers
NOW_HEADER = {("ihc_bmk", "pd_l1_ihc_methods"), ("ihc_bmk", "mmr_ihc_methods"), ("ihc_bmk", "her2_ihc_methods"),
              ("ihc_bmk", "estrogen_receptor_ihc_methods"), ("ihc_bmk", "progesterone_receptor_ihc_methods")}


def _old_canon(p, removed):
    """The current canonical template plus the removed items / options = what the old version held of them."""
    import copy
    from sinoptik import template_versions as tv
    canon = copy.deepcopy(tv.canonical(p))
    items = {it["id"]: it for s in canon["sections"] for it in s["items"]}
    for iid, typ, opts in removed:
        if iid in items:
            items[iid]["type"] = typ
            items[iid]["options"] += [{"id": o, "label": o} for o in opts]
        else:
            canon["sections"][0]["items"].append({"id": iid, "label": iid, "type": typ,
                                                  "options": [{"id": o, "label": o} for o in (opts or [])]})
    return canon


@pytest.mark.parametrize("pid", sorted(REMOVED))
def test_c_old_draft_with_removed_ids_opens_prints_and_lists_them(P, pid):
    from sinoptik import template_versions as tv
    p = P[pid]
    answers = {}
    for iid, typ, opts in REMOVED[pid]:
        answers[iid] = "stari tekst" if typ == "text" else opts[0]
    p.missing_required(answers)
    p.suggestions(answers)
    p.render_text(answers)
    rows = tv.orphan_answers(answers, _old_canon(p, REMOVED[pid]), tv.canonical(p))
    listed = {r["item"] for r in rows}
    for iid, _, _ in REMOVED[pid]:
        if (pid, iid) in NOW_HEADER:
            continue
        label = p.item(iid).label if iid in {it.id for it in p.items()} else iid
        assert label in listed, (pid, iid, rows)


def test_c_retyped_items_keep_old_drafts_printable(P):
    """Items whose type the audit corrected (text -> number with %, single -> select all that apply): an old
    draft value still prints and is not lost."""
    lung = P["lung"]
    a = {"regional_lymph_node_status": "regional_lymph_nodes_present_t",
         "right_nodal_stations_involved": "4r_lower_paratracheal"}          # old single answer (a string)
    assert "4R" in lung.render_text(a) or "4r" in lung.render_text(a).lower()
    assert lung.item("right_nodal_stations_involved").type == "multi"
    m = P["heme_myeloid_mixed_amb_bx_res"]
    t = m.render_text({"site_of_tumor_involvement_in_sample": "bone_marrow",
                       "specify_percent_blasts_blast_equivalents": "oko 30 %"})   # old free text in a number item
    assert "oko 30" in t


@pytest.mark.parametrize("pid,iid", [("kidney_wilms", "children_s_oncology_group_staging_system"),
                                     ("kidney_wilms", "chemotherapy"),
                                     ("centralnervoussystem_bx_res", "history_of_prior_therapy_for_this_neopla"),
                                     ("paragang_pheochrom", "functional_status")])
def test_c_kept_old_combined_options_are_explained(P, pid, iid):
    """Old combined "answer – sub-answer" options stay (saved drafts use them) next to the new plain answer + list;
    the form says which way is the old one."""
    assert "stari oblik unosa" in P[pid].item(iid).hint


def test_c_heme_labels_follow_who_names(P):
    """Serbian labels name the WHO entities; label_en keeps CAP's own (mis)print (card to Bojan, 14 Dec 2026)."""
    m = P["heme_myeloid_mixed_amb_bx_res"]
    cap = {"Myelodysplastic neoplasm with neutrophilia", "Myelodysplastic neoplasm with SF3B1 mutation and thrombocytosis",
           "Myelodysplastic neoplasm, NOS"}
    labels = [o.label for it in m.items() if "mijeloproliferativne" in it.label for o in it.options if o.label_en in cap]
    assert len(labels) == 3
    assert labels and all(x.startswith("Mijelodisplastična / mijeloproliferativna neoplazma") for x in labels)
    o = next(it.option("klkf2_mutation") for it in P["heme_lymphoid_bx_res"].items() if it.option("klkf2_mutation"))
    assert o.label == "Mutacija KLF2 (navesti)" and o.label_en == "KLKF2 mutation (specify)"


# variable dictionary: ids that hold something else than their name says (coordinator 14 Dec 2026, waits for Bojan's
# shared-code card before it goes into the group)
def test_c_variables_follow_what_the_question_holds(P):
    from sinoptik import variables as V
    for key, var in V.ITEM_VARIABLES.items():
        pid, iid = key.split(":")
        assert P[pid].item(iid) is not None and P[pid].item(iid).type != "header", key
    ps = {k: P[k] for k in ("kidney_wilms", "liver_hepatoblastoma", "liver_hepatoblastoma_bx", "pnet_ewing", "colon_res")
          if k in P}
    _, m = V.build(ps)
    assert m[("kidney_wilms", "tumor_extent")] == "post_therapy_classification"
    assert m[("kidney_wilms", "chemotherapy")] == "siop_stage"
    assert m[("kidney_wilms", "histologic_type")] == "histologic_type"
    assert m[("liver_hepatoblastoma", "ancillary_studies_may_be_performed_to_cl")] == "histologic_type"
    assert m[("liver_hepatoblastoma", "ancillary_studies_may_be_performed_to_cl_2")] == "post_treatment_histologic_type"
    assert m[("liver_hepatoblastoma", "to_include_necrosis_fibrosis_and_other_t")] == "treatment_effect"
    assert m[("liver_hepatoblastoma_bx", "ancillary_studies_may_be_performed_to_cl")] == "histologic_type"
    assert m[("pnet_ewing", "treatment_effect_includes_necrosis_fibro")] == "treatment_effect"
    # a user override still wins
    _, m2 = V.build(ps, {"kidney_wilms:tumor_extent": "moja_varijabla"})
    assert m2[("kidney_wilms", "tumor_extent")] == "moja_varijabla"
    # the search index row of a hepatoblastoma biopsy carries its type under histologic_type
    hb = P["liver_hepatoblastoma_bx"]
    it = hb.item("ancillary_studies_may_be_performed_to_cl")
    a = {it.id: it.options[0].id}
    rows = V.extract(hb, a, m)
    assert any(r["variable"] == "histologic_type" and r["item_id"] == it.id for r in rows)
