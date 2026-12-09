"""Nuklearna medicina, part NM-1 (Bojan, 2 Dec 2026; design accepted by the coordinator the same evening): the
thyroid ultrasound form with EU-TIRADS and ACR TI-RADS from one set of ticks, the recommendations, the lymph node
class and the store. No malignancy-risk percentage and no MKB code anywhere (Bojan, 2 Dec 20:41 Belgrade)."""
import json
import os
import re
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import thyroid as T  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402


@pytest.fixture
def db(tmp_path):
    d = CaseDB(tmp_path / "nm.db", {})
    yield d
    d.conn.close()


@pytest.fixture
def store(db):
    return T.NmStore(db.conn)


def _user(name="nm", perms=(T.PERM_EDIT, T.PERM_SIGN, T.PERM_REOPEN_OWN)):
    return SimpleNamespace(username=name, can=lambda action: action in perms)


ADMIN = _user("admin", (T.PERM_EDIT, T.PERM_SIGN, T.PERM_REOPEN, T.PERM_REOPEN_OWN))
DOC = _user("nm")
DOC2 = _user("nm2")
TECH = _user("teh", ())
RESIDENT = _user("spec", (T.PERM_EDIT,))


def _nod(**values) -> dict:
    v = {"composition": "solid", "echogenicity": "isoechoic", "shape": "oval", "margin": "smooth",
         "foci": ["none"]}
    v.update(values)
    return v


def _complete(patient="104242", systems="both", **nod) -> dict:
    r = T.blank(patient, "2026-12-02", "nm", systems)
    r["answers"] = {"age_years": "52", "indication": "palpable", "cmp": "none", "lobe_r_mm": ["18", "16", "48"],
                    "lobe_l_mm": ["15", "14", "45"], "gland_echo": "normal", "conclusion": "Solitarni čvor desno"}
    r["comments"] = {"indication": "pacijentkinja napipala"}
    f = T.new_nodule(1)
    f["values"] = _nod(echogenicity="marked_hypo", lobe="right", third="lower", size_mm=["18", "12", "10"], **nod)
    f["rec"] = T.default_rec(dict(r, nodules=[f]), 1)
    r["nodules"] = [f]
    ln = T.new_node(1)
    ln["values"] = {"level": "III", "side": "right", "size_mm": ["9", "5", "4"], "node_features": ["hilum"]}
    r["nodes"] = [ln]
    return r


# ---------------------------------------------------------------- ACR TI-RADS points (ACR17 chart)
@pytest.mark.parametrize("values, total", [
    (_nod(), 2 + 1 + 0 + 0 + 0),
    (_nod(composition="mixed_cystic", echogenicity="hyperechoic"), 1 + 1),
    (_nod(echogenicity="marked_hypo", shape="taller", margin="ete", foci=["punctate", "rim", "macro"]),
     2 + 3 + 3 + 3 + 3 + 2 + 1),
    (_nod(composition="pure_cyst", echogenicity="anechoic", foci=["comet"]), 0),
    (_nod(composition="undetermined", echogenicity="undetermined", margin="undetermined"), 2 + 1 + 0),
    (_nod(margin="lobulated"), 2 + 1 + 2),
    (_nod(margin="ill_defined", shape="round"), 2 + 1),
])
def test_acr_points_add_one_value_per_group_and_every_focus(values, total):
    got, parts, gaps = T.acr_points(values)
    assert gaps == [] and got == total and sum(parts.values()) == total


def test_spongiform_scores_zero_and_the_other_groups_are_not_counted():
    for comp in ("spongiform_entire", "spongiform_mostly"):
        total, parts, gaps = T.acr_points({"composition": comp, "echogenicity": "marked_hypo", "shape": "taller"})
        assert (total, parts, gaps) == (0, {"composition": 0}, [])
        assert T.acr_level(total) == 1
        assert "spongiforman" in T.acr_sum_text({"composition": comp})


def test_a_missing_group_gives_no_total_and_names_the_group():
    total, _parts, gaps = T.acr_points({"composition": "solid", "echogenicity": "isoechoic"})
    assert total is None and T.acr_level(total) is None
    assert gaps == ["Oblik", "Ivica", "Ehogeni fokusi (sve što postoji)"]
    assert "nedostaje" in T.acr_sum_text({"composition": "solid"})


def test_a_focus_ticked_twice_counts_once():
    assert T.acr_points(_nod(foci=["punctate", "punctate"]))[0] == 2 + 1 + 3


@pytest.mark.parametrize("total, level", [(0, 1), (1, None), (2, 2), (3, 3), (4, 4), (5, 4), (6, 4), (7, 5),
                                          (8, 5), (14, 5), (None, None)])
def test_acr_level_from_points_and_one_point_has_no_level(total, level):
    assert T.acr_level(total) == level


def test_live_line_shows_the_sum_and_the_level():
    line = T.acr_sum_text(_nod(echogenicity="marked_hypo"))
    assert line == "ACR TI-RADS: 2 + 3 + 0 + 0 + 0 = 5 bodova → TR4 – Umereno suspektan"
    gap = T.acr_sum_text(_nod(composition="mixed_cystic", echogenicity="anechoic"))
    assert "= 1 bod" in gap and "izaberite TR1 ili TR2" in gap
    assert T.bodova(2) == "boda" and T.bodova(11) == "bodova" and T.bodova(21) == "bod" and T.bodova(12) == "bodova"


# ---------------------------------------------------------------- EU-TIRADS (EU17, ETA23)
@pytest.mark.parametrize("values, cat", [
    (_nod(composition="pure_cyst", echogenicity="anechoic"), 2),
    (_nod(composition="spongiform_entire"), 2),
    (_nod(), 3),
    (_nod(echogenicity="hyperechoic"), 3),
    (_nod(composition="almost_cystic", echogenicity="anechoic"), 3),
    (_nod(echogenicity="mild_hypo"), 4),
    (_nod(composition="mixed_cystic", echogenicity="marked_hypo"), 4),
    (_nod(echogenicity="marked_hypo"), 5),
    (_nod(composition="mixed_solid", echogenicity="marked_hypo"), 4),     # v0.126.0 (D8): EU17 "(and solid)"
    (_nod(composition="mixed_solid", echogenicity="marked_hypo", _rules=3), 5),   # signed under rules 3
    (_nod(shape="taller"), 5),
    (_nod(shape="irregular"), 5),
    (_nod(shape="round"), 5),                     # coordinator, 2 Dec: round counts as non-oval
    (_nod(margin="lobulated"), 5),
    (_nod(margin="irregular"), 5),
    (_nod(margin="ill_defined"), 3),              # ill-defined does not change the category
    (_nod(foci=["punctate"]), 5),
    (_nod(foci=["macro", "rim"]), 3),
    (_nod(composition="spongiform_mostly", echogenicity="isoechoic"), 3),
])
def test_eu_category(values, cat):
    assert T.eu_category(values)[0] == cat


def test_high_risk_features_are_listed_as_the_reason():
    cat, why = T.eu_category(_nod(echogenicity="marked_hypo", foci=["punctate"]))
    assert cat == 5 and why == ["mikrokalcifikacije", "izrazito hipoehogen"]
    assert T.eu_line(_nod(echogenicity="marked_hypo")) == "EU-TIRADS 5 – Visok rizik (izrazito hipoehogen)"


def test_punctate_foci_in_an_entire_spongiform_nodule_are_not_microcalcifications():
    assert T.eu_category({"composition": "spongiform_entire", "foci": ["punctate"]})[0] == 2
    assert T.eu_category({"composition": "pure_cyst", "foci": ["punctate"]})[0] == 2


def test_a_doubtful_high_risk_feature_gives_4():
    cat, why = T.eu_category(_nod(shape="taller", hr_uncertain=["yes"]))
    assert cat == 4 and "nije sigurno" in why[-1]


def test_eu_needs_composition_and_echogenicity_and_undetermined_echo_is_left_to_the_doctor():
    assert T.eu_category({})[0] is None
    assert T.eu_category({"composition": "solid"})[0] is None
    cat, why = T.eu_category(_nod(echogenicity="undetermined"))
    assert cat is None and "izaberite" in why[0]


# ---------------------------------------------------------------- measurements
def test_size_volume_growth_and_taller_suggestion():
    assert T.dims(["18", "12,5"]) == [18.0, 12.5, None] and T.max_mm(["4", "12", "9"]) == 12
    assert T.size_text(["18", "12,5", "10"]) == "18 × 12,5 × 10 mm"
    assert T.volume_ml(["18", "16", "48"]) == 7.2 and T.volume_ml(["18", "16"]) is None
    assert T.taller_suggestion(["10", "12", "9"]) == (True, 1.2)
    assert T.taller_suggestion(["12", "10"]) == (False, 0.83)
    assert T.taller_suggestion(["", "10"]) is None
    assert T.growth(["10", "10", "10"], ["12", "12", "10"]) is True          # +20 % and +2 mm in two diameters
    assert T.growth(["5", "5", "5"], ["6", "6", "5"]) is False               # 20 % but only 1 mm
    assert T.growth(["10", "10", "10"], ["11.5", "11.5", "11.5"]) is True    # volume +52 %
    assert T.growth(["10", "10", "10"], ["10", "10", "10"]) is False
    assert T.growth(["10"], ["14"]) is None


# ---------------------------------------------------------------- lymph nodes (ETA13)
def test_taller_than_long_is_suggested_for_eu_tirads_only():
    """Bojan, 7 Dec 2026 ("implement all from acr and EU tirads"): EU17 lexicon – non-oval shape is taller than wide
    (AP/T > 1) or taller than long (AP/L > 1); ACR17 scores only taller-than-wide on the transverse image."""
    assert T.longer_suggestion(["8", "12", "10"]) == (True, 1.2)
    assert T.longer_suggestion(["8", "9", "10"]) == (False, 0.9)
    assert T.longer_suggestion(["8", "9"]) is None and T.longer_suggestion(["8", "", "10"]) is None
    # AP > L but AP < T: the suggestion is „viši nego duži”, EU only, nothing is set by itself
    v = _nod(size_mm=["14", "12", "10"])
    line = T.shape_suggestion(v)
    assert line.startswith("Prema merama: viši nego duži (AP/L = 1,2)") and "samo za EU-TIRADS" in line
    assert "ACR TI-RADS ga ne boduje" in line and v["shape"] == "oval"
    # AP > T: taller than wide wins (both systems), also when AP > L too
    assert T.shape_suggestion(_nod(size_mm=["10", "12", "9"])) == "Prema merama: viši nego širi (AP/T = 1,2) – " \
        "potvrdite oblik."
    assert T.shape_suggestion(_nod(shape="taller_long", size_mm=["10", "12", "9"])).startswith(
        "Prema merama: viši nego širi")
    # once ticked, or with an oval nodule, nothing; T/L is used by neither system
    assert T.shape_suggestion(_nod(shape="taller_long", size_mm=["14", "12", "10"])) is None
    assert T.shape_suggestion(_nod(shape="taller", size_mm=["14", "12", "10"])) is None
    assert T.shape_suggestion(_nod(size_mm=["30", "8", "10"])) is None          # T/L = 3: nothing
    assert T.shape_suggestion(_nod(size_mm=["14", "12"])) is None
    # ticked: EU-TIRADS 5 (high-risk feature), ACR shape 0 points
    tl = _nod(shape="taller_long", size_mm=["14", "12", "10"])
    assert T.eu_category(tl) == (5, ["viši nego duži"])
    total, parts, _g = T.acr_points(tl)
    assert parts["shape"] == 0 and total == 2 + 1 and T.acr_level(total) == 3
    assert T.acr_points(_nod(shape="taller"))[1]["shape"] == 3
    assert T.label_of(T.SHAPE, "taller_long") == "Viši nego duži"
    ev = T.evaluate({"nodules": [dict(T.new_nodule(1), values=tl)]})[1]
    assert ev["longer"] == (True, 1.2) and ev["eu"] == 5 and ev["acr"] == 3


def test_an_entirely_calcified_nodule_is_low_risk_in_eu_tirads():
    """EU17: "Isolated macrocalcification, occupying an entirely calcified nodule: low risk"."""
    v = _nod(composition="undetermined", echogenicity="undetermined", foci=["macro"])
    assert T.eu_category(v) == (3, ["potpuno kalcifikovan čvor (makrokalcifikacija)"])
    assert T.eu_category(dict(v, foci=["rim"]))[0] is None                       # not stated: the doctor decides
    assert T.eu_category(dict(v, shape="taller"))[0] == 5                        # a high-risk feature still wins
    assert T.acr_points(v)[0] == 2 + 1 + 0 + 0 + 1                               # ACR17: 2 + 1 for the shadow


def test_small_eu_tirads_5_follow_up_may_be_less_frequent_after_two_years():
    """ETA23 Table 1 footnote e: "If no changes are observed after 2 years, one may consider decreasing the
    intensity of follow-up"."""
    recs = T.recommend_eu({"size_mm": ["8", "5", "5"]}, 5)
    assert recs[0][0] == T.FOLLOW and "Ako posle 2 godine nema promena, kontrole mogu biti ređe." in recs[0][1]


def test_lymph_node_class():
    assert T.node_class({"node_features": ["hilum"]}) == ("normal", ["očuvan hilus"])
    assert T.node_class({"node_features": ["hilum", "micro"]})[0] == "suspicious"
    assert T.node_class({"node_features": ["cystic"]})[0] == "suspicious"
    assert T.node_class({"node_features": ["peripheral"]})[0] == "suspicious"
    cls, why = T.node_class({"level": "II", "size_mm": ["12", "9", "8"], "node_features": ["no_hilum"]})
    assert cls == "indeterminate" and "okrugao oblik" in why and "kratka osa 8 mm" in why
    assert T.node_class({"level": "IV", "size_mm": ["15", "5", "4"], "node_features": ["no_hilum", "central"]})[0] \
        == "indeterminate"
    assert T.node_class({"level": "III", "size_mm": ["15", "6", "4"], "node_features": ["no_hilum"]})[0] is None
    assert T.node_class({})[0] is None
    assert T.node_final({"values": {"node_features": ["hilum"], "node_class": "suspicious"}}) == "suspicious"


# ---------------------------------------------------------------- recommendations
def test_a_suspicious_lymph_node_is_one_recommendation_naming_the_most_suspicious_nodule(store):
    """Coordinator, 3 Dec 2026: once, in the lymph node part, pre-ticked once, naming the nodule with the highest
    category (ties: the largest); never under each nodule, never under a benign nodule."""
    r = _complete(systems="eu")
    assert T.node_recs(r) == [] and "limfnog čvora" not in T.report_text(r)      # the node is normal
    r["nodes"][0]["values"]["node_features"] = ["no_hilum", "micro"]               # now suspicious
    benign = T.new_nodule(2)
    benign["values"] = _nod(composition="spongiform_entire", lobe="left", third="upper", size_mm=["30", "20", "20"])
    same = T.new_nodule(3)                     # EU 5 like nodule 1 but larger: the tie goes to the larger one
    same["values"] = _nod(echogenicity="marked_hypo", lobe="left", third="lower", size_mm=["25", "12", "10"])
    r["nodules"] += [benign, same]
    for f in r["nodules"]:
        f["rec"] = T.default_rec(r, f["n"])
    line = ("Suspektan limfni čvor: punkcija limfnog čvora (citologija i tireoglobulin iz ispirka igle) "
            "i najsuspektnijeg čvora (čvor 3, EU-TIRADS 5).")
    assert T.node_recs(r) == [line] and T.evaluate(r)["node_rec"] == [line]
    assert not any("limfn" in x for f in r["nodules"] for x in f["rec"])          # not under any nodule
    for n in (1, 2, 3):
        ev = T.evaluate(r)[n]
        assert not any("limfni čvor" in t.lower() and "punkcija limfnog" in t for _k, t in ev["rec_eu"] + ev["rec_acr"])
    text = T.report_text(r)
    assert text.count("punkcija limfnog čvora") == 1
    node_part = text.split("Limfni čvor 1 –")[1]
    assert node_part.splitlines()[1] == "Preporuka: " + line
    # the doctor unticks it: nothing prints; kept with the report
    r["node_rec_auto"], r["node_rec"] = False, []
    assert "punkcija limfnog čvora" not in T.report_text(r)
    stored = store.save(r, DOC)
    assert stored["node_rec_auto"] is False and stored["node_rec"] == []
    stored["node_rec"] = [line]
    assert store.save(stored, DOC)["node_rec"] == [line]
    # ACR-only report: the ACR level names it; no categorised nodule: the node alone; a child: P4 instead
    acr = dict(r, systems="acr", node_rec_auto=True)
    assert T.node_recs(acr)[0].endswith(f"(čvor {T.target_nodule(acr)['n']}, TR{T.acr_final(T.target_nodule(acr))}).")
    assert T.node_recs(dict(r, nodules=[], no_nodules=True)) == [
        "Suspektan limfni čvor: punkcija limfnog čvora (citologija i tireoglobulin iz ispirka igle)."]
    child = dict(r, answers=dict(r["answers"], age_years="12"))
    assert T.node_recs(child) == []
    assert T.blank()["node_rec"] == [] and T.blank()["node_rec_auto"] is True


def _kinds(recs):
    return [k for k, _t in recs]


@pytest.mark.parametrize("cat, size, kind", [
    (3, "21", T.FNA), (3, "20", T.FOLLOW), (3, "10", T.NONE),
    (4, "16", T.FNA), (4, "15", T.FOLLOW), (4, "8", T.FOLLOW),
    (5, "11", T.FNA), (5, "10", T.FOLLOW), (5, "6", T.FOLLOW),
])
def test_eu_fna_only_above_20_15_10_mm(cat, size, kind):
    recs = T.recommend_eu({"size_mm": [size, "5", "5"]}, cat)
    assert recs[0][0] == kind
    if kind == T.FNA:
        assert f"veći od {({3: 20, 4: 15, 5: 10})[cat]} mm" in recs[0][1]


def test_eu_category_2_hot_nodule_node_and_ete():
    assert _kinds(T.recommend_eu({"size_mm": ["30", "20", "20"]}, 2)) == [T.NONE, T.FOLLOW]
    assert _kinds(T.recommend_eu({"size_mm": ["8", "5", "5"]}, 2)) == [T.NONE, T.NONE]
    hot = T.recommend_eu({"size_mm": ["30", "20", "20"], "scintigraphy": "hot"}, 4, nodes_suspicious=True)
    assert _kinds(hot) == [T.NONE] and "topao" in hot[0][1]
    # a suspicious lymph node adds no line under the nodule (it is one line of the report: node_recs)
    node = T.recommend_eu({"size_mm": ["8", "5", "5"]}, 3, nodes_suspicious=True)
    assert _kinds(node) == [T.NONE] and "limfni" not in node[0][1].lower()
    ete = T.recommend_eu({"size_mm": ["8", "5", "5"], "margin": "ete"}, 4)
    assert ete[-1][0] == T.FNA and "bez obzira na kategoriju" in ete[-1][1]
    small5 = T.recommend_eu({"size_mm": ["8", "5", "5"]}, 5, nodes_suspicious=True)
    assert _kinds(small5) == [T.FOLLOW, T.FNA]
    assert _kinds(T.recommend_eu({}, 4)) == [T.NOTE] and T.recommend_eu({"size_mm": ["9"]}, None) == []


@pytest.mark.parametrize("level, size, need", [
    (1, "40", T.NONE), (2, "40", T.NONE),
    (3, "25", T.FNA), (3, "24", T.FOLLOW), (3, "15", T.FOLLOW), (3, "14", T.NONE),
    (4, "15", T.FNA), (4, "14", T.FOLLOW), (4, "10", T.FOLLOW), (4, "9", T.NONE),
    (5, "10", T.FNA), (5, "9", T.FOLLOW), (5, "5", T.FOLLOW), (5, "4", T.NONE),
])
def test_acr_fna_and_follow_up_at_or_above_the_thresholds(level, size, need):
    assert T.acr_need(level, float(size)) == need
    recs = T.recommend_acr({"size_mm": [size, "3", "3"]}, level)
    assert recs[0][0] == need


def test_acr_microcarcinoma_note_and_trachea():
    recs = T.recommend_acr({"size_mm": ["7", "5", "5"], "trachea": "yes"}, 5)
    assert _kinds(recs) == [T.FOLLOW, T.NOTE] and "mikrokarcinom" in recs[1][1] and "traheju" in recs[1][1]
    assert T.recommend_acr({}, 4) == [(T.NOTE, "Upišite veličinu čvora za preporuku.")]
    assert T.recommend_acr({"size_mm": ["30"]}, None) == []


def test_acr_punctures_at_most_two_nodules_and_follows_at_most_four():
    r = T.blank("5", "2026-12-02")
    specs = [("marked_hypo", "taller", "30"), ("marked_hypo", "oval", "40"), ("mild_hypo", "oval", "20"),
             ("marked_hypo", "oval", "16")]
    for i, (echo, shape, size) in enumerate(specs, 1):
        f = T.new_nodule(i)
        f["values"] = _nod(echogenicity=echo, shape=shape, size_mm=[size, "8", "8"])
        r["nodules"].append(f)
    sel = T.acr_selection(r)
    # points: 1 -> 8 (TR5), 2 -> 5, 3 -> 4, 4 -> 5 (all TR4/5 at FNA size); the two with most points, larger first
    assert sel == {1: "fna", 2: "fna", 4: "fna_extra", 3: "fna_extra"}
    ev = T.evaluate(r)
    assert ev[4]["rec_acr"][0][0] == T.NOTE and "najviše dva" in ev[4]["rec_acr"][0][1]
    assert ev[1]["rec_acr"][0][0] == T.FNA
    follow = T.blank("5", "2026-12-02")
    for i in range(1, 6):
        f = T.new_nodule(i)
        f["values"] = _nod(echogenicity="mild_hypo", size_mm=[str(10 + i), "5", "5"])   # TR4, 11-15 mm
        follow["nodules"].append(f)
    sel = T.acr_selection(follow)
    assert sel[5] == "fna" and [sel[n] for n in (4, 3, 2)] == ["follow"] * 3 and sel[1] == "follow"
    follow["nodules"][4]["values"]["size_mm"] = ["14", "5", "5"]
    sel = T.acr_selection(follow)
    assert sorted(sel.values()) == ["follow"] * 4 + ["follow_extra"] and sel[1] == "follow_extra"


def test_no_risk_percentage_and_no_code_in_any_text():
    r = _complete()
    r["nodules"][0]["values"]["foci"] = ["punctate"]
    texts = [T.report_text(r)] + [t for f in r["nodules"] for _k, t in
                                  T.evaluate(r)[f["n"]]["rec_eu"] + T.evaluate(r)[f["n"]]["rec_acr"]]
    for t in texts:
        assert not re.search(r"\d\s*%", t.replace("> 50 %", "")), t
        assert not re.search(r"\b[A-Z]\d\d(\.\d)?\b", t), t
        assert "MKB" not in t and "ROM" not in t


# ---------------------------------------------------------------- the report
def test_evaluate_gives_both_systems_and_the_maxima():
    r = _complete()
    ev = T.evaluate(r)
    assert ev[1]["eu"] == 5 and ev[1]["acr_total"] == 5 and ev[1]["acr"] == 4
    assert ev["eu_max"] == 5 and ev["acr_max"] == 4
    assert ev[1]["taller"] == (False, 0.67) and ev[1]["growth"] is None
    only_eu = dict(r, systems="eu")
    ev = T.evaluate(only_eu)                       # ACR is still calculated and shown on screen
    assert ev["acr_max"] == 4 and ev[1]["rec_acr"][0][0] == T.FNA and ev[1]["fna_differs"] is False
    none = T.blank("5", "2026-12-02")
    none["no_nodules"] = True
    assert T.evaluate(none)["eu_max"] == 1 and T.evaluate(none)["acr_max"] is None


def test_default_recommendation_is_pre_ticked_from_both_systems():
    r = _complete()
    rec = r["nodules"][0]["rec"]
    assert rec == ["EU-TIRADS: Indikovana punkcija (FNA): čvor je veći od 10 mm.",
                   "ACR TI-RADS: Indikovana punkcija (FNA): čvor ≥ 15 mm."]


def test_the_department_reports_eu_tirads_only_by_default():
    """Bojan, 2 Dec 2026: EU-TIRADS only on the report; ACR on screen; the doctor ticks the final recommendation."""
    assert T.blank()["systems"] == T.DEFAULT_SYSTEMS == "eu"
    r = _complete(systems="eu")
    assert r["nodules"][0]["rec"] == ["EU-TIRADS: Indikovana punkcija (FNA): čvor je veći od 10 mm."]
    text = T.report_text(r)
    assert text.splitlines()[0] == "ULTRAZVUK ŠTITASTE ŽLEZDE – EU-TIRADS"
    assert "EU-TIRADS 5 – Visok rizik" in text and "ACR" not in text and "TR4" not in text
    assert T.missing(r) == []
    f = r["nodules"][0]
    f["values"]["size_mm"] = ["12", "9", "8"]          # EU 5 > 10 mm: FNA; ACR TR4 12 mm: follow-up only
    ev = T.evaluate(r)[1]
    assert ev["fna_differs"] is True and ev["rec_acr"][0][0] == T.FOLLOW
    f["rec"] = ["Kontrolni ultrazvuk za godinu dana."]   # the doctor's final choice is what prints
    assert "  Preporuka: Kontrolni ultrazvuk za godinu dana." in T.report_text(r)
    gap = _complete(systems="eu")
    gap["nodules"][0]["values"].update(composition="mixed_cystic", echogenicity="anechoic")   # ACR 1 point
    assert not [k for k, _t in T.missing(gap) if "acr" in k]


def test_store_keeps_eu_as_the_default_system(store):
    r = _complete(systems="eu")
    r.pop("systems")
    saved = store.save(r, DOC)
    assert saved["systems"] == "eu" and saved["acr_max"] == 4


def test_children_get_the_note_and_the_paediatric_lines_instead_of_adult_thresholds():
    """Bojan, 2 Dec 2026: children too, per the ETA and ATA paediatric guidelines; coordinator's design (3.6)."""
    adult = _complete(systems="eu")
    adult["answers"]["age_years"] = "18"                 # ETA: 18 is an adult (until Bojan says otherwise)
    assert not T.is_child(adult) and T.evaluate(adult)[1]["rec_eu"]
    child = _complete(systems="both")
    child["answers"]["age_years"] = "14"
    assert T.is_child(child) and T.age_of(child) == 14
    ev = T.evaluate(child)
    assert ev["child"] is True and ev[1]["eu"] == 5 and ev[1]["acr"] == 4           # still calculated
    assert ev[1]["rec_eu"] == [] and ev[1]["rec_acr"] == [] and ev[1]["fna_differs"] is False
    assert T.default_rec(child, 1) == []
    child["nodules"][0]["rec"] = []
    assert ("n1.rec", "Čvor 1: preporuka") in T.missing(child)
    child["nodules"][0]["rec"] = [T.PAED_LINES["P1"], T.PAED_LINES["P4"]]
    child["answers"]["history"] = ["irradiation", "syndrome"]
    assert T.missing(child) == []
    text = T.report_text(child)
    lines = text.splitlines()
    assert "Starost: 14 god." in lines[1] and lines[4] == T.PAED_NOTE
    assert "  EU-TIRADS 5 – Visok rizik – opis karakteristika, sistem nije validiran kod dece" in text
    assert "ACR TI-RADS TR4 – Umereno suspektan – opis karakteristika" in text
    assert "zračenje vrata u detinjstvu, sindrom predispozicije" in text
    assert "Preporuka: Čvor sa suspektnim ultrazvučnim karakteristikama: preporučuje se FNA" in text
    assert "veći od 10 mm" not in text and "≥ 15 mm" not in text
    assert "Indikacija: palpabilan čvor (pacijentkinja napipala); anamneza:" in text
    assert set(T.PAED_LINES) == {"P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8a", "P8b", "P9", "P10", "P11"}
    assert T.PAED_ATA_ONLY <= set(T.PAED_LINES)
    # Bojan, 5 Dec 2026: Betezda III/IV in a child – ETA and ATA as two lines to tick, one or both, each with its source
    assert T.PAED_LINES["P8a"] == "Neodređena citologija (Betezda III ili IV), " + T.PAED_P8_ETA
    assert T.PAED_LINES["P8b"] == "Neodređena citologija (Betezda III ili IV), " + T.PAED_P8_ATA
    assert T.PAED_P8_ETA.startswith("prema ETA (2022): ponovljena FNA posle 6 meseci")
    assert T.PAED_P8_ATA.startswith("prema ATA (2015):") and "hirurgija (lobektomija sa istmusektomijom)" in T.PAED_P8_ATA
    assert list(T.PAED_LINES).index("P8a") + 1 == list(T.PAED_LINES).index("P8b")       # ETA first
    assert T.CHILD_AGE == 18 and not T.is_child({"answers": {"age_years": "18"}})        # adult from the 18th birthday
    assert T.is_child({"answers": {"age_years": "17"}})
    for t in [T.PAED_NOTE, *T.PAED_LINES.values()]:
        assert not re.search(r"\d\s*%", t) and not re.search(r"\b[A-Z]\d\d(\.\d)?\b", t)
    for bad in ("", "abc", "-1", "12.5", "130"):
        child["answers"]["age_years"] = bad
        assert ("age_years", "Starost pacijenta (navršene godine)") in T.missing(child)
        assert not T.is_child(child)


def test_the_paediatric_betezda_iii_iv_lines_print_one_or_both():
    child = _complete(systems="both")
    child["answers"]["age_years"] = "15"
    child["answers"]["history"] = ["irradiation"]
    head = "Neodređena citologija (Betezda III ili IV)"

    def recs(*keys):
        child["nodules"][0]["rec"] = [T.PAED_LINES[k] for k in keys]
        lines = T.report_text(child).splitlines()
        i = next(n for n, x in enumerate(lines) if x.startswith("  Preporuka:"))
        return lines[i:i + 4]

    # both ticked: the heading once, the two rows under it, ETA first (as in v0.93.1)
    got = recs("P1", "P8a", "P8b")
    assert got == ["  Preporuka: " + T.PAED_LINES["P1"],
                   f"    {head} – preporuke smernica za decu se razlikuju:",
                   "    – " + T.PAED_P8_ETA, "    – " + T.PAED_P8_ATA]
    assert recs("P8b", "P8a")[2:] == ["    – " + T.PAED_P8_ETA, "    – " + T.PAED_P8_ATA]   # order of ticks no matter
    html = T.report_html(child)
    assert html.index("prema ETA (2022)") < html.index("prema ATA (2015)")                   # the print and the PDF
    # one ticked: one ordinary line, the other advice nowhere
    got = recs("P8a")
    assert got[0] == "  Preporuka: " + T.PAED_LINES["P8a"] and "prema ATA" not in T.report_text(child)
    got = recs("P1", "P8b")
    assert got[0] == "  Preporuka: " + T.PAED_LINES["P1"] + " " + T.PAED_LINES["P8b"]
    assert "prema ETA" not in T.report_text(child)
    # a report saved with v0.93.1 keeps its stored three-row line
    child["nodules"][0]["rec"] = [T.PAED_P8]
    lines = T.report_text(child).splitlines()
    i = lines.index("  Preporuka:")
    assert lines[i + 2] == "    – " + T.PAED_P8_ETA and lines[i + 3] == "    – " + T.PAED_P8_ATA
    adult = _complete(systems="both")                                          # adults unchanged
    assert "prema ETA (2022)" not in T.report_text(adult) and "prema ATA" not in T.report_text(adult)


def test_missing_lists_what_must_be_filled():
    assert T.missing(_complete()) == []
    r = T.blank("")
    r["exam_date"] = ""
    keys = [k for k, _t in T.missing(r)]
    assert keys == ["patient_id", "exam_date", "age_years", "indication", "cmp", "nodules"]
    r = _complete()
    f = r["nodules"][0]
    f["values"].pop("third")
    f["values"]["size_mm"] = ["18", "", "10"]
    f["values"].pop("margin")
    f["values"]["foci"] = ["none", "macro"]
    f["rec"] = []
    r["nodes"][0]["values"] = {"node_features": ["no_hilum"]}
    keys = [k for k, _t in T.missing(r)]
    assert keys == ["n1.third", "n1.size_mm", "n1.margin", "n1.foci", "n1.final_acr", "n1.rec", "l1.level",
                    "l1.node_class"]
    isthmus = _complete()
    isthmus["nodules"][0]["values"].update(lobe="isthmus", third="")
    assert T.missing(isthmus) == []


def test_changed_category_needs_a_reason_and_one_acr_point_needs_tr1_or_tr2():
    r = _complete()
    f = r["nodules"][0]
    f["final_eu"] = 4
    assert ("n1.eu_reason", "Čvor 1: razlog promene EU-TIRADS 5 u 4") in T.missing(r)
    f["eu_reason"] = "izrazita hipoehogenost zbog fibroze"
    f["final_acr"] = 5
    assert [k for k, _t in T.missing(r)] == ["n1.acr_reason"]
    f["acr_reason"] = "klinički rast"
    assert T.missing(r) == []
    text = T.report_text(r)
    assert "EU-TIRADS 4 – Srednji rizik (izračunato EU-TIRADS 5; promenjeno: izrazita hipoehogenost zbog fibroze)" \
        in text and "izračunato TR4, promenjeno: klinički rast" in text
    gap = _complete()
    g = gap["nodules"][0]
    g["values"].update(composition="mixed_cystic", echogenicity="anechoic")      # 1 point
    assert ("n1.final_acr", "Čvor 1: " + T.GAP_TEXT) in T.missing(gap)
    g["final_acr"] = 3
    assert ("n1.final_acr", "Čvor 1: " + T.GAP_TEXT) in T.missing(gap)
    g["final_acr"] = 2
    assert not [k for k, _t in T.missing(gap) if k.startswith("n1.acr") or k == "n1.final_acr"]


def test_report_text():
    r = _complete()
    r["nodules"][0]["comments"] = {"margin": "dobro ograničen"}
    text = T.report_text(r, {"nm": "dr Nina Nikolić"})
    lines = text.splitlines()
    assert lines[0] == "ULTRAZVUK ŠTITASTE ŽLEZDE – EU-TIRADS i ACR TI-RADS"
    assert "ID pacijenta: 104242" in lines[1] and "02.12.2026." in lines[1] and lines[2] == "Lekar: dr Nina Nikolić"
    assert "Indikacija: palpabilan čvor (pacijentkinja napipala)." in text
    assert ("Desni režanj 18 × 16 × 48 mm, zapremina 7,24 ml (7 238 mm³), levi režanj 15 × 14 × 45 mm, zapremina "
            "4,95 ml (4 948 mm³); ukupno 12,19 ml (12 186 mm³).") in text      # v0.124.0: ml and mm³
    assert "Čvor 1 – Desni režanj, donja trećina: 18 × 12 × 10 mm, zapremina 1,13 ml (1 131 mm³)." in text
    assert "Sastav: solidan ili skoro potpuno solidan; ehogenost: izrazito hipoehogen (tamniji od pretiroidnih " \
           "mišića); oblik: ovalan, širi nego viši; ivica: glatka (dobro ograničen); ehogeni fokusi: bez." in text
    assert "Poređenje: nema prethodnih pregleda." in text
    assert "  EU-TIRADS 5 – Visok rizik (izrazito hipoehogen)." in text
    assert "  ACR TI-RADS TR4 – Umereno suspektan (2 + 3 + 0 + 0 + 0 = 5 bodova)." in text
    assert "  Preporuka: EU-TIRADS: Indikovana punkcija (FNA): čvor je veći od 10 mm. ACR TI-RADS:" in text
    assert "Limfni čvor 1 – Nivo III (srednji jugularni), desno: 9 × 5 × 4 mm; očuvan masni hilus. Normalan." in text
    assert text.rstrip().endswith("ZAKLJUČAK: Solitarni čvor desno. Najviša kategorija EU-TIRADS 5; najviši nivo "
                                  "ACR TI-RADS TR4.")
    assert "Elektronski potpisao" not in text
    none = T.blank("5", "2026-12-02", systems="acr")
    none["no_nodules"] = True
    assert "Bez čvorova." in T.report_text(none) and "EU-TIRADS" not in T.report_text(none).split("\n", 1)[1]
    assert "NACRT" in T.report_html(r) and "Nuklearna medicina" in T.report_html(r)


def test_previous_nodules_are_copied_for_growth():
    prev = _complete()
    prev["nodules"][0]["values"]["position"] = ["medial"]
    nodules = T.nodules_from(prev)
    v = nodules[0]["values"]
    assert v == {"lobe": "right", "third": "lower", "position": ["medial"], "prev_size_mm": ["18", "12", "10"],
                 "prev_date": "02.12.2026.", "prev_eu": "5", "prev_acr": "4"}      # v0.123.0: the previous categories
    assert nodules[0]["final_eu"] is None and nodules[0]["rec"] == []
    now = _complete()
    now["nodules"][0]["values"].update(prev_size_mm=["10", "8", "10"], prev_date="01.06.2026.")
    assert T.evaluate(now)[1]["growth"] is True
    assert ("Prethodno 10 × 8 × 10 mm (01.06.2026.), zapremina 0,42 ml (419 mm³), promena zapremine +170 %; "
            "značajan rast.") in T.report_text(now)


def test_option_labels_and_ids():
    assert T.label_of(T.SHAPE, "taller") == "Viši nego širi" and T.id_of(T.SHAPE, "Viši nego širi") == "taller"
    assert T.label_of(T.FOCI, ["macro", "rim"]) == "Makrokalcifikacije, Periferne (rubne) kalcifikacije"
    assert T.label_of(T.SHAPE, None) == "" and T.id_of(T.SHAPE, "nema") is None
    for f in T.SCORED:
        assert len({o.id for o in f.options}) == len(f.options) and all(o.acr is not None for o in f.options)
    assert T.group(5) == "malignant" and T.group(1) == "benign" and T.group(None) == "none"
    assert T.eu_text(3) == "EU-TIRADS 3 – Nizak rizik" and T.acr_text(2) == "TR2 – Nije suspektan"


# ---------------------------------------------------------------- the store
def test_tables_are_made_on_first_use(db):
    T.NmStore(db.conn)
    T.NmStore(db.conn)
    names = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"nm_reports", "nm_log"} <= names


def test_save_list_and_versions(store):
    r = store.save(_complete(), DOC)
    assert r["id"] and r["version"] == 1 and r["status"] == "draft" and r["eu_max"] == 5 and r["acr_max"] == 4
    f = r["nodules"][0]
    assert (f["eu_calc"], f["acr_points"], f["acr_calc"]) == (5, 5, 4)
    r["answers"]["conclusion"] = "Izmenjeno"
    r2 = store.save(r, DOC)
    assert r2["version"] == 2 and r2["answers"]["conclusion"] == "Izmenjeno" and r2["updated_by"] == "nm"
    with pytest.raises(T.ConflictError):
        store.save(r, DOC2)                       # still version 1
    other = _complete("7009")
    other["exam_date"] = "2026-11-30"
    store.save(other, DOC)
    assert [x["patient_id"] for x in store.list()] == ["104242", "7009"]
    assert [x["patient_id"] for x in store.list("70")] == ["7009"]
    assert [x["id"] for x in store.of_patient(" 104242 ")] == [r["id"]]
    assert store.stamp()[0] == 2
    assert [x["action"] for x in store.log(r["id"])] == ["created", "saved"]


def test_save_checks_patient_date_systems_and_rights(store):
    with pytest.raises(T.ThyroidError, match="999999"):
        store.save(_complete("Petrović"), DOC)
    with pytest.raises(T.ThyroidError, match="999999"):
        store.save(_complete("1000000"), DOC)
    bad = _complete()
    bad["exam_date"] = "02.12.2026"
    with pytest.raises(T.ThyroidError, match="datum"):
        store.save(bad, DOC)
    with pytest.raises(T.ThyroidError, match="sistem"):
        store.save(dict(_complete(), systems="tirads"), DOC)
    with pytest.raises(T.ThyroidError, match="lekar nuklearne medicine"):
        store.save(_complete(), TECH)
    assert store.list() == []


def test_finalize_signs_once_and_keeps_both_values_in_the_log(store):
    draft = _complete()
    draft["nodules"][0]["final_eu"] = 4
    with pytest.raises(T.ThyroidError, match="razlog promene"):
        store.finalize(draft, DOC)
    draft["nodules"][0]["eu_reason"] = "fibroza"
    signed = store.finalize(draft, DOC, {"nm": "dr Nina Nikolić"})
    assert signed["status"] == "final" and signed["finalized_by"] == "nm" and signed["doctor"] == "nm"
    assert "Elektronski potpisao: dr Nina Nikolić" in signed["report_text"]
    assert signed["eu_max"] == 4
    snap = json.loads(store.log(signed["id"])[-1]["snapshot"])
    f = snap["nodules"][0]
    assert (f["eu_calc"], f["final_eu"], f["eu_reason"]) == (5, 4, "fibroza")
    assert [x["action"] for x in store.log(signed["id"])] == ["created", "finalized"]
    with pytest.raises(T.ConflictError):
        store.save(signed, DOC)
    assert "NACRT" not in T.report_html(signed) and signed["report_text"].splitlines()[0] in T.report_html(signed)


def test_finalize_refuses_an_incomplete_report(store):
    r = _complete()
    r["nodules"][0]["values"].pop("lobe")
    with pytest.raises(T.ThyroidError, match="Čvor 1: režanj"):
        store.finalize(r, DOC)
    assert store.list() == []


def test_reopen_rules(store):
    signed = store.finalize(_complete(), DOC)
    with pytest.raises(T.ThyroidError, match="razlog"):
        store.reopen(signed["id"], DOC, " ")
    with pytest.raises(T.ThyroidError, match="administrator"):
        store.reopen(signed["id"], DOC2, "ispravka")
    late = dict(signed, finalized_at=(datetime.now() - timedelta(days=T.REOPEN_DAYS + 1)).isoformat())
    assert not T.may_reopen(DOC, late) and T.may_reopen(ADMIN, late) and T.may_reopen(None, late)
    assert not T.may_reopen(ADMIN, dict(signed, status="draft"))
    back = store.reopen(signed["id"], DOC, "ispravka veličine")
    assert back["status"] == "draft" and back["report_text"] is None and back["finalized_by"] is None
    log = store.log(signed["id"])
    assert log[-1]["action"] == "reopened" and log[-1]["reason"] == "ispravka veličine"
    assert json.loads(log[-2]["snapshot"])["report_text"]        # the signed text stays in the log
    again = store.finalize(back, DOC)
    assert again["status"] == "final"


def test_may_edit():
    assert T.may_edit(None) and T.may_edit(DOC) and not T.may_edit(TECH)
    assert T.may_sign(None) and T.may_sign(DOC) and T.may_sign(ADMIN) and not T.may_sign(RESIDENT)


def test_a_resident_writes_the_draft_and_a_specialist_signs_it(store):
    """Bojan, 2 Dec 2026: specialists and residents work at Nuklearna medicina; a resident cannot sign alone."""
    draft = store.save(_complete(), RESIDENT)
    assert draft["created_by"] == "spec" and draft["status"] == "draft"
    with pytest.raises(T.ThyroidError, match="specijalista"):
        store.finalize(draft, RESIDENT)
    assert store.get(draft["id"])["status"] == "draft"
    signed = store.finalize(draft, DOC)
    assert signed["status"] == "final" and signed["finalized_by"] == "nm" and signed["doctor"] == "nm"
    assert not T.may_reopen(RESIDENT, signed)
