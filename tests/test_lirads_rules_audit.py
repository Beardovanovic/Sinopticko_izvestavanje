"""Rules audit of the liver reports (Bojan 11 Dec 2026: "Go over all ... AGAIN!!!"): every decision path of the ACR
guidelines as a whole-examination test on the program's real functions. Each test names its source page:
Core = LI-RADS CT/MRI v2018 Core, US = LI-RADS US Surveillance v2024 Core, NR/RAD = CT/MRI Nonradiation / Radiation
TRA v2024 Cores, ch.N = LI-RADS v2018 Manual chapter N, G064 = RCPath tissue pathways for liver biopsies (2020).
All files are in /mnt/project-files/smernice/jetra/; the full table is /mnt/project-files/provera-pravila/jetra.md."""
import pytest

from sinoptik import liver_bx as BX
from sinoptik import lirads as LR


# ---------------------------------------------------------------- helpers: a whole examination
def exam(*obs, modality="ct", phases=("arterial", "pvp", "delayed"), date="2026-12-10", **answers) -> dict:
    r = LR.blank("104242", date, "rad")
    r["answers"] = {"age_years": "62", "risk": ["cirrhosis"], "modality": modality, "phases": list(phases),
                    "adequacy": "adequate", **answers}
    r["observations"] = list(obs)
    return r


def ob(n=1, **values) -> dict:
    o = LR.new_obs(n)
    o["values"].update({"segments": ["VII"], **values})
    return o


def cat(report, n=1):
    return LR.evaluate(report)[n]["final"]


def keys(report) -> set:
    return {k for k, _t in LR.missing(report)}


def texts(report) -> str:
    return " | ".join(t for _k, t in LR.missing(report))


# ================================================================ CT/MRI v2018: who is scored (Core p.3, p.5; ch.2 p.2-7)
@pytest.mark.parametrize("answers, scored", [
    ({"age_years": "17"}, False), ({"age_years": "18"}, True),
    ({"risk": []}, False), ({"risk": ["hbv"]}, True), ({"risk": ["hcc"]}, True),
    ({"excluded": True}, False),
    ({"phases": ["pre", "arterial"]}, False), ({"phases": ["arterial", "pvp"]}, True),
])
def test_applicability(answers, scored):
    r = exam(ob(size_mm="25", aphe="nonrim", washout="nonperipheral"))
    r["answers"].update(answers)
    assert (cat(r) is not None) is scored
    assert (LR.evaluate(r)["na"] is None) is scored


# ================================================================ diagnostic table at the size limits (Core p.8)
@pytest.mark.parametrize("size, aphe, wash, cap, expected", [
    # no APHE: < 20 none/one -> LR-3, two -> LR-4; >= 20 one -> LR-4
    ("19", "none", "nonperipheral", False, "LR-3"), ("19", "none", "nonperipheral", True, "LR-4"),
    ("19.9", "none", "nonperipheral", False, "LR-3"), ("20", "none", "nonperipheral", False, "LR-4"),
    ("21", "none", "none", False, "LR-3"),
    # nonrim APHE < 10: none LR-3, any LR-4 (never LR-5)
    ("9", "nonrim", "none", False, "LR-3"), ("9", "nonrim", "nonperipheral", True, "LR-4"),
    ("9.9", "nonrim", "nonperipheral", False, "LR-4"),
    # 10-19: capsule alone LR-4, washout alone LR-5, both LR-5
    ("10", "nonrim", "none", False, "LR-3"), ("10", "nonrim", "none", True, "LR-4"),
    ("10", "nonrim", "nonperipheral", False, "LR-5"), ("11", "nonrim", "nonperipheral", True, "LR-5"),
    ("19", "nonrim", "none", True, "LR-4"),
    # >= 20: none LR-4, any LR-5
    ("20", "nonrim", "none", False, "LR-4"), ("20", "nonrim", "none", True, "LR-5"),
    ("21", "nonrim", "nonperipheral", False, "LR-5"),
])
def test_table_in_a_whole_exam(size, aphe, wash, cap, expected):
    assert cat(exam(ob(size_mm=size, aphe=aphe, washout=wash, capsule=cap))) == expected


def test_lr5_under_10_mm_cannot_be_signed():                                   # Core p.8 (LR-5 needs >= 10 mm)
    o = ob(size_mm="9", aphe="nonrim", washout="nonperipheral")
    o["cat_final"], o["reason"] = "LR-5", "x"
    assert "o1.cat" in keys(exam(o))


# ================================================================ threshold growth (Core p.20, p.31; Lexicon)
@pytest.mark.parametrize("prev_date, prev, now, threshold", [
    ("2026-06-10", "10", "15", True),          # +50 %, +5 mm, exactly 6 months: threshold
    ("2026-06-09", "10", "15", False),         # 6 months and 1 day: not threshold
    ("2026-06-10", "10", "14.9", False),       # 49 %: not threshold
    ("2026-09-10", "4", "6", False),           # +50 % but only 2 mm: Core p.31 suggests 5 mm
    ("2026-09-10", "6", "11", True),           # +83 %, 5 mm
])
def test_threshold_growth_from_dates_and_sizes(prev_date, prev, now, threshold):
    e = LR.evaluate(exam(ob(size_mm=now, aphe="nonrim", prev_size_mm=prev, prev_date=prev_date)))[1]
    assert e["threshold"] is threshold


def test_six_months_after_the_end_of_a_month():
    assert LR.growth("15", "10", "2027-02-28", "2026-08-31")["threshold"] is True
    assert LR.growth("15", "10", "2027-03-01", "2026-08-31")["threshold"] is False


def test_growth_under_5_mm_is_shown_and_can_be_ticked_by_hand():
    o = ob(size_mm="6", aphe="nonrim", prev_size_mm="4", prev_date="2026-09-10")
    e = LR.evaluate(exam(o))[1]
    assert e["cat"] == "LR-3" and any("manji od 5 mm" in n for n in e["notes"])
    o["values"]["threshold"] = True                     # the radiologist's judgement (Lexicon "Growth")
    assert cat(exam(o)) == "LR-4"


def test_threshold_growth_makes_a_10_19_mm_observation_lr5_and_stays_on_later_exams():
    first = exam(ob(size_mm="12", aphe="nonrim", prev_size_mm="7", prev_date="2026-08-01"), date="2026-12-01")
    first["id"], first["status"] = 7, "final"
    assert cat(first) == "LR-5"
    taken = LR.observations_from(first, "2027-03-01")
    assert taken[0]["values"]["prev_threshold"] is True and taken[0]["values"]["prev_size_mm"] == "12"
    taken[0]["values"].update(size_mm="12", aphe="nonrim")      # no new growth, the threshold stays
    assert cat(exam(*taken, date="2027-03-01")) == "LR-5"


def test_pseudolesion_tick_stops_computed_growth():
    o = ob(size_mm="15", aphe="nonrim", prev_size_mm="10", prev_date="2026-09-10", pseudo=True)
    assert cat(exam(o)) == "LR-3"


# ================================================================ LR-M and tumour in vein (Core p.21-22; ch.16)
def test_targetoid_mass_is_lrm_even_when_lr5_criteria_are_met():       # ch.16 p.16-9, 16-38, 16-207
    o = ob(size_mm="25", aphe="nonrim", washout="nonperipheral", targetoid=["dwi"])
    assert cat(exam(o, modality="mri_eca", phases=["arterial", "pvp", "delayed", "dwi"])) == "LR-M"


def test_nontargetoid_feature_yields_to_lr5_criteria():               # Core p.22, ch.16 p.16-10, 16-240
    e = LR.evaluate(exam(ob(size_mm="25", aphe="nonrim", washout="nonperipheral", nontargetoid=["necrosis"])))[1]
    assert e["final"] == "LR-5" and any("nisu targetoidne" in n for n in e["notes"])
    assert cat(exam(ob(size_mm="25", aphe="nonrim", nontargetoid=["necrosis"]))) == "LR-M"


@pytest.mark.parametrize("values, pair, expected", [                    # Core p.10 step 3; ch.8 p.8-10/11/14
    ({"size_mm": "25", "aphe": "nonrim", "nontargetoid": ["necrosis"]}, "4-M", "LR-M"),
    ({"size_mm": "25", "aphe": "nonrim"}, "4-M", "LR-M"),
    ({"size_mm": "25", "aphe": "nonrim", "washout": "nonperipheral"}, "5-M", "LR-M"),
    ({"size_mm": "21", "aphe": "none"}, "3-M", "LR-3"),
    ({"size_mm": "25", "aphe": "rim"}, "3-M", "LR-3"),
])
def test_tie_breaks_with_lrm(values, pair, expected):
    assert cat(exam(ob(unsure=pair, **values))) == expected


def test_tie_break_3_m_lands_on_lr3_from_either_side():
    lrm = exam(ob(size_mm="15", aphe="nonrim", nontargetoid=["necrosis"], unsure="3-M"))
    assert LR.evaluate(lrm)[1]["cat"] == "LR-3"            # computed LR-M, doctor unsure LR-3 vs LR-M -> LR-3


def test_ancillary_features_never_change_lrm_or_tiv():                   # ch.16 p.16-12
    assert cat(exam(ob(size_mm="25", aphe="rim", af_ben=["blood_pool"]))) == "LR-M"
    assert cat(exam(ob(size_mm="25", tiv="definite", af_ben=["blood_pool"]))) == "LR-TIV"


def test_tiv_cause_follows_the_contiguous_mass():                        # Core p.21, ch.14 p.14-8, ch.16 p.16-247
    o = ob(size_mm="40", tiv="definite", tiv_vessels=["rpv"], tiv_contig="targetoid")
    assert "nije hepatocelularni karcinom" in LR.evaluate(exam(o))[1]["advice"]
    assert LR.label_of(LR.TIV_CONTIG, "targetoid") == "targetoidnu masu"           # not "any LR-M mass"
    o["values"]["tiv_contig"] = "lr5"
    assert "sigurno poreklom od hepatocelularnog" in LR.evaluate(exam(o))[1]["advice"]
    o["values"]["tiv_contig"] = "other"
    assert "verovatno poreklom od hepatocelularnog" in LR.evaluate(exam(o))[1]["advice"]


def test_suspected_tiv_is_not_lrtiv():                                   # Core p.10 "if unsure about TIV"
    assert cat(exam(ob(size_mm="25", aphe="nonrim", washout="nonperipheral", tiv="suspected"))) == "LR-5"


# ================================================================ ancillary features (Core p.9, p.24-26, p.41-42)
def test_ancillary_features_one_step_never_to_lr5():
    mri = dict(modality="mri_eca", phases=["arterial", "pvp", "delayed", "t2", "dwi"])
    assert cat(exam(ob(size_mm="25", aphe="nonrim", af_mal=["dwi"]), **mri)) == "LR-4"
    assert cat(exam(ob(size_mm="15", aphe="none", af_mal=["dwi"]), **mri)) == "LR-4"
    assert cat(exam(ob(size_mm="15", aphe="none", af_mal=["dwi"], apply_af=False), **mri)) == "LR-3"
    assert cat(exam(ob(size_mm="15", aphe="none", af_mal=["dwi"], af_ben=["smaller"]), **mri)) == "LR-3"
    assert cat(exam(ob(size_mm="25", aphe="nonrim", washout="nonperipheral", af_ben=["smaller"]), **mri)) == "LR-4"


@pytest.mark.parametrize("values, expected, signable", [                # Core p.20 and FAQ p.41
    ({"size_mm": "12", "benign": "distinctive"}, "LR-2", True),
    ({"size_mm": "12", "benign": "distinctive", "af_mal": ["t2"]}, "LR-3", True),
    ({"size_mm": "12", "benign": "distinctive", "af_mal": ["fat_sparing"], "af_ben": ["smaller"]}, "LR-2", True),
    ({"size_mm": "12", "benign": "distinctive", "af_mal": ["t2"], "apply_af": False}, "LR-3", True),
    ({"size_mm": "22", "benign": "distinctive"}, "LR-2", False),               # >= 20 mm: FAQ p.42, LR-3
    ({"size_mm": "12", "benign": "distinctive", "washout": "nonperipheral"}, "LR-2", False),
    ({"size_mm": "12", "benign": "distinctive", "threshold": True}, "LR-2", False),   # ch.16 p.16-177
])
def test_distinctive_nodule(values, expected, signable):
    r = exam(ob(**values), modality="mri_eca", phases=["arterial", "pvp", "delayed", "t2"])
    assert cat(r) == expected
    assert ("o1.benign" not in keys(r)) is signable


def test_washout_or_capsule_exclude_lr1_and_lr2():                        # ch.16 p.16-141, 16-185, 16-190
    r = exam(ob(size_mm="15", benign="probable", benign_entity="hemangioma", washout="nonperipheral"))
    assert "o1.benign" in keys(r)
    r = exam(ob(size_mm="15", benign="definite", benign_entity="cyst", capsule=True))
    assert "o1.benign" in keys(r)
    assert "o1.benign" not in keys(exam(ob(size_mm="15", benign="definite", benign_entity="cyst")))


def test_regenerative_or_dysplastic_nodule_is_never_lr1():               # ch.5 p.5-2, 5-15
    r = exam(ob(size_mm="12", status="path_hep", benign="definite", benign_entity="other", note="RN"))
    assert "ne može biti LR-1" in texts(r)
    assert "o1.benign" not in keys(exam(ob(size_mm="12", status="path_hep", benign="probable",
                                              benign_entity="other", note="RN")))


def test_mri_only_features_are_refused_on_ct_and_kept_apart_from_other_observations():   # ch.16 "Applicable mod."
    o1 = ob(1, size_mm="15", aphe="none", af_mal=["dwi"])
    o2 = ob(2, size_mm="25", aphe="nonrim", washout="nonperipheral")
    r = exam(o1, o2)
    assert "o1.af_mal" in keys(r) and "o2.af_mal" not in keys(r)
    assert cat(r, 2) == "LR-5"                      # the other observation is not touched
    mri = exam(o1, o2, modality="mri_eca", phases=["arterial", "pvp", "delayed", "dwi"])
    assert "o1.af_mal" not in keys(mri)
    for field, value in (("af_ben", "t2"), ("af_mal", "iron_sparing"), ("targetoid", "dwi"), ("nontargetoid", "dwi")):
        assert "o1.af_mal" in keys(exam(ob(size_mm="25", **{field: [value]}))), (field, value)


def test_hbp_isointensity_not_used_when_the_hbp_is_poor():               # ch.13 p.13-34, Lexicon
    hba = dict(modality="mri_hba", phases=["arterial", "pvp", "transitional", "hbp"])
    r = exam(ob(size_mm="15", aphe="nonrim", af_ben=["hbp"]), hbp_ok="no", **hba)
    assert "o1.af_ben" in keys(r)
    assert "o1.af_ben" not in keys(exam(ob(size_mm="15", aphe="nonrim", af_ben=["hbp"]), hbp_ok="yes", **hba))
    assert "o1.af_mal" not in keys(exam(ob(size_mm="15", aphe="nonrim", af_mal=["hbp"]), hbp_ok="no", **hba))


def test_gadobenate_hbp_features_only_with_an_hbp_done():
    # Bojan's card 12 Dec 2026 ("Allow at 1-3 hours"): ch.13 p.13-1, 13-7, Lexicon HBP terms "gadoxetate or
    # gadobenate"; the transitional phase stays gadoxetate only (ch.13 p.13-5, 13-39).
    gdb_hbp = dict(modality="mri_gdb", phases=["arterial", "pvp", "delayed", "hbp"], hbp_ok="yes")
    gdb = dict(modality="mri_gdb", phases=["arterial", "pvp", "delayed"])
    hypo = ob(size_mm="15", aphe="nonrim", af_mal=["hbp"])
    r = exam(hypo, **gdb_hbp)
    assert keys(r) == set() and cat(r) == "LR-4"                 # LR-3 + HBP hypointensity, one step up
    assert "o1.af_mal" in keys(exam(hypo, **gdb))               # no HBP done: the feature cannot be used
    assert "o1.af_mal" in keys(exam(hypo, modality="mri_eca", phases=gdb_hbp["phases"]))
    assert "phases" in keys(exam(hypo, modality="mri_eca", phases=gdb_hbp["phases"]))
    iso = ob(size_mm="15", aphe="nonrim", washout="nonperipheral", af_ben=["hbp"])
    assert cat(exam(iso, **gdb_hbp)) == "LR-4"                  # LR-5 by table, HBP isointensity one step down
    assert "o1.af_ben" in keys(exam(iso, **{**gdb_hbp, "hbp_ok": "no"}))
    assert "hbp_ok" in keys(exam(hypo, modality="mri_gdb", phases=gdb_hbp["phases"]))
    target = ob(size_mm="25", aphe="nonrim", washout="nonperipheral", targetoid=["hbp"])
    assert cat(exam(target, **gdb_hbp)) == "LR-M"
    tp = exam(ob(size_mm="15", aphe="nonrim", af_mal=["tp"]), **gdb_hbp)
    assert "o1.af_mal" in keys(tp)                              # transitional phase: gadoxetate only
    assert "phases" in keys(exam(hypo, modality="mri_gdb", phases=["arterial", "pvp", "transitional", "hbp"],
                                 hbp_ok="yes"))
    old = exam(ob(size_mm="25", aphe="nonrim", washout="nonperipheral"), modality="mri_eca")
    assert cat(old) == "LR-5" and keys(old) == set()             # old reports with gadobenate as ECA still sign
    assert LR.short_title(exam(hypo, **gdb_hbp)).startswith("MR jetre")


# ================================================================ the whole exam: several observations
def test_several_observations_each_with_its_own_category_and_advice():
    r = exam(ob(1, size_mm="25", aphe="nonrim", washout="nonperipheral"),
             ob(2, size_mm="30", aphe="rim", etiology="iCCA"),
             ob(3, size_mm="8", benign="definite", benign_entity="cyst"),
             ob(4, size_mm="14", status="treated"))
    ev = LR.evaluate(r)
    assert [ev[n]["final"] for n in (1, 2, 3, 4)] == ["LR-5", "LR-M", "LR-1", None]
    assert LR.highest(r) == "LR-M"
    assert "stadijuma" in ev[1]["advice"] and "biopsija se obično savetuje" in ev[2]["advice"]
    assert "6 meseci" in ev[3]["advice"] and ev[4]["advice"] == ""
    text = LR.report_text(r)
    assert "Opservacija 4" in text and "Bez LI-RADS kategorije: lečena lezija" in text
    assert "%" not in text                                                    # no risk figure on the report


def test_no_observation_advice():                                         # Core p.14
    r = exam()
    r["no_obs"] = True
    assert "6 meseci" in LR.report_text(r) and not LR.missing(r)


# ================================================================ US surveillance v2024 (US p.1-2, p.15-16)
def us(*obs, vis="A", **answers) -> dict:
    r = LR.us_blank("104242", "2026-12-10", "rad")
    r["answers"] = {"age_years": "60", "risk": ["cirrhosis"], "vis": vis, **answers}
    if vis in ("B", "C"):
        r["answers"].setdefault("vis_reason", ["attenuation"])
    r["observations"] = list(obs)
    r["no_obs"] = not obs
    return r


@pytest.mark.parametrize("size, followed, benign, expected", [
    ("9.9", False, "none", "US-2"), ("10", False, "none", "US-3"), ("11", False, "none", "US-3"),
    ("8", True, "none", "US-1"), ("25", False, "cyst", "US-1"),
])
def test_us_category_by_size(size, followed, benign, expected):
    assert LR.us_evaluate(us(ob(size_mm=size, followed=followed, us_benign=benign)))["final"] == expected


def test_us_whole_exam_takes_the_highest_and_distortion_or_thrombus_are_us3():
    r = us(ob(1, size_mm="6"), ob(2, size_mm="20", us_benign="hemangioma"))
    assert LR.us_evaluate(r)["final"] == "US-2"
    r["answers"]["distortion"] = True
    assert LR.us_evaluate(r)["final"] == "US-3"
    assert LR.us_evaluate(us(thrombus=["portal"]))["final"] == "US-3"
    assert LR.us_evaluate(us())["final"] == "US-1"


@pytest.mark.parametrize("vis, risk, size, starts", [                    # US p.1 algorithm and p.2
    ("A", [], None, "Negativan nalaz"), ("B", [], "6", "Promena manja od 10 mm"),
    ("C", [], None, "Pregled je bio znatno ograničen (VIS-C). Ponoviti"),
    ("C", ["bmi"], "6", "Pregled je bio znatno ograničen (VIS-C), a verovatno"),
    ("C", [], "12", "Pozitivan nalaz"),
])
def test_us_advice_order(vis, risk, size, starts):
    r = us(*( [ob(size_mm=size)] if size else []), vis=vis, visc_risk=risk)
    assert LR.us_evaluate(r)["advice"].startswith(starts)


def test_us_under_18_or_without_risk_not_scored_and_followed_needs_under_10():
    assert LR.us_evaluate(us(age_years="17"))["final"] is None
    assert LR.us_evaluate(us(risk=[]))["final"] is None
    assert "o1.followed" in {k for k, _t in LR.us_missing(us(ob(size_mm="12", followed=True)))}


def test_afp_is_printed_without_interpretation_and_does_not_change_the_category():
    # US p.1 footnote c, p.13, template p.30: the referrer decides whether AFP is positive (v0.146.0 tick afp_pos).
    r = us(ob(size_mm="6"))
    r["afp"] = {"id": "afp", "name": "AFP", "value": "350", "unit": "µg/L", "low": "", "high": "7"}
    ev = LR.us_evaluate(r)
    assert ev["final"] == "US-2"
    assert "AFP:" in LR.report_text(r) and "350" in LR.report_text(r)
    assert LR.US_ADVICE_AFP not in ev["advice"]          # the number alone never changes the advice


def test_positive_afp_in_a_whole_us_exam():
    # US p.1-2: positive AFP without US-3 -> diagnostic MRI/CT, also with VIS-C and several observations;
    # US-3 keeps its own line; the category never changes.
    r = us(ob(1, size_mm="6"), ob(2, size_mm="9.9"), afp_pos="pos")
    ev = LR.us_evaluate(r)
    assert ev["final"] == "US-2" and LR.US_ADVICE_AFP in ev["advice"] and "%" not in LR.report_text(r)
    rc = us(ob(1, size_mm="6"), vis="C", afp_pos="pos")
    assert LR.US_ADVICE_AFP in LR.us_evaluate(rc)["advice"]
    r3 = us(ob(1, size_mm="6"), ob(2, size_mm="10"), afp_pos="pos")
    ev3 = LR.us_evaluate(r3)
    assert ev3["final"] == "US-3" and LR.US_ADVICE_AFP not in ev3["advice"]


# ================================================================ treatment response v2024 (NR p.1-3, RAD p.1-4)
def tra(*obs, modality="mri_eca") -> dict:
    r = LR.tra_blank("104242", "2026-12-10", "rad")
    r["answers"] = {"age_years": "62", "risk": ["hcc"], "modality": modality,
                    "phases": ["arterial", "pvp", "delayed"], "adequacy": "adequate"}
    r["observations"] = list(obs)
    return r


def tob(**values):
    o = LR.tra_new_obs(1)
    o["values"].update({"segments": ["VI"], "pre_cat": "LR-5", "pre_size_mm": "25", "treat_date": "2026-09-01",
                        **values})
    return o


@pytest.mark.parametrize("values, modality, expected", [
    ({"treatment": "rfa", "masslike": "absent"}, "mri_eca", "LR-TR Nonviable"),
    ({"treatment": "rfa", "masslike": "uncertain"}, "mri_eca", "LR-TR Equivocal"),
    ({"treatment": "rfa", "masslike": "uncertain", "af_dwi": True}, "mri_eca", "LR-TR Viable"),
    ({"treatment": "rfa", "masslike": "uncertain", "af_dwi": True}, "ct", "LR-TR Equivocal"),   # AF MRI only
    ({"treatment": "debtace", "masslike": "present"}, "ct", "LR-TR Viable"),
    ({"treatment": "rfa", "noneval": True}, "ct", "LR-TR Nonevaluable"),
    ({"treatment": "tare", "masslike": "absent"}, "mri_eca", "LR-TR Nonviable"),
    ({"treatment": "tare", "masslike": "uncertain"}, "mri_eca", "LR-TR Nonprogressing"),
    ({"treatment": "sbrt", "masslike": "present", "trend": "stable"}, "mri_eca", "LR-TR Nonprogressing"),
    ({"treatment": "sbrt", "masslike": "present", "trend": "decreased"}, "mri_eca", "LR-TR Nonprogressing"),
    ({"treatment": "sbrt", "masslike": "present", "trend": "new"}, "ct", "LR-TR Viable"),
    ({"treatment": "sbrt", "masslike": "present", "trend": "increased"}, "ct", "LR-TR Viable"),
    ({"treatment": "sbrt", "masslike": "present", "trend": "stable", "af_t2": True, "af_new": True}, "mri_eca",
     "LR-TR Viable"),
    ({"treatment": "sbrt", "masslike": "present", "trend": "stable", "af_t2": True}, "mri_eca",
     "LR-TR Nonprogressing"),
])
def test_treatment_response(values, modality, expected):
    assert LR.tra_evaluate(tra(tob(**values), modality=modality))[1]["final"] == expected


def test_treatment_response_categories_that_do_not_exist_cannot_be_signed():
    o = tob(treatment="sbrt", masslike="uncertain", mass_mm="12")
    o["cat_final"], o["reason"] = "LR-TR Equivocal", "x"
    assert any("neodređeno" in t for _k, t in LR.tra_missing(tra(o)))
    o = tob(treatment="rfa", masslike="uncertain", mass_mm="12")
    o["cat_final"], o["reason"] = "LR-TR Nonprogressing", "x"
    assert any("samo posle zračenja" in t for _k, t in LR.tra_missing(tra(o)))


def test_treatment_response_takes_over_only_lr4_lr5_lrm():               # NR p.1 "LR-4, LR-5, LR-M or path HCC"
    prev = exam(ob(1, size_mm="25", aphe="nonrim", washout="nonperipheral"), ob(2, size_mm="12", aphe="none"),
                ob(3, size_mm="30", aphe="rim", etiology="iCCA"))
    prev["id"] = 3
    taken = LR.tra_observations_from(prev)
    assert [(o["n"], o["values"]["pre_cat"]) for o in taken] == [(1, "LR-5"), (3, "LR-M")]


# ================================================================ liver needle biopsy (G064 p.8, p.13)
@pytest.mark.parametrize("answers, expected", [
    ({"length_total": "9.9"}, "inadequate"), ({"length_total": "10"}, "limited"),
    ({"length_total": "20"}, "limited"), ({"length_total": "20.1"}, "adequate"),
    ({"length_total": "36", "length_max": "12"}, "adequate"),          # three 12 mm cores: the TOTAL counts
    ({"length_max": "21"}, "adequate"), ({"length_max": "18"}, None),
    ({"bx_type": "targeted", "lesion_present": "yes", "finding": "malignant", "length_total": "8"}, None),
    ({"bx_type": "targeted", "lesion_present": "no", "length_total": "8"}, "inadequate"),
    ({"bx_type": "both", "lesion_present": "yes", "finding": "malignant", "length_total": "8"}, "inadequate"),
])
def test_biopsy_adequacy(answers, expected):
    got = BX.suggest_adequacy(answers)
    assert (got[0] if got else None) == expected


def test_biopsy_portal_tract_note_and_nas():
    assert "potcenjene" in BX.suggest_adequacy({"length_total": "25", "portal_tracts": "10",
                                                "bx_type": "nontargeted"})[1]
    assert "potcenjene" not in BX.suggest_adequacy({"length_total": "25", "portal_tracts": "11",
                                                    "bx_type": "nontargeted"})[1]
    assert BX.suggest_nas({"steatosis_grade": "s3", "lobular_inflammation": "3", "ballooning": "2"})[0] == "8"
    assert BX.suggest_nas({"steatosis_grade": "s0", "lobular_inflammation": "0", "ballooning": "0"})[0] == "0"
