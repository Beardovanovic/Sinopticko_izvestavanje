"""Recheck of the thyroid rules by test cases (Bojan, 11 Dec 2026: "Go over all chats, artifacts, used pdf for
guidelines … AGAIN!!!"). Every decision path of the guidelines the program follows is one row below, run through the
program's real evaluate() on whole examinations: thresholds exactly at and 1 mm around each limit, examinations with
several nodules where one nodule's or the examination's fields could leak into another nodule, missing fields, and
reports signed under the previous rules. The decision table with the quoted guideline text and page is
/mnt/project-files/provera-pravila/tireoidea.md; the guideline PDFs are in /mnt/project-files/smernice/tireoidea/.

Sources (row ids in the table): EU17 = Russ et al., Eur Thyroid J 2017;6:225 (EU-TIRADS); ETA23 = Durante et al.,
Eur Thyroid J 2023;12:e230067; ACR17 = Tessler et al., JACR 2017;14:587 (ACR TI-RADS) + ACR TI-RADS FAQ; ATA15 =
Haugen et al., Thyroid 2016;26:1."""
import json
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import thyroid as T  # noqa: E402
from sinoptik import thyroid_cytology as C  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402

DOC = SimpleNamespace(username="nm", can=lambda a: a in (T.PERM_EDIT, T.PERM_SIGN))

# feature sets that give one category in both systems (checked in test_feature_sets_give_their_category)
EU2 = {"composition": "spongiform_entire", "echogenicity": "isoechoic", "shape": "oval", "margin": "smooth",
       "foci": ["none"]}
EU3 = {"composition": "mixed_solid", "echogenicity": "isoechoic", "shape": "oval", "margin": "smooth", "foci": ["none"]}
EU4 = {"composition": "solid", "echogenicity": "mild_hypo", "shape": "oval", "margin": "smooth", "foci": ["none"]}
EU5 = {"composition": "solid", "echogenicity": "marked_hypo", "shape": "oval", "margin": "smooth", "foci": ["none"]}
TR3 = {"composition": "solid", "echogenicity": "isoechoic", "shape": "oval", "margin": "smooth", "foci": ["none"]}
TR4 = EU4                                       # 2 + 2 = 4 points
TR5 = {"composition": "solid", "echogenicity": "mild_hypo", "shape": "oval", "margin": "irregular", "foci": ["punctate"]}


def _f(n: int, base: dict, size: float, **extra) -> dict:
    f = T.new_nodule(n)
    f["values"] = {"lobe": ["right"], "third": ["middle"], **base, "size_mm": [str(size)] * 3, **extra}
    return f


def _exam(*nodules, systems="both", age="52", nodes=(), status="draft", rules=None, **answers) -> dict:
    r = T.blank("104242", "2026-12-11", "nm", systems)
    r["answers"] = {"age_years": age, "indication": "palpable", "cmp": "none", **answers}
    r["nodules"] = list(nodules)
    r["nodes"] = []
    for i, v in enumerate(nodes, 1):
        x = T.new_node(i)
        x["values"] = dict(v)
        r["nodes"].append(x)
    r["status"] = status
    if rules is not None:                       # what NmStore._row gives for a report signed under older rules
        r["rules"] = rules
        for x in r["nodules"] + r["nodes"]:
            x["values"]["_rules"] = rules
    return r


def _kinds(recs) -> list[str]:
    return [k for k, _t in recs]


def _one(base, size, system, **extra):
    ev = T.evaluate(_exam(_f(1, base, size, **extra)))
    return ev[1]["rec_eu" if system == "eu" else "rec_acr"]


SUSPICIOUS_NODE = {"level": "III", "side": "right", "node_features": ["micro"]}


def test_feature_sets_give_their_category():
    for base, eu, acr in ((EU2, 2, None), (EU3, 3, None), (EU4, 4, 4), (EU5, 5, None), (TR3, None, 3), (TR5, None, 5)):
        ev = T.evaluate(_exam(_f(1, base, 12)))[1]
        if eu:
            assert ev["eu"] == eu, base
        if acr:
            assert ev["acr"] == acr, base


# ------------------------------------------------------------------ EU-TIRADS 2017 / ETA 2023 size limits (">")
# E1-E8: EU17 Table / ETA23 Table 1 and Fig. 2A: FNA EU-3 >20 mm, EU-4 >15 mm, EU-5 >10 mm; EU-2 none
EU_ROWS = [
    ("E1", EU2, 30, ["none", "follow"]),             # EU-2: no FNA; >10 mm follow-up 3-5 years (ETA23 Table 1)
    ("E2", EU2, 10, ["none", "none"]),
    ("E3", EU3, 19, ["follow"]), ("E3", EU3, 20, ["follow"]), ("E3", EU3, 21, ["fna"]),
    ("E4", EU3, 10, ["none"]), ("E4", EU3, 11, ["follow"]),
    ("E5", EU4, 14, ["follow"]), ("E5", EU4, 15, ["follow"]), ("E5", EU4, 16, ["fna"]),
    ("E6", EU5, 9, ["follow"]), ("E6", EU5, 10, ["follow"]), ("E6", EU5, 11, ["fna"]),
]


@pytest.mark.parametrize("row, base, size, kinds", EU_ROWS)
def test_eu_size_limits(row, base, size, kinds):
    assert _kinds(_one(base, size, "eu")) == kinds, row


def test_e7_eu5_small_with_suspicious_node_is_consider_fna_and_the_node_line_names_it():
    r = _exam(_f(1, EU5, 8), nodes=[SUSPICIOUS_NODE])
    ev = T.evaluate(r)
    assert any("Punkciju razmotriti" in t for _k, t in ev[1]["rec_eu"])
    assert "čvor 1, EU-TIRADS 5" in ev["node_rec"][0]


# ------------------------------------------------------------------ ACR TI-RADS 2017 size limits ("≥")
ACR_ROWS = [
    ("A1", TR3, 14, ["none"]), ("A1", TR3, 15, ["follow"]), ("A1", TR3, 24, ["follow"]), ("A1", TR3, 25, ["fna"]),
    ("A2", TR4, 9, ["none"]), ("A2", TR4, 10, ["follow"]), ("A2", TR4, 14, ["follow"]), ("A2", TR4, 15, ["fna"]),
    ("A3", TR5, 4, ["none"]), ("A3", TR5, 5, ["follow", "note"]), ("A3", TR5, 9, ["follow", "note"]),
    ("A3", TR5, 10, ["fna"]),
]


@pytest.mark.parametrize("row, base, size, kinds", ACR_ROWS)
def test_acr_size_limits(row, base, size, kinds):
    assert _kinds(_one(base, size, "acr")) == kinds, row


def test_a4_acr_level_raised_gives_one_year_line_instead_of_none():
    recs = _one(TR4, 8, "acr", prev_acr=3)
    assert _kinds(recs) == ["follow"] and "TR3 → TR4" in recs[0][1]


def test_a5_acr_at_most_two_fna_and_four_follow_ups_by_points():
    big = [_f(i, TR5 if i == 3 else TR4, 30 - i) for i in range(1, 4)]
    ev = T.evaluate(_exam(*big))
    assert [_kinds(ev[n]["rec_acr"]) for n in (1, 2, 3)] == [["fna"], ["note"], ["fna"]]    # TR5 first, then larger
    small = [_f(i, TR4, 14 - i * 0.5) for i in range(1, 6)]
    ev = T.evaluate(_exam(*small))
    assert [_kinds(ev[n]["rec_acr"])[0] for n in range(1, 6)] == ["follow"] * 4 + ["note"]


# ------------------------------------------------------------------ growth (ACR17, ETA23): 20 % + 2 mm in two, or 50 %
def test_g1_growth_exactly_at_the_limits_counts():
    assert T.growth(["11", "11", "5"], ["13.2", "13.2", "5"], True, True) is True       # +20 % and +2,2 mm
    assert T.growth(["10", "10", "10"], ["10", "10", "15"], True, True) is True         # volume +50 %
    assert T.growth(["10", "10", "10"], ["10", "10", "14.9"], True, True) is False
    assert T.growth(["10", "10", "5"], ["11.9", "11.9", "5"], True, True) is False      # under 2 mm
    # rules 5 and before: as signed (the decimals of the computer decided the exact limit)
    assert T.growth(["11", "11", "5"], ["13.2", "13.2", "5"]) is False


def test_g2_eu4_growth_in_a_new_exam_gives_consider_fna_and_keeps_follow_up():
    recs = _one(EU4, 12, "eu", prev_size_mm=["9", "9", "9"])
    assert _kinds(recs) == ["follow", "fna"] and recs[-1][1] == T.GROWTH_CONSIDER


def test_g3_eu5_small_proven_growth_gives_fna():
    recs = _one(EU5, 9, "eu", prev_size_mm=["6", "6", "6"])
    assert recs == [("fna", T.GROWTH_FNA)]


# ------------------------------------------------------------------ hot nodules (ETA23, ATA15 Rec 2)
def test_h1_hot_nodule_no_fna_unless_highly_suspicious():
    assert _one(EU4, 30, "eu", scintigraphy="hot") == [("none", "Scintigrafski topao čvor: punkcija se ne radi.")]
    assert _one(EU5, 30, "eu", scintigraphy="hot") == [("fna", T.HOT_SUSPICIOUS)]


def test_t1_lymph_node_line_never_names_a_hot_nodule_that_is_not_highly_suspicious():
    """Finding T1: a suspicious lymph node with a hot 30 mm EU-4 nodule and a cold 12 mm EU-4 nodule named the HOT
    nodule as the one to puncture, while that nodule's own line said "punkcija se ne radi" and the cold nodule kept
    "Kontrolni ultrazvuk za godinu dana"."""
    r = _exam(_f(1, EU4, 30, scintigraphy="hot"), _f(2, EU4, 12), nodes=[SUSPICIOUS_NODE])
    ev = T.evaluate(r)
    assert "čvor 2, EU-TIRADS 4" in ev["node_rec"][0]
    assert ev[1]["rec_eu"] == [("none", "Scintigrafski topao čvor: punkcija se ne radi.")]
    assert ev[2]["rec_eu"] == [("fna", T.NODE_TARGET_EU)]
    # only hot, not suspicious nodules: the lymph node alone
    ev = T.evaluate(_exam(_f(1, EU4, 30, scintigraphy="hot"), nodes=[SUSPICIOUS_NODE]))
    assert ev["node_rec"] == [f"Suspektan limfni čvor: punkcija limfnog čvora {T.NODE_FNA}."]
    # a hot nodule that IS highly suspicious may still be named
    ev = T.evaluate(_exam(_f(1, EU5, 30, scintigraphy="hot"), _f(2, EU4, 12), nodes=[SUSPICIOUS_NODE]))
    assert "čvor 1, EU-TIRADS 5" in ev["node_rec"][0]
    # signed under rules 5: as signed
    old = _exam(_f(1, EU4, 30, scintigraphy="hot"), _f(2, EU4, 12), nodes=[SUSPICIOUS_NODE], status="final", rules=5)
    assert "čvor 1, EU-TIRADS 4" in T.evaluate(old)["node_rec"][0]


def test_q2_hot_nodule_acr_line_says_no_fna_unless_highly_suspicious():
    """Bojan 12 Dec 2026, card Q2: "Yes, no FNA unless highly suspicious" (ATA 2015 Rec 2; ETA 2023)."""
    assert _one(TR4, 30, "acr", scintigraphy="hot") == [("none", T.HOT_NONE)]
    assert _one(EU5, 30, "acr", scintigraphy="hot") == [("fna", T.HOT_SUSPICIOUS)]
    assert _one(TR4, 30, "acr", scintigraphy="hot", ete="obvious")[-1] == ("fna", T.HOT_SUSPICIOUS)
    assert _one(TR4, 30, "acr", scintigraphy="cold") == [("fna", "Indikovana punkcija (FNA): čvor ≥ 15 mm.")]
    # a hot nodule takes none of ACR's two FNA places
    tr5_eu4 = dict(TR4, foci=["rim", "macro"])           # 7 points (TR5) without an EU-TIRADS high-risk feature
    ev = T.evaluate(_exam(_f(1, tr5_eu4, 30, scintigraphy="hot"), _f(2, TR5, 20), _f(3, TR5, 18)))
    assert ev[1]["rec_acr"] == [("none", T.HOT_NONE)]
    assert _kinds(ev[2]["rec_acr"]) == ["fna"] and _kinds(ev[3]["rec_acr"]) == ["fna"]
    # signed under rules 7 (v0.147.0): as signed
    old = T.evaluate(_exam(_f(1, TR4, 30, scintigraphy="hot"), status="final", rules=7))[1]
    assert _kinds(old["rec_acr"]) == ["fna"]


# ------------------------------------------------------------------ earlier cytology (ETA23 Table 1, Fig. 2B; ACR FAQ)
def test_t2_a_nodule_with_earlier_cytology_takes_no_acr_fna_place():
    """Finding T2: three TR5 nodules ≥ 10 mm, the first with Betezda VI and growth (surgery line): the third still got
    "ACR recommends FNA of at most two nodules" although only two nodules were left to puncture."""
    r = _exam(_f(1, TR5, 20, prior_bethesda="vi", prev_size_mm=["15", "8", "6"]), _f(2, TR5, 18), _f(3, TR5, 16))
    ev = T.evaluate(r)
    assert _kinds(ev[1]["rec_acr"]) == ["surgery"]
    assert _kinds(ev[2]["rec_acr"]) == ["fna"] and _kinds(ev[3]["rec_acr"]) == ["fna"]
    old = _exam(_f(1, TR5, 20, prior_bethesda="vi", prev_size_mm=["15", "8", "6"]), _f(2, TR5, 18), _f(3, TR5, 16),
                status="final", rules=5)
    assert _kinds(T.evaluate(old)[3]["rec_acr"]) == ["note"]


PRIOR_ROWS = [
    # (row, base, size, prior, kind, text start after "Ranija citologija: ")
    ("C1", EU3, 25, "ii", "follow", C.BENIGN_EU34),                 # ETA23 Table 1: re-evaluate in 3-5 years
    ("C1", EU4, 18, "ii", "follow", C.BENIGN_EU34),
    ("C2", EU5, 15, "ii", "fna", "EU-TIRADS 5 i benigna citologija"),  # EU17: repeat FNA within 3 months
    ("C3", EU2, 25, "ii", "none", T.PRIOR_BENIGN),
    ("C4", EU4, 18, "i", "fna", "Betezda I"),
    ("C5", EU4, 18, "iii", "fna", "Betezda III"),
    ("C6", EU4, 18, "iv", "surgery", "Betezda IV"),                 # offer surgery
    ("C7", EU5, 15, "vi", "surgery", "Betezda VI: preporučuje se operacija"),
    ("C7", EU5, 8, "v", "surgery", "Betezda V: preporučuje se operacija"),
]


@pytest.mark.parametrize("row, base, size, prior, kind, text", PRIOR_ROWS)
def test_t3_earlier_betezda_decides_the_line_in_both_systems(row, base, size, prior, kind, text):
    """Finding T3: an earlier Betezda result entered by hand was ignored by the size lines (Betezda VI, EU-5 15 mm:
    "Indikovana punkcija"; Betezda II, EU-3 25 mm: "Indikovana punkcija")."""
    ev = T.evaluate(_exam(_f(1, base, size, prior_bethesda=prior)))[1]
    for key in ("rec_eu", "rec_acr"):
        recs = [x for x in ev[key] if x[0] != "note"]
        assert len(recs) == 1 and recs[0][0] == kind, (row, key, ev[key])
        assert recs[0][1].startswith(T.PRIOR + text), (row, recs)


def test_t3_benign_and_grown_repeat_fna_and_old_reports_unchanged():
    ev = T.evaluate(_exam(_f(1, EU4, 18, prior_bethesda="ii", prev_size_mm=["12", "8", "6"])))[1]
    assert ev["rec_eu"] == [("fna", T.PRIOR + T.PRIOR_BENIGN_GROWTH)]
    assert not any("nije punktiran" in t for _k, t in ev["rec_eu"] + ev["rec_acr"])
    old = T.evaluate(_exam(_f(1, EU5, 15, prior_bethesda="vi"), status="final", rules=5))[1]
    assert _kinds(old["rec_eu"]) == ["fna"] and "Indikovana punkcija" in old["rec_eu"][0][1]


def test_t3_pregnancy_and_other_nodules_do_not_leak():
    r = _exam(_f(1, EU4, 18, prior_bethesda="iv"), _f(2, EU4, 18), _f(3, EU4, 18, prior_bethesda="i"),
              pregnancy=["pregnant"], trimester="2")
    ev = T.evaluate(r)
    assert "molekularno" not in ev[1]["rec_eu"][0][1] and C.PREG_MOLECULAR in ev[1]["rec_eu"][0][1]
    assert ev[2]["rec_eu"] == [("fna", f"Indikovana punkcija (FNA): čvor je veći od 15 mm. {T.PREG_FNA}")]
    assert ev[3]["rec_eu"][0][1].endswith(T.PREG_FNA) and "Betezda I" in ev[3]["rec_eu"][0][1]
    # the prior result is a field of nodule 1 and 3 only
    assert "Ranija" not in ev[2]["rec_acr"][0][1]


def test_t3_child_gets_no_adult_line():
    ev = T.evaluate(_exam(_f(1, EU5, 15, prior_bethesda="vi"), age="16"))
    assert ev["child"] and ev[1]["rec_eu"] == [] and ev[1]["rec_acr"] == []


# ------------------------------------------------------------------ PET (ACR FAQ-111; ATA15 Rec 5A) – size > 10 mm
@pytest.mark.parametrize("size, pet", [(9, False), (10, True), (11, True)])
def test_p1_pet_line_from_10_mm_only_on_the_ticked_nodule(size, pet):
    """v0.146.0: only the nodule ticked „Nakupljanje FDG na PET-CT”. Bojan 12 Dec 2026, card Q3: "Yes, from 10 mm
    (ATA)" – ATA15 Rec 5A "≥1 cm" (ACR FAQ-111 says ">1cm")."""
    ev = T.evaluate(_exam(_f(1, TR3, size, pet=["yes"]), _f(2, TR3, size), indication="pet"))
    assert any(t == T.PET_LINE_10 for _k, t in ev[1]["rec_acr"]) is pet
    assert not any("PET" in t for _k, t in ev[2]["rec_acr"])
    old = T.evaluate(_exam(_f(1, TR3, size, pet=["yes"]), indication="pet", status="final", rules=7))[1]
    assert any(t == T.PET_LINE for _k, t in old["rec_acr"]) is (size > 10)


def test_q4_suspicious_node_pointer_only_on_the_eu_side():
    """Bojan 12 Dec 2026, card Q4: ACR17 p.7 "FNA of suspicious nodes, in addition to up to two nodules that warrant
    biopsy on the basis of the ACR TI-RADS" – the ACR side keeps its own size line."""
    ev = T.evaluate(_exam(_f(1, EU4, 12), nodes=[SUSPICIOUS_NODE]))
    assert ev[1]["rec_eu"] == [("fna", T.NODE_TARGET_EU)]
    assert ev[1]["rec_acr"] == [("follow", T.ACR_FOLLOW[4][1])]
    old = T.evaluate(_exam(_f(1, EU4, 12), nodes=[SUSPICIOUS_NODE], status="final", rules=7))
    assert old[1]["rec_acr"] == [("fna", T.NODE_TARGET_ACR)]


# ------------------------------------------------------------------ missing fields and children
def test_m1_missing_size_asks_for_it_in_both_systems():
    f = _f(1, EU4, 10)
    f["values"]["size_mm"] = ["", "", ""]
    ev = T.evaluate(_exam(f))[1]
    assert _kinds(ev["rec_eu"]) == ["note"] and _kinds(ev["rec_acr"]) == ["note"]


@pytest.mark.parametrize("age, child", [("17", True), ("18", False), ("", False)])
def test_m2_child_under_18_gets_no_adult_size_lines(age, child):
    ev = T.evaluate(_exam(_f(1, EU4, 20), age=age))
    assert ev["child"] is child and (ev[1]["rec_eu"] == []) is child


# ------------------------------------------------------------------ saved and signed through the store
@pytest.fixture
def store(tmp_path):
    d = CaseDB(tmp_path / "nm.db", {})
    yield T.NmStore(d.conn)
    d.conn.close()


def test_s1_report_signed_under_rules_6_keeps_its_calculation(store):
    r = _exam(_f(1, EU5, 15, prior_bethesda="vi"))
    r["nodes_clear"] = True
    for f in r["nodules"]:
        f["rec"] = T.default_rec(r, f["n"]) or ["Kontrola."]
    signed = store.finalize(r, DOC)
    data = json.loads(store.conn.execute("SELECT data FROM nm_reports WHERE id=?", (signed["id"],)).fetchone()[0])
    assert data["rules"] == T.RULES >= 7
    data["rules"] = 6
    with store.conn:
        store.conn.execute("UPDATE nm_reports SET data=? WHERE id=?", (json.dumps(data), signed["id"]))
    old = store.get(signed["id"])
    assert old["nodules"][0]["values"]["_rules"] == 6
    assert "Indikovana punkcija" in T.evaluate(old)[1]["rec_eu"][0][1]
    r = _exam(_f(1, EU5, 15, prior_bethesda="vi"))
    r["nodes_clear"] = True
    r["nodules"][0]["rec"] = ["Kontrola."]
    new = store.get(store.finalize(r, DOC)["id"])
    assert T.evaluate(new)[1]["rec_eu"][0][0] == "surgery"


def test_new_lines_carry_no_percentage_or_code():
    for line in (T.HOT_NONE, T.PET_LINE_10, T.PRIOR_BENIGN, T.PRIOR_BENIGN_GROWTH):
        assert "%" not in line and "MKB" not in line
