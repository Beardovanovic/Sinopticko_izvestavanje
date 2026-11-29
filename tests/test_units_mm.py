"""v0.57 (schema 16): every length in mm – templates, staging thresholds, migration of saved cases, wording."""
import json
import re
import sqlite3
from pathlib import Path

import pytest

from sinoptik import units, wording
from sinoptik.db import CaseDB
from sinoptik.engine import load_all

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def P():
    return load_all(ROOT / "protocols")


# ------------------------------------------------------------------ conversion helpers
@pytest.mark.parametrize("old,new", [
    ("pT1: tumor manji od ili jednak 2 cm u najvećoj dimenziji", "pT1: tumor manji od ili jednak 20 mm u najvećoj dimenziji"),
    ("Manje od 0,1 cm", "Manje od 1 mm"), ("Less than 0.1 cm", "Less than 1 mm"),
    ("1,0–2,0 cm", "10–20 mm"), ("3.1 to 8.0 cm", "31 to 80 mm"), ("T2 > 2 do ≤ 5 cm", "T2 > 20 do ≤ 50 mm"),
    ("Npr. 3,2 x 2,5 cm", "Npr. 32 x 25 mm"), ("(< 3 / 3–5 / > 5 cm)", "(< 30 / 30–50 / > 50 mm)"),
    ("Najveća dimenzija u centimetrima (cm)", "Najveća dimenzija u milimetrima (mm)"),
    ("Greatest dimension in Centimeters (cm)", "Greatest dimension in Millimeters (mm)"),
    ("Tačna udaljenost u cm", "Tačna udaljenost u mm"), ("1 presek po cm", "1 presek na 10 mm"),
    ("udaljen 0,05 cm", "udaljen 0,5 mm"), ("~1 cm³ tkiva", "~1 cm³ tkiva"), ("pT1a (AJCC 8)", "pT1a (AJCC 8)"),
])
def test_text_to_mm(old, new):
    assert units.text_to_mm(old) == new
    assert units.text_to_mm(new) == new          # running it again changes nothing


def test_scale_keeps_value_and_decimal_mark():
    assert [units.scale(x) for x in ("3,5", "0.25", "2", "1,0", "0,05")] == ["35", "2.5", "20", "10", "0,5"]
    assert units.number_to_mm("2,5") == "25" and units.number_to_mm(2.5) == 25.0 and units.number_to_mm(3) == 30
    assert units.number_to_mm("nije meren") == "nije meren" and units.number_to_mm(None) is None


def test_dims_to_mm():
    assert units.dims_to_mm("3 x 2") == "30 x 20"
    assert units.dims_to_mm("25 × 6 × 4 cm") == "250 × 60 × 40 mm"
    assert units.dims_to_mm("3,5 × 2,2 cm.") == "35 × 22 mm."
    assert units.dims_to_mm("30 x 20 mm") == "30 x 20 mm"                 # already written in mm: kept
    assert units.dims_to_mm("oko 3 x 2") == "oko 3 x 2 cm"               # not only numbers: kept, unit made clear
    assert units.dims_to_mm("nepravilnog oblika") == "nepravilnog oblika"


# ------------------------------------------------------------------ templates
def _nodes(p):
    for sec in p.sections:
        for it in sec.items:
            yield it, None
            for o in it.options:
                yield it, o


def test_no_centimetre_field_left(P):
    for pid, p in P.items():
        for it, o in _nodes(p):
            unit = (o.unit if o else it.unit)
            if unit == "cm":
                assert (pid, it.id) in units.KEEP_CM, f"{pid}:{it.id}{':' + o.id if o else ''} still in cm"


def test_no_centimetre_text_left(P):
    allowed = re.compile(r"cm[²³]|subcentimet")
    for pid, p in P.items():
        for it, o in _nodes(p):
            if (pid, it.id) in units.KEEP_CM:
                continue
            for s in ((o.label, o.label_en) if o else (it.label, it.label_en, it.hint)):
                s = allowed.sub("", s or "")
                assert not re.search(r"\bcm\b|centimet", s, re.I), f"{pid}:{it.id}: {s}"


def test_notes_in_mm():
    for f in (ROOT / "protocols" / "napomene").glob("*.json"):
        text = re.sub(r"cm[²³]|subcentimet", "", f.read_text(encoding="utf-8"))
        assert not re.search(r"\d\s*cm\b", text), f.name


def test_whole_body_measures_stay_cm(P):
    a = P["autopsy_adult"]
    assert a.item("body_length_in_centimeters").unit == "cm"
    assert {o.unit for o in a.item("mid_calf_circumference").options if o.input} == {"cm"}
    assert a.item("left_ventricular_free_wall_in_centimeter").unit == "mm"


def test_manifest_lists_existing_fields(P):
    man = units.load_manifest()
    assert sum(len(v["number"]) for v in man.values()) >= 270
    for pid, keys in man.items():
        p = P[pid]
        for key in keys["number"] + keys["dims"]:
            iid, _, oid = key.partition(":")
            it = p.item(iid)
            assert (it.option(oid) if oid else it) is not None, key
            assert (it.option(oid).unit if oid else it.unit or "mm") == "mm" or not oid and it.type == "text"


def test_gross_fields_in_mm(P):
    p = P["colorectal_res"]
    assert p.item("gross_length").unit == "mm" and p.item("gross_dimensions").unit == "mm"


# ------------------------------------------------------------------ staging thresholds (same clinical cut-offs)
def _sug(p, a, target):
    s = p.suggestions(a)
    return p.item(target).option(s[target][0]).code if target in s else None


def _size(p, iid, mm, prefix=None):
    it = p.item(iid)
    o = next(o for o in it.options if o.input == "number" and (prefix is None or o.id.startswith(prefix)))
    return {iid: o.id, f"{iid}:{o.id}": str(mm).replace(".", ",")}


LUNG = [(10, "pT1a"), (10.5, "pT1b"), (20, "pT1b"), (21, "pT1c"), (30, "pT1c"), (31, "pT2a"), (40, "pT2a"),
        (41, "pT2b"), (50, "pT2b"), (51, "pT3"), (70, "pT3"), (71, "pT4")]


@pytest.mark.parametrize("mm,code", LUNG)
def test_lung_pt_thresholds(P, mm, code):
    p = P["lung"]
    assert _sug(p, _size(p, "invasive_tumor_size", mm), "pt_category") == code


@pytest.mark.parametrize("mm,code", [(10, "pT1a"), (11, "pT1b"), (20, "pT1b"), (21, "pT2"), (40, "pT2"),
                                     (41, "pT3a")])
def test_thyroid_pt_thresholds(P, mm, code):
    from sinoptik import autocalc
    p = P["thyroid"]
    assert autocalc.thyroid_pt({**_size(p, "tumor_size", mm), "extrathyroidal_extension": "not_identified"}, p)[0] \
        == code


@pytest.mark.parametrize("mm,code", [(5, "pT1a"), (5.5, "pT1b"), (10, "pT1b"), (11, "pT1c"), (20, "pT1c"),
                                     (21, "pT2"), (40, "pT2"), (41, "pT3")])
def test_pancreas_pt_thresholds(P, mm, code):
    p = P["panc_exo"]
    assert _sug(p, _size(p, "tumor_size", mm, "unifocal"), "pt_category") == code


@pytest.mark.parametrize("mm,code", [(20, "pT1"), (21, "pT2"), (50, "pT2"), (51, "pT3"), (100, "pT3"),
                                     (101, "pT4")])
def test_gist_pt_thresholds(P, mm, code):
    p = P["gist"]
    assert _sug(p, _size(p, "tumor_size", mm), "pt_category") == code


@pytest.mark.parametrize("mm,mit,risk", [(20, "3", "none"), (50, "3", "very_low_risk"), (51, "3", "low_risk"),
                                         (100, "3", "low_risk"), (101, "3", "moderate_risk"),
                                         (50, "8", "moderate_risk"), (51, "8", "high_risk")])
def test_gist_risk_stomach(P, mm, mit, risk):
    from sinoptik import autocalc
    p = P["gist"]
    a = {**_size(p, "tumor_size", mm), "tumor_site": "stomach", "mitotic_rate": "specify_mitotic_rate_per_5_mm2",
         "mitotic_rate:specify_mitotic_rate_per_5_mm2": mit}
    r = autocalc.gist_risk(a, p)
    assert r[0] == risk and f"{mm} mm" in r[1]


@pytest.mark.parametrize("mm,code", [(40, "pT1a"), (41, "pT1b"), (70, "pT1b"), (71, "pT2a"), (100, "pT2a"),
                                     (101, "pT2b")])
def test_kidney_pt_thresholds(P, mm, code):
    p = P["kidney"]
    a = {"tumor_extent": ["limited_to_kidney"], **_size(p, "if_multiple_tumors_are_present_document", mm)}
    assert _sug(p, a, "pt_category") == code


def test_kidney_pt_is_only_a_suggestion(P):
    p = P["kidney"]
    a = {"tumor_extent": ["limited_to_kidney"], **_size(p, "if_multiple_tumors_are_present_document", 55)}
    chosen = next(o.id for o in p.item("pt_category").options if o.code == "pT2a")
    answers = {**a, "pt_category": chosen}
    s = p.suggestions(answers)
    assert p.item("pt_category").option(s["pt_category"][0]).code == "pT1b"     # shown beside the choice
    assert answers["pt_category"] == chosen                                     # the pathologist's pT stays


@pytest.mark.parametrize("mm,code", [(29.9, "pT1a"), (30, "pT1b")])
def test_testis_seminoma_threshold(P, mm, code):
    from sinoptik import autocalc
    p = P["testis"]
    a = {**_size(p, "tumor_size", mm), "tumor_extent": ["limited_to_testis"],
         "the_germinoma_family_of_tumors": "seminoma", "lymphatic_and_or_vascular_invasion": "not_identified"}
    assert autocalc.testis_pt(a, p)[0] == code


@pytest.mark.parametrize("mm,code", [(50, "pT1"), (51, "pT2"), (100, "pT2"), (101, "pT3"), (150, "pT3"),
                                     (151, "pT4")])
def test_phyllodes_pt_thresholds(P, mm, code):
    from sinoptik import autocalc
    p = P["breast_phyllodes"]
    assert autocalc.phyllodes_pt(_size(p, "tumor_size", mm), p)[0] == code


@pytest.mark.parametrize("mm,code", [(20, "pT1"), (21, "pT2"), (50, "pT2"), (51, "pT3")])
def test_anus_pt_thresholds(P, mm, code):
    p = P["anus"]
    assert _sug(p, _size(p, "tumor_size", mm), "pt_category") == code


@pytest.mark.parametrize("mm,lat,code", [(30, "ipsilateral", "pN1"), (31, "ipsilateral", "pN2a"),
                                         (60, "bilateral", "pN2c"), (61, "ipsilateral", "pN3a")])
def test_head_neck_pn_thresholds(P, mm, lat, code):
    from sinoptik import autocalc
    p = P["hn_larynx"]
    a = {"regional_lymph_node_status": "regional_lymph_nodes_present_t", "number_of_lymph_nodes_with_tumor":
         "exact_number", "number_of_lymph_nodes_with_tumor:exact_number": "1",
         "laterality_of_lymph_node_with_tumor": lat, "extranodal_extension": "not_identified",
         **_size(p, "specify_in_centimeters", mm, "exact_size")}
    fn = autocalc.RULES["hn_larynx"]["pn_category"]
    assert fn(a, p)[0] == code


def test_explanation_in_mm(P):
    p = P["lung"]
    why = p.suggestions(_size(p, "invasive_tumor_size", 25))["pt_category"][1]
    assert "25 mm" in why and "cm" not in why


# ------------------------------------------------------------------ schema 16 migration
def _old_db(path: Path, P):
    """A database as v0.56 left it: schema 15, answers in cm."""
    db = CaseDB(path, P)
    p = P["lung"]
    opt = next(o.id for o in p.item("invasive_tumor_size").options if o.input == "number")
    cid = db.save(None, {"case_number": "100/26"}, p, {"invasive_tumor_size": opt, f"invasive_tumor_size:{opt}": "2,5",
                                                         "gross_dimensions": "12 × 8 × 3 cm"}, "TEKST 2,5 cm", "final")
    a = P["autopsy_adult"]
    aid = db.save(None, {"case_number": "101/26"}, a, {"body_length_in_centimeters": "175",
                                                       "left_ventricular_free_wall_in_centimeter": "1,4"}, "x")
    db.conn.execute("INSERT INTO wording_docs (case_id, grp, field, protocol_id, feats, signer, signed_at, masked)"
                    " VALUES (?,?,?,?,?,?,?,?)", (cid, cid, "gross", "lung", "[]", "dr", "2026-01-01",
                                                  "Tumor ⟦DIM:cm⟧, udaljen ⟦MERA:cm⟧."))
    db.conn.execute("INSERT INTO wording_sents (doc_id, pos, skeleton, text) VALUES (1, 0, ?, ?)",
                    ("tumor ⟦dim:cm⟧", "Tumor ⟦DIM:cm⟧."))
    db.conn.execute("DELETE FROM settings WHERE key=?", (units.MIGRATION_KEY,))
    db.conn.execute("PRAGMA user_version = 15")
    db.conn.commit()
    db.conn.close()
    return cid, aid, opt


def test_migration_converts_once(tmp_path, P):
    path = tmp_path / "s.db"
    cid, aid, opt = _old_db(path, P)
    db = CaseDB(path, P)
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == 18
    row = db.conn.execute("SELECT answers, report_text FROM cases WHERE id=?", (cid,)).fetchone()
    a = json.loads(row[0])
    assert a[f"invasive_tumor_size:{opt}"] == "25" and a["gross_dimensions"] == "120 × 80 × 30 mm"
    assert row[1] == "TEKST 2,5 cm"                                  # the signed text stays as it was signed
    b = json.loads(db.conn.execute("SELECT answers FROM cases WHERE id=?", (aid,)).fetchone()[0])
    assert b == {"body_length_in_centimeters": "175", "left_ventricular_free_wall_in_centimeter": "14"}
    assert db.conn.execute("SELECT masked FROM wording_docs").fetchone()[0] == "Tumor ⟦DIM:mm⟧, udaljen ⟦MERA:mm⟧."
    assert db.conn.execute("SELECT skeleton FROM wording_sents").fetchone()[0] == "tumor ⟦dim:mm⟧"
    assert "cases=2" in db.conn.execute("SELECT value FROM settings WHERE key=?", (units.MIGRATION_KEY,)).fetchone()[0]
    # same real size in the regenerated report and in the search index (mm)
    assert P["lung"].suggestions(a)["pt_category"][0].startswith("pt1c")
    assert tuple(db.conn.execute("SELECT num, unit FROM case_values WHERE case_id=? AND item_id='invasive_tumor_size'",
                                 (cid,)).fetchone()) == (25.0, "mm")
    db.conn.close()
    # running again (another PC, a restart, a forced second call) changes nothing
    db = CaseDB(path, P)
    assert units.migrate(db.conn) == {}
    assert json.loads(db.conn.execute("SELECT answers FROM cases WHERE id=?", (cid,)).fetchone()[0])[
        f"invasive_tumor_size:{opt}"] == "25"
    db.conn.close()


def test_migration_versions_and_addenda(tmp_path, P):
    con = sqlite3.connect(":memory:")
    con.executescript("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);"
                      "CREATE TABLE cases (id INTEGER PRIMARY KEY, protocol_id TEXT, answers TEXT);"
                      "CREATE TABLE report_versions (id INTEGER PRIMARY KEY, protocol_id TEXT, answers TEXT);"
                      "CREATE TABLE addenda (id INTEGER PRIMARY KEY, protocol_id TEXT, answers TEXT);"
                      + wording.SCHEMA)
    con.execute("INSERT INTO report_versions VALUES (1, 'gist', ?)",
                (json.dumps({"tumor_size": "greatest_dimension_in_centimet",
                             "tumor_size:greatest_dimension_in_centimet": "4.2"}),))
    con.execute("INSERT INTO cases VALUES (1, 'colorectal_res', ?)", (json.dumps({"gross_length": 24}),))
    done = units.migrate(con)
    assert done["versions"] == 1 and done["cases"] == 1
    assert json.loads(con.execute("SELECT answers FROM report_versions").fetchone()[0])[
        "tumor_size:greatest_dimension_in_centimet"] == "42"
    assert json.loads(con.execute("SELECT answers FROM cases").fetchone()[0]) == {"gross_length": 240}


# ------------------------------------------------------------------ wording
def test_wording_learns_and_fills_mm(P):
    m = wording.mask("Preparat dimenzija 25 × 6 × 4 cm, dužine 24 cm, tumor udaljen 1,2 cm od margine.")
    assert "⟦DIM:mm⟧" in m and "⟦DUZ:mm⟧" in m and "⟦MERA:mm⟧" in m and ":cm⟧" not in m
    text, missing = wording.fill(m, P["colorectal_res"], {"gross_dimensions": "250 × 60 × 40", "gross_length": "240"})
    assert "250 × 60 × 40 mm" in text and "240 mm" in text and "[___ mm]" in text and missing == 1
    old = wording.fill("Dužine ⟦DUZ:cm⟧, tumor ⟦MERA:cm⟧.", P["colorectal_res"], {"gross_length": "240"})[0]
    assert old == "Dužine 240 mm, tumor [___ mm]."
