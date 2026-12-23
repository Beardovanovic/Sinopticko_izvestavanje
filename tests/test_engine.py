from pathlib import Path

import pytest

from sinoptik import calculators, export
from sinoptik.db import CaseDB
from sinoptik.engine import evaluate, load_all

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


BREAST = {
    "procedure": "excision", "laterality": "left", "focality": "unifocal",
    "histologic_type": "nst", "tubules": "s3", "pleomorphism": "s2", "mitoses": "s2",
    "overall_grade": "g2", "tumor_size": "largest", "tumor_size:largest": "17",
    "dcis": "present", "dcis_extent": ["admixed"], "dcis_grade": "g2",
    "tumor_extent": "na", "lvi": "not_identified", "dermal_lvi": "na",
    "treatment_breast": "none", "margin_invasive": "gt2", "margin_dcis": "gt2",
    "ln_status": "positive", "ln_macro": "exact", "ln_macro:exact": "1",
    "ln_micro": "exact", "ln_micro:exact": "0", "ln_itc": "na",
    "ln_largest": "exact", "ln_largest:exact": "4", "ene": "not_identified",
    "ln_total": "exact", "ln_total:exact": "3", "pt": "pT1c", "pn": "pN1a",
    "n_suffix": ["sn"], "biomarkers_done": ["er", "her2_ihc"], "er": "positive",
    "er_percent": "90", "her2_ihc": "1plus",
}


def test_protocols_load(protocols):
    assert {"breast_invasive_res", "colorectal_res"} <= set(protocols)
    assert len(protocols) >= 100
    for pid in ("stomach", "esophagus", "panc_exo", "uterus", "cervix", "ovary_ft_perit",
                "vulva", "soft_tissue", "gist", "bone"):
        assert pid in protocols, pid


def test_breast_complete_case(protocols):
    p = protocols["breast_invasive_res"]
    assert [i.id for i in p.missing_required(BREAST)] == []
    text = p.render_text(BREAST, {"case_number": "H-1"})
    assert "Najveći kontinuirani fokus invazivnog karcinoma: 17 mm" in text
    assert "pTNM (AJCC 8): pT1cN1a(sn)" in text
    # hidden conditional items not shown (no DCIS percent given, tumour extent n/a)
    assert "Status kože" not in text


def test_breast_conditionals(protocols):
    p = protocols["breast_invasive_res"]
    a = dict(BREAST, ln_status="negative")
    missing = {i.id for i in p.missing_required(a)}
    assert "ln_macro" not in missing          # hidden when nodes negative
    a = dict(BREAST)
    del a["ln_total:exact"]
    assert "ln_total" in {i.id for i in p.missing_required(a)}  # exact number required


def test_nottingham():
    assert calculators.nottingham({"tubules": "s3", "pleomorphism": "s3", "mitoses": "s2"})[0] == "g3"
    assert calculators.nottingham({"tubules": "s1", "pleomorphism": "s2", "mitoses": "s1"})[0] == "g1"
    assert calculators.nottingham({"tubules": "s2", "pleomorphism": "s2", "mitoses": "s3"})[0] == "g2"
    assert calculators.nottingham({"tubules": "s2"}) is None


@pytest.mark.parametrize("mm,code", [(1, "pT1mi"), (3, "pT1a"), (10, "pT1b"), (10.5, "pT1c"),
                                     (20, "pT1c"), (21, "pT2"), (50, "pT2"), (51, "pT3")])
def test_breast_pt_size(mm, code):
    assert calculators.breast_pt({"tumor_size": "largest", "tumor_size:largest": str(mm)})[0] == code


def test_breast_pt_t4():
    a = {"tumor_size": "largest", "tumor_size:largest": "15", "tumor_extent": "applicable", "skin": "ulcer"}
    assert calculators.breast_pt(a)[0] == "pT4b"
    a["skeletal_muscle"] = "chest_wall"
    assert calculators.breast_pt(a)[0] == "pT4c"


@pytest.mark.parametrize("macro,micro,itc,code", [
    (0, 0, 0, "pN0"), (0, 0, 2, "pN0i"), (0, 2, 0, "pN1mi"), (1, 0, 0, "pN1a"),
    (2, 2, 0, "pN2a"), (10, 0, 0, "pN3a")])
def test_breast_pn(macro, micro, itc, code):
    a = {"ln_status": "positive", "ln_macro": "exact", "ln_macro:exact": str(macro),
         "ln_micro": "exact", "ln_micro:exact": str(micro), "ln_itc": "exact", "ln_itc:exact": str(itc)}
    assert calculators.breast_pn(a)[0] == code


@pytest.mark.parametrize("n,dep,code", [(0, True, "pN1c"), (1, False, "pN1a"), (3, False, "pN1b"),
                                        (4, False, "pN2a"), (7, False, "pN2b")])
def test_crc_pn(n, dep, code):
    a = {"ln_status": "positive", "ln_positive": "exact", "ln_positive:exact": str(n),
         "tumor_deposits": "present" if dep else "not_identified"}
    assert calculators.crc_pn(a)[0] == code
    assert calculators.crc_pn({"ln_status": "negative", "tumor_deposits": "present"})[0] == "pN1c"


def test_crc_rectal_conditionals(protocols):
    p = protocols["colorectal_res"]
    a = {"tumor_site": ["sigmoid"], "margin_invasive": "negative"}
    vis = {it.id for _, it in p.visible_items(a)}
    assert "mesorectum" not in vis and "radial_distance" not in vis
    a["tumor_site"] = ["rectum"]
    vis = {it.id for _, it in p.visible_items(a)}
    assert {"mesorectum", "rectal_location", "radial_distance", "distal_distance"} <= vis


def test_mmr():
    a = {"mlh1": "loss", "pms2": "loss", "msh2": "intact", "msh6": "intact"}
    assert calculators.mmr_interpretation(a)[0] == "mlh1_pms2"


def test_chained_visibility(protocols):
    p = protocols["breast_invasive_res"]
    # dcis_percent depends on dcis_extent which depends on dcis
    a = {"dcis": "not_identified", "dcis_extent": ["admixed"], "dcis_percent": "30"}
    assert not evaluate(p.item("dcis_percent").show_if, a, p)


def test_y_prefix(protocols):
    p = protocols["breast_invasive_res"]
    a = dict(BREAST, modifier=["y"], treatment_breast="response", treatment_ln="response")
    assert "ypT1cN1a(sn)" in p.render_text(a)


def test_exports_and_db(protocols, tmp_path):
    p = protocols["breast_invasive_res"]
    meta = {"case_number": "H-2026|1", "patient": "Petar Petrović", "patient_id": "123", "pathologist": "Dr X",
            "status": "final"}
    hl7 = export.to_hl7(p, BREAST, meta)
    assert hl7.startswith("MSH|^~\\&|BRPIS")
    assert "H-2026\\F\\1" in hl7  # escaped pipe
    assert "OBX|" in hl7
    js = export.to_json(p, BREAST, meta)
    assert '"pt"' in js and "Petrović" not in js and '"patient_id": "123"' in js
    assert "Petrović" not in hl7 and "Petrović" not in p.render_text(BREAST, meta)

    db = CaseDB(tmp_path / "t.db")
    cid = db.save(None, meta, p, BREAST, p.render_text(BREAST, meta), "draft")
    db.save(cid, meta, p, BREAST, "", "final")
    assert db.get(cid)["status"] == "final"
    assert db.search("123")[0]["id"] == cid and db.search("Petrov") == []
    assert "Petrov" not in str(dict(db.conn.execute("SELECT * FROM cases").fetchone()))
    db.reopen(cid)
    assert db.get(cid)["status"] == "draft"


@pytest.mark.parametrize("count,diam,score", [
    (4, "0.40", "s1"), (5, "0.40", "s2"), (10, "0.40", "s3"),
    (7, "0,50", "s1"), (14, "0.50", "s2"), (15, "0.50", "s3"),
    (13, "0.69", "s1"), (27, "0.69", "s2"), (28, "0.69", "s3")])
def test_mitotic_score(count, diam, score):
    assert calculators.mitotic_score({"mitotic_count": str(count), "field_diameter": diam})[0] == score


def test_mitotic_table_consistent():
    assert len(calculators.MITOSIS_TABLE) == 30
    prev = (0, 0)
    for d in sorted(calculators.MITOSIS_TABLE):
        s1, s3 = calculators.MITOSIS_TABLE[d]
        assert s1 < s3 and s1 >= prev[0] and s3 >= prev[1]
        prev = (s1, s3)
    assert calculators.mitotic_score({"mitotic_count": "5", "field_diameter": "0.75"}) is None


@pytest.mark.parametrize("pct,er,pr", [("0", "negative", "negative"), ("1", "low", "positive"),
                                       ("10", "low", "positive"), ("11", "positive", "positive")])
def test_receptor_status(pct, er, pr):
    assert calculators.er_status({"er_percent": pct})[0] == er
    assert calculators.pr_status({"pr_percent": pct})[0] == pr


@pytest.mark.parametrize("s,c", [("0", "rcb0"), ("1.36", "rcb1"), ("1.37", "rcb2"), ("3.28", "rcb2"), ("3.5", "rcb3")])
def test_rcb(s, c):
    assert calculators.rcb_class({"rcb_score": s})[0] == c


@pytest.mark.parametrize("n,c", [(0, "low"), (4, "low"), (5, "intermediate"), (9, "intermediate"), (10, "high")])
def test_budding(n, c):
    assert calculators.crc_budding({"buds_number": str(n)})[0] == c


def test_notes_present(protocols):
    for p in (protocols["breast_invasive_res"], protocols["colorectal_res"]):
        assert p.notes
        for it in p.items():
            if it.note:
                assert it.note in p.notes and p.notes[it.note]["text"].strip()
    assert protocols["breast_invasive_res"].item("overall_grade").note == "E"
    assert protocols["colorectal_res"].item("budding").note == "H"


def test_exclude_from_report(protocols):
    p = protocols["breast_invasive_res"]
    a = dict(BREAST, mitotic_count="12", field_diameter="0.55", _excluded=["mitotic_count", "field_diameter", "pn"])
    text = p.render_text(a)
    assert "Broj mitoza" not in text and "Prečnik vidnog polja" not in text
    assert "pN kategorija" not in text
    assert "pTNM (AJCC 8): pT1c" in text and "pN1a" not in text   # summary respects exclusion
    # data is kept and flagged in the structured export
    full = {r["item_id"]: r for r in p.render_items(a, include_excluded=True)}
    assert full["mitotic_count"]["in_report"] is False and full["pt"]["in_report"] is True
    assert '"in_report": false' in export.to_json(p, a, {})
    assert "Broj mitoza" not in export.to_hl7(p, a, {})
    assert [i.id for i in p.excluded_required(a)] == ["pn"]
    assert p.missing_required(a) == []                       # exclusion does not affect completeness


@pytest.mark.parametrize("pct,inten,opt", [("85", "strong", "ps5_is3"), ("50", "moderate", "ps4_is2"),
                                           ("20", "weak", "ps3_is1"), ("5", "strong", "ps2_is3"),
                                           ("0.5", "weak", "ps1_is1"), ("0", None, "ps0")])
def test_allred_suggestion(pct, inten, opt):
    a = {"er_percent": pct}
    if inten:
        a["er_intensity"] = inten
    assert calculators.SUGGESTERS["er_allred"](a)[0] == opt


def test_allred_report_format(protocols):
    p = protocols["breast_invasive_res"]
    a = dict(BREAST, er_percent="85", er_intensity="strong", er_allred="ps5_is3")
    assert "Allred skor 8 (5+3) - izrazito pozitivan" in p.render_text(a)
    a["_excluded"] = ["er_allred"]
    assert "Allred" not in p.render_text(a)


def test_allred_asco_conflict(protocols):
    p = protocols["breast_invasive_res"]
    a = dict(BREAST, biomarkers_done=["er", "pr"], pr="negative", pr_percent="0.5",
             pr_intensity="strong", pr_allred="ps1_is3")
    assert "pr_allred" in p.warnings(a)
    text = p.render_text(a)
    assert "Allred skor 4 (1+3) - slabo pozitivan\n  Napomena: status određen prema ASCO/CAP" in text
    a.update(pr_percent="50", pr_intensity="moderate", pr_allred="ps4_is2", pr="positive")
    assert "pr_allred" not in p.warnings(a)


def test_all_protocols_metadata_and_text(protocols):
    import re
    from sinoptik.engine import CATEGORY_ORDER
    for p in protocols.values():
        assert p.category in CATEGORY_ORDER, (p.id, p.category)
        assert p.kind in ("Resekcija", "Biopsija", "Biomarkeri", "Obdukcija", "Citologija"), p.id
        own = (p.category in ("Netumorski nalazi", "Citologija") or p.source.startswith("BRPIS")
               or p.id.startswith("nt_"))
        if not own:   # own templates (v0.36, perinatal and paediatric autopsy; v0.143.0 nt_ovary_bx „Jajnik – biopsija”,
            # v0.145.0 nt_liver_bx „Jetra – iglena biopsija”) are not converted from CAP
            assert p.cap_file and p.cap_file.endswith(".docx"), p.id
        for it in p.items():
            assert it.label and not re.search(r"[\u0400-\u04FF]", it.label), (p.id, it.id)
            for o in it.options:
                assert o.label and not re.search(r"[\u0400-\u04FF]", o.label), (p.id, it.id, o.id)
        assert p.render_text({}) is not None


def test_converted_tnm_summary(protocols):
    p = protocols["stomach"]
    pt = next(o.id for o in p.item("pt_category").options if o.code == "pT3")
    pn = next(o.id for o in p.item("pn_category").options if o.code == "pN1")
    text = p.render_text({"pt_category": pt, "pn_category": pn, "modified_classification": ["y"]})
    assert "pTNM (AJCC-UICC 8): ypT3N1" in text
    a = {"pt_category": pt, "pn_category": pn, "_excluded": ["pn_category"]}
    assert "pTNM (AJCC-UICC 8): pT3\n" in p.render_text(a) + "\n"


def test_compact_tnm_and_pm_suggestions(protocols):
    assert calculators.compact_tnm("y", "pT4b", "pN2a", "pM1c") == "ypT4bN2aM1c"
    assert calculators.compact_tnm("", "", "pN1", "") == "pN1"
    crc = protocols["colorectal_res"]
    assert crc.suggestions({"distant_sites": ["liver"]})["pm"][0] == "pM1a"
    assert crc.suggestions({"distant_sites": ["liver", "nonregional_ln"]})["pm"][0] == "pM1b"
    assert crc.suggestions({"distant_sites": ["liver", "peritoneum"]})["pm"][0] == "pM1c"
    assert crc.suggestions({"distant_sites": ["na"]})["pm"][0] == "na"
    br = protocols["breast_invasive_res"]
    assert br.suggestions({"distant_sites": ["bone"]})["pm"][0] == "pM1"
    net = protocols["panc_endo"]
    code = lambda a: net.item("pm_category").option(net.suggestions(a)["pm_category"][0]).code
    assert code({"distant_site_involved_if_applicable": ["liver"]}) == "pM1a"
    assert code({"distant_site_involved_if_applicable": ["lung"]}) == "pM1b"
    assert code({"distant_site_involved_if_applicable": ["liver", "bone"]}) == "pM1c"
    st = protocols["stomach"]
    s = st.suggestions({"distant_site_involved_if_applicable": ["liver"]})
    assert st.item("pm_category").option(s["pm_category"][0]).code == "pM1"


def test_staging_notes(protocols):
    assert "pM1c1" in protocols["colorectal_res"].item("pm").staging_note
    assert "LCIS" in protocols["breast_invasive_res"].item("pt").staging_note
    assert protocols["testis"].item("pt_category").staging_note
    assert protocols["uterus"].item("pt_category").staging_note
    assert protocols["lung"].item("pt_category").staging_note is None   # CAP = AJCC 9 = UICC 9


def test_extended_tnm(protocols):
    p = protocols["colorectal_res"]
    a = {"pt": "pT4b", "pn": "pN2a", "pm": "pM1c", "lvi": ["small", "large_extramural"],
         "pni": "present", "budding": "high", "margin_invasive": "negative", "grade": "g3",
         "mmr_done": "done", "mmr_interpretation": "proficient", "tumor_deposits": "present",
         "deposits_number": "exact", "deposits_number:exact": "2"}
    assert "Prošireni" not in p.render_text(a)                      # off by default
    a["_ext_tnm"] = "uicc"
    assert "Prošireni TNM: pT4bN2aM1c L1 V1 Pn1 G3 R0 | Bd3 TD2 pMMR" in p.render_text(a)
    a["_ext_tnm"] = "compact"
    assert "Prošireni TNM: pT4bN2aM1cL1V1Pn1G3R0Bd3TD2pMMR" in p.render_text(a)
    a.update(lvi=["nos"], _ext_tnm="uicc")
    assert " LV1 Pn1" in p.render_text(a)
    b = protocols["breast_invasive_res"]
    t = b.render_text({"pt": "pT1c", "pn": "pN0", "lvi": "not_identified", "overall_grade": "g2", "histologic_type": "nst",
                       "margin_invasive": "gt2", "er": "positive", "pr": "positive",
                       "her2_ihc": "1plus", "_ext_tnm": "uicc"})
    assert "Prošireni TNM: pT1cN0 L0 V0 G2 R0 | ER+ PR+ HER2 1+" in t
    s = protocols["stomach"]
    pt = next(o.id for o in s.item("pt_category").options if o.code == "pT3")
    t = s.render_text({"pt_category": pt, "perineural_invasion": "present",
                       "lymphatic_and_or_vascular_invasion": ["not_identified"],
                       "histologic_grade": "g3_poorly_differentiated", "_ext_tnm": "uicc"})
    assert "Prošireni TNM: pT3 L0 V0 Pn1 G3" in t


def test_converter_keeps_present_option(protocols):
    # regression: "___ Present" used to be merged into the previous option
    opts = [o.id for o in protocols["ampulla"].item("perineural_invasion").options]
    assert "present" in opts
    assert "dog1" in [o.id for o in protocols["gist"].item("immunohistochemical_studies").options]


# ---------------------------------------------------------------- v0.8 calculators and FIGO
def _code(p, iid, c):
    return next(o.id for o in p.item(iid).options if o.code == c)


def _sug(p, a, iid):
    s = p.suggestions(a).get(iid)
    if not s:
        return None
    o = p.item(iid).option(s[0])
    return o.code or (o.label_en or o.label).split(":")[0].split(" (")[0].split(",")[0]


def _num(item, opt, v):
    return {item: opt, f"{item}:{opt}": v}


def test_figo_suggestions(protocols):
    c, u = protocols["cervix"], protocols["uterus"]
    assert _sug(c, {"pt_category": _code(c, "pt_category", "pT1b2")}, "figo_stage") == "IB2"
    assert _sug(c, {"pt_category": _code(c, "pt_category", "pT1b2"),
                    "pn_category": _code(c, "pn_category", "pN1a")}, "figo_stage") == "IIIC1"
    assert _sug(u, {"pt_category": _code(u, "pt_category", "pT1b")}, "figo_stage") == "IB"
    base = {"histologic_type": "endometrioid_carcinoma", "histologic_grade": "figo_grade_1",
            "myometrial_invasion": "present_inner_half", "lymphatic_and_or_vascular_invasion": "not_identified"}
    assert _sug(u, base, "figo_stage_2") == "IA2"
    assert _sug(u, {**base, "histologic_type": "serous_carcinoma"}, "figo_stage_2") == "IIC"
    assert _sug(u, {**base, "pole_status": "mutated"}, "figo_stage_2") == "IAm"
    assert _sug(u, {**base, "p53_immunohistochemistry": "abnormal_expression_null"}, "figo_stage_2") == "IICm"
    assert _sug(u, {**base, "lymphatic_and_or_vascular_invasion": "present_greater_than_or_equal"},
                "figo_stage_2") == "IIB"
    o = protocols["ovary_ft_perit"]
    assert _sug(o, {"pt_category": _code(o, "pt_category", "pT1a"),
                    "pn_category": _code(o, "pn_category", "pN1b")}, "figo_stage") == "IIIA1(ii)"
    v = protocols["vulva"]
    assert _sug(v, {"pt_category": _code(v, "pt_category", "pT1b"),
                    "pn_category": _code(v, "pn_category", "pN1b")}, "figo_stage") == "IIIB"
    t = protocols["trophoblast"]
    assert _sug(t, {"pm_category": _code(t, "pm_category", "pM1a")}, "figo_stage") == "III"


def test_protocol_calculators(protocols):
    P = protocols
    assert _sug(P["stomach"], {"tumor_extent": "invades_submucosa"}, "pt_category") == "pT1b"
    assert _sug(P["stomach"], _num("number_of_lymph_nodes_with_tumor", "exact_number", "9"), "pn_category") == "pN3a"
    assert _sug(P["esophagus"], {"tumor_extent": "invades_adjacent_structure_or_6"}, "pt_category") == "pT4b"
    assert _sug(P["panc_exo"], _num("tumor_size", "unifocal_invasive_carcinoma_gr", "18"), "pt_category") == "pT1c"
    assert _sug(P["lung"], _num("invasive_tumor_size", "greatest_dimension_in_centimet", "25"), "pt_category") == "pT1c"
    assert _sug(P["thyroid"], {"pt_category": "for_malignant_follicular_cell",
                               **_num("tumor_size", "greatest_dimension_in_centimet", "15")},
                "there_is_no_category_of_carcinoma_in_sit") == "pT1b"
    assert _sug(P["skin_inv_melanoma_res"], {**_num("maximum_tumor_thickness_in_millimeters",
                                                    "specify_in_millimeters", "1.4"), "ulceration": "present"},
                "pt_category") == "pT2b"
    gist = {**_num("tumor_size", "greatest_dimension_in_centimet", "70"),
            **_num("mitotic_rate", "specify_mitotic_rate_per_5_mm2", "3"), "tumor_site": "stomach"}
    assert P["gist"].suggestions(gist)["risk_assessment"][0] == "low_risk"
    assert _sug(P["gist"], gist, "pt_category") == "pT3"
    st = {"fnclcc_differentiation": "2", **_num("mitotic_rate", "specify_mitotic_rate_per_10_hi", "12"),
          "necrosis": "present", **_num("extent_of_necrosis", "specify_percentage", "30")}
    assert P["soft_tissue"].suggestions(st)["histologic_grade"][0].startswith("g2")
    net = {**_num("ki_67_labeling_index", "specify_ki_67_percentage", "25"),
           "mm2_needed_to_assign_tumor_grade": "less_than_2_mitoses_per_2_mm2"}
    assert P["stomach_net"].suggestions(net)["histologic_type_and_grade"][0].startswith("g3")
    pr = P["prostate"].suggestions({"gleason_primary": "4", "gleason_secondary": "3"})["grade"]
    assert pr[0] == "grade_group_3" and "ISUP" in pr[1]
    assert P["prostate_needle_case_bx"].suggestions(
        {"gleason_primary": "5", "gleason_secondary": "4"})["highest_grade"][0] == "grade_group_5_2"
    assert P["breast_invasive_bx"].suggestions(
        {"histologic_grade": "nottingham_score", "tubule_formation": "score_3", "nuclear_pleomorphism": "score_2",
         "see_table_1_in_note_b": "score_2"})["overall_grade"][0] == "grade_2"
    assert _sug(P["hn_oral"], {**_num("tumor_size", "greatest_dimension_in_centimet", "30"),
                               **_num("tumor_depth_of_invasion", "specify_depth_in_millimeters", "12")},
                "doi_is_depth_of_invasion_and_not_tumor_t") == "pT3"
    assert _sug(P["cervix"], {**_num("depth_of_stromal_invasion", "specify_in_millimeters", "7"),
                              **_num("tumor_size", "greatest_dimension_in_centimet", "30")}, "pt_category") == "pT1b2"


def test_oral_and_thyroid_tnm_in_summary(protocols):
    o = protocols["hn_oral"]
    pt = _code(o, "doi_is_depth_of_invasion_and_not_tumor_t", "pT2")
    assert "pTNM" in o.render_text({"doi_is_depth_of_invasion_and_not_tumor_t": pt})


def test_v09_remaining_protocol_calculators(protocols):
    P = protocols
    T = "regional_lymph_node_status"
    pos = {T: "regional_lymph_nodes_present_t"}
    n = lambda k, iid="number_of_lymph_nodes_with_tumor": {**pos, **_num(iid, "exact_number", str(k))}
    # node status → "pN not assigned" (no pNX code since the CAP check of 14 Dec 2026) / pN0 for any protocol, generic pN1
    assert _sug(P["adrenal"], {T: "not_applicable"}, "pn_category") == "pN not assigned"
    assert _sug(P["adrenal"], {T: "regional_lymph_nodes_present_a"}, "pn_category") == "pN0"
    assert _sug(P["adrenal"], n(2), "pn_category") == "pN1"
    assert _sug(P["thyroid"], {T: "regional_lymph_nodes_present_a"}, "pn_category") == "pN0a"
    # GI / hepatobiliary
    assert _sug(P["ampulla"], {"tumor_extent": ["invades_into_muscularis_propri", "extends_more_than_0_5_cm_into"]},
                "pt_category") == "pT3b"
    assert _sug(P["bileductph"], {"tumor_extent": "invades_adjacent_liver_parench"}, "pt_category") == "pT2b"
    assert P["appendix"].suggestions({"histologic_type": "low_grade_appendiceal_mucinous",   # pTis (LAMN) only for LAMN
                                      "tumor_extent": "acellular_mucin_invades_muscul"})["pt_category"][0] \
        == "ptis_low_grade_appendiceal_muc"
    assert _sug(P["anus"], _num("tumor_size", "greatest_dimension_in_centimet", "30"), "pt_category") == "pT2"
    assert _sug(P["anus"], {**pos, **_num("number_of_external_iliac_nodes_with_tumo", "exact_number", "1"),
                            "other_regional_nodal_site_with_tumor": ["right_inguinal"]}, "pn_category") == "pN1c"
    # urinary / male genital
    assert _sug(P["bladder"], {"tumor_extent": ["invades_deep_muscularis_propri", "invades_adjacent_structure_pro"]},
                "pt_category") == "pT4a"
    assert _sug(P["bladder"], n(3), "pn_category") == "pN2"
    assert _sug(P["prostate"], {"extraprostatic_extension": "present_focal",
                                "seminal_vesicle_invasion": "not_identified"}, "pt_category") == "pT3a"
    assert _sug(P["testis"], {"tumor_extent": ["limited_to_testis"], "the_germinoma_family_of_tumors": "seminoma",
                              **_num("tumor_size", "greatest_dimension_of_main_tum", "35")}, "pt_category") == "pT1b"
    assert _sug(P["penis"], {"tumor_extent": ["glans_invades_lamina_propria"], "lymphatic_and_or_vascular_invasion":
                             "present"}, "pt_category") == "pT1b"
    assert _sug(P["urethra"], {"male": "carcinoma_of_prostatic_urethra_6"}, "pt_category") is not None
    # thorax, H&N, skin
    # AJCC version 9: mediastinal pleura no longer upstages; size decides T1a / T1b
    assert _sug(P["thymus"], {"site_involved_by_direct_tumor_invasion": ["mediastinal_pleura"]},
                "pt_category") == "pT1"
    lung = {**n(3), "specimen_laterality": "right", "right_nodal_stations_involved": "4r_lower_paratracheal",
            "central_nodal_stations_involved": "7_subcarinal"}
    assert _sug(P["lung"], lung, "pn_category") == "pN2b"
    hn = {**n(1), "laterality_of_lymph_node_with_tumor": "ipsilateral", "extranodal_extension": "not_identified",
          **_num("specify_in_centimeters", "exact_size", "40")}
    assert _sug(P["hn_larynx"], hn, "pn_category") == "pN2a"
    assert _sug(P["hn_salivary_res"], {**hn, "extranodal_extension": "present"}, "pn_category") == "pN2"
    assert _sug(P["hn_hpv_assoc_oropharynx_res"], {**n(3), "extranodal_extension": "not_identified"},
                "pn_category") == "pN1b"
    mel = {**n(2, "total_number_of_lymph_nodes_with_tumor"),
           **_num("number_of_sentinel_lymph_nodes_with_tumo", "exact_number", "2")}
    assert _sug(P["skin_inv_melanoma_res"], mel, "pn_category") == "pN2a"
    # gynaecology, eye, bone, breast
    assert _sug(P["vulva"], {**pos, **_num("number_of_nodes_with_metastasis_greater", "exact_number", "1")},
                "pn_category") == "pN1b"
    assert _sug(P["ovary_ft_perit"], {"largest_extrapelvic_peritoneal_focus": "macroscopic_2"},
                "pt_category") == "pT3c"
    assert _sug(P["vagina"], {"any_organ_not_selected_is_either_not_inv": "paravaginal_tissues",
                              **_num("tumor_size", "greatest_dimension_in_centimet", "30")}, "pt_category") == "pT2b"
    uv = {**_num("specify_in_millimeters_3", "exact_measurement", "14"),
          **_num("specify_in_millimeters_5", "exact_measurement", "7"),
          "other_ocular_structures_involved_by_tumo": ["ciliary_body"], "scleral_involvement": "not_identified"}
    assert P["uvea_mel"].suggestions(uv).get("ciliary_body_and_choroid", ("",))[0].startswith("pt3b")
    assert _sug(P["retinoblastoma"], {"other_ocular_structures_involved_by_tumo": ["choroid_massive"],
                                      "extent_of_optic_nerve_invasion": "none_identified"}, "pt_category") == "pT3a"
    assert _sug(P["breast_phyllodes"], {"ptnm_classification_2": "tumor_is_malignant",
                                        **_num("tumor_size", "greatest_dimension_in_millimet", "62")},
                "pt_category") == "pT2"


def test_rcb_calculator(protocols):
    from sinoptik.calculators import rcb_index
    # hand-checked example: d_prim = √(20·15), f_inv = 0.9·0.3, LN 2, d_met 5 mm
    assert abs(rcb_index(20, 15, 30, 10, 2, 5) - 3.2657) < 1e-3
    assert rcb_index(0, 0, 0, 0, 0, 0) == 0
    p = protocols["breast_invasive_res"]
    a = {"treatment_breast": "response", "rcb_d1": "20", "rcb_d2": "15", "rcb_cellularity": "30",
         "rcb_insitu": "10", "ln_status": "positive", "ln_macro": "exact", "ln_macro:exact": "1",
         "ln_micro": "exact", "ln_micro:exact": "1", "ln_largest": "exact", "ln_largest:exact": "5"}
    s = p.suggestions(a)
    assert s["rcb_ln"][0] == "2" and s["rcb_dmet"][0] == "5"
    a.update(rcb_ln="2", rcb_dmet="5")
    s = p.suggestions(a)
    assert s["rcb_score"][0] == "3.266"
    assert s["rcb_class"][0] == "rcb2"
    a["rcb_score"] = "3,266"
    assert p.same_answer(p.item("rcb_score"), a["rcb_score"], s["rcb_score"][0])
    pcr = {"treatment_breast": "pcr", "rcb_d1": "0", "rcb_d2": "0", "rcb_cellularity": "0", "rcb_insitu": "0",
           "ln_status": "negative"}
    s = p.suggestions(pcr)
    pcr.update(rcb_ln=s["rcb_ln"][0], rcb_dmet=s["rcb_dmet"][0])
    assert p.suggestions(pcr)["rcb_class"][0] == "rcb0"


def test_autopsy_protocols(protocols):
    p, cns = protocols["autopsy_adult"], protocols["autopsy_adult_cns"]
    assert p.category == cns.category == "Obdukcija"
    assert p.source == "CAP Autopsy.Adult 1.0.0.0"
    a = {"pericardium": ["unremarkable"], "body_weight_in_kilograms": "80", "body_length_in_centimeters": "180",
         "left_main_coronary_artery": "coronary_atherosclerosis_prese", "percent_stenosis": "70",
         "heart_weight_in_grams": "350"}
    assert p.suggestions(a)["body_mass_index"][0] == "24.7"
    vis = {it.id for _, it in p.visible_items(a)}
    assert "pattern_of_stenosis" in vis and "pattern_of_stenosis_2" not in vis
    assert "prostate_weight_in_grams" in vis            # organ weights are always shown
    txt = p.render_text(a)
    assert "Perikard: Bez osobenosti (smeđkast, gladak i intaktan perikard)" in txt
    assert "Masa srca: 350 g" in txt and "Prema: CAP Autopsy.Adult 1.0.0.0\n" in txt
    defined = [o for it in p.items() for o in it.options if o.define]
    assert len(defined) == 82
    assert any(o.define for it in cns.items() for o in it.options)


def test_old_database_patient_names_removed(protocols, tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript(
        "CREATE TABLE cases (id INTEGER PRIMARY KEY AUTOINCREMENT, case_number TEXT NOT NULL, patient TEXT,"
        " patient_id TEXT, pathologist TEXT, protocol_id TEXT NOT NULL, protocol_version TEXT NOT NULL,"
        " answers TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft', report_text TEXT, created_at TEXT NOT NULL,"
        " updated_at TEXT NOT NULL, finalized_at TEXT);"
        "INSERT INTO cases (case_number, patient, patient_id, protocol_id, protocol_version, answers, created_at,"
        " updated_at) VALUES ('1/26', 'Petar Petrović', '123', 'breast_invasive_res', '1', '{}', 'x', 'x');")
    con.commit()
    con.close()
    db = CaseDB(path)
    cols = {r[1] for r in db.conn.execute("PRAGMA table_info(cases)")}
    row = dict(db.conn.execute("SELECT * FROM cases").fetchone())
    assert row["patient_id"] == "123" and not row.get("patient")
    assert "patient" not in cols or row["patient"] is None
    db.conn.close()
    assert "Petrovi".encode() not in path.read_bytes()


def test_rcb_matches_published_scores():
    """161 cases from the TransNEO cohort (Sammut et al., Nature 2022; Supplementary Table 1):
    the six calculator inputs and the published RCB index / class."""
    import csv
    from pathlib import Path
    from sinoptik.calculators import rcb_index, rcb_class
    rows = list(csv.DictReader(open(Path(__file__).parent / "data" / "rcb_transneo.csv")))
    assert len(rows) == 161
    names = {"rcb0": "pCR", "rcb1": "RCB-I", "rcb2": "RCB-II", "rcb3": "RCB-III"}
    for r in rows:
        v = rcb_index(*(float(r[k]) for k in ("d1", "d2", "cellularity_pct", "cis_pct", "pos_LN", "max_met")))
        assert abs(v - float(r["RCB_published"])) <= 0.0101, r["case"]
        assert names[rcb_class({"rcb_score": f"{v:.3f}"})[0]] == r["class_published"], r["case"]


def test_v012_criteria_calculators(protocols):
    P = protocols
    lx = P["hn_larynx"]
    assert _sug(lx, {"pt_category": "glottis", "crit_glottis": ["t1a", "t1b"]}, "pt_category_3") == "pT1b"
    assert _sug(lx, {"pt_category": "supraglottis", "crit_supraglottis": ["t2", "t3"]}, "pt_category_2") == "pT3"
    assert _sug(lx, {"pt_category": "subglottis", "crit_subglottis": ["t4b"]}, "pt_category_4") == "pT4b"
    assert _sug(P["hn_nasal"], {"pt_category": "maxillary_sinus", "crit_maxillary": ["t2"]}, "pt_category_2") == "pT2"
    assert _sug(P["hn_nasal"], {"pt_category": "nasal_cavity_and_ethmoid_sinus", "crit_nasal_ethmoid": ["t3"]},
                "pt_category_3") == "pT3"
    assert _sug(P["hn_nasopharynx_res"], {"crit_nasopharynx": ["t2"]}, "pt_category") == "pT2"
    hp = {"pt_category": "hypopharynx", "crit_hypopharynx": ["t1"],
          **_num("tumor_size", "greatest_dimension_in_centimet", "30")}
    assert _sug(P["hn_hpv_ind_oropharynx_hypopharynx"], hp, "pt_category_3") == "pT2"    # size wins
    assert _sug(P["hn_mucosalmelanoma_res"], {"crit_mucosal_melanoma": ["t3", "t4a"]}, "pt_category") == "pT4a"
    uv = P["uvea_mel"]
    assert _sug(uv, {"iris_extent": "iris", "iris_clock_hours": "4", "iris_glaucoma": "no"}, "iris") == "pT1b"
    assert _sug(uv, {"iris_extent": "ciliary_body_choroid", "iris_glaucoma": "no"}, "iris") == "pT2b"
    assert _sug(uv, {"iris_extent": "iris", "scleral_involvement": "extrascleral_less_than_or_equa"}, "iris") == "pT4a"
    bone = P["bone"]
    sp = {"ptnm_classification_2": "histologic_type_appropriate_fo", "pt_category": "spine"}
    assert _sug(bone, {**sp, "spine_segments": "3"}, "pt_category_3") == "pT2"
    assert _sug(bone, {**sp, "spine_segments": "2", "spine_flags": ["canal"]}, "pt_category_3") == "pT4a"
    pv = {"ptnm_classification_2": "histologic_type_appropriate_fo", "pt_category": "pelvis",
          "pelvis_segments": "2", "pelvis_flags": ["extraosseous"],
          **_num("tumor_size", "greatest_dimension_in_centimet", "90")}
    assert _sug(bone, pv, "pt_category_4") == "pT3b"
    assert bone.suggestions({"histologic_type": "osteogenic_tumors_conventional"})["histologic_grade"][0] \
        == "g3_poorly_differentiated_high"
    assert bone.suggestions({"histologic_type": "chondrogenic_tumors_chondrosar", "chondrosarcoma_grade": "2"}) \
        ["histologic_grade"][0] == "g2_moderately_differentiated_h"
    st = P["soft_tissue"]
    base = {"ptnm_classification_2": "histologic_type_appropriate_fo"}
    assert _sug(st, {**base, "pt_category": "abdomen_and_thoracic_visceral", "visceral_extent": "serosa"},
                "pt_category_4") == "pT2a"
    assert _sug(st, {**base, "pt_category": "abdomen_and_thoracic_visceral", "visceral_sites": "4"},
                "pt_category_4") == "pT4b"
    assert _sug(st, {**base, "pt_category": "orbit", "orbit_extent": "none",
                     **_num("tumor_size", "greatest_dimension_in_centimet", "15")}, "pt_category_6") == "pT1"


def _oid(p, a, iid):
    s = p.suggestions(a).get(iid)
    return s[0] if s else None


def test_v13_note_defined_rules(protocols):
    P = protocols
    g = lambda pid, a, iid: _oid(P[pid], a, iid)
    # grade fixed by histologic type
    assert g("uterus", {"histologic_type": "serous_carcinoma"}, "histologic_grade") == "high_grade"
    assert g("ovary_ft_perit", {"histologic_type": "high_grade_serous_carcinoma"}, "histologic_grade") == "not_applicable"
    assert g("ovary_ft_perit", {"3_tier_grading_system": "grade_2"}, "2_tier_grading_system") == "high_grade"
    K = "see_table_for_renal_carcinoma_subtype_gr"
    assert g("kidney", {"sarcomatoid_features": "present"}, K) == "g4_extreme_nuclear_pleomorphis"
    assert g("kidney", {"oncocytic_and_chromophobe_renal_tumors": "chromophobe_renal_cell_carcino"}, K) == "not_applicable"
    assert g("gallbladder", {"histologic_type": "signet_ring_cell_carcinoma"}, "histologic_grade") \
        == "g3_poorly_differentiated"
    # CAP audit A (14 Dec): urology type/grade groups are shown once ticked in their selector
    assert g("bladder", {"histologic_type_groups": ["urothelial"], "urothelial": "urothelial_carcinoma_micropapi",
                         "histologic_grade_system": "for_urothelial_carcinoma_other_variants"},
             "for_urothelial_carcinoma_other_variants") == "high_grade"
    meso = {"histologic_type": "epithelioid_mesothelioma", "nuclear_grade": "2"}
    assert g("pleurapericard", {**meso, "necrosis": "present"}, "histologic_grade") == "high_grade"
    assert g("pleurapericard", {**meso, "necrosis": "not_identified"}, "histologic_grade") == "low_grade"
    assert g("centralnervoussystem_bx_res", {"adult_type_diffuse_gliomas": "glioblastoma_idh_wildtype"},
             "integrated_histologic_molecular_grade") == "cns_who_grade_4"
    assert g("soft_tissue", {"histologic_type": "tumors_of_uncertain_differenti_11"}, "fnclcc_differentiation") == "3"
    assert g("soft_tissue", {"histologic_type": "tumors_of_uncertain_differenti_14"}, "histologic_grade") \
        == "ungraded_sarcoma_not_applicabl"
    # other note definitions
    assert _sug(P["thymus"], {"site_involved_by_direct_tumor_invasion": ["lung_involved"]}, "pt_category") == "pT2"
    assert _sug(P["thymus"], {"site_involved_by_direct_tumor_invasion": ["mediastinal_fat"],
                              **_num("tumor_size", "greatest_dimension_in_centimet", "60")}, "pt_category") == "pT1b"
    assert _sug(P["appendix"], {"regional_lymph_node_status": "regional_lymph_nodes_present_a", "tumor_deposits": "present"},
                "pn_category") == "pN1c"
    assert _sug(P["lung"], {"visceral_pleura_invasion": "present"}, "pt_category") == "pT2a"
    cr = P["colorectal_res"]
    assert _oid(cr, {"ln_status": "negative", "tumor_deposits": "present"}, "pn") == "pN1c"
    assert _oid(cr, {"ln_status": "positive", "ln_positive": "exact", "ln_positive:exact": "5"}, "pn") == "pN2a"
    sg = P["hn_salivary_res"]
    assert _oid(sg, {"histologic_type": "salivary_duct_carcinoma"}, "grade_intrinsic_biologic_potential") \
        == "high_high_grade_transformation"
    assert _oid(sg, {"histologic_type": "acinic_cell_carcinoma"}, "grade_intrinsic_biologic_potential") == "low"
    assert _oid(sg, {"histologic_type": "mucoepidermoid_carcinoma"}, "grade_intrinsic_biologic_potential") is None
    # size boundaries are inclusive (≤) as in the AJCC definitions
    sz = lambda v: _num("tumor_size", "greatest_dimension_in_centimet", v)
    assert _sug(P["panc_endo"], sz("20"), "pt_category") == "pT1"
    assert _sug(P["hn_skin_cutaneous"], sz("20"), "pt_category") == "pT1"
    assert _sug(P["hn_skin_cutaneous"], sz("40"), "pt_category") == "pT2"


def test_v14_who_notes_and_grades(protocols):
    P = protocols
    from sinoptik.who_notes import WHO_NOTES
    for pid, d in WHO_NOTES.items():
        for iid in d:
            assert P[pid].item(iid).who_note, (pid, iid)
    assert "dvostepeni" in P["colorectal_res"].item("grade").who_note
    cns = P["centralnervoussystem_bx_res"]
    g = "integrated_histologic_molecular_grade"
    assert _oid(cns, {"ependymal_tumors": "subependymoma"}, g) == "cns_who_grade_1"
    assert _oid(cns, {"integrated_diagnosis": "other_cns_embryonal_tumors_cns_2"}, g) is None   # BCOR ITD: no grade
    assert _oid(cns, {"integrated_diagnosis": "germ_cell_tumors_germinoma"}, g) is None
    assert _oid(P["colorectal_res"], {"histologic_type": "medullary"}, "grade") == "na"


def test_v15_who_reporting_notes(protocols):
    from sinoptik.who_notes import WHO_REPORTING
    for pid, d in WHO_REPORTING.items():
        for iid in d:
            assert protocols[pid].item(iid).who_note, (pid, iid)
    assert "okvir 7.03" in protocols["colorectal_res"].item("lvi").who_note


def test_v16_database_values_fts_and_migration(protocols, tmp_path):
    import json
    import sqlite3
    from sinoptik.db import CaseDB
    # an old v1 database with one case
    old = tmp_path / "old.db"
    c = sqlite3.connect(old)
    c.executescript("""CREATE TABLE cases (id INTEGER PRIMARY KEY AUTOINCREMENT, case_number TEXT NOT NULL,
        patient_id TEXT, pathologist TEXT, protocol_id TEXT NOT NULL, protocol_version TEXT NOT NULL,
        answers TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft', report_text TEXT, created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL, finalized_at TEXT);""")
    ans = {"tumor_size": "greatest_dimension_in_centimet", "tumor_size:greatest_dimension_in_centimet": "2,5",
           "lymphovascular_invasion": "present"}
    p = protocols["anus"]
    c.execute("INSERT INTO cases (case_number, protocol_id, protocol_version, answers, report_text, created_at,"
              " updated_at) VALUES ('12/26','anus',?,?,'Duktalni adenokarcinom pankreasa, želudac','x','x')",
              (p.version, json.dumps(ans)))
    c.commit(); c.close()
    db = CaseDB(old, protocols, tmp_path)
    from sinoptik.db import SCHEMA_VERSION
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert list(tmp_path.glob(f"old_pre-v{SCHEMA_VERSION}_*.db")), "backup before migration"
    size = db.conn.execute("SELECT num, unit FROM case_values WHERE variable='tumor_size'").fetchone()
    assert tuple(size) == (25.0, "mm")
    assert db.search("zeludac") and db.search("adeno") and db.search("12/26")
    assert db.search_values([{"variable": "tumor_size", "op": ">=", "value": 20},
                             {"variable": "lvi", "op": "=", "value": "present"}]) == [1]
    assert db.search_values([{"variable": "tumor_size", "op": ">", "value": 30}]) == []
    # save re-indexes in the same transaction
    cid = db.save(None, {"case_number": "13/26"}, p, {**ans, "tumor_size:greatest_dimension_in_centimet": "40"},
                  "Novi izveštaj", "final")
    assert db.values([cid], ["tumor_size"])[cid]["tumor_size"] == "40"
    assert db.conn.execute("SELECT COUNT(*) FROM case_wide").fetchone()[0] == 2
    db.delete(cid)
    assert db.conn.execute("SELECT COUNT(*) FROM case_values WHERE case_id=?", (cid,)).fetchone()[0] == 0
    # one variable for the same concept across protocols
    for pid, iid in (("colorectal_res", "lvi"), ("anus", "lymphovascular_invasion"), ("lung", "pt_category")):
        assert db.mapping[(pid, iid)] in ("lvi", "pt")


def test_v17_users_roles_signature(protocols, tmp_path):
    import pytest as _pt
    from sinoptik.auth import AuthError, signature_line, prepared_line
    from sinoptik.db import CaseDB
    db = CaseDB(tmp_path / "u.db", protocols, tmp_path)
    U = db.users
    admin = U.create("admin", "Ana Admin", "admin", "lozinka-1234", title="dr", must_change=False)
    res = U.create("rez", "Rade Rezident", "resident", "lozinka-5678", title="dr", windows_account="RRez")
    pat = U.create("pat", "Petar Patolog", "pathologist", "lozinka-9999", title="prof. dr", windows_account="PPat",
                   must_change=False)
    with _pt.raises(AuthError):
        U.create("x", "X", "pathologist", "kratka")              # < 10 characters
    assert U.authenticate("PAT", "lozinka-9999").id == pat.id   # username case-insensitive
    for _ in range(5):
        with _pt.raises(AuthError):
            U.authenticate("pat", "pogresna-lozinka")
    with _pt.raises(AuthError, match="zaključan"):
        U.authenticate("pat", "lozinka-9999")
    assert U.windows_signin("ppat").id == pat.id                # Windows account, case-insensitive
    assert U.windows_signin("rrez") is None                     # must change the first password first
    with _pt.raises(AuthError):
        U.update(admin.id, role="pathologist")                  # last active administrator stays
    assert res.can("edit") and not res.can("finalize") and pat.can("finalize")
    # v0.33: a pathologist deletes a case that was never signed, a signed one only the administrator
    assert pat.can("delete") and not pat.can("delete_final") and not res.can("delete") and admin.can("delete_final")
    p = protocols["anus"]
    cid = db.save(None, {"case_number": "5/26"}, p, {}, "nacrt", "draft", user=res)
    meta = {"case_number": "5/26", "prepared": prepared_line(res), "signature": signature_line(pat),
            "status": "final"}                           # C60: the signature line only on a signed report
    text = p.render_text({}, meta)
    assert "Pripremio: dr Rade Rezident (lekar na specijalizaciji)" in text and "Elektronski potpisao: prof. dr Petar" in text
    db.save(cid, meta, p, {}, text, "final", user=pat)
    row = db.get(cid)
    assert (row["created_by"], row["prepared_by"], row["finalized_by"]) == ("rez", "rez", "pat")
    db.reopen(cid, pat, "dopuna imunohistohemije")
    a = db.conn.execute("SELECT user, reason FROM audit WHERE action='reopen'").fetchone()
    assert tuple(a) == ("pat", "dopuna imunohistohemije")


def test_v17_backups(protocols, tmp_path):
    from datetime import datetime, timedelta
    from sinoptik.backup import BackupError, BackupManager
    from sinoptik.db import CaseDB
    import pytest as _pt
    db = CaseDB(tmp_path / "db" / "sinoptik.db", protocols, tmp_path)
    bm = BackupManager(db)
    assert bm.status()[0] == "alarm"
    with _pt.raises(BackupError):
        bm.set_folder(tmp_path / "db")                          # never the database folder
    bm.set_folder(tmp_path / "bk")
    p = protocols["anus"]
    db.save(None, {"case_number": "1/26"}, p, {}, "Izveštaj jedan", "final")
    rec = bm.run("manual")
    assert rec["ok"] == 1 and rec["cases"] == 1 and bm.status()[0] == "ok" and not bm.needed()
    # retention: fake 60 daily copies, keep newest per day (14), week (8), month (12), year
    folder = tmp_path / "bk"
    today = datetime(2026, 11, 21, 12, 0)
    for d in range(60):
        at = today - timedelta(days=d)
        (folder / f"sinoptik_{at:%Y-%m-%d_%H%M}.zip").write_bytes(b"x")
    bm.prune(today)
    left = {f.name[9:19] for f in folder.glob("sinoptik_*.zip")}
    assert len(left) < 30 and (today - timedelta(days=13)).strftime("%Y-%m-%d") in left
    # older than 14 days: each copy left is the newest of its ISO week or of its month
    made = [(today - timedelta(days=d)).date() for d in range(60)]
    for d in (x for x in left if x < (today - timedelta(days=14)).strftime("%Y-%m-%d")):
        day = datetime.strptime(d, "%Y-%m-%d").date()
        newest_week = max(x for x in made if x.isocalendar()[:2] == day.isocalendar()[:2])
        newest_month = max(x for x in made if (x.year, x.month) == (day.year, day.month))
        assert day in (newest_week, newest_month), d
    # restore brings back the deleted case, after a pre-restore copy
    good = rec["file"]
    cid = db.save(None, {"case_number": "2/26"}, p, {}, "Izveštaj dva", "final")
    assert db.count() == 2
    assert bm.restore(good) == 1 and db.count() == 1
    out = bm.export_reports(force=True)
    assert out and list(out.glob("*.txt")) and (out / "svi_finalizovani.json").exists()


def test_v18_search_and_export(tmp_path):
    import openpyxl
    from sinoptik.db import CaseDB
    from sinoptik import search_export as SE
    P = load_all(ROOT / "protocols")
    db = CaseDB(tmp_path / "s.db", P, tmp_path)
    pat = db.users.create("pat", "Petar Patolog", "pathologist", "lozinka-9999", must_change=False)
    p = P["anus"]
    ids = []
    for i, (lvi, size) in enumerate([("present", "45"), ("not_identified", "12"), ("present", "20"), ("present", "30")]):
        a = {"lymphovascular_invasion": lvi, "tumor_size": "greatest_dimension_in_centimet",
             "tumor_size:greatest_dimension_in_centimet": size,
             "histologic_type": p.item("histologic_type").options[1].id}
        ids.append(db.save(None, {"case_number": f"{i + 1}/26", "patient_id": "MB9" if i < 2 else f"MB{i}"},
                           p, a, p.render_text(a, {}), "final" if i else "draft", user=pat))
    conds = [{"variable": "lvi", "op": "=", "value": "present"}, {"variable": "tumor_size", "op": ">=", "value": "25"}]
    hit = db.search_values(conds)
    assert set(hit) == {ids[0], ids[3]}
    assert set(db.search_values(conds, match="any")) == {ids[0], ids[2], ids[3]}
    assert db.search_values(conds, text="1/26") == [ids[0]]
    assert db.search_values(conds, status="final") == [ids[3]]
    assert db.search_values([], pathologist="pat") and db.search_values([], pathologist="nobody") == []
    assert db.search_values([], text="skvamo")                       # prefix, diacritic-insensitive
    assert ("present", "Prisutno", 3) in [(c, t, n) for c, t, n in db.distinct_values("lvi")]
    header, rows = SE.build_table(db, ids, ["tumor_size", "lvi"], P, pseudonymize=True)
    assert header[-2] == "Veličina tumora (mm)" and rows[0][-2] == "45"
    assert [r[1] for r in rows] == ["P0001", "P0001", "P0002", "P0003"]   # same patient → same code
    assert rows[1][5] == "Petar Patolog" and rows[1][4].count(".") == 3
    numeric = SE.numeric_columns(db, ["tumor_size", "lvi"])          # C39 (v0.155.0): only declared columns
    assert numeric == [len(header) - 2]
    SE.to_xlsx(tmp_path / "r.xlsx", header, rows, numeric=numeric)
    ws = openpyxl.load_workbook(tmp_path / "r.xlsx").active
    assert ws["A1"].value == "Broj slučaja" and ws.cell(2, len(header) - 1).value == 45
    SE.to_csv(tmp_path / "r.csv", header, rows)
    assert "MB9" not in (tmp_path / "r.csv").read_text(encoding="utf-8-sig")


def _user(db, name, role="pathologist"):
    return db.users.create(name, name.title(), role, "lozinka-9999", must_change=False)


def test_v19_encryption_key_and_move(tmp_path):
    from sinoptik import storage
    from sinoptik.backup import BackupManager
    P = load_all(ROOT / "protocols")
    key = storage.new_key()
    code = storage.recovery_code(key)
    assert len(code.split("-")) == 14 and storage.parse_recovery_code(code.lower()) == key
    with pytest.raises(storage.StorageError):
        storage.parse_recovery_code(code[:-1] + ("A" if code[-1] != "A" else "B"))
    storage.write_key(tmp_path / "k.bin", key)
    assert storage.read_key(tmp_path / "k.bin") == key
    # local plain database with one case, moved to a "shared folder" and encrypted
    local = CaseDB(tmp_path / "local" / "sinoptik.db", P, tmp_path)
    u = _user(local, "pat")
    p = P["anus"]
    a = {"lymphovascular_invasion": "present"}
    local.save(None, {"case_number": "1/26", "patient_id": "PID-SIFROVANJE-7781"}, p, a, p.render_text(a, {}), user=u)
    local.conn.close()
    shared = tmp_path / "share" / "sinoptik.db"
    assert storage.move_database(tmp_path / "local" / "sinoptik.db", None, shared, key) == 1
    assert not (tmp_path / "local" / "sinoptik.db").exists() and list((tmp_path / "local").glob("*_premestena_*"))
    assert not storage.is_plain_sqlite(shared) and b"PID-SIFROVANJE-7781" not in shared.read_bytes()
    with pytest.raises(storage.StorageError, match="ključ"):
        CaseDB(shared, P, tmp_path)                       # no key
    with pytest.raises(storage.StorageError, match="Ključ ne odgovara"):
        CaseDB(shared, P, tmp_path, key=storage.new_key())
    db = CaseDB(shared, P, tmp_path, key=key)
    assert db.search("PID-SIFROVANJE-7781") and db.search_values([{"variable": "lvi", "op": "=", "value": "present"}])
    assert db.conn.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    # backups stay encrypted and restore
    bm = BackupManager(db, tmp_path / "bak")
    rec = bm.run("manual")
    import zipfile
    raw = zipfile.ZipFile(rec["file"]).read("sinoptik.db")
    assert not raw.startswith(b"SQLite format 3") and b"PID-SIFROVANJE-7781" not in raw
    db.delete(db.search("PID-SIFROVANJE-7781")[0]["id"], u)
    assert bm.restore(rec["file"]) == 1 and db.search("PID-SIFROVANJE-7781")
    # a database from a newer program version is refused
    db.conn.execute("PRAGMA user_version = 99"); db.conn.commit(); db.conn.close()
    with pytest.raises(storage.StorageError, match="novijom verzijom"):
        CaseDB(shared, P, tmp_path, key=key)


def test_v19_locks_and_conflicts(tmp_path):
    from sinoptik import db as D
    from sinoptik import storage
    P = load_all(ROOT / "protocols")
    a_db = CaseDB(tmp_path / "s.db", P, tmp_path)          # PC "A"
    b_db = CaseDB(tmp_path / "s.db", P, tmp_path)          # PC "B" – same file
    b_db.host = "PC-B"
    ana, boris = _user(a_db, "ana"), _user(b_db, "boris")
    p = P["anus"]
    ans = {"lymphovascular_invasion": "present"}
    cid = a_db.save(None, {"case_number": "5/26"}, p, ans, "t", user=ana)
    rev = a_db.rev(cid)
    assert a_db.acquire_lock(cid, ana) is None              # A edits
    held = b_db.acquire_lock(cid, boris)
    assert held and held["username"] == "ana" and held["host"] == a_db.host
    with pytest.raises(D.ConflictError, match="uređuje Ana"):
        b_db.save(cid, {"case_number": "5/26"}, p, ans, "b", user=boris, expected_rev=rev)
    with pytest.raises(D.ConflictError):
        b_db.delete(cid, boris)
    rev = a_db.rev(cid)
    a_db.save(cid, {"case_number": "5/26"}, p, ans, "a2", user=ana, expected_rev=rev)
    assert a_db.heartbeat(cid, ana)
    a_db.release_lock(cid, ana)
    # B opened the case earlier (old revision) → its save must not overwrite A's
    assert b_db.acquire_lock(cid, boris) is None
    with pytest.raises(D.ConflictError, match="izmenio ana"):
        b_db.save(cid, {"case_number": "5/26"}, p, ans, "b", user=boris, expected_rev=rev)
    assert a_db.get(cid)["report_text"] == "a2"
    # stale lock (crashed PC) is taken over automatically; admin can force a fresh one
    b_db.conn.execute("UPDATE case_locks SET heartbeat='2000-01-01T00:00:00'"); b_db.conn.commit()
    assert a_db.lock_holder(cid, ana) is None and a_db.acquire_lock(cid, ana) is None
    assert not b_db.heartbeat(cid, boris)                   # B learns it lost the lock
    from sinoptik.auth import AuthError
    with pytest.raises(AuthError):                          # C24: forcing a fresh lock is the administrator's
        b_db.acquire_lock(cid, boris, force=True)
    admin = _user(b_db, "admin", "admin")
    assert b_db.acquire_lock(cid, admin, force=True) is None
    assert a_db.lock_holder(cid, ana)["host"] == "PC-B"
    assert [r["id"] for r in a_db.same_case_number("5/26")] == [cid] and not a_db.same_case_number("5/26", cid)
    # dictionary is not rewritten by every PC that starts
    sig = a_db.setting("dictionary_sig")
    c = CaseDB(tmp_path / "s.db", P, tmp_path)
    assert c.setting("dictionary_sig") == sig
    assert storage.BUSY_MS >= 10_000


def test_v19_config_file(tmp_path, monkeypatch):
    from sinoptik import storage
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "pd"))
    data = tmp_path / "data"
    cfg = storage.load_config(data, argv=["Sinoptik.exe"])
    assert cfg.source is None and cfg.db_path == data / "sinoptik.db" and cfg.server and not cfg.shared
    shared = storage.Config(storage.Path(r"\\SERVER\Sinoptik\sinoptik.db"), encrypted=True, server=False)
    written = storage.save_config(shared)
    assert written == tmp_path / "pd" / "Sinoptik" / "sinoptik.ini"
    back = storage.load_config(data, argv=["Sinoptik.exe"])
    assert back.encrypted and not back.server and back.shared and str(back.db_path).startswith("\\\\SERVER")
    other = tmp_path / "x.ini"
    other.write_text("[baza]\nputanja = D:\\Sinoptik\\sinoptik.db ; lokalno\nserver = da\n", encoding="utf-8")
    c = storage.load_config(data, argv=["Sinoptik.exe", "--backup", "--config", str(other)])
    assert c.source == other and c.server and not c.encrypted and str(c.db_path).endswith("sinoptik.db")
    assert storage.default_key_path(back) == tmp_path / "pd" / "Sinoptik" / "kljuc.bin"


def test_v20_addenda_amendment_patient_history(tmp_path):
    from sinoptik import db as D
    from sinoptik import export as X
    P = load_all(ROOT / "protocols")
    db = CaseDB(tmp_path / "s.db", P, tmp_path)
    pat = _user(db, "pat")
    p = P["anus"]
    a = {"lymphovascular_invasion": "present"}
    biopsy = db.save(None, {"case_number": "1/26", "patient_id": "MB7"}, p, a, "BIOPSIJA\n", "final", user=pat)
    cid = db.save(None, {"case_number": "9/26", "patient_id": "MB7"}, p, a, "IZVESTAJ v1\n", "final", user=pat)
    with pytest.raises(D.ConflictError):           # drafts get no addenda
        db.add_addendum(db.save(None, {"case_number": "2/26"}, p, a, "x", user=pat), "t", pat, "sig")
    db.add_addendum(cid, "IHH: MLH1 i PMS2 očuvani.", pat, "Elektronski potpisao: Pat, 01.12.2026. 10:00")
    db.add_addendum(cid, "KRAS divlji tip.", pat, "Elektronski potpisao: Pat, 05.12.2026. 09:00")
    full = db.full_report(cid)
    assert full.startswith("IZVESTAJ v1") and "DODATAK 1 (" in full and "DODATAK 2 (" in full
    assert full.index("MLH1") < full.index("KRAS") and full.count("Elektronski potpisao") == 2
    assert db.get(cid)["report_text"] == "IZVESTAJ v1\n"          # signed report untouched
    assert db.search("pms2") and db.search("kras")                 # addenda are searchable
    # amended report: signed version archived, new version needs a reason
    with pytest.raises(ValueError):
        db.amend(cid, pat, "  ")
    assert db.amend(cid, pat, "Ispravljen pT nakon revizije preseka") == 2
    with pytest.raises(D.ConflictError):
        db.amend(cid, pat, "ponovo")                               # already a draft
    v = db.versions(cid)
    assert len(v) == 1 and v[0]["version"] == 1 and v[0]["report_text"] == "IZVESTAJ v1\n" and v[0]["signed_by"] == "pat"
    c = db.get(cid)
    assert c["status"] == "draft" and c["version"] == 2 and c["amend_reason"].startswith("Ispravljen")
    meta = {"case_number": "9/26", "amended": "IZMENJENI IZVEŠTAJ – verzija 2. Razlog izmene: x.",
            "addenda": db.addenda(cid), "version": 2, "status": "final"}
    text = p.render_text(a, meta)
    assert text.splitlines()[2].startswith("IZMENJENI IZVEŠTAJ")
    j = __import__("json").loads(X.to_json(p, a, meta))
    assert j["version"] == 2 and len(j["addenda"]) == 2 and "DODATAK 2" in j["report_text"]
    assert X.to_hl7(p, a, meta).count("ADDENDUM^Dodatak") == 2
    # patient's other cases
    others = db.patient_cases("MB7", exclude=cid)
    assert [o["id"] for o in others] == [biopsy] and db.patient_cases("") == []
    assert db.patient_cases("MB7", exclude=biopsy)[0]["n_addenda"] == 2


def test_v21_biomarker_addenda(tmp_path):
    from sinoptik import biomarkers as B
    P = load_all(ROOT / "protocols")
    assert B.suggested("breast_invasive_res", P)[0] == "breast_bmk"
    assert B.suggested("colorectal_res", P)[:2] == ["colorectal_bmk", "dna_mmr_bmk"]
    assert B.suggested("stomach", P)[0] == "cp_gastric_her2biomarker17_1001"
    assert B.suggested("kidney", P) == ["dna_mmr_bmk", "ihc_bmk"]               # general ones always offered
    assert len(B.biomarker_protocols(P)) == 11 and all(B.is_biomarker(p.id) for p in B.biomarker_protocols(P))
    db = CaseDB(tmp_path / "s.db", P, tmp_path)
    pat = _user(db, "pat")
    p, bp = P["breast_invasive_res"], P["breast_bmk"]
    cid = db.save(None, {"case_number": "30/26", "patient_id": "MB3"}, p, {}, "DOJKA\n", "final", user=pat)
    ans = {"test_performed": ["estrogen_receptor_status"], "estrogen_receptor_status": "positive"}
    text = B.addendum_text(bp, ans)
    assert text.startswith("DOJKA – BIOMARKERI") and "SINOPTIČKI" not in text
    assert "Status estrogenskog receptora (ER)" in text
    db.add_addendum(cid, text, pat, "Elektronski potpisao: Pat", kind="biomarker", protocol_id=bp.id, answers=ans)
    a = db.addenda(cid)[0]
    assert a["kind"] == "biomarker" and a["answers"] == ans and a["protocol_id"] == "breast_bmk"
    assert "DODATAK – BIOMARKERI 1" in db.full_report(cid)
    assert db.search_values([{"variable": "er_status", "op": "=", "value": "positive"}]) == [cid]
    db.reindex_all()                                                  # values survive a rebuild of the index
    assert db.search_values([{"variable": "er_status", "op": "=", "value": "positive"}]) == [cid]


def test_v22_icdo_codes(tmp_path):
    from sinoptik import icdo
    P = load_all(ROOT / "protocols")
    with_codes = [p for p in P.values() if any(s.id == icdo.SECTION_ID for s in p.sections)]
    assert len(with_codes) >= 80 and not any(icdo.applies(P[i]) for i in ("breast_bmk", "autopsy_adult"))
    d = icdo.data()
    assert all(icdo.TOPO_RE.match(c) and c in d["topography_terms"] for c in d["topography_site"].values())
    assert all(c in d["morphology_terms"] for c in d["morphology"].values())
    p = P["colorectal_res"]
    s = p.suggestions({"tumor_site": ["sigmoid"], "histologic_type": "adeno"})
    assert s["icdo_topography"][0] == "C18.7" and s["icdo_morphology"][0] == "8140/3" and s["icd10"][0] == "C18.7"
    assert p.suggestions({"tumor_site": ["cecum", "sigmoid"]})["icdo_topography"][0] == "C18.9"
    assert p.suggestions({"tumor_site": ["rectum"], "histologic_type": "mucinous"})["icd10"][0] == "C20.9"
    # entered codes win over suggestions when ICD-10 is derived
    s = p.suggestions({"tumor_site": ["sigmoid"], "icdo_topography": "C19.9", "icdo_morphology": "8480/3"})
    assert s["icd10"][0] == "C19.9"
    assert icdo.icd10("C50.4", "8520/2")[0] == "D05.0" and icdo.icd10("C50.1", "8500/2")[0] == "D05.1"
    assert icdo.icd10("C44.6", "8720/3")[0] == "C43.6" and icdo.icd10("C44.6", "8720/2")[0] == "D03.6"
    assert icdo.icd10("C38.4", "9052/3")[0] == "C45.0" and icdo.icd10("C53.9", "8070/2")[0] == "D06.9"
    assert icdo.icd10("C34.1", "8140/1") is None and icdo.icd10("C77.0", "9680/3") is None
    assert P["breast_invasive_res"].suggestions({"histologic_type": "ilc_classic"})["icdo_morphology"][0] == "8520/3"
    assert icdo.check_code("icdo_morphology", "8140-3") and icdo.check_code("icdo_topography", "C99.9")
    assert icdo.check_code("icdo_morphology", "M8140/3") is None and icdo.check_code("icd10", "C18.7") is None
    # codes become shared variables: searchable across protocols
    db = CaseDB(tmp_path / "s.db", P, tmp_path)
    a = {"tumor_site": ["sigmoid"], "histologic_type": "adeno", "icdo_topography": "C18.7",
         "icdo_morphology": "8140/3", "icd10": "C18.7"}
    cid = db.save(None, {"case_number": "40/26"}, p, a, p.render_text(a, {}), "final")
    assert db.search_values([{"variable": "icdo_morphology", "op": "contains", "value": "8140"}]) == [cid]


def test_v23_gross_template():
    from sinoptik import gross
    P = load_all(ROOT / "protocols")
    tissue = [p for p in P.values() if p.kind != "Citologija"]
    assert sum(gross.applies(p) for p in tissue) == 94 + 11           # + 9 non-tumour (v0.36), nt_ovary_bx, nt_liver_bx
    assert all(gross.applies(p) for p in P.values() if p.kind == "Citologija")   # short cytology gross section
    assert not any(s.id == gross.SECTION_ID for s in P["breast_bmk"].sections)
    p = P["colorectal_res"]
    assert p.sections[0].id == "gross" and p.item("gross_length") and p.item("gross_weight")
    b = P["colorectal_bx"]
    ids_b = {it.id for it in b.sections[0].items}
    assert "gross_weight" not in ids_b and "gross_length" not in ids_b and "gross_cassettes" in ids_b
    ids = gross.gross_ids(p)
    assert {"procedure", "tumor_site", "mesorectum", "tumor_size", "tumor_size_additional", "gross_cassettes"} <= ids
    assert not ids & {"histologic_type", "margin_invasive", "lymphovascular_invasion", "icdo_morphology"}
    a = {"gross_fixative": "formalin", "gross_length": "240", "gross_cassettes": "A1–A4 tumor; B1 proksimalna margina",
         "gross_by": "dr Ana", "tumor_site": ["sigmoid"]}
    text = p.render_text(a, {})
    assert text.index("MAKROSKOPSKI OPIS") < text.index("Sigmoidni kolon")
    assert "Dužina segmenta creva / organa: 240 mm" in text and "Ključ kaseta: A1–A4 tumor" in text
    assert "prostate_weight_in_grams" in gross.gross_ids(P["prostate"])


def test_v24_iccr_mapping():
    from sinoptik import iccr
    P = load_all(ROOT / "protocols")
    d = iccr.data()
    assert len(d["protocols"]) >= 65 and all(v["dataset"] in d["datasets"] for v in d["protocols"].values())
    for pid, v in d["protocols"].items():                    # every mapped item exists in its protocol
        ids = {it.id for it in P[pid].items()}
        assert all(i in ids for e in v["elements"] for i in e["items"]), pid
    ds = iccr.dataset_for("colorectal_res")
    assert ds["slug"] == "colorectal" and ds["url"].startswith("https://www.iccr-cancer.org/")
    p = P["colorectal_res"]
    st = {s.name: s for s in iccr.status(p, {})}
    assert st["TUMOUR SITE"].state == "open" and "tumor_site" in st["TUMOUR SITE"].items
    assert st["PERINEURAL INVASION"].items == ["pni"] and st["TUMOUR DEPOSITS"].core
    assert "mesorectum" not in st["PLANE OF MESOCOLIC EXCISION"].items
    st = {s.name: s for s in iccr.status(p, {"tumor_site": ["sigmoid"], "pni": "not_identified"})}
    assert st["TUMOUR SITE"].state == "done" and st["PERINEURAL INVASION"].state in ("done", "open")
    lung = {s.name: s for s in iccr.status(P["lung"], {})}
    assert not any("metasta" in P["lung"].item(i).id for i in lung["SPREAD THROUGH AIR SPACES (STAS)"].items)
    assert lung["ANCILLARY STUDIES"].state == "absent"
    assert {s.name: s for s in iccr.status(P["lung"], {}, [{"kind": "biomarker"}])}["ANCILLARY STUDIES"].state == "addendum"
    done, total = iccr.summary(iccr.status(p, {"tumor_site": ["sigmoid"]}))
    assert 0 < done < total
    assert iccr.pretty("LYMPHOVASCULAR INVASION") == "Limfovaskularna invazija"
    assert iccr.pretty("IDH1/IDH2 ALTERATIONS") == "IDH1/IDH2 – alteracije"
    assert iccr.pretty("TUMOUR SITEA,B") == "Lokalizacija tumora"
    assert iccr.dataset_for("hn_skin_cutaneous") is None


def test_v24_icdo_grouped_types_and_site_codes():
    from sinoptik import icdo
    P = load_all(ROOT / "protocols")
    d = icdo.data()
    assert {"urothelial", "squamous"} <= set(d["type_items"]["bladder"])
    assert not {"lymphatic_and_or_vascular_invasion", "tumor_size"} & set(d["type_items"]["thymus"])
    pr = P["prostate"]
    acinar = next(o.id for o in pr.item("glandular").options if (o.label_en or "").startswith("Acinar adenocarcinoma"))
    s = pr.suggestions({"glandular": acinar})
    assert s["icdo_morphology"][0] == "8140/3" and s["icdo_topography"][0] == "C61.9" and s["icd10"][0] == "C61.9"
    lung = P["lung"]
    it = next(i for i in icdo.data()["type_items"]["lung"])
    ac = next(o.id for o in lung.item(it).options if o.label_en == "Invasive acinar adenocarcinoma")
    assert lung.suggestions({it: ac})["icdo_morphology"][0] == "8551/3"
    b = P["bladder"]
    uc = next(o.id for o in b.item("urothelial").options if o.label_en == "Urothelial carcinoma, invasive (conventional)")
    assert b.suggestions({"urothelial": uc})["icdo_morphology"][0] == "8120/3"
    assert len(d["morphology"]) > 1100


def test_v25_naaccr_vol_v(tmp_path):
    from sinoptik import naaccr
    P = load_all(ROOT / "protocols")
    db = CaseDB(tmp_path / "s.db", P, tmp_path)
    u = _user(db, "pat")
    p = P["colorectal_res"]
    a = {"tumor_site": ["sigmoid"], "histologic_type": "adeno"}
    meta = {"case_number": "1234/26", "patient_id": "MB-778"}
    draft = db.save(None, {"case_number": "9/26", "patient_id": "X"}, p, a, "", "draft", user=u)
    with pytest.raises(naaccr.ExportError):
        naaccr.build_message(db, draft, P)
    cid = db.save(None, meta, p, a, p.render_text(a, {}), "final", user=u)
    m = naaccr.build_message(db, cid, P).split("\r")
    msh = m[0].split("|")
    assert msh[8] == "ORU^R01^ORU_R01" and msh[11] == "2.5.1" and msh[20] == "VOL_V_51_ORU_R01^NAACCR_CP"
    pid = next(s for s in m if s.startswith("PID")).split("|")
    assert pid[3].startswith("MB-778^^^") and pid[3].endswith("^MR") and pid[5] == "^^^^^^U"   # no name
    obr = [s.split("|") for s in m if s.startswith("OBR")]
    assert len(obr) == 1 and obr[0][4] == "60568-3^Synoptic report^LN" and obr[0][3].startswith("1234/26^")
    assert obr[0][25] == "F"
    obx = [s.split("|") for s in m if s.startswith("OBX")]
    assert obx[0][3].startswith("60573-3") and obx[0][5] == "CAP Synoptic Segmented"
    assert obx[1][3].startswith("60572-5") and obx[2][3].startswith("60574-1") and obx[2][5]
    assert any(o[3] == "^Header" for o in obx) and any(o[3] == "^Lokalizacija tumora" and o[5] == "Sigmoidni kolon"
                                                      for o in obx)
    # amended + addenda → panel, C status, narrative and synoptic addendum OBRs
    db.add_addendum(cid, "IHH: MMR očuvan.", u, "potpis")
    bp = P["breast_bmk"]
    it = next(i for _, i in bp.visible_items({}) if i.type == "choice" and i.options)
    db.add_addendum(cid, "Biomarkeri", u, "potpis", "biomarker", bp.id, {it.id: it.options[0].id})
    db.amend(cid, u, "Ispravka")
    db.save(cid, meta, p, a, p.render_text(a, {}), "final", user=u, expected_rev=db.get(cid)["rev"])
    m = naaccr.build_message(db, cid, P).split("\r")
    codes = [s.split("|")[4].split("^")[0] for s in m if s.startswith("OBR")]
    assert codes == ["60567-5", "60568-3", "35265-8", "60569-1"]
    assert next(s for s in m if "60568-3" in s).split("|")[25] == "C"
    # batch + "only new" bookkeeping
    today = db.get(cid)["finalized_at"][:10]
    ids = naaccr.finalized_cases(db, today, today)
    assert ids == [cid]
    batch, done, skipped = naaccr.build_batch(db, ids + [draft], P)
    assert batch.startswith("BHS|") and batch.endswith("BTS|1\r") and done == [cid] and len(skipped) == 1
    naaccr.record_export(db, done, u, "x.hl7")
    assert naaccr.finalized_cases(db, today, today) == [] and naaccr.finalized_cases(db, today, today, False) == [cid]
    assert naaccr.last_export(db, cid)
    # English CAP wording + settings persistence
    lung = P["lung"]
    rows = naaccr._rows(lung, {"specimen_laterality": "right"} if lung.item("specimen_laterality") else {}, "en")
    assert all(isinstance(r, tuple) for r in rows)
    s = naaccr.Settings(facility_id="IOV", processing="P", language="en")
    s.save(db)
    assert naaccr.Settings.load(db).facility_id == "IOV" and naaccr.Settings.load(db).processing == "P"
    assert all(naaccr._template(P[k])[1] for k in P)


@pytest.mark.serial            # times SQLite writes against the 200 ms / 2 s limits: not while other tests load the PC
def test_v26_network_check(tmp_path):
    import threading
    from sinoptik import netcheck
    r = netcheck.run(tmp_path / "share", rounds=10)
    assert r.state == netcheck.OK, r.text()
    names = {c.name for c in r.checks}
    assert {"Putanja", "Pisanje u folder", "Sat računara", "Brzina upisa", "Izgubljeni upisi",
            "Integritet probne baze"} <= names
    assert not (tmp_path / "share" / netcheck.PROBE_DB).exists()          # test file removed
    assert "pacijent" not in r.text().lower().replace("podacima o pacijentima", "")
    class NoFolder:                                                       # v0.28: bez "Rezervne kopije: Rezervne kopije:"
        def status(self):
            return "alarm", "Rezervne kopije: folder nije podešen"
    rb = netcheck.run(tmp_path / "share", rounds=2, backups=NoFolder())
    assert "Rezervne kopije: Rezervne kopije" not in rb.text() and ("Rezervne kopije", "folder nije podešen") in rb.info
    bad = netcheck.Report(tmp_path / "OneDrive - IOV" / "Sinoptik", "PC")
    netcheck._path_checks(bad)
    assert bad.state == netcheck.FAIL
    reps = []

    def go(h):
        rep = netcheck.Report(tmp_path / "share", h)
        netcheck._sqlite_checks(rep, 0, 1.5, None)
        reps.append(rep)
    ts = [threading.Thread(target=go, args=(h,)) for h in ("PC1", "PC2")]
    [t.start() for t in ts]
    [t.join() for t in ts]
    for rep in reps:
        assert rep.state == netcheck.OK, rep.text()
        assert any(c.name == "Istovremeni rad" and "još 1" in c.detail for c in rep.checks), rep.text()
    p = netcheck.save(r, tmp_path)
    assert p.read_text(encoding="utf-8").startswith("BRPIS ")


def test_v27_reviewed_icdo_codes_and_oropharynx_groups():
    from sinoptik import icdo
    P = load_all(ROOT / "protocols")
    d = icdo.data()

    def code(pid, label, item=None):
        p = P[pid]
        # CAP audit A (14 Dec): a group question behind a group selector is shown once its group is ticked there
        sel = {o.id: (s.id, s.type) for s in p.items() for o in (s.options or []) if s.id.endswith("_groups")}
        for it in p.items():
            if item and it.id != item:
                continue
            for o in it.options or []:
                if o.label_en == label:
                    a = {it.id: o.id}
                    if it.id in sel:
                        sid, typ = sel[it.id]
                        a[sid] = [it.id] if typ == "multi" else it.id
                    if it not in [x for _, x in p.visible_items(a)]:
                        continue
                    s = p.suggestions(a).get("icdo_morphology")
                    return s[0] if s else None
        raise AssertionError((pid, label))
    assert code("kidney", "Fumarate hydratase-deficient renal cell carcinoma") == "8311/3"
    assert code("soft_tissue_bx", "Tyrosine kinase fusion tumors, RAS-MAP pathway (Note D) – NTRK 1/2/3 fusion tumor") == "8990/3"
    assert code("stomach", "Gastroblastoma") == "8976/3" and "8976/1" in d["morphology_terms"]["8976/3"]
    assert code("prostate", "Ductal adenocarcinoma") == "8500/3"
    # deliberately left uncoded (no published code, or /1)
    assert code("kidney", "Clear cell papillary renal cell tumor") is None
    assert code("hn_salivary_res", "Microsecretory adenocarcinoma") is None
    assert code("stomach", "Adenocarcinoma of fundic-gland type") is None
    # HPV-independent oropharynx / hypopharynx: group choice opens the subtype list, which now gives the code
    p = P["hn_hpv_ind_oropharynx_hypopharynx"]
    assert "squamous_cell_carcinoma_subtypes_of_the" in d["type_items"][p.id]
    a = {"tumor_site": "oropharynx", "histologic_type": "oropharynx",
         "squamous_cell_carcinoma_subtypes_of_the": "carcinoma_cuniculatum"}
    assert p.suggestions(a)["icdo_morphology"][0] == "8051/3"
    assert p.item("histologic_type").option("oropharynx").label.startswith("Orofarinks – skvamocelularni")
    assert not any(k.endswith(":histologic_type:oropharynx") for k in d["morphology"])
    uncoded = [l for l in (ROOT / "tools" / "icdo" / "nekodirano.txt").read_text(encoding="utf-8").splitlines()
               if l and not l.startswith("#")]
    assert len(uncoded) == 18


SERBIAN_NOTES = [
    "breast_dcis", "breast_dcis_bx", "breast_phyllodes", "breast_invasive_bx", "breast_bmk",
    "centralnervoussystem_bx_res", "thyroid", "appendix_net", "adrenal", "colorectal_net",
    "duodamp_net", "jejunum_ileum_net", "panc_endo", "paragang_pheochrom", "pituitary_net",
    "stomach_net", "cp_biomarker_thyroid_2016_v1001",
    "stomach", "small_int", "gist_bx", "cp_gastric_her2biomarker17_1001", "bileductph", "panc_exo",
    "bileductih", "liver_hcc", "gist_bmk", "gallbladder", "gist", "esophagus", "bileductde",
    "colorectal_bmk", "colorectal_bx", "appendix", "anus", "ampulla", "anus_bx_tde",
    "penis", "prostate_needle_case_bx", "prostate_needle_specimen_bx", "prostate", "prostate_turp",
    "testis", "testis_rpl", "ureterrenalpelvis_bx", "ureterrenalpelvis_res", "urethra_bx", "urethra",
    "bladder", "bladder_bx_turbt", "kidney_bx", "kidney",
    "vagina", "vulva", "uterus", "gynecologic_bmk", "ovary_ft_perit", "trophoblast", "cervix_bx", "cervix", "uterus_sarc",
    "hn_skin_cutaneous", "hn_hpv_assoc_oropharynx_res", "hn_hpv_ind_oropharynx_hypopharynx", "hn_larynx",
    "hn_mucosalmelanoma_res", "hn_nasal", "hn_nasopharynx_res", "hn_oral", "hn_salivary_res",
    "heme_lymphoid_bx_res", "heme_myeloid_mixed_amb_bx_res", "heme_plasmacell_immuno_bx_res",
    "retinoblastoma", "uvea_mel",
    "pnet_ewing", "pnet_ewing_bx", "exgonad_gct", "exgonad_gct_bx", "liver_hepatoblastoma", "liver_hepatoblastoma_bx",
    "neuroblastoma", "neuroblastoma_bx", "rhabdomyosarcoma", "rhabdomyosarcoma_bx", "kidney_wilms", "kidney_wilms_bx",
    "skin_inv_melanoma_bx", "skin_inv_melanoma_res", "cp_skin_melanoma_15biomarker_1002", "skin_merkel",
    "lung", "pleurapericard", "thymus",
    "bone_bx", "bone", "soft_tissue_bx", "soft_tissue",
    "autopsy_adult",
]


@pytest.mark.parametrize("pid", SERBIAN_NOTES)
def test_serbian_cap_notes(protocols, pid):
    # Serbian summaries in protocols/napomene/<id>.json cover every note the form links to
    p = protocols[pid]
    assert p.notes, pid
    for it in p.items():
        if it.note:
            assert it.note in p.notes and p.notes[it.note]["text"].strip(), (pid, it.id)
    for n in p.notes.values():
        assert n["title"].strip() and n["text"].strip()


def test_serbian_notes_files_match_protocols():
    import json
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / "protocols"
    ids = {json.loads(f.read_text(encoding="utf-8"))["id"] for f in root.glob("*.json")}
    for f in (root / "napomene").glob("*.json"):
        data = json.loads(f.read_text(encoding="utf-8"))
        assert f.stem in ids and data["protocol"] == f.stem
