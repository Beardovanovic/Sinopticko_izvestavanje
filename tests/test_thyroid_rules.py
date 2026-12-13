"""v0.123.0 – every ACR TI-RADS and EU-TIRADS rule of the sources (Bojan, 7 Dec 2026: "Yes, implement all from acr and
EU tirads"; review /mnt/project-files/nuklearna-medicina/tirads-pregled-pravila.md, coordinator's decisions P1-P13):
extrathyroidal extension as its own field, the previous categories, measurability, Betezda advice at Nuklearna
medicina, the neck examined, the thyroglossal duct, EU-TIRADS 4 modifiers, spongiform foci, round nodes with a hilum.
A report signed before keeps its calculation and its text."""
import json
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import thyroid as T  # noqa: E402
from sinoptik import thyroid_cytology as C  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402

DOC = SimpleNamespace(username="nm", can=lambda a: a in (T.PERM_EDIT, T.PERM_SIGN))


@pytest.fixture
def store(tmp_path):
    d = CaseDB(tmp_path / "nm.db", {})
    yield T.NmStore(d.conn)
    d.conn.close()


def _nod(**values) -> dict:
    v = {"composition": "solid", "echogenicity": "isoechoic", "shape": "oval", "margin": "smooth", "foci": ["none"]}
    v.update(values)
    return v


def _report(nodules, nodes=(), age="52", systems="eu", **extra) -> dict:
    r = T.blank("104242", "2026-12-07", "nm", systems)
    r["answers"] = {"age_years": age, "indication": "palpable", "cmp": "none"}
    r["nodules"] = []
    for i, v in enumerate(nodules, 1):
        f = T.new_nodule(i)
        f["values"] = {"lobe": "right", "third": "lower", "size_mm": ["18", "12", "10"], **v}
        r["nodules"].append(f)
    for f in r["nodules"]:
        f["rec"] = T.default_rec(r, f["n"]) or ["Kontrola."]
    r["nodes"] = []
    for i, v in enumerate(nodes, 1):
        x = T.new_node(i)
        x["values"] = dict(v)
        r["nodes"].append(x)
    r.update(extra)
    return r


# ---------------------------------------------------------------- P1: extrathyroidal extension
def test_ete_is_its_own_field_and_keeps_the_eu_margin_feature():
    v = _nod(margin="irregular", ete="obvious")
    total, parts, _g = T.acr_points(v)
    assert parts["margin"] == 3 and total == 2 + 1 + 0 + 3 + 0                 # ACR picks one margin: ETE (3)
    # v0.125.0 (RD1): a suspected ETE keeps the margin's own ACR points; signed under rules 2 it scored 3
    assert T.acr_points(dict(v, ete="suspected"))[1]["margin"] == 2
    assert T.acr_points(dict(v, ete="suspected", _rules=2))[1]["margin"] == 3
    assert T.eu_category(v) == (5, ["nepravilna ivica"])                      # the EU high-risk margin stays
    recs = T.recommend_eu(dict(v, size_mm=["8", "5", "5"]), 5)
    assert recs[-1][0] == T.FNA and "ekstratireoidno" in recs[-1][1]
    small = T.recommend_eu(_nod(ete="obvious", size_mm=["8", "5", "5"]), 3)
    assert small[-1] == (T.FNA, "Sumnja na ekstratireoidno širenje: punkcija bez obzira na kategoriju.")
    assert T.acr_points(_nod(ete="no"))[1]["margin"] == 0
    assert T.acr_points(_nod(margin=None, ete="obvious"))[0] is None             # the margin is still asked
    assert "ete" not in [o.id for o in T.MARGIN.options if not o.legacy]


def test_an_old_margin_ete_reads_as_before():
    v = _nod(margin="ete")
    assert T.acr_points(v)[1]["margin"] == 3 and T.ete_of(v)
    assert T.label_of(T.MARGIN, "ete") == "Ekstratireoidno širenje"
    recs = T.recommend_eu(dict(v, size_mm=["8", "5", "5"]), 3)
    assert recs[-1][0] == T.FNA
    assert T.eu_category(v)[0] == 3                                           # ETE is not an EU high-risk feature


# ---------------------------------------------------------------- P2: previous categories
def test_a_raised_acr_level_brings_the_next_ultrasound_in_one_year():
    v = _nod(echogenicity="mild_hypo", size_mm=["12", "8", "8"], prev_acr="3")      # TR4, 12 mm: follow-up
    recs = T.recommend_acr(v, 4)
    assert recs[-1] == (T.FOLLOW, "Nivo ACR TI-RADS je viši nego na prethodnom pregledu (TR3 → TR4): sledeći "
                                  "ultrazvuk za godinu dana.")
    small = T.recommend_acr(_nod(size_mm=["8", "6", "6"], prev_acr="2"), 3)         # TR3 8 mm: nothing, now 1 year
    assert [k for k, _t in small] == [T.FOLLOW] and "TR2 → TR3" in small[0][1]
    assert not any("viši nego na prethodnom" in t for _k, t in T.recommend_acr(dict(v, prev_acr="4"), 4))
    big = T.recommend_acr(dict(v, size_mm=["20", "8", "8"]), 4)                     # FNA: no follow-up line
    assert [k for k, _t in big] == [T.FNA]
    assert not any("viši" in t for _k, t in T.recommend_acr(dict(v, prev_acr="x"), 4))


def test_the_previous_categories_are_printed_for_the_printed_system():
    r = _report([_nod(prev_size_mm=["10", "8", "8"], prev_date="01.12.2025.", prev_eu="3", prev_acr="3")])
    text = T.report_text(r)
    assert "Prethodno 10 × 8 × 8 mm (01.12.2025.), zapremina 0,34 ml (335 mm³), EU-TIRADS 3," in text and "TR3" not in text
    both = T.report_text(dict(r, systems="both"))
    assert "(335 mm³), EU-TIRADS 3, TR3" in both
    only = _report([_nod(prev_eu="4")])
    assert "Prethodno EU-TIRADS 4." in T.report_text(only)


# ---------------------------------------------------------------- P3: measured reproducibly
def test_tr5_microcarcinoma_note_says_whether_it_can_be_measured():
    v = _nod(echogenicity="marked_hypo", shape="taller", size_mm=["8", "9", "7"], measurable="yes", trachea="yes")
    note = T.recommend_acr(v, 5)[-1][1]
    assert "mikrokarcinom" in note and note.endswith("Čvor naleže na traheju ili traheoezofagealni žleb. Čvor se "
                                                      "može ponovljivo meriti na kontrolama.")
    assert T.recommend_acr(dict(v, measurable="no"), 5)[-1][1].endswith("Čvor se ne može ponovljivo meriti na "
                                                                         "kontrolama.")


# ---------------------------------------------------------------- P4: Betezda advice at Nuklearna medicina
@pytest.mark.parametrize("cat, roman, eu, text", [
    ("i", "I", 4, "Betezda I (nedijagnostički uzorak): ponoviti punkciju, osim kod solitarne ciste (ETA 2023)."),
    ("ii", "II", 5, "EU-TIRADS 5 i benigna citologija (Betezda II): ponoviti punkciju u roku od 3 meseca "
                    "(EU-TIRADS 2017; ETA 2023)."),
    ("ii", "II", 4, C.BENIGN_EU34),                                            # v0.126.0 (D5)
    ("ii", "II", 2, ""),
    ("iii", "III", 3, "Betezda III: ponoviti punkciju (ETA 2023)."),
    ("iv", "IV", 3, "Betezda IV: bez obzira na kategoriju EU-TIRADS ponuditi operaciju; molekularno testiranje ako je "
                    "dostupno (ETA 2023)."),
    ("v", "V", 5, "Betezda V: preporučuje se operacija (ETA 2023). " + C.META_NOTE),        # + Betezda 2023 Table
    ("vi", "VI", 5, "Betezda VI: preporučuje se operacija (ETA 2023). " + C.META_NOTE),      # 1.2 footnote i
])
def test_betezda_advice_on_screen(cat, roman, eu, text):
    r = _report([_nod()])
    f = dict(r["nodules"][0], final_eu=eu)
    res = {"category": cat, "roman": roman, "label": "x"}
    assert C.management_note(r, f, res) == text
    child = dict(r, answers=dict(r["answers"], age_years="12"))
    assert C.management_note(child, f, res) == ""                               # children: paediatric lines
    assert C.management_note(r, f, None) == ""
    assert "%" not in text and "MKB" not in text


# ---------------------------------------------------------------- P5: lymph nodes of the neck
def test_an_eu_4_or_5_nodule_needs_the_neck_examined():
    r = _report([_nod(echogenicity="mild_hypo")])                              # EU-TIRADS 4, no lymph node
    keys = [k for k, _t in T.missing(r)]
    assert "nodes" in keys
    assert "nodes" not in [k for k, _t in T.missing(dict(r, nodes_clear=True))]
    with_node = _report([_nod(echogenicity="mild_hypo")], nodes=[{"level": "III", "node_features": ["hilum"]}])
    assert "nodes" not in [k for k, _t in T.missing(with_node)]
    assert "nodes" not in [k for k, _t in T.missing(_report([_nod()]))]            # EU-TIRADS 3
    child = _report([_nod(echogenicity="mild_hypo")], age="12")
    assert "nodes" not in [k for k, _t in T.missing(child)]
    text = T.report_text(dict(r, nodes_clear=True))
    assert "Limfni čvorovi vrata: nivoi II–VI obostrano bez suspektnih limfnih čvorova." in text
    assert "nivoi II–VI obostrano" not in T.report_text(dict(with_node, nodes_clear=True))   # a node card wins
    assert T.blank()["nodes_clear"] is False


def test_nodes_clear_is_stored(store):
    r = _report([_nod(echogenicity="mild_hypo")], nodes_clear=True)
    saved = store.save(r, DOC)
    assert store.get(saved["id"])["nodes_clear"] is True


# ---------------------------------------------------------------- P6, P12, P13: thyroglossal duct and hints
def test_thyroglossal_duct_and_hints():
    r = _report([_nod()])
    r["answers"]["thyroglossal"] = "normal"
    assert "tireoglosalni kanal: bez promena" in T.report_text(r).lower()
    by = {f.key: f for f in T.NODULE_OTHER}
    assert "30 mm" in by["elasticity"].hint
    assert "submandibularnu" in T.ECHOGENICITY.hint and "režnjevita ivica (ACR)" in T.MARGIN.hint


# ---------------------------------------------------------------- P7: EU-TIRADS 4 modifiers
def test_eu4_modifiers_are_listed_and_change_nothing():
    v = _nod(echogenicity="mild_hypo", composition="mixed_solid", halo="thick", vascularity="type2",
             elasticity="hard", foci=["comet"])
    lower, higher = T.eu4_modifiers(v)
    assert lower == ["delimično cističan sastav", "artefakti repa komete", "periferna vaskularizacija (tip II)"]
    assert higher == ["debeo halo", "tvrdo na elastografiji"]
    assert T.eu4_note(v) == ("Uz EU-TIRADS 4 (kategorija se ne menja; EU-TIRADS 2017): manji rizik – delimično "
                             "cističan sastav, artefakti repa komete, periferna vaskularizacija (tip II); veći rizik – "
                             "debeo halo, tvrdo na elastografiji.")
    assert T.eu_category(v)[0] == 4 and T.eu4_note(_nod()) == ""
    assert "Uz EU-TIRADS 4" not in T.report_text(_report([v], nodes_clear=True))   # never printed


# ---------------------------------------------------------------- P9, P10
def test_punctate_foci_in_a_mostly_spongiform_nodule_are_not_microcalcifications():
    v = _nod(composition="spongiform_mostly", foci=["punctate"])
    assert "mikrokalcifikacije" not in T.high_risk(v) and T.eu_category(v)[0] == 3
    assert "mikrokalcifikacije" in T.high_risk(_nod(composition="mixed_solid", foci=["punctate"]))


def test_a_round_lymph_node_with_a_hilum_is_left_to_the_doctor():
    assert T.node_class({"node_features": ["hilum", "round"]}) == (None, ["očuvan hilus, ali okrugao oblik: procenite"])
    assert T.node_class({"size_mm": ["8", "6", "5"], "node_features": ["hilum"]})[0] is None        # L/S < 2
    assert T.node_class({"size_mm": ["12", "5", "4"], "node_features": ["hilum"]})[0] == "normal"


# ---------------------------------------------------------------- signed reports never change
OLD = [
    _nod(composition="spongiform_mostly", foci=["punctate"], size_mm=["14", "10", "9"]),      # old: EU 5
    _nod(composition="undetermined", echogenicity="undetermined", foci=["macro"], size_mm=["9", "8", "8"]),
    _nod(margin="ete", size_mm=["12", "8", "8"]),
]
OLD_NODES = [{"level": "III", "side": "right", "node_features": ["hilum", "round"]}]


def _signed_before(store) -> dict:
    """A report signed with the rules before v0.123.0: its stored data has no "rules"."""
    r = _report(OLD, nodes=OLD_NODES)
    r["nodules"][1]["final_eu"] = 3                     # the doctor had to pick it (no calculated category then)
    for x in r["nodules"] + r["nodes"]:                 # signed with the old calculation …
        x["values"]["_rules"] = 1
    signed = store.finalize(r, DOC)
    data = json.loads(store.conn.execute("SELECT data FROM nm_reports WHERE id=?", (signed["id"],)).fetchone()[0])
    assert data.pop("rules") == T.RULES                 # … and stored as before v0.123.0
    for x in data["nodules"] + data["nodes"]:
        x["values"].pop("_rules")
    with store.conn:
        store.conn.execute("UPDATE nm_reports SET data=? WHERE id=?", (json.dumps(data), signed["id"]))
    return store.get(signed["id"])


def test_a_report_signed_before_keeps_its_calculation_and_text(store):
    old = _signed_before(store)
    text_before = old["report_text"]
    ev = T.evaluate(old)
    assert ev[1]["eu_calc"] == 5 and "mikrokalcifikacije" in ev[1]["eu_why"]       # as when it was signed
    assert ev[2]["eu_calc"] is None and ev[2]["eu"] == 3
    assert ev[3]["acr_parts"]["margin"] == 3
    assert T.node_final(old["nodes"][0]) == "normal"
    assert T.report_html(old).count(text_before.splitlines()[0]) == 1 and old["report_text"] == text_before
    assert "Limfni čvor 1" in text_before and "Normalan" in text_before
    # the same answers in a new report use the v0.123.0 rules
    new = _report(OLD, nodes=OLD_NODES)
    ev2 = T.evaluate(new)
    assert ev2[1]["eu_calc"] == 3 and ev2[2]["eu_calc"] == 3 and T.node_final(new["nodes"][0]) is None
    # a report signed with the new rules is read with them
    new["nodes"][0]["values"]["node_class"] = "normal"
    signed = store.finalize(new, DOC)
    assert "_rules" not in json.dumps(store.get(signed["id"])["nodules"]) and T.evaluate(signed)[1]["eu_calc"] == 3


def test_old_answers_without_the_new_fields_score_as_before():
    """Answers saved before v0.123.0 (no ete, measurable, prev_eu, prev_acr, thyroglossal, nodes_clear) give the
    same points, categories and recommendations, except for the three rule changes above."""
    cases = [
        (_nod(), 3, 3),
        (_nod(echogenicity="marked_hypo", shape="taller", margin="irregular", foci=["punctate", "rim"]), 5, 5),
        (_nod(composition="mixed_cystic", echogenicity="mild_hypo"), 4, 3),
        (_nod(composition="pure_cyst", echogenicity="anechoic"), 2, 1),
        (_nod(margin="lobulated", foci=["macro"]), 5, 4),
    ]
    for v, eu, tr in cases:
        assert T.eu_category(v)[0] == eu and T.acr_level(T.acr_points(v)[0]) == tr, v
        assert T.eu_category(dict(v, _rules=1)) == T.eu_category(v)
        assert T.acr_points(dict(v, _rules=1)) == T.acr_points(v)
