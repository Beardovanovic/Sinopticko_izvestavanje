"""Shared-code fixes from the CAP item-by-item check of 14 Dec 2026 (third B owns sinoptik/autocalc.py,
sinoptik/data/icdo.json and sinoptik/data/iccr.json). Each test names the CAP protocol and the finding number
(S-numbers from provera-pravila/cap-b.md; third C findings from cap-c.md section 9).

Templates owned by thirds A and C are used through small stub protocols where the items are new on their branches,
so these tests run on this branch alone and after the group is integrated."""
import json

import pytest

from sinoptik import autocalc, engine, iccr


@pytest.fixture(scope="module")
def P():
    return engine.load_all("protocols")


def _sug(p, a, iid):
    s = p.suggestions(a).get(iid)
    if not s:
        return None
    o = p.item(iid).option(s[0])
    return o.code or (o.label_en or o.label).split(":")[0].split(" (")[0].split(",")[0]


def _stub(tmp_path, pid, items):
    """A minimal protocol with the given items (one section)."""
    data = {"id": pid, "title": pid, "report_title": pid, "source": "test", "version": "test", "staging": "",
            "sections": [{"id": "s", "title": "s", "items": items}]}
    f = tmp_path / f"{pid}.json"
    f.write_text(json.dumps(data), encoding="utf-8")
    return engine.Protocol.load(f)


def _count_item(iid, suffixes=("",)):
    opts = []
    for s in suffixes:
        opts += [{"id": f"exact_number{s}", "label": "x", "input": "number"},
                 {"id": f"at_least{s}", "label": "x", "input": "number"}]
    return {"id": iid, "label": iid, "type": "choice", "options": opts}


# ------------------------------------------------------------------ S7: pNX / pTX no longer exist as codes
def test_s7_status_not_applicable_resolves_to_not_assigned(P):
    assert _sug(P["adrenal"], {"regional_lymph_node_status": "not_applicable"}, "pn_category") == "pN not assigned"
    seen = 0
    for pid, p in P.items():
        if not autocalc.has(p, "pn_category") or not autocalc.has(p, "regional_lymph_node_status"):
            continue
        s = p.suggestions({"regional_lymph_node_status": "not_applicable"}).get("pn_category")
        if s:
            seen += 1
            o = p.item("pn_category").option(s[0])
            assert not o.code and (o.label_en or "").lower().startswith("pn not assigned"), pid
    assert seen > 10


def test_s7_resolve_fallback_only_to_codeless_not_assigned(P):
    it = P["adrenal"].item("pn_category")
    oid = autocalc.resolve(it, "pNX")
    assert oid and not it.option(oid).code and it.option(oid).label_en.lower().startswith("pn not assigned")


# ------------------------------------------------------------------ S1 / S2: appendix (CAP Appendix 5.1.0.0)
@pytest.mark.parametrize("ext", ["tumor_invades_lamina_propria_o", "acellular_mucin_invades_submuc",
                                 "tumor_invades_submucosa", "acellular_mucin_invades_muscul",
                                 "tumor_invades_muscularis_propr"])
def test_s1_lamn_confined_to_wall_is_ptis_lamn_never_pt1_pt2(P, ext):
    a = {"histologic_type": "low_grade_appendiceal_mucinous", "tumor_extent": [ext]}
    assert P["appendix"].suggestions(a)["pt_category"][0] == "ptis_low_grade_appendiceal_muc"


def test_s1_lamn_beyond_muscularis_and_hamn(P):
    p = P["appendix"]
    lamn = {"histologic_type": "low_grade_appendiceal_mucinous"}
    assert _sug(p, {**lamn, "tumor_extent": ["acellular_mucin_invades_subser"]}, "pt_category") == "pT3"
    assert _sug(p, {**lamn, "tumor_extent": ["acellular_mucin_invades_viscer"]}, "pt_category") == "pT4a"
    hamn = {"histologic_type": "high_grade_appendiceal_mucinou"}   # staged like mucinous adenocarcinoma
    assert _sug(p, {**hamn, "tumor_extent": ["acellular_mucin_invades_submuc"]}, "pt_category") == "pT1"
    assert _sug(p, {**hamn, "tumor_extent": ["acellular_mucin_invades_muscul"]}, "pt_category") == "pT2"
    assert p.suggestions({"histologic_type": "adenocarcinoma", "tumor_extent": ["tumor_invades_lamina_propria_o"]}
                         )["pt_category"][0] == "ptis_carcinoma_in_situ"


@pytest.mark.parametrize("t,g", [("low_grade_appendiceal_mucinous", "g1_well_differentiated"),
                                 ("high_grade_appendiceal_mucinou", "g2_moderately_differentiated"),
                                 ("signet_ring_cell_carcinoma", "g3_poorly_differentiated"),
                                 ("goblet_cell_adenocarcinoma", "not_applicable"),
                                 ("adenocarcinoma", None)])
def test_s2_appendix_grade_by_type(P, t, g):
    s = P["appendix"].suggestions({"histologic_type": t}).get("histologic_grade")
    assert (s[0] if s else None) == g


# ------------------------------------------------------------------ S5: perihilar bile duct (AJCC 8)
def test_s5_bilateral_second_order_radicals_alone_not_pt4(P):
    p = P["bileductph"]
    assert _sug(p, {"tumor_extent": ["invades_second_order_biliary_r_2"]}, "pt_category") != "pT4"
    assert _sug(p, {"tumor_extent": ["invades_second_order_biliary_r_2", "invades_common_hepatic_artery"]},
                "pt_category") == "pT4"


# ------------------------------------------------------------------ S6: duodenal / ampullary NET
def test_s6_duodamp_size_from_largest_tumor_item_and_serosa(P):
    p = P["duodamp_net"]
    size = {"specify_size_of_largest_tumor_if_multipl": "greatest_dimension_in_centimet",
            "specify_size_of_largest_tumor_if_multipl:greatest_dimension_in_centimet": "12"}
    sub = {"tumor_extent": ["duodenal_tumor", "duodenal_tumor_invades_submuco"]}
    assert _sug(p, {**size, **sub}, "pt_category") == "pT2"
    size["specify_size_of_largest_tumor_if_multipl:greatest_dimension_in_centimet"] = "8"
    assert _sug(p, {**size, **sub}, "pt_category") == "pT1"
    assert _sug(p, {"tumor_extent": ["duodenal_tumor", "duodenal_tumor_invades_viscera"]}, "pt_category") == "pT4"


# ------------------------------------------------------------------ S8 / S9: GIST risk (CAP GIST 4.4.0.0 Table 1)
def _gist(site, mm, mit):
    return {"tumor_site": site, "tumor_size": "greatest_dimension_in_centimet",
            "tumor_size:greatest_dimension_in_centimet": str(mm),
            "mitotic_rate": "specify_mitotic_rate_per_5_mm2", "mitotic_rate:specify_mitotic_rate_per_5_mm2": str(mit)}


@pytest.mark.parametrize("site,mm,mit,risk", [
    ("stomach", 15, 8, "none"),                 # S8: gastric <= 2 cm, > 5 mitoses = None
    ("duodenum", 70, 3, "moderate_risk"),       # S9: insufficient data -> jejunum/ileum criteria
    ("duodenum", 15, 8, "high_risk"),
    ("rectum", 70, 8, "high_risk"),
    ("esophagus", 30, 2, "low_risk"),           # S9: site not in the table -> jejunum/ileum criteria
    ("peritoneum_abdomen", 70, 2, "moderate_risk"),
    ("cannot_be_determined", 30, 2, None),
])
def test_s8_s9_gist_risk(P, site, mm, mit, risk):
    s = P["gist"].suggestions(_gist(site, mm, mit)).get("risk_assessment")
    assert (s[0] if s else None) == risk


# ------------------------------------------------------------------ S10 / S11 / S12 / S13
def test_s10_jejunum_net_large_mesenteric_masses_pn2(P):
    a = {"number_of_lymph_nodes_with_tumor": "exact_number", "number_of_lymph_nodes_with_tumor:exact_number": "2",
         "large_mesenteric_masses": "present"}
    assert _sug(P["jejunum_ileum_net"], a, "pn_category") == "pN2"


def test_s11_hcc_uses_viable_size_only(P):
    p = P["liver_hcc"]
    a = {"tumor_focality": "solitary", "vascular_invasion": ["not_identified"]}
    if autocalc.has(p, "greatest_dimension_of_tumor_on_gross_exa"):
        g = {"greatest_dimension_of_tumor_on_gross_exa": "30"}
        assert _sug(p, {**a, **g}, "pt_category") is None
    v = {"tumor_size": "greatest_dimension_of_viable_t", "tumor_size:greatest_dimension_of_viable_t": "30"}
    assert _sug(p, {**a, **v}, "pt_category") == "pT1b"


def _psize(mm):
    return {"tumor_size": "greatest_dimension_in_centimet", "tumor_size:greatest_dimension_in_centimet": str(mm)}


@pytest.mark.parametrize("ext,code", [(["stomach"], "pT4"), (["portal_vein"], "pT4"), (["duodenum"], "pT3"),
                                      (["common_bile_duct"], "pT3"), (["limited_to_pancreas"], "pT1")])
def test_s12_panc_net_extension_before_size(P, ext, code):
    assert _sug(P["panc_endo"], {**_psize(15), "site_involved_by_direct_tumor_extension": ext}, "pt_category") == code


def test_s13_panc_exo_pt4_any_size(P):
    p = P["panc_exo"]
    a = {"tumor_size": "unifocal_invasive_carcinoma_gr", "tumor_size:unifocal_invasive_carcinoma_gr": "15"}
    for v in ("celiac_axis", "superior_mesenteric_artery", "common_hepatic_artery"):
        assert _sug(p, {**a, "site_involved_by_direct_tumor_extension": [v]}, "pt_category") == "pT4"
    assert _sug(p, {**a, "site_involved_by_direct_tumor_extension": ["superior_mesenteric_vein"]},
                "pt_category") == "pT1c"


# ------------------------------------------------------------------ S17: AJCC 9 needs 6 nodes for pN0
def _nodes(pos, examined):
    a = {"number_of_lymph_nodes_with_tumor": "exact_number", "number_of_lymph_nodes_with_tumor:exact_number": str(pos)}
    if examined is not None:
        a.update({"number_of_lymph_nodes_examined": "exact_number",
                  "number_of_lymph_nodes_examined:exact_number": str(examined)})
    return a


@pytest.mark.parametrize("pid", ["hn_hpv_assoc_oropharynx_res", "hn_nasopharynx_res", "hn_salivary_res"])
def test_s17_ajcc9_pn0_needs_six_nodes(P, pid):
    p = P[pid]
    assert _sug(p, _nodes(0, 5), "pn_category") is None
    assert _sug(p, _nodes(0, None), "pn_category") is None
    assert _sug(p, _nodes(0, 6), "pn_category") == "pN0"


def test_s17_ajcc8_templates_unchanged(P):
    assert _sug(P["hn_larynx"], _nodes(0, 3), "pn_category") == "pN0"


# ------------------------------------------------------------------ S24 / S25: salivary grade, skin PNI
@pytest.mark.parametrize("t,g", [
    ("adenoid_cystic_carcinoma_tubul", "low"), ("mucinous_adenocarcinoma_intrad", "low"), ("sialoblastoma", "low"),
    ("acinic_cell_carcinoma", "low"),
    ("mucinous_adenocarcinoma_nos", "high_high_grade_transformation"),
    ("mucinous_adenocarcinoma_colloi", "high_high_grade_transformation"),
    ("salivary_duct_carcinoma", "high_high_grade_transformation"),
    ("myoepithelial_carcinoma", None), ("sebaceous_adenocarcinoma", None), ("mucoepidermoid_carcinoma", None),
    ("carcinoma_ex_pleomorphic_adeno", None)])
def test_s24_salivary_aggression_cap_table1(P, t, g):
    s = P["hn_salivary_res"].suggestions({"histologic_type": t}).get("grade_intrinsic_biologic_potential")
    assert (s[0] if s else None) == g


def test_s25_skin_hn_pni_gives_pt3(P):
    p = P["hn_skin_cutaneous"]
    a = {"tumor_size": "greatest_dimension_in_centimet", "tumor_size:greatest_dimension_in_centimet": "15"}
    assert _sug(p, a, "pt_category") == "pT1"
    assert _sug(p, {**a, "perineural_invasion": "present_greater_than_or_equal"}, "pt_category") == "pT3"
    assert _sug(p, {**a, "perineural_invasion": "present_less_than_0_1_mm_in_ca"}, "pt_category") == "pT1"


# ------------------------------------------------------------------ third A findings (stub protocols)
def test_s14_gyn_pn_separate_micro_and_itc_items(tmp_path):
    items = [_count_item("total_number_of_pelvic_nodes_with_macrom"),
             _count_item("total_number_of_para_aortic_nodes_with_m"),
             _count_item("total_number_of_pelvic_nodes_with_micro"),
             _count_item("total_number_of_para_aortic_nodes_with_micro"),
             _count_item("total_number_of_para_aortic_nodes_with_itc"),
             _count_item("clusters_of_cells_less_than_or_equal_to")]
    p = _stub(tmp_path, "uterus", items)
    fn = autocalc._gyn_pn("total_number_of_pelvic_nodes_with_macrom", "total_number_of_para_aortic_nodes_with_m",
                          "clusters_of_cells_less_than_or_equal_to")

    def n(iid, v):
        return {iid: "exact_number", f"{iid}:exact_number": str(v)}
    base = {**n("total_number_of_pelvic_nodes_with_macrom", 0), **n("total_number_of_para_aortic_nodes_with_m", 0)}
    assert fn({**base, **n("total_number_of_pelvic_nodes_with_micro", 2)}, p)[0] == "pN1mi"
    assert fn({**base, **n("total_number_of_para_aortic_nodes_with_micro", 1)}, p)[0] == "pN2mi"
    assert fn({**base, **n("total_number_of_para_aortic_nodes_with_itc", 1)}, p)[0] == "pN0(i+)"
    assert fn({**base, **n("total_number_of_pelvic_nodes_with_micro", 0)}, p)[0] == "pN0"


def test_s15_trophoblast_nongenital_spread_not_pt2():
    assert autocalc.trophoblast_pt({"any_organ_not_selected_is_either_not_inv": ["other_organs_tissue"]}, None) is None
    assert autocalc.trophoblast_pt({"any_organ_not_selected_is_either_not_inv": ["vagina"]}, None)[0] == "pT2"


def test_s16_vagina_confined_to_wall(tmp_path):
    p = _stub(tmp_path, "vagina", [{"id": "any_organ_not_selected_is_either_not_inv", "label": "x", "type": "choice",
                                    "options": [{"id": "confined_to_vaginal_wall", "label": "x"}]}])
    assert autocalc.vagina_pt({"any_organ_not_selected_is_either_not_inv": "confined_to_vaginal_wall"}, p)[0] == "pT1"


def test_s20_penis_sarcomatoid_pt1b():
    a = {"tumor_extent": ["glans_invades_lamina_propria"], "histologic_type": "hpv_independent_squamous_cell_4"}
    assert autocalc.penis_pt(a, None)[0] == "pT1b"


def test_s21_testis_mixed_components_not_pure_seminoma(tmp_path):
    p = _stub(tmp_path, "testis", [{"id": "tumor_size", "label": "x", "type": "number"}])
    a = {"tumor_extent": ["limited_to_testis"], "the_germinoma_family_of_tumors": "seminoma", "tumor_size": "20"}
    assert autocalc.testis_pt(a, p)[0] == "pT1a"
    a["mixed_germ_cell_tumor_components"] = ["mixed_germ_cell_tumor_embryona"]
    assert autocalc.testis_pt(a, p)[0] == "pT1"


# ------------------------------------------------------------------ third C findings
def test_c_adrenal_vein_thrombus_pt4(P):
    p = P["adrenal"]
    a = {"tumor_size": "greatest_dimension_in_centimet", "tumor_size:greatest_dimension_in_centimet": "40"}
    pt = "there_is_no_category_of_carcinoma_in_sit"    # the adrenal pT item (CAP heading converted to the id)
    assert _sug(p, a, pt) == "pT1"
    for v in ("large_vessel_invasion_renal_ve", "large_vessel_invasion_vena_cav"):
        assert _sug(p, {**a, "lymphatic_and_or_vascular_invasion": [v]}, pt) == "pT4"


@pytest.mark.parametrize("pid,t,g", [
    ("bone", "chondrogenic_tumors_periosteal", "ungraded_tumor_not_applicable"),
    ("bone", "vascular_tumors_angiosarcoma", "ungraded_tumor_not_applicable"),
    ("bone", "epithelial_tumors_adamantinoma", "ungraded_tumor_not_applicable"),
    ("bone", "other_mesenchymal_tumors_or_tu", "g3_poorly_differentiated_high"),     # leiomyosarcoma
    ("bone", "other_mesenchymal_tumors_or_tu_2", "g3_poorly_differentiated_high"),   # rhabdomyosarcoma
    ("bone", "other_mesenchymal_tumors_or_tu_4", "g3_poorly_differentiated_high"),   # UPS
    ("bone_bx", "other_mesenchymal_or_tumors_of", "g3_poorly_differentiated_high"),
    ("bone_bx", "other_mesenchymal_or_tumors_of_4", "g3_poorly_differentiated_high"),
    ("bone", "osteogenic_tumors_periosteal_o", "g2_moderately_differentiated_h"),
])
def test_c_bone_grade_note_f(P, pid, t, g):
    p = P[pid]
    assert p.item("histologic_type").option(t), t
    s = p.suggestions({"histologic_type": t}).get("histologic_grade")
    assert (s[0] if s else None) == g


def test_c_pelvis_pt4_subcategory(P):
    p, pel = P["bone"], {"ptnm_classification_2": "histologic_type_appropriate_fo", "pt_category": "pelvis"}
    assert _sug(p, {**pel, "pelvis_segments": "3"}, "pt_category_4") == "pT4"
    assert _sug(p, {**pel, "pelvis_segments": "2", "pelvis_flags": ["si_joint"]}, "pt_category_4") == "pT4"
    assert _sug(p, {**pel, "pelvis_segments": "2", "pelvis_flags": ["si_joint", "si_joint_medial"]},
                "pt_category_4") == "pT4a"
    assert _sug(p, {**pel, "pelvis_segments": "2", "pelvis_flags": ["vessels"]}, "pt_category_4") == "pT4b"


def test_c_soft_tissue_lms_and_ofmt(P):
    for pid in ("soft_tissue", "soft_tissue_bx"):
        p = P[pid]
        assert "fnclcc_differentiation" not in p.suggestions({"histologic_type": "smooth_muscle_tumors_leiomyosa"})
        s = p.suggestions({"histologic_type": "tumors_of_uncertain_differenti_9"}).get("histologic_grade")
        assert s and s[0] == "ungraded_sarcoma_not_applicabl"


@pytest.mark.parametrize("iid,oid,g", [("vascular_tumors", "hemangioblastoma", 1),
                                       ("tumors_of_uncertain_differentiation", "cic_rearranged_sarcoma", 4),
                                       ("tumors_of_uncertain_differentiation", "ewing_sarcoma", 4),
                                       ("integrated_diagnosis", "cranial_and_paraspinal_nerve_t_5", 1)])
def test_c_cns_fixed_grades(P, iid, oid, g):
    p = P["centralnervoussystem_bx_res"]
    it = p.item(iid)
    v = [oid] if it.type == "multi" else oid
    assert autocalc.cns_grade({iid: v}, p)[0] == f"cns_who_grade_{g}"


def test_c_paraganglioma_pt(P):
    p = P["paragang_pheochrom"]
    s = {"tumor_size": "greatest_dimension_in_centimet", "tumor_size:greatest_dimension_in_centimet": "30"}
    assert _sug(p, {**s, "histologic_type": "pheochromocytoma"}, "pt_category") == "pT1"
    assert _sug(p, {**s, "histologic_type": "paraganglioma"}, "pt_category") == "pT2"
    assert _sug(p, {**s, "histologic_type": "paraganglioma", "tumor_extent": ["adjacent_organ_tissue_invasion"]},
                "pt_category") == "pT3"


def _mel(th, kind="specify_in_millimeters"):
    return {"maximum_tumor_thickness_in_millimeters": kind,
            f"maximum_tumor_thickness_in_millimeters:{kind}": th, "ulceration": "not_identified"}


@pytest.mark.parametrize("th,code", [("2.05", "pT3a"), ("4.05", "pT4a"), ("2.04", "pT2a"), ("0.75", "pT1b")])
def test_c_melanoma_thickness_rounds_half_up(P, th, code):
    assert autocalc.melanoma_pt(_mel(th), P["skin_inv_melanoma_res"])[0] == code


def test_c_melanoma_at_least_no_pt(P):
    assert autocalc.melanoma_pt(_mel("3", "at_least_in_millimeters"), P["skin_inv_melanoma_res"]) is None


def test_c_merkel_pt_pn(P):
    p = P["skin_merkel"]
    assert _sug(p, {"tumor_extent": ["no_evidence_of_primary_tumor"]}, "pt_category") == "pT0"
    assert _sug(p, {"tumor_extent": ["invasion_not_identified"]}, "pt_category") == "pTis"
    n0 = {"total_number_of_lymph_nodes_with_tumor": "exact_number",
          "total_number_of_lymph_nodes_with_tumor:exact_number": "0"}
    assert _sug(p, n0, "pn_category") == "pN0"
    assert _sug(p, {**n0, "locoregional_cutaneous_metastases": "present"}, "pn_category") == "pN2"
    n2 = {**n0, "total_number_of_lymph_nodes_with_tumor:exact_number": "2"}
    assert _sug(p, {**n2, "locoregional_cutaneous_metastases": "present"}, "pn_category") == "pN3"


# ------------------------------------------------------------------ data files
def test_iccr_mappings_point_to_answer_items(P):
    data = json.loads(open("sinoptik/data/iccr.json", encoding="utf-8").read())["protocols"]

    def items(pid, name):
        return next(e["items"] for e in data[pid]["elements"] if e["name"] == name)
    assert items("bone", "LYMPHOVASCULAR INVASION") == ["lymphatic_and_or_vascular_invasion"]
    assert "tumor_extent" in items("kidney_wilms", "POST-THERAPY HISTOLOGICAL CLASSIFICATION OF WILMS TUMOUR")
    assert "ancillary_studies_may_be_performed_to_cl" not in items("liver_hepatoblastoma_bx", "ANCILLARY STUDIES")
    assert "ini_1_ihc" in items("liver_hepatoblastoma", "ANCILLARY STUDIES")
    assert items("neuroblastoma", "MITOTIC-KARYORRHECTIC INDEX (MKI)") == ["report_neuroblastic_component_if_not_pre_2"]
    for pid in ("bone", "kidney_wilms", "liver_hepatoblastoma", "liver_hepatoblastoma_bx", "neuroblastoma",
                "neuroblastoma_bx"):
        for e in data[pid]["elements"]:
            for i in e["items"]:
                assert iccr._exists(P[pid], i), (pid, e["name"], i)


def test_iccr_ancillary_not_done_by_histologic_type(P):
    p = P["liver_hepatoblastoma_bx"]
    it = p.item("ancillary_studies_may_be_performed_to_cl")
    a = {it.id: [it.options[0].id] if it.type == "multi" else it.options[0].id}
    st = {s.name: s.state for s in iccr.status(p, a)}
    assert st["HISTOLOGICAL TUMOUR TYPE"] == "done" and st["ANCILLARY STUDIES"] != "done"


@pytest.mark.parametrize("site,code", [("penis_glans_penis", "C60.1"), ("penis_penis_nos", "C60.9"),
                                       ("vulva_vulva_nos", "C51.9"), ("vulva_clitoris", "C51.2"), ("scrotum", "C63.2")])
def test_icdo_melanoma_genital_sites(P, site, code):
    for pid in ("skin_inv_melanoma_bx", "skin_inv_melanoma_res"):
        assert P[pid].suggestions({"tumor_site": site})["icdo_topography"][0] == code


def test_icdo_stomach_minen_net(P):
    s = P["stomach"].suggestions({"histologic_type": "mixed_adenocarcinoma_neuroendo_2"})
    assert s["icdo_morphology"][0] == "8154/3"


# ------------------------------------------------------------------ S4: intrahepatic bile duct LVI (Bojan's card 14 Dec)
def test_s4_bileductih_lvi_pt2_with_vessel_warning(P):
    p = P["bileductih"]
    a = {"tumor_extent": ["confined_to_hepatic_parenchyma"], "lymphatic_and_or_vascular_invasion": "present"}
    s = p.suggestions(a)["pt_category"]
    assert p.item("pt_category").option(s[0]).code == "pT2" and "krvnih sudova" in s[1] and "proveriti" in s[1]


# ------------------------------------------------------------------ S26: salivary pT from macroscopic extent
@pytest.mark.parametrize("ext,code", [(["extraparenchymal_soft_tissue"], "pT3"), (["facial_nerve"], "pT4a"),
                                      (["ear_canal", "extraparenchymal_soft_tissue"], "pT4a"),
                                      (["carotid_artery_encasement", "skin"], "pT4b"),
                                      (["no_gross_extraparenchymal_exte"], "pT1")])
def test_s26_salivary_pt_from_extent(P, ext, code):
    a = {"tumor_size": "greatest_dimension_in_centimet", "tumor_size:greatest_dimension_in_centimet": "15",
         "macroscopic_tumor_extent": ext}
    assert _sug(P["hn_salivary_res"], a, "pt_category") == code


# ------------------------------------------------------------------ myxoid liposarcoma cutoff (Bojan's card 14 Dec)
def test_myxoid_lps_5_percent_cutoff_names_who(P):
    p = P["soft_tissue"]
    a = {"histologic_type": "adipocytic_tumors_myxoid_lipos"}
    item = p.item("percentage_of_hypercellular_areas")
    if item.type == "number":
        hi, lo = {"percentage_of_hypercellular_areas": "5"}, {"percentage_of_hypercellular_areas": "4"}
    else:
        o = item.options[0].id
        hi = {"percentage_of_hypercellular_areas": o, f"percentage_of_hypercellular_areas:{o}": "5"}
        lo = {"percentage_of_hypercellular_areas": o, f"percentage_of_hypercellular_areas:{o}": "4"}
    r = autocalc.st_differentiation({**a, **hi}, p)
    assert r[0] == "3" and "SZO" in r[1]
    assert autocalc.st_differentiation({**a, **lo}, p)[0] == "2"
