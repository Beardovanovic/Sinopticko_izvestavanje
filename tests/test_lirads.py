"""LI-RADS CT/MR jetre (plan step 4, 10 Dec 2026): the rules of the ACR CT/MRI v2018 Core in our own words, the
applicability, threshold growth, the ancillary features and tie-break, the doctor's override, AFP, the report text and
the store (version-checked saves, full-snapshot log, signed text, own reopen within 3 days)."""
import json
from datetime import datetime, timedelta

import pytest

from sinoptik import lirads as LR
from sinoptik.db import CaseDB

PW = "lozinka12345"


@pytest.fixture
def db(tmp_path):
    d = CaseDB(tmp_path / "lr.db", {})
    yield d
    d.conn.close()


def _users(db):
    u = db.users
    return {"admin": u.create("admin", "Ana Admin", "admin", PW, must_change=False),
            "rad": u.create("rad", "Ivana Ivić", "radiologist", PW, title="dr", must_change=False),
            "rad2": u.create("rad2", "Marko Marić", "radiologist", PW, title="dr", must_change=False),
            "rez": u.create("rez", "Rada Rezident", "resident", PW, must_change=False),
            "pat": u.create("pat", "Petar Patolog", "pathologist", PW, title="dr", must_change=False)}


def _exam(**answers) -> dict:
    r = LR.blank("104242", "2026-12-10", "rad")
    r["answers"] = {"age_years": "62", "risk": ["cirrhosis"], "modality": "ct",
                    "phases": ["arterial", "pvp", "delayed"], "adequacy": "adequate", **answers}
    return r


def _obs(n=1, **values) -> dict:
    o = LR.new_obs(n)
    o["values"].update({"segments": ["VII"], **values})
    return o


def _cat(report, obs) -> str | None:
    return LR.evaluate_obs(report, obs)["cat"]


def _complete() -> dict:
    r = _exam()
    r["observations"] = [_obs(1, size_mm="23", aphe="nonrim", washout="nonperipheral", capsule=True)]
    return r


# ---------------------------------------------------------------- the diagnostic table (research Part B 2.5)
@pytest.mark.parametrize("aphe, size, wash, cap, thr, cat", [
    # no nonrim APHE, < 20 mm
    (False, 15, False, False, False, "LR-3"), (False, 15, True, False, False, "LR-3"),
    (False, 15, True, True, False, "LR-4"), (False, 15, True, True, True, "LR-4"),
    # no nonrim APHE, >= 20 mm
    (False, 20, False, False, False, "LR-3"), (False, 25, True, False, False, "LR-4"),
    (False, 25, True, True, True, "LR-4"),
    # nonrim APHE, < 10 mm: never LR-5
    (True, 9.9, False, False, False, "LR-3"), (True, 9, True, False, False, "LR-4"),
    (True, 9, True, True, True, "LR-4"),
    # nonrim APHE, 10-19 mm
    (True, 10, False, False, False, "LR-3"), (True, 15, False, True, False, "LR-4"),
    (True, 15, True, False, False, "LR-5"), (True, 15, False, False, True, "LR-5"),
    (True, 19.9, True, True, False, "LR-5"), (True, 15, False, True, True, "LR-5"),
    # nonrim APHE, >= 20 mm
    (True, 20, False, False, False, "LR-4"), (True, 30, False, True, False, "LR-5"),
    (True, 30, True, True, True, "LR-5"),
])
def test_table(aphe, size, wash, cap, thr, cat):
    assert LR.table_category(aphe, size, wash, cap, thr) == cat


def test_table_from_the_form():
    r = _exam()
    assert _cat(r, _obs(size_mm="15", aphe="nonrim", washout="nonperipheral")) == "LR-5"
    assert _cat(r, _obs(size_mm="15", aphe="nonrim", capsule=True)) == "LR-4"
    assert _cat(r, _obs(size_mm="8", aphe="nonrim", washout="nonperipheral", capsule=True)) == "LR-4"
    assert _cat(r, _obs(size_mm="25")) == "LR-3"


# ---------------------------------------------------------------- step 1: special categories
def test_lr_nc_tiv_and_benign_come_first():
    r = _exam()
    big = {"size_mm": "30", "aphe": "nonrim", "washout": "nonperipheral"}
    assert _cat(r, _obs(nc=True, **big)) == "LR-NC"
    assert _cat(r, _obs(tiv="definite", tiv_vessels=["mpv"], **big)) == "LR-TIV"
    assert _cat(r, _obs(tiv="suspected", **big)) == "LR-5"           # unsure TIV never gives LR-TIV
    assert _cat(r, _obs(size_mm="12", benign="definite", benign_entity="cyst")) == "LR-1"
    assert _cat(r, _obs(benign="disappeared")) == "LR-1"
    assert _cat(r, _obs(size_mm="12", benign="probable", benign_entity="hemangioma")) == "LR-2"
    assert _cat(r, _obs(size_mm="12", benign="distinctive")) == "LR-2"


def test_lr_m_when_lr5_criteria_are_not_met():
    r = _exam()
    assert _cat(r, _obs(size_mm="25", aphe="rim")) == "LR-M"                       # rim APHE = targetoid
    assert _cat(r, _obs(size_mm="25", washout="peripheral")) == "LR-M"
    assert _cat(r, _obs(size_mm="25", targetoid=["central"])) == "LR-M"
    assert _cat(r, _obs(size_mm="25", nontargetoid=["necrosis"])) == "LR-M"
    # table LR-4 with an LR-M feature: LR-M
    assert _cat(r, _obs(size_mm="25", aphe="nonrim", nontargetoid=["infiltrative"])) == "LR-M"


def test_lr5_criteria_win_over_lr_m_features():
    """ACR CT/MRI v2018 Core p.22 (LR-M: "Not meeting LR-5 criteria"), p.28 and p.39 FAQ; coordinator 10 Dec 2026."""
    r = _exam()
    o = _obs(size_mm="25", aphe="nonrim", washout="nonperipheral", nontargetoid=["infiltrative"])
    ev = LR.evaluate_obs(r, o)
    assert ev["cat"] == "LR-5"
    assert any("kriterijumi LR-5" in n for n in ev["notes"])
    o["values"]["unsure"] = "5-M"                     # the doctor's own doubt: the lower certainty
    assert _cat(r, o) == "LR-M"


def test_tiv_cause_and_advice():
    o = _obs(size_mm="30", tiv="definite", tiv_vessels=["mpv", "rpv"], tiv_contig="lr5")
    ev = LR.evaluate(dict(_exam(), observations=[o]))[1]
    assert ev["final"] == "LR-TIV"
    assert "glavno stablo vene porte, desna grana vene porte" in ev["advice"]
    assert "sigurno poreklom od hepatocelularnog karcinoma" in ev["advice"]
    o["values"]["tiv_contig"] = "targetoid"
    assert "nije hepatocelularni" in LR.advice(o, "LR-TIV")
    o["values"]["tiv_contig"] = "other"
    assert "verovatno poreklom" in LR.advice(o, "LR-TIV")


# ---------------------------------------------------------------- applicability
def test_no_category_without_high_risk_or_for_children():
    r = _exam(risk=[])
    o = _obs(size_mm="25", aphe="nonrim", washout="nonperipheral")
    ev = LR.evaluate_obs(r, o)
    assert ev["cat"] is None and "visokog rizika" in ev["no_cat"]
    assert LR.final_category(r, dict(o, cat_final="LR-5")) is None          # no override around it
    r = _exam(age_years="17")
    assert LR.evaluate_obs(r, o)["no_cat"] == "pacijent je mlađi od 18 godina"
    assert LR.not_applicable(_exam(age_years="18")) is None
    assert "kongenitalne" in LR.not_applicable(_exam(excluded=True))
    assert "dve faze" in LR.not_applicable(_exam(phases=["pvp", "t2"]))
    assert LR.not_applicable(_exam(phases=[])) is None                      # missing() asks for the phases
    text = LR.report_text(dict(_exam(risk=[]), observations=[o]))
    assert "LI-RADS kategorije se ne primenjuju" in text and "Kategorija:" not in text


def test_observations_without_a_category():
    r = _exam()
    for status, word in (("path_malignant", "malignitet"), ("path_benign", "nehepatocelularna"),
                         ("treated", "lečena")):
        ev = LR.evaluate_obs(r, _obs(size_mm="25", aphe="nonrim", washout="nonperipheral", status=status))
        assert ev["cat"] is None and word in ev["no_cat"]
    assert _cat(r, _obs(size_mm="25", aphe="nonrim", washout="nonperipheral", status="path_hep")) == "LR-5"


# ---------------------------------------------------------------- growth
def test_threshold_growth_from_unrounded_sizes():
    g = LR.growth("15", "10", "2026-12-10", "2026-06-10")
    assert g["threshold"] and round(g["pct"]) == 50
    # 14.96 / 9.98 = +49.9 %: rounding both to whole mm (15 / 10) would wrongly give 50 %
    assert not LR.growth("14.96", "9.98", "2026-12-10", "2026-06-10")["threshold"]
    assert LR.growth("14.96", "9.98", "2026-12-10", "2026-06-10")["subthreshold"]
    assert not LR.growth("20", "10", "2026-12-11", "2026-06-10")["threshold"]          # over 6 months
    assert LR.growth("20", "10", "2026-12-11", "2026-06-10")["subthreshold"]
    assert LR.growth("20", "10", "2026-06-10", "2026-12-10") is None                 # earlier exam later
    assert LR.growth("20", "", "2026-12-10", "2026-06-10") is None
    assert LR.growth("20", "10", "2026-12-10", "10.06.2026.")["threshold"]           # a typed date


def test_threshold_growth_counts_as_a_major_feature():
    r = _exam()
    o = _obs(size_mm="15", aphe="nonrim", prev_size_mm="9.5", prev_date="2026-08-01")
    ev = LR.evaluate_obs(r, o)
    assert ev["threshold"] and ev["cat"] == "LR-5"
    o["values"]["pseudo"] = True                       # possible pseudolesion: the calculated growth is not counted
    assert _cat(r, o) == "LR-3"
    o["values"]["threshold"] = True                    # the doctor ticks it by hand (older exam compared manually)
    assert _cat(r, o) == "LR-5"
    o2 = _obs(size_mm="15", aphe="nonrim", prev_threshold=True)       # carried from the earlier report
    assert _cat(r, o2) == "LR-5"
    o3 = _obs(size_mm="15", aphe="nonrim", prev_size_mm="12", prev_date="2026-08-01")
    assert any("Rast ispod praga" in n for n in LR.evaluate_obs(r, o3)["notes"])


# ---------------------------------------------------------------- ancillary features and tie-break
def test_ancillary_features():
    r = _exam()
    base = {"size_mm": "25"}                                                   # LR-3 by the table
    assert _cat(r, _obs(af_mal=["dwi"], **base)) == "LR-4"
    assert _cat(r, _obs(af_hcc=["mosaic"], **base)) == "LR-4"
    assert _cat(r, _obs(af_ben=["stable"], **base)) == "LR-2"
    assert _cat(r, _obs(af_mal=["dwi"], af_ben=["stable"], **base)) == "LR-3"
    assert _cat(r, _obs(af_mal=["dwi"], apply_af=False, **base)) == "LR-3"
    # never up to LR-5
    assert _cat(r, _obs(size_mm="25", aphe="nonrim", af_mal=["dwi", "t2"])) == "LR-4"
    # LR-5 down to LR-4 with a benign feature (the Core does not forbid it; coordinator point 5)
    assert _cat(r, _obs(size_mm="25", aphe="nonrim", washout="nonperipheral", af_ben=["blood_pool"])) == "LR-4"
    # LR-1 cannot go lower; LR-M and LR-TIV are not adjusted
    assert _cat(r, _obs(size_mm="12", benign="definite", benign_entity="cyst", af_ben=["t2"])) == "LR-1"
    assert _cat(r, _obs(size_mm="25", aphe="rim", af_ben=["t2"])) == "LR-M"
    assert _cat(r, _obs(size_mm="25", tiv="definite", af_ben=["t2"])) == "LR-TIV"


@pytest.mark.parametrize("values, pair, cat", [
    ({"size_mm": "12", "benign": "definite", "benign_entity": "cyst"}, "1-2", "LR-2"),
    ({"size_mm": "12", "benign": "probable", "benign_entity": "cyst"}, "2-3", "LR-3"),
    ({"size_mm": "25", "aphe": "nonrim"}, "3-4", "LR-3"),
    ({"size_mm": "25", "aphe": "nonrim", "washout": "nonperipheral"}, "4-5", "LR-4"),
    ({"size_mm": "25", "aphe": "nonrim", "washout": "nonperipheral"}, "5-M", "LR-M"),
])
def test_tie_break_takes_the_lower_certainty(values, pair, cat):
    assert _cat(_exam(), _obs(unsure=pair, **values)) == cat


def test_tie_break_pair_not_about_the_category_is_ignored():
    ev = LR.evaluate_obs(_exam(), _obs(size_mm="25", unsure="4-5"))
    assert ev["cat"] == "LR-3" and any("nije primenjeno" in n for n in ev["notes"])


# ---------------------------------------------------------------- the doctor's category, missing items
def test_override_needs_a_reason_and_is_printed():
    r = _complete()
    o = r["observations"][0]
    o["cat_final"] = "LR-4"
    assert ("o1.reason", "Opservacija 1: razlog promene LR-5 u LR-4") in LR.missing(r)
    o["reason"] = "artefakt pokreta u kasnoj fazi"
    assert not LR.missing(r)
    text = LR.report_text(r)
    assert "Kategorija: LR-4 (verovatno HCC); izračunata LR-5, razlog lekara: artefakt pokreta u kasnoj fazi." in text


def test_lr5_below_10_mm_is_refused():
    r = _exam()
    o = _obs(size_mm="8", aphe="nonrim", washout="nonperipheral", cat_final="LR-5", reason="x")
    o["cat_final"] = "LR-5"
    r["observations"] = [o]
    assert any(k == "o1.cat" and "10 mm" in t for k, t in LR.missing(r))


def test_missing_items():
    r = LR.blank("", "2026-12-10")
    keys = {k for k, _t in LR.missing(r)}
    assert {"patient_id", "age_years", "risk", "modality", "phases", "adequacy", "observations"} <= keys
    r = _exam(adequacy="limited")
    r["no_obs"] = True
    assert [k for k, _t in LR.missing(r)] == ["adequacy"]               # the reason in the comment
    r["comments"] = {"adequacy": "artefakti disanja"}
    assert LR.missing(r) == []
    r = _exam()
    r["observations"] = [_obs(size_mm="25", aphe="rim")]                 # LR-M needs the likely etiology
    assert [k for k, _t in LR.missing(r)] == ["o1.etiology"]
    r["observations"] = [_obs(size_mm="25", tiv="definite")]
    assert {"o1.tiv_vessels", "o1.tiv_contig"} <= {k for k, _t in LR.missing(r)}
    r["observations"] = [_obs(size_mm="22", benign="distinctive")]
    assert any("manji od 20 mm" in t for _k, t in LR.missing(r))
    r = _exam(modality="ct", phases=["arterial", "pvp", "hbp"])
    r["no_obs"] = True
    assert any("samo uz gadoksetat ili gadobenat" in t for _k, t in LR.missing(r))
    r = _exam(modality="mri_hba", phases=["arterial", "transitional", "hbp"])
    r["observations"] = [_obs(size_mm="15", aphe="nonrim", washout="nonperipheral")]
    keys = {k for k, _t in LR.missing(r)}
    assert "hbp_ok" in keys and "o1.washout" in keys                     # gadoxetate: washout only in PVP


# ---------------------------------------------------------------- AFP and the settings
def test_afp_line_with_the_administrators_range(db):
    u = _users(db)
    assert LR.afp_setting(db.setting) == {"unit": "µg/L", "low": "", "high": ""}
    with pytest.raises(LR.LiradsError):
        LR.save_afp_setting(db.set_setting, u["rad"], "µg/L", "", "7")
    LR.save_afp_setting(db.set_setting, u["admin"], "µg/L", "", "7,0")
    s = LR.afp_setting(db.setting)
    assert s == {"unit": "µg/L", "low": "", "high": "7"}
    row = LR.afp_row(None, s)
    row.update(value="350", date="01.12.2026.")
    r = dict(_complete(), afp=row)
    assert "AFP: 350 µg/L (< 7) ↑ 01.12.2026." in LR.report_text(r)
    # the saved row keeps its range after the Administrator changes the setting
    LR.save_afp_setting(db.set_setting, u["admin"], "µg/L", "", "10")
    assert LR.afp_row(row, LR.afp_setting(db.setting))["high"] == "7"
    assert LR.evaluate(r)[1]["final"] == "LR-5"                         # no interpretation: no change


def test_risk_percentages_only_with_the_setting_and_never_printed(db):
    u = _users(db)
    assert not LR.risk_shown(db.setting)
    with pytest.raises(LR.LiradsError):
        LR.save_risk_setting(db.set_setting, u["rad"], True)
    LR.save_risk_setting(db.set_setting, u["admin"], True)
    assert LR.risk_shown(db.setting)
    text = LR.report_text(_complete())
    assert "94 %" not in text and "HCC 94" not in text and "%" not in text


# ---------------------------------------------------------------- the text
def test_report_text():
    r = _complete()
    r["answers"].update(indication="ciroza, HBV, skrining", comparison="CT 01.06.2026.", conclusion="Nova lezija")
    r["observations"].append(_obs(2, segments=["II", "III"], size_mm="7", benign="definite", benign_entity="cyst"))
    r["observations"][1]["advice_print"] = False
    text = LR.report_text(r, {"rad": "dr Ivana Ivić"})
    assert text.startswith("CT/MR JETRE – LI-RADS CT/MR v2018\n")
    assert "Lekar: dr Ivana Ivić" in text
    assert "Grupa visokog rizika: ciroza jetre." in text
    assert "Opservacija 1 (segment VII): 23 mm; glavne osobine: ne-rubno arterijsko pojačanje, ne-periferno " \
           "ispiranje, kapsula koja se prebojava." in text
    assert "Kategorija: LR-5 (HCC)." in text
    assert "Preporuka: Hepatocelularni karcinom prema slikovnim kriterijumima" in text
    assert "Opservacija 2 (segmenti II, III): 7 mm; sigurno benigna – cista." in text
    assert text.count("Preporuka:") == 1                                # observation 2: not printed
    assert "ZAKLJUČAK: Nova lezija. Opservacija 1: LR-5; opservacija 2: LR-1." in text
    assert "MKB" not in text
    r = _exam()
    r["no_obs"] = True
    assert LR.ADVICE_NONE in LR.report_text(r)
    html = LR.report_html(_complete())
    assert "NACRT" in html and "LI-RADS CT/MR v2018" in html


def test_advice_lines_are_our_own_and_complete():
    assert set(LR.ADVICE) == set(LR.CATS)
    for c in LR.CATS:
        assert LR.ADVICE[c] and "ACR" not in LR.ADVICE[c]


# ---------------------------------------------------------------- the store
def test_store_save_sign_reopen_and_log(db):
    u = _users(db)
    s = LR.LiradsStore(db.conn)
    with pytest.raises(LR.LiradsError):
        s.save(_complete(), u["rez"])                                   # residents have no access
    with pytest.raises(LR.LiradsError):
        s.save(_complete(), u["pat"])
    r = s.save(_complete(), u["rad"])
    assert r["version"] == 1 and r["lr_max"] == "LR-5" and r["rules"] == LR.RULES and r["kind"] == "ctmr"
    assert r["observations"][0]["cat_calc"] == "LR-5"
    stale = dict(r)
    r = s.save(dict(r, answers=dict(r["answers"], conclusion="x")), u["rad"])
    with pytest.raises(LR.ConflictError):
        s.save(stale, u["rad2"])
    signed = s.finalize(r, u["rad"], {"rad": "dr Ivana Ivić"})
    assert signed["status"] == "final" and "Elektronski potpisao: dr Ivana Ivić" in signed["report_text"]
    with pytest.raises(LR.ConflictError):
        s.save(signed, u["rad"])
    assert not LR.may_reopen(u["rad2"], signed)
    assert LR.may_reopen(u["rad"], signed)
    late = datetime.now() + timedelta(days=LR.REOPEN_DAYS, hours=1)
    assert not LR.may_reopen(u["rad"], signed, late) and LR.may_reopen(u["admin"], signed, late)
    with pytest.raises(LR.LiradsError):
        s.reopen(signed["id"], u["rad"], "  ")
    back = s.reopen(signed["id"], u["rad"], "ispravka segmenta")
    assert back["status"] == "draft" and back["report_text"] is None
    log = s.log(signed["id"])
    assert [x["action"] for x in log] == ["created", "saved", "saved", "finalized", "reopened"]
    assert log[-1]["reason"] == "ispravka segmenta"
    assert json.loads(log[3]["snapshot"])["report_text"].startswith("CT/MR JETRE")
    assert s.list("1042")[0]["id"] == signed["id"] and s.list("999") == []


def test_finalize_refuses_an_incomplete_report(db):
    u = _users(db)
    s = LR.LiradsStore(db.conn)
    r = _complete()
    r["answers"].pop("adequacy")
    with pytest.raises(LR.LiradsError, match="Kvalitet pregleda"):
        s.finalize(r, u["rad"])


def test_override_is_stored_and_logged(db):
    u = _users(db)
    s = LR.LiradsStore(db.conn)
    r = _complete()
    r["observations"][0].update(cat_final="LR-4", reason="nesiguran arterijski talas")
    signed = s.finalize(r, u["rad"])
    o = signed["observations"][0]
    assert (o["cat_calc"], o["cat_final"], o["reason"]) == ("LR-5", "LR-4", "nesiguran arterijski talas")
    snap = json.loads(s.log(signed["id"])[-1]["snapshot"])
    assert snap["observations"][0]["cat_calc"] == "LR-5"
    assert "izračunata LR-5, razlog lekara: nesiguran arterijski talas" in signed["report_text"]
    assert signed["lr_max"] == "LR-4"


def test_take_over_observations_from_the_previous_signed_report(db):
    u = _users(db)
    s = LR.LiradsStore(db.conn)
    first = _exam()
    first["exam_date"] = "2026-08-01"
    first["observations"] = [_obs(1, size_mm="9.6", aphe="nonrim"),
                             _obs(3, segments=["II"], size_mm="20", status="treated"),
                             _obs(4, segments=["V"], size_mm="12", aphe="nonrim", threshold=True)]
    signed = s.finalize(first, u["rad"])
    draft = s.save(dict(_exam(), observations=[]), u["rad"])
    assert s.previous("104242", draft["id"], "2026-12-10")["id"] == signed["id"]
    assert s.previous("104242", draft["id"], "2026-07-01") is None
    obs = LR.observations_from(signed, "2026-12-10")
    assert [o["n"] for o in obs] == [1, 3, 4]                            # the numbers stay
    v1 = obs[0]["values"]
    assert v1["segments"] == ["VII"] and v1["prev_size_mm"] == "9.6" and v1["prev_date"] == "2026-08-01"
    assert v1["prev_cat"] == "LR-3" and "aphe" not in v1                  # features described anew
    assert obs[1]["values"]["status"] == "treated"
    assert obs[2]["values"]["prev_threshold"] is True                     # once present, it stays
    now = dict(_exam(), observations=obs)
    obs[0]["values"].update(size_mm="15", aphe="nonrim")                  # +56 % in 4 months
    assert LR.evaluate(now)[1]["final"] == "LR-5"
    obs[2]["values"].update(size_mm="12", aphe="nonrim")
    assert LR.evaluate(now)[4]["final"] == "LR-5"
    assert LR.next_n(obs) == 5


def test_tables_made_on_first_use_and_labelled_for_the_merge(db):
    from sinoptik import dbmerge
    LR.LiradsStore(db.conn)
    names = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"lirads_reports", "lirads_log"} <= names
    assert "lirads_reports" in dbmerge.LABELS and "lirads_log" in dbmerge.LABELS
    plan = [r[3] for r in db.conn.execute("EXPLAIN QUERY PLAN SELECT MAX(updated_at) FROM lirads_reports")]
    assert any("lirads_reports_updated" in p for p in plan)



# ================================================================ US surveillance v2024 (plan step 5)
def _us(**answers) -> dict:
    r = LR.us_blank("104242", "2026-12-10", "rad")
    r["answers"] = {"age_years": "58", "risk": ["cirrhosis"], "vis": "A", **answers}
    return r


def _uo(n=1, **values) -> dict:
    o = LR.us_new_obs(n)
    o["values"].update({"segments": ["VI"], **values})
    return o


def _us_cat(r) -> str | None:
    return LR.evaluate(r)["final"]


@pytest.mark.parametrize("values, cat", [
    ({"size_mm": "9.9"}, "US-2"), ({"size_mm": "10"}, "US-3"), ({"size_mm": "25"}, "US-3"),
    ({"size_mm": "30", "us_benign": "cyst"}, "US-1"), ({"size_mm": "15", "us_benign": "hemangioma"}, "US-1"),
    ({"size_mm": "7", "followed": True}, "US-1"),
])
def test_us_category_of_one_observation(values, cat):
    r = _us()
    r["observations"] = [_uo(1, **values)]
    assert _us_cat(r) == cat


def test_us_whole_examination_takes_the_highest_and_distortion_or_thrombus_is_positive():
    r = _us()
    r["no_obs"] = True
    assert _us_cat(r) == "US-1"
    r = _us()
    r["observations"] = [_uo(1, size_mm="6"), _uo(2, size_mm="40", us_benign="cyst")]
    assert _us_cat(r) == "US-2"
    r["observations"].append(_uo(3, size_mm="12"))
    ev = LR.evaluate(r)
    assert ev["final"] == "US-3" and ev["why"] == ["opservacija 3: 12 mm, nije sigurno benigna (10 mm i više)"]
    r = _us(distortion=True)
    r["no_obs"] = True
    assert _us_cat(r) == "US-3"
    r = _us(thrombus=["portal"])
    r["no_obs"] = True
    assert _us_cat(r) == "US-3"


def test_us_not_scored_under_18_or_without_risk():
    r = _us(age_years="17")
    r["observations"] = [_uo(1, size_mm="12")]
    ev = LR.evaluate(r)
    assert ev["final"] is None and "mlađi od 18" in ev["na"] and LR.highest(r) is None
    r = _us(risk=[])
    r["observations"] = [_uo(1, size_mm="12")]
    assert "visokog rizika" in LR.evaluate(r)["na"]
    assert "LI-RADS kategorije se ne primenjuju" in LR.report_text(r)


def test_us_advice_by_category_and_visualisation_score():
    def adv(cat_values, **a):
        r = _us(**a)
        r["observations"] = [_uo(1, **cat_values)] if cat_values else []
        r["no_obs"] = not cat_values
        return LR.evaluate(r)["advice"]
    assert adv(None) == LR.US_ADVICE["US-1"]
    assert adv(None, vis="B", vis_reason=["shadowing"]) == LR.US_ADVICE["US-1"]      # VIS-B: routine 6 months
    assert adv({"size_mm": "6"}) == LR.US_ADVICE["US-2"]
    assert adv({"size_mm": "6"}, vis="C") == LR.US_ADVICE_VISC                       # no risk factor: within 3 months
    assert adv(None, vis="C", visc_risk=["bmi"]) == LR.US_ADVICE_VISC_ALT            # a risk factor: another way now
    assert adv(None, vis="C", prev_visc=True) == LR.US_ADVICE_VISC_ALT               # VIS-C again
    assert adv({"size_mm": "15"}, vis="C", visc_risk=["mash"]) == LR.US_ADVICE["US-3"]   # US-3 whatever the score
    assert adv(None, not_rec=["ctp_c"]).endswith(LR.US_ADVICE_NOT_REC)


def test_us_override_needs_a_reason_and_changes_the_advice():
    r = _us()
    r["observations"] = [_uo(1, size_mm="8")]
    r["summary"]["cat_final"] = "US-3"
    ev = LR.evaluate(r)
    assert ev["cat"] == "US-2" and ev["final"] == "US-3" and ev["changed"]
    assert ev["advice"] == LR.US_ADVICE["US-3"]
    assert ("summary.reason", "Razlog promene US-2 u US-3") in LR.missing(r)
    r["summary"]["reason"] = "nejasna ivica, verovatno veća"
    assert LR.missing(r) == []
    assert "izračunata US-2, razlog lekara: nejasna ivica, verovatno veća" in LR.report_text(r)


def test_us_missing_items():
    r = LR.us_blank("", "2026-12-10", "rad")
    keys = {k for k, _t in LR.missing(r)}
    assert {"patient_id", "age_years", "risk", "vis", "observations"} <= keys
    r = _us(vis="C", distortion=True)
    r["observations"] = [_uo(1, size_mm="12", followed=True), _uo(2, segments=[], us_benign="other")]
    keys = {k for k, _t in LR.missing(r)}
    assert {"vis_reason", "distortion_segments", "o1.followed", "o2.segments", "o2.size_mm", "o2.note"} <= keys


def test_us_report_text_without_percentages():
    r = _us(vis="B", vis_reason=["attenuation"], setting="inpatient", spleen_mm="140", ascites="small",
            thrombus=["portal"], thrombus_flow="arterial")
    r["observations"] = [_uo(1, size_mm="11.5", dims="10 x 9", echo="hypo")]
    r["afp"] = {"id": "afp", "name": "AFP", "value": "35", "unit": "µg/L", "low": "", "high": "7", "date": ""}
    t = LR.report_text(r)
    assert t.startswith("ULTRAZVUK JETRE – LI-RADS US praćenje v2024")
    assert "Prikazivost: VIS-B – slabljenje snopa (npr. steatoza)." in t
    assert "Opservacija 1 (segment VI): 11,5 mm (ostali promeri 10 x 9 mm); hipoehogena." in t
    assert "Novi tromb: vena porta (stablo ili grana); arterijski protok u trombu." in t
    assert "Kategorija: US-3 (pozitivan nalaz), VIS-B." in t and "AFP: 35" in t
    assert "%" not in t
    assert LR.short_title(dict(r, lr_max="US-3")).startswith("UZ jetre (praćenje) 10.12.2026.")


def test_us_store_kind_summary_and_take_over_only_from_ct_mr(db):
    u = _users(db)
    s = LR.LiradsStore(db.conn)
    r = _us()
    r["observations"] = [_uo(1, size_mm="8")]
    r["summary"]["cat_final"] = "US-3"
    r["summary"]["reason"] = "razlog"
    f = s.finalize(r, u["rad"])
    assert f["kind"] == "us" and f["rules"] == "us2024" and f["lr_max"] == "US-3"
    assert f["summary"]["cat_calc"] == "US-2" and f["summary"]["cat_final"] == "US-3"
    assert "LI-RADS US praćenje v2024" in f["report_text"]
    assert s.previous("104242") is None                            # „Preuzmi lezije” reads CT/MR reports only
    assert s.previous("104242", kind="us")["id"] == f["id"]
    assert s.list()[0]["kind"] == "us"
    with pytest.raises(LR.LiradsError):
        s.finalize(dict(_us(), id=None, observations=[]), u["rad"])   # no observation and no „Bez opservacija”


# ================================================================ treatment response v2024 (plan step 6)
def _tra(**answers) -> dict:
    r = LR.tra_blank("104242", "2026-12-10", "rad")
    r["answers"] = {"age_years": "62", "risk": ["cirrhosis"], "modality": "mri_eca",
                    "phases": ["arterial", "pvp", "delayed", "t2", "dwi"], "adequacy": "adequate", **answers}
    return r


def _to(n=1, **values) -> dict:
    o = LR.tra_new_obs(n)
    o["values"].update({"segments": ["VII"], "pre_cat": "LR-5", "pre_size_mm": "24", "pre_date": "2026-06-01",
                        "treat_date": "2026-07-01", **values})
    return o


def _tra_cat(r=None, **values):
    r = r or _tra()
    r["observations"] = [_to(1, **values)]
    return LR.evaluate(r)[1]["final"]


@pytest.mark.parametrize("values, cat", [
    # without radiation (ablation, embolisation, TACE, resection margin)
    ({"treatment": "rfa", "masslike": "absent"}, "LR-TR Nonviable"),
    ({"treatment": "mwa", "masslike": "uncertain"}, "LR-TR Equivocal"),
    ({"treatment": "ctace", "masslike": "present"}, "LR-TR Viable"),
    ({"treatment": "rfa", "masslike": "uncertain", "af_dwi": True}, "LR-TR Viable"),           # MRI AF: up
    ({"treatment": "rfa", "masslike": "uncertain", "af_t2": True, "apply_af": False}, "LR-TR Equivocal"),
    ({"treatment": "resection", "noneval": True}, "LR-TR Nonevaluable"),
    # radiation (TARE, SBRT)
    ({"treatment": "tare", "masslike": "absent"}, "LR-TR Nonviable"),
    ({"treatment": "tare", "masslike": "uncertain"}, "LR-TR Nonprogressing"),                  # lower certainty
    ({"treatment": "sbrt", "masslike": "present", "trend": "stable"}, "LR-TR Nonprogressing"),
    ({"treatment": "sbrt", "masslike": "present", "trend": "decreased"}, "LR-TR Nonprogressing"),
    ({"treatment": "sbrt", "masslike": "present", "trend": "unsure"}, "LR-TR Nonprogressing"),
    ({"treatment": "tare", "masslike": "present", "trend": "new"}, "LR-TR Viable"),
    ({"treatment": "tare", "masslike": "present", "trend": "increased"}, "LR-TR Viable"),
    ({"treatment": "tare", "masslike": "present", "trend": "stable", "af_dwi": True}, "LR-TR Nonprogressing"),
    ({"treatment": "tare", "masslike": "present", "trend": "stable", "af_dwi": True, "af_new": True}, "LR-TR Viable"),
])
def test_tra_category(values, cat):
    assert _tra_cat(**values) == cat


def test_tra_ancillary_features_count_only_on_mri_and_no_equivocal_after_radiation():
    assert _tra_cat(_tra(modality="ct"), treatment="rfa", masslike="uncertain", af_dwi=True) == "LR-TR Equivocal"
    r = _tra()
    r["observations"] = [_to(1, treatment="tare", masslike="present", trend="stable", mass_mm="18")]
    r["observations"][0]["cat_final"] = "LR-TR Equivocal"
    r["observations"][0]["reason"] = "r"
    assert any("posle zračenja nema kategorije" in t for _k, t in LR.missing(r))
    r["observations"] = [_to(1, treatment="rfa", masslike="present", mass_mm="18")]
    r["observations"][0]["cat_final"] = "LR-TR Nonprogressing"
    r["observations"][0]["reason"] = "r"
    assert any("samo posle zračenja" in t for _k, t in LR.missing(r))


def test_tra_not_applicable_and_missing():
    assert _tra_cat(_tra(age_years="16"), treatment="rfa", masslike="absent") is None
    assert _tra_cat(_tra(phases=["pvp"]), treatment="rfa", masslike="absent") is None
    r = _tra()
    r["observations"] = [LR.tra_new_obs(1)]
    keys = {k for k, _t in LR.missing(r)}
    assert {"o1.segments", "o1.pre_cat", "o1.pre_size_mm", "o1.treatment", "o1.treat_date", "o1.cat"} <= keys
    r["observations"] = [_to(1, treatment="rfa", masslike="present"), _to(2, treatment="rfa", noneval=True)]
    keys = {k for k, _t in LR.missing(r)}
    assert {"o1.mass_mm", "o2.noneval_reason"} <= keys
    r = _tra()
    assert ("observations", "Lečena opservacija: dodajte je ili preuzmite iz ranijeg izveštaja") in LR.missing(r)


def test_tra_override_advice_and_text():
    r = _tra(systemic=True)
    r["observations"] = [_to(1, treatment="tare", masslike="present", trend="stable", mass_mm="18",
                             prev_mass_mm="21", prev_mass_date="2026-09-01", location=["inside"]),
                         _to(2, segments=["II"], treatment="rfa", noneval=True, noneval_reason=["timing"])]
    ev = LR.evaluate(r)
    assert ev[1]["advice"] == LR.TRA_ADVICE["LR-TR Nonprogressing"]
    assert "pogrešno vreme arterijske faze" in ev[2]["advice"]
    r["observations"][0]["cat_final"] = "LR-TR Viable"
    assert ("o1.reason", "Opservacija 1: razlog promene LR-TR Nonprogressing u LR-TR Viable") in LR.missing(r)
    r["observations"][0]["reason"] = "nova restrikcija na DWI, uz skraćen pregled"
    t = LR.report_text(r)
    assert t.startswith("CT/MR JETRE – LI-RADS CT/MR odgovor na lečenje v2024")
    assert "Uz lokoregionalno lečenje i sistemska terapija (procena sa oprezom)." in t
    assert ("Lečena opservacija 1 (segment VII): pre lečenja LR-5, 24 mm (01.06.2026.); lečenje: radioembolizacija "
            "(TARE, Y-90) 01.07.2026.; masoliko prebojavanje (unutar lečene lezije), najveći masoliki deo 18 mm; u odnosu "
            "na raniji pregled posle lečenja: stabilno (ranije 21 mm, 01.09.2026.).") in t
    assert "Kategorija: LR-TR Viable (vijabilan tumor); izračunata LR-TR Nonprogressing, razlog lekara" in t
    assert "ZAKLJUČAK: Lečena opservacija 1: LR-TR Viable; lečena opservacija 2: LR-TR Nonevaluable." in t
    assert "%" not in t
    assert LR.highest(r) == "LR-TR Viable"


def test_tra_take_over_from_ct_mr_and_from_tra(db):
    u = _users(db)
    s = LR.LiradsStore(db.conn)
    diag = _exam()
    diag["exam_date"] = "2026-06-01"
    diag["observations"] = [_obs(1, size_mm="24", aphe="nonrim", washout="nonperipheral"),
                            _obs(2, segments=["II"], size_mm="8", benign="definite", benign_entity="cyst")]
    diag = s.finalize(diag, u["rad"])
    obs = LR.tra_observations_from(diag)
    assert len(obs) == 1                                          # only LR-4, LR-5, LR-M are treated lesions
    v = obs[0]["values"]
    assert obs[0]["n"] == 1 and v["pre_cat"] == "LR-5" and v["pre_size_mm"] == "24" and v["pre_date"] == "2026-06-01"
    assert s.previous("104242", kind=("tra", "ctmr"))["id"] == diag["id"]
    t1 = _tra()
    t1["exam_date"] = "2026-09-01"
    t1["observations"] = [dict(obs[0], values=dict(v, treatment="tare", treat_date="2026-07-01", masslike="present",
                                                   trend="stable", mass_mm="21"))]
    t1 = s.finalize(t1, u["rad"])
    assert t1["kind"] == "tra" and t1["lr_max"] == "LR-TR Nonprogressing"
    assert s.previous("104242", kind=("tra", "ctmr"))["id"] == t1["id"]
    assert s.previous("104242")["id"] == diag["id"]             # CT/MR „Preuzmi lezije” still reads CT/MR only
    again = LR.tra_observations_from(t1)
    w = again[0]["values"]
    assert w["treatment"] == "tare" and w["prev_mass_mm"] == "21" and w["prev_mass_date"] == "2026-09-01"
    assert w["pre_cat"] == "LR-5" and "masslike" not in w and "trend" not in w


def test_treated_status_points_to_the_treatment_response_report():
    assert "Procena odgovora na lečenje" in LR.STATUS.hint
    assert "LI-RADS TRA" in LR.NO_CAT["treated"] and "nije deo ovog obrasca" not in LR.NO_CAT["treated"]
