"""v0.126.0 – the second check against the guidelines (Bojan, 9 Dec 2026: "Go. But still no risk on report, or make it
optional to show if you insist"; list D1-D12 in /mnt/project-files/nuklearna-medicina/tirads-druga-provera.md,
coordinator's design the same day). Rules version 4; a report signed under rules 1-3 keeps its calculation."""
import json
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import thyroid as T  # noqa: E402
from sinoptik import thyroid_cytology as C  # noqa: E402
from sinoptik import thyroid_lab as TL  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402

DOC = SimpleNamespace(username="nm", can=lambda a: a in (T.PERM_EDIT, T.PERM_SIGN))


def _nod(**values) -> dict:
    v = {"lobe": ["right"], "third": ["lower"], "size_mm": ["18", "12", "10"], "composition": "solid",
         "echogenicity": "isoechoic", "shape": "oval", "margin": "smooth", "foci": ["none"]}
    v.update(values)
    return v


def _report(*nodules, age="52", systems="eu", **extra) -> dict:
    r = T.blank("104242", "2026-12-09", "nm", systems)
    r["answers"] = {"age_years": age, "indication": "palpable", "cmp": "none"}
    r["nodules"] = []
    for i, v in enumerate(nodules, 1):
        f = T.new_nodule(i)
        f["values"] = dict(v)
        r["nodules"].append(f)
    r.update(extra)
    for f in r["nodules"]:
        f["rec"] = T.default_rec(r, f["n"]) or ["Kontrola."]
    return r


def _bad_node() -> dict:
    x = T.new_node(1)
    x["values"] = {"level": "III", "node_features": ["no_hilum", "micro"]}
    return x


def _texts(recs) -> list[str]:
    return [t for _k, t in recs]


def test_rules_version_is_4():
    assert T.RULES >= 4 and T.blank()["rules"] == T.RULES               # 5 since v0.127.0
    assert T._rules4({}) and not T._rules4({"_rules": 3})
    assert T.report_rules4({"status": "draft", "rules": 1}) and T.report_rules4({"status": "final", "rules": 4})
    assert not T.report_rules4({"status": "final", "rules": 3}) and not T.report_rules4({"status": "final"})


# ---------------------------------------------------------------- D1: growth on unrounded volumes
@pytest.mark.parametrize("prev, now, new, old", [
    (["5", "5", "5"], ["6", "6", "6"], True, False),          # +73 %: both rounded to 0,1 ml before
    (["4", "4", "4"], ["5", "5", "5"], True, False),          # +95 %: 0,0 ml before
    (["3", "6", "11"], ["3", "8", "12"], False, True),        # +45 %: rounding made it 50 %
    (["10", "10", "10"], ["11.5", "11.5", "11.5"], True, True),
    (["10", "10", "10"], ["10", "10", "10"], False, False),
])
def test_growth_compares_unrounded_volumes(prev, now, new, old):
    assert T.growth(prev, now) is new
    assert T.growth(prev, now, exact=False) is old
    assert (T.volume_change(prev, now) >= 50) is new             # the printed % change agrees now


def test_evaluate_uses_the_old_growth_for_a_report_signed_under_rules_3():
    v = _nod(size_mm=["6", "6", "6"], prev_size_mm=["5", "5", "5"])
    assert T.evaluate(_report(v))[1]["growth"] is True
    assert T.evaluate(_report(dict(v, _rules=3)))[1]["growth"] is False


# ---------------------------------------------------------------- D2: growth changes the EU-TIRADS line
def test_growth_of_a_small_eu5_nodule_gives_fna_instead_of_surveillance():
    v = _nod(echogenicity="marked_hypo", size_mm=["9", "7", "8"], prev_size_mm=["6", "5", "6"])
    recs = T.recommend_eu(v, 5)
    assert recs == [(T.FNA, T.GROWTH_FNA)]
    assert "nije punktiran" in T.GROWTH_FNA and "nije punktiran" in T.GROWTH_CONSIDER   # coordinator, third reading
    old = T.recommend_eu(dict(v, _rules=3), 5)
    assert old[0][0] == T.FOLLOW and old[0][1].startswith("Aktivno praćenje")
    stable = T.recommend_eu(dict(v, prev_size_mm=["9", "7", "8"]), 5)
    assert stable[0][1].startswith("Aktivno praćenje")


@pytest.mark.parametrize("cat, values, gone", [
    (3, {"size_mm": ["9", "8", "8"], "prev_size_mm": ["6", "6", "6"]}, "Dalje praćenje nije potrebno."),
    (2, {"composition": "spongiform_entire", "size_mm": ["9", "8", "8"], "prev_size_mm": ["6", "6", "6"]},
     "Dalje praćenje nije potrebno."),
])
def test_growth_in_eu2_to_4_offers_consider_fna(cat, values, gone):
    v = _nod(**values)
    recs = T.recommend_eu(v, cat)
    assert recs[-1] == (T.FNA, T.GROWTH_CONSIDER) and gone not in _texts(recs)
    assert not any(k == T.NONE for k, _t in recs)
    assert T.GROWTH_CONSIDER not in _texts(T.recommend_eu(dict(v, _rules=3), cat))


def test_growth_keeps_the_follow_up_line_and_an_fna_line_stays_alone():
    eu4 = T.recommend_eu(_nod(size_mm=["12", "8", "8"], prev_size_mm=["9", "6", "6"]), 4)
    assert eu4 == [(T.FOLLOW, "Kontrolni ultrazvuk za godinu dana."), (T.FNA, T.GROWTH_CONSIDER)]
    big = T.recommend_eu(_nod(size_mm=["30", "8", "8"], prev_size_mm=["20", "6", "6"]), 3)
    assert big == [(T.FNA, "Indikovana punkcija (FNA): čvor je veći od 20 mm.")]
    hot = T.recommend_eu(_nod(size_mm=["12", "8", "8"], prev_size_mm=["9", "6", "6"], scintigraphy="hot"), 4)
    assert _texts(hot) == ["Scintigrafski topao čvor: punkcija se ne radi."]


def test_growth_line_is_pre_ticked_and_printed():
    r = _report(_nod(echogenicity="marked_hypo", size_mm=["9", "7", "8"], prev_size_mm=["6", "5", "6"]),
                nodes_clear=True)
    assert r["nodules"][0]["rec"] == ["EU-TIRADS: " + T.GROWTH_FNA]
    assert "značajan rast" in T.report_text(r) and T.GROWTH_FNA in T.report_text(r)


# ---------------------------------------------------------------- D3: a hot nodule that looks highly suspicious
def test_hot_nodule_highly_suspicious_may_be_punctured():
    eu5 = T.recommend_eu(_nod(echogenicity="marked_hypo", scintigraphy="hot"), 5)
    assert eu5 == [(T.FNA, T.HOT_SUSPICIOUS)]
    ete = T.recommend_eu(_nod(scintigraphy="hot", ete="suspected"), 3)
    assert ete == [(T.FNA, T.HOT_SUSPICIOUS)]
    for cat in (2, 3, 4):
        assert T.recommend_eu(_nod(scintigraphy="hot", size_mm=["40", "20", "20"]), cat) == [
            (T.NONE, "Scintigrafski topao čvor: punkcija se ne radi.")]
    assert T.recommend_eu(_nod(scintigraphy="hot", _rules=3), 5) == [
        (T.NONE, "Scintigrafski topao čvor: punkcija se ne radi.")]


# ---------------------------------------------------------------- D4, D5: Betezda next steps (screen only)
def _res(cat, roman):
    return {"category": cat, "roman": roman, "label": "Nalaz"}


@pytest.mark.parametrize("eu, i_line, iii_line", [
    (3, C.SECOND_I_EU3, C.SECOND_III_EU3),
    (4, C.SECOND_I_EU45, C.SECOND_III_EU45),
    (5, C.SECOND_I_EU45, C.SECOND_III_EU45),
])
def test_second_betezda_i_or_iii_gets_the_next_step(eu, i_line, iii_line):
    r = _report(_nod())
    f = dict(r["nodules"][0], final_eu=eu)
    first_i = C.management_note(r, f, _res("i", "I"))
    assert C.management_notes(r, f, [_res("i", "I")]) == [first_i]
    two_i = C.management_notes(r, f, [_res("i", "I"), _res("i", "I")])
    assert two_i == [i_line] and "CNB" in i_line
    first_iii = C.management_note(r, f, _res("iii", "III"))
    assert C.management_notes(r, f, [_res("iii", "III")]) == [first_iii]
    assert C.management_notes(r, f, [_res("iii", "III"), _res("iii", "III")]) == [iii_line]
    mixed = C.management_notes(r, f, [_res("i", "I"), _res("iii", "III")])
    assert mixed == [first_i, first_iii]                                     # one of each: the first-result lines
    child = dict(r, answers=dict(r["answers"], age_years="12"))
    assert C.management_notes(child, f, [_res("i", "I"), _res("i", "I")]) == []
    for line in (i_line, iii_line):
        assert "%" not in line and "(ETA 2023)" in line


def test_second_betezda_without_a_category_rule():
    r = _report(_nod(composition="spongiform_entire"))
    f = dict(r["nodules"][0], final_eu=2)
    assert C.management_notes(r, f, [_res("i", "I")] * 2) == [C.SECOND_I + " (ETA 2023)."]
    assert C.management_notes(r, f, [_res("iii", "III")] * 2) == ["Betezda III: ponoviti punkciju (ETA 2023)."]


def test_benign_cytology_in_eu3_or_4_gets_the_follow_up_line():
    r = _report(_nod())
    for eu in (3, 4):
        f = dict(r["nodules"][0], final_eu=eu)
        assert C.management_notes(r, f, [_res("ii", "II")]) == [C.BENIGN_EU34]
        assert C.management_notes(r, f, [_res("ii", "II")] * 2) == [C.BENIGN_EU34, C.TWO_BENIGN]
    assert C.management_notes(r, dict(r["nodules"][0], final_eu=2), [_res("ii", "II")]) == []
    assert "%" not in C.BENIGN_EU34


# ---------------------------------------------------------------- D6: the target nodule of the lymph node line
def test_lymph_node_line_target_nodule_loses_its_follow_up_line():
    r = _report(_nod(size_mm=["12", "8", "8"]), nodes=[_bad_node()], systems="both")
    ev = T.evaluate(r)
    assert ev["node_rec"] and "(čvor 1, EU-TIRADS 3)" in ev["node_rec"][0]
    assert ev[1]["rec_eu"] == [(T.FNA, T.NODE_TARGET_EU)]
    # rules 8 (Bojan 12 Dec 2026, card Q4): the ACR side keeps its own size line; under rules 7 both pointed there
    assert (T.FNA, T.NODE_TARGET_ACR) not in ev[1]["rec_acr"]
    assert not any("Kontrolni ultrazvuk" in t for t in _texts(ev[1]["rec_eu"]))
    assert T.default_rec(r, 1)[0] == "EU-TIRADS: " + T.NODE_TARGET_EU
    old = dict(r, status="final", rules=7, nodules=[dict(r["nodules"][0], values=dict(r["nodules"][0]["values"],
                                                                                        _rules=7))])
    assert (T.FNA, T.NODE_TARGET_ACR) in T.evaluate(old)[1]["rec_acr"]
    # without the suspicious node, after the doctor removed the node line, or for a hot nodule: as before
    assert T.evaluate(dict(r, nodes=[]))[1]["rec_eu"] == [(T.FOLLOW, "Kontrolni ultrazvuk za 3–5 godina.")]
    assert T.evaluate(dict(r, node_rec_auto=False, node_rec=[]))[1]["rec_eu"][0][0] == T.FOLLOW
    hot = _report(_nod(size_mm=["12", "8", "8"], scintigraphy="hot"), nodes=[_bad_node()])
    assert T.evaluate(hot)[1]["rec_eu"][0][0] == T.NONE
    # a nodule other than the target keeps its own line
    two = _report(_nod(echogenicity="marked_hypo", size_mm=["20", "8", "8"]),
                  _nod(size_mm=["12", "8", "8"], lobe=["left"]), nodes=[_bad_node()])
    assert T.evaluate(two)[2]["rec_eu"] == [(T.FOLLOW, "Kontrolni ultrazvuk za 3–5 godina.")]
    # signed under rules 3: as signed
    old = dict(r, status="final", rules=3)
    assert T.evaluate(old)[1]["rec_eu"] == [(T.FOLLOW, "Kontrolni ultrazvuk za 3–5 godina.")]


# ---------------------------------------------------------------- D7: anechoic only for a cystic nodule
def test_anechoic_only_for_a_cystic_nodule():
    r = _report(_nod(composition="mixed_cystic", echogenicity="anechoic"), nodes_clear=True)
    keys = [k for k, _t in T.missing(r)]
    assert "n1.echogenicity" in keys
    text = dict(T.missing(r))["n1.echogenicity"]
    assert "anehogen" in text and "(ACR)" in text
    for comp in T.ANECHOIC_OK:
        ok = _report(_nod(composition=comp, echogenicity="anechoic"), nodes_clear=True)
        assert "n1.echogenicity" not in [k for k, _t in T.missing(ok)]


# ---------------------------------------------------------------- D8: marked hypoechogenicity only when solid
def test_marked_hypo_mixed_solid_is_eu4():
    v = _nod(composition="mixed_solid", echogenicity="marked_hypo")
    assert T.eu_category(v) == (4, ["izrazito hipoehogen, ali nije solidan"])
    assert T.eu_category(dict(v, _rules=3))[0] == 5
    assert T.eu_category(_nod(echogenicity="marked_hypo"))[0] == 5                    # solid: still EU 5
    assert T.eu_category(_nod(composition="undetermined", echogenicity="marked_hypo"))[0] == 5


def test_a_report_signed_under_rules_3_keeps_its_category(tmp_path):
    d = CaseDB(tmp_path / "nm.db", {})
    store = T.NmStore(d.conn)
    r = _report(_nod(composition="mixed_solid", echogenicity="marked_hypo", size_mm=["8", "6", "7"]), nodes_clear=True)
    signed = store.finalize(store.save(r, DOC), DOC)
    data = json.loads(d.conn.execute("SELECT data FROM nm_reports WHERE id=?", (signed["id"],)).fetchone()[0])
    assert data["rules"] == T.RULES >= 4
    data["rules"] = 3                                       # as v0.125.0 signed it
    d.conn.execute("UPDATE nm_reports SET data=? WHERE id=?", (json.dumps(data), signed["id"]))
    d.conn.commit()
    old = store.get(signed["id"])
    assert old["nodules"][0]["values"]["_rules"] == 3 and T.evaluate(old)[1]["eu_calc"] == 5
    assert T.evaluate(store.get(signed["id"]) | {"status": "draft"})[1]["eu_calc"] == 5   # values keep the mark
    assert T.evaluate(r)[1]["eu_calc"] == 4


# ---------------------------------------------------------------- D9: the PET line
def test_pet_line_names_the_acr_condition():
    assert "normalnim trajanjem života" in T.PET_LINE and "(ACR; ATA 2015)" in T.PET_LINE
    r = _report(_nod(size_mm=["14", "8", "9"], pet=["yes"]), systems="both")     # v0.146.0: ticked per nodule
    r["answers"]["indication"] = "pet"
    assert T.evaluate(r)[1]["rec_acr"] == [(T.FNA, T.PET_LINE_10)]                # rules 8: „od 10 mm ili veći”
    r["nodules"][0]["values"]["_rules"] = 7
    assert T.evaluate(r)[1]["rec_acr"] == [(T.FNA, T.PET_LINE)]
    r["nodules"][0]["values"]["_rules"] = 3
    assert T.evaluate(r)[1]["rec_acr"] == [(T.FNA, T.PET_LINE_OLD)]


# ---------------------------------------------------------------- D10: calcitonin washout
def _ctn(value):
    return [dict(TL.row_from({"id": "ctn", "name": "Kalcitonin", "unit": "pg/mL", "high": "10"}), value=value)]


def test_raised_calcitonin_asks_for_calcitonin_washout():
    r = _report(_nod(), nodes=[_bad_node()], lab=_ctn("35"))
    assert T.node_recs(r)[0].startswith("Suspektan limfni čvor: punkcija limfnog čvora " + T.NODE_FNA_CTN)
    assert T.NODE_FNA_CTN in T.report_text(r)
    assert T.NODE_FNA in T.node_recs(dict(r, lab=_ctn("5")))[0]
    assert T.NODE_FNA in T.node_recs(dict(r, lab=[]))[0]
    assert T.NODE_FNA in T.node_recs(dict(r, status="final", rules=3))[0]                # signed under rules 3


# ---------------------------------------------------------------- D11: children
def test_children_lines_p10_and_p11():
    assert "Betezda V ili VI" in T.PAED_LINES["P10"] and "ETA 2022, ATA 2015" in T.PAED_LINES["P10"]
    assert "40 mm" in T.PAED_LINES["P11"] and "P11" in T.PAED_ATA_ONLY and "P10" not in T.PAED_ATA_ONLY
    child = _report(_nod(), age="12")
    assert T.default_rec(child, 1) == []                                              # nothing pre-ticked
    child["nodules"][0]["rec"] = [T.PAED_LINES["P10"]]
    assert "Preporuka: " + T.PAED_LINES["P10"] in T.report_text(child)


def test_no_new_line_carries_a_percentage():
    for line in (T.GROWTH_FNA, T.GROWTH_CONSIDER, T.HOT_SUSPICIOUS, T.NODE_TARGET_EU, T.NODE_TARGET_ACR, T.PET_LINE,
                 T.NODE_FNA_CTN, T.PAED_LINES["P10"], T.PAED_LINES["P11"], C.BENIGN_EU34, C.SECOND_I_EU3,
                 C.SECOND_I_EU45, C.SECOND_III_EU3, C.SECOND_III_EU45):
        assert "%" not in line and "MKB" not in line
