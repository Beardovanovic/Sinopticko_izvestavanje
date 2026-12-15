"""O-RADS ultrazvuk (orads.py, O-RADS US v2022; Bojan, 10 Dec 2026): the calculated category of every kind of lesion,
the menopausal status from the date of the last period (or the age rule), ascites and peritoneal nodules, the advice
lines, what is missing before signing, the report text and the store (version-checked saves, signing, own reopen
within 3 days, the log). Rules checked against the ACR v2022 assessment table and update deck."""
from datetime import date, datetime, timedelta

import pytest

from sinoptik import auth
from sinoptik import orads as O
from sinoptik import thyroid_lab as TL
from sinoptik import workplace as W
from sinoptik.db import CaseDB

PW = "lozinka12345"
EXAM = "2026-12-10"


def rep(lmp="05.2026", age="40", **answers) -> dict:
    r = O.blank("104242", EXAM, "gin")
    r["answers"] = dict({"age": age, "lmp": lmp, "technique": "tv", "adequacy": "adequate", "ascites": "none",
                         "peritoneal": "no"}, **answers)
    return r


def cat(values, r=None):
    return O.category(dict(values, side="R"), r or rep())[0]


def lesion(r, **values):
    x = O.new_lesion(len(r["lesions"]) + 1)
    x["values"] = dict({"side": "L"}, **values)
    r["lesions"].append(x)
    return x


POST_EARLY, POST_LATE = "03.2024", "01.2019"


# ---------------------------------------------------------------- menopausal status
def test_status_from_the_last_period_against_the_exam_date():
    assert O.meno_class(rep("01.2026"))[0] == "pre"                    # 11 months
    assert O.meno_class(rep("12.2025"))[0] == "post_early"             # 12 months: amenorrhoea of one year
    assert O.meno_class(rep("15.12.2025"))[0] == "pre"                 # the day counts when typed: 11 months
    assert O.meno_class(rep("10.12.2025."))[0] == "post_early"
    assert O.meno_class(rep("01.2022"))[0] == "post_early"             # 59 months
    assert O.meno_class(rep("12.2021"))[0] == "post_late"              # 60 months
    cls, how = O.meno_class(rep(POST_EARLY))
    assert cls == "post_early" and "pre 33 meseca" in how and "rana postmenopauza" in how
    assert O.meno_class(rep("2024"))[0] is None and "mesec i godinu" in O.meno_class(rep("2024"))[1]
    assert O.meno_class(rep("01.2027"))[0] is None                     # after the exam
    assert O.meno_class(rep(""))[0] is None
    assert O.parse_lmp("3/2024") == (2024, 3, None) and O.parse_lmp("31.02.2024") is None


def test_unknown_status_uses_the_age_rule():
    def unknown(age):
        return O.meno_class(rep("", age, meno_unknown=["yes"]))
    assert unknown("50")[0] == "pre" and "premenopauzom" in unknown("50")[1]      # our reading (ACR silent)
    assert unknown("51")[0] == "post_early" and unknown("54")[0] == "post_early"
    assert unknown("55")[0] == "post_late"
    assert unknown("")[0] is None
    assert O.meno_class(rep("01.2026", "60", meno_unknown=["yes"]))[0] == "post_late"   # the tick wins


# ---------------------------------------------------------------- categories (ACR O-RADS US v2022)
def test_cysts_without_solid_component():
    assert cat({"kind": "uni", "fluid": "simple", "wall": "smooth", "size_mm": "30"}) == 1   # follicle, premenopause
    assert cat({"kind": "uni", "fluid": "simple", "wall": "smooth", "size_mm": "30"}, rep(POST_EARLY)) == 2
    assert cat({"kind": "uni", "fluid": "simple", "wall": "smooth", "size_mm": "31"}) == 2
    assert cat({"kind": "uni", "fluid": "nonsimple", "wall": "smooth", "size_mm": "99"}) == 2
    assert cat({"kind": "uni", "fluid": "nonsimple", "wall": "smooth", "size_mm": "100"}) == 3
    assert cat({"kind": "uni", "fluid": "simple", "wall": "irregular", "size_mm": "20"}) == 3
    assert cat({"kind": "bi", "wall": "smooth", "size_mm": "99"}) == 2
    assert cat({"kind": "bi", "wall": "smooth", "size_mm": "120", "colour": "4"}) == 3     # regardless of CS
    assert cat({"kind": "bi", "wall": "irregular", "size_mm": "20"}) == 4
    assert cat({"kind": "multi", "wall": "smooth", "colour": "3", "size_mm": "99"}) == 3
    assert cat({"kind": "multi", "wall": "smooth", "colour": "3", "size_mm": "100"}) == 4
    assert cat({"kind": "multi", "wall": "smooth", "colour": "4", "size_mm": "20"}) == 4
    assert cat({"kind": "multi", "wall": "irregular", "colour": "1", "size_mm": "20"}) == 4
    assert cat({"kind": "multi", "wall": "smooth", "size_mm": "20"}) is None             # colour score missing


def test_cysts_with_solid_component_and_solid_lesions():
    assert cat({"kind": "uni_solid", "papillary": "pp_1_3", "size_mm": "40"}) == 4
    assert cat({"kind": "uni_solid", "papillary": "none", "size_mm": "40"}) == 4
    assert cat({"kind": "uni_solid", "papillary": "pp_4", "size_mm": "40"}) == 5
    for kind in ("bi_solid", "multi_solid"):
        assert [cat({"kind": kind, "colour": str(c), "size_mm": "40"}) for c in (1, 2, 3, 4)] == [4, 4, 5, 5]
    solid = {"kind": "solid", "size_mm": "40", "contour": "smooth"}
    assert cat(dict(solid, contour="irregular", colour="1")) == 5
    assert cat(dict(solid, colour="4", shadow="yes")) == 5
    assert cat(dict(solid, colour="1")) == 3
    assert cat(dict(solid, colour="2", shadow="yes")) == 3 and cat(dict(solid, colour="3", shadow="yes")) == 3
    assert cat(dict(solid, colour="2", shadow="no")) == 4 and cat(dict(solid, colour="3", shadow="no")) == 4
    assert cat(dict(solid, colour="2")) is None                                          # shadowing decides here


def test_classic_benign_and_physiologic_lesions():
    for kind in ("paraovarian", "inclusion", "hydrosalpinx"):
        assert cat({"kind": kind, "size_mm": "150"}) == 2                                 # any size
    for kind in ("haemorrhagic", "dermoid", "endometrioma"):
        assert cat({"kind": kind, "size_mm": "99"}) == 2 and cat({"kind": kind, "size_mm": "100"}) == 3
    late = O.category({"kind": "haemorrhagic", "size_mm": "40"}, rep(POST_LATE))
    assert late[0] is None and "ne bi trebalo" in late[1]
    assert cat({"kind": "haemorrhagic", "size_mm": "40"}, rep(POST_EARLY)) == 2
    assert cat({"kind": "corpus_luteum", "size_mm": "25"}) == 1
    assert cat({"kind": "follicle", "size_mm": "25"}) == 1
    assert cat({"kind": "follicle", "size_mm": "35"}) is None
    assert cat({"kind": "follicle", "size_mm": "25"}, rep(POST_EARLY)) is None


def test_inadequate_exam_children_and_the_report_category():
    r = rep(adequacy="inadequate")
    assert O.report_category(r) == 0                  # nothing could be seen: O-RADS 0
    # Bojan 12 Dec 2026 (card): each lesion is still scored; 0 only for a lesion ticked as not describable
    assert cat({"kind": "solid", "size_mm": "40"}, r) is None
    assert cat({"kind": "solid", "size_mm": "40", "unseen": "yes"}, r) == 0
    child = rep("", "16")
    assert cat({"kind": "uni_solid", "papillary": "pp_4", "size_mm": "40"}, child) is None
    assert O.report_category(child) is None and O.offered(child, lesion(child, kind="solid")) == []
    r = rep()
    assert O.report_category(r) is None
    r["no_lesions"] = True
    assert O.report_category(r) == 1
    r = rep()
    lesion(r, kind="dermoid", size_mm="40")
    x = lesion(r, kind="multi", wall="smooth", colour="2", size_mm="50")
    assert O.report_category(r) == 3
    x["final"] = 4                                                    # the doctor's own category (with a reason)
    assert O.report_category(r) == 4 and O.evaluate(r)[2] == {"calc": 3, "why": O.evaluate(r)[2]["why"], "final": 4}


def test_ascites_and_peritoneal_nodules():
    r = rep(ascites="ascites")
    lesion(r, kind="multi", wall="smooth", colour="2", size_mm="50")
    assert O.report_category(r) == 5 and not O.peritoneal_note(r)
    r2 = rep(peritoneal="yes")
    lesion(r2, kind="dermoid", size_mm="40")
    assert O.report_category(r2) == 5 and "drugi uzrok" in O.peritoneal_note(r2)       # categories 1-2: consider
    r2["answers"]["other_cause"] = "yes"
    assert O.report_category(r2) == 2 and not O.peritoneal_note(r2)
    assert ("cause_text", "Drugi uzrok ascitesa / čvorova (koji)") in O.missing(r2)       # a written cause
    assert O.report_category(rep(ascites="physiologic")) is None
    assert [c for c, _t in O.report_offered(r)] == ["peritoneal"]


# ---------------------------------------------------------------- advice lines
def codes(r, **values):
    return [c for c, _t in O.offered(r, lesion(r, **values))]


def test_advice_for_category_two_by_menopause_and_size():
    pre, post = rep(), rep(POST_EARLY)
    simple = {"kind": "uni", "fluid": "simple", "wall": "smooth"}
    assert codes(rep(), **simple, size_mm="45") == ["2_none"]
    assert codes(rep(), **simple, size_mm="60") == ["2_fu12", "2_surv"]
    assert codes(rep(POST_EARLY), **simple, size_mm="30") == ["2_none"]
    assert codes(rep(POST_EARLY), **simple, size_mm="31") == ["2_fu12", "2_surv"]
    for kind in ({"kind": "uni", "fluid": "nonsimple", "wall": "smooth"}, {"kind": "bi", "wall": "smooth"}):
        assert codes(rep(), **kind, size_mm="30") == ["2_none"]
        assert codes(rep(POST_EARLY), **kind, size_mm="30") == ["2_fu12", "2_surv"]
        assert codes(rep(), **kind, size_mm="60") == ["2_fu6", "2_surv"]
        assert codes(rep(POST_LATE), **kind, size_mm="60") == ["2_fu6", "2_surv"]
    assert codes(pre, kind="haemorrhagic", size_mm="50") == ["haem_small"]
    assert codes(rep(), kind="haemorrhagic", size_mm="51") == ["haem_large"]
    assert codes(post, kind="haemorrhagic", size_mm="40") == ["haem_post"]
    assert codes(rep(), kind="dermoid", size_mm="30") == ["dermoid_small", "classic_surv"]
    assert codes(rep(), kind="dermoid", size_mm="31") == ["dermoid", "classic_surv"]
    assert codes(rep(), kind="endometrioma", size_mm="40") == ["endo_pre", "classic_surv", "endo_note"]
    assert codes(rep(POST_LATE), kind="endometrioma", size_mm="40") == ["endo_post", "classic_surv", "endo_note"]
    assert codes(rep(), kind="hydrosalpinx", size_mm="80", suggestive=["yes"]) == ["extra", "suggestive"]


def test_advice_for_categories_zero_three_four_five_and_pregnancy():
    assert codes(rep(adequacy="inadequate"), kind="solid", size_mm="40", unseen="yes") == ["0"]
    assert codes(rep(), kind="uni", fluid="simple", wall="irregular", size_mm="40") == ["3", "3_surv"]
    assert codes(rep(), kind="solid", contour="smooth", colour="1", size_mm="40") == ["3", "3_solid", "3_surv"]
    assert codes(rep(), kind="bi", wall="irregular", size_mm="40") == ["4"]
    assert codes(rep(), kind="uni_solid", papillary="pp_4", size_mm="40") == ["5"]
    assert codes(rep(pregnant=["yes"]), kind="bi", wall="irregular", size_mm="40") == ["4", "modifier"]
    every = " ".join(O.ADV.values())
    assert "%" not in every.replace("10–15 %", "")              # only size change in %, no risk percentage
    assert not any(band in every for band in O.RISK.values())
    assert "MKB" not in every


def test_lines_are_ticked_when_first_offered():
    r = rep()
    x = lesion(r, kind="dermoid", size_mm="40")
    assert O.default_rec(O.offered(r, x)) == [O.ADV["dermoid"], O.ADV["classic_surv"]]


# ---------------------------------------------------------------- missing and text
def test_what_is_missing_before_signing():
    r = O.blank("", EXAM)
    keys = {k for k, _t in O.missing(r)}
    assert {"patient_id", "age", "lmp", "technique", "adequacy", "ascites", "peritoneal", "lesions"} <= keys
    r = rep()
    x = lesion(r, kind="solid")
    keys = {k for k, _t in O.missing(r)}
    assert {"l1.size_mm", "l1.contour", "l1.colour"} <= keys and "l1.fluid" not in keys
    x["values"].update(size_mm="40", contour="smooth", colour="2")
    assert "l1.shadow" in {k for k, _t in O.missing(r)}
    x["values"]["shadow"] = "no"
    assert {k for k, _t in O.missing(r)} == {"l1.rec"}
    x["final"] = 3
    assert "l1.final" in {k for k, _t in O.missing(r)}                  # a changed category needs a reason
    x["reason"] = "Senka na kontrolnom snimku"
    x["rec"] = O.default_rec(O.offered(r, x))
    assert O.missing(r) == []
    r = rep(adequacy="inadequate")
    assert O.missing(r) == []                                           # an inadequate exam needs no lesion
    child = rep("", "15")
    child["no_lesions"] = True
    assert O.missing(child) == []                                       # no menopausal status under 18


def test_report_text_prints_status_categories_override_and_lines_without_risk():
    r = rep(POST_EARLY, "58", ascites="ascites", other_cause="yes", cause_text="ciroza jetre")
    r["lab"] = [dict(TL.row_from(a), value="48", date="01.12.2026.") for a in O.lab_ranges(lambda _k: None)]
    r["lab"][0]["high"] = "35"
    x = lesion(r, kind="solid", contour="smooth", colour="2", shadow="no", size_mm="42")
    x["final"], x["reason"] = 5, "brz rast u odnosu na raniji pregled"
    x["rec"] = O.default_rec(O.offered(r, x))
    r["comments"] = {"technique": "pun mokraćni bešika"}
    text = O.report_text(r, {"gin": "dr Gina Ginić"})
    assert text.startswith(O.HEADING) and "Lekar: dr Gina Ginić" in text
    assert "Menopauzni status: poslednja menstruacija 03.2024 (pre 33 meseca): rana postmenopauza" in text
    assert "Tumorski markeri: CA-125 48 U/mL (< 35) ↑ 01.12.2026.; HE4 48 pmol/L 01.12.2026." in text
    assert "Tehnika pregleda: transvaginalno (pun mokraćni bešika)." in text
    assert "Promena 1 (levo): Solidna promena" in text
    assert "Kategorija: O-RADS 5 – visok rizik (izračunato: O-RADS 4; promenjeno: brz rast" in text
    assert "Preporuka: Visok rizik od maligniteta" in text
    assert "objašnjeno drugim uzrokom: ciroza jetre." in text
    assert "ZAKLJUČAK: Ukupna kategorija O-RADS 5" in text and "O-RADS US v2022" in text
    assert not any(band in text for band in O.RISK.values()) and "rizik maligniteta" not in text
    assert O.cat_text(4) == "O-RADS 4 – Srednji rizik" and "10 % do < 50 %" in O.cat_text(4, risk=True)
    child = rep("", "15")
    child["no_lesions"] = True
    assert O.PAED_NOTE in O.report_text(child) and "Ukupna kategorija" not in O.report_text(child)
    assert "<b>NACRT" in O.report_html(r)


# ---------------------------------------------------------------- store
@pytest.fixture
def db(tmp_path):
    d = CaseDB(tmp_path / "o.db", {})
    yield d
    d.conn.close()


def users(db):
    u = db.users
    return {"admin": u.create("admin", "Ana Admin", "admin", PW, must_change=False),
            "gin": u.create("gin", "Gina Ginić", "gynecologist", PW, title="dr", must_change=False),
            "gin2": u.create("gin2", "Goran Gajić", "gynecologist", PW, title="dr", must_change=False),
            "rad": u.create("rad", "Rada Radić", "radiologist", PW, title="dr", must_change=False),
            "rez": u.create("rez", "Rade Rezident", "resident", PW, title="dr", must_change=False),
            "pat": u.create("pat", "Petar Patolog", "pathologist", PW, title="dr", must_change=False)}


def complete(r):
    x = lesion(r, kind="dermoid", size_mm="40")
    x["rec"] = O.default_rec(O.offered(r, x))
    return r


def test_levels_permissions_and_workplace():
    assert auth.ROLES["gynecologist"] == "Ginekolog" and auth.GYN_ROLE == "gynecologist"
    assert auth.PERMISSIONS["orads_report"] == {"admin", "radiologist", "gynecologist"}     # no residents at all
    assert auth.PERMISSIONS["orads_sign"] == {"admin", "radiologist", "gynecologist"}
    assert auth.PERMISSIONS["orads_print"] == {"admin", "radiologist", "gynecologist"}
    assert auth.PERMISSIONS["orads_reopen"] == {"admin"}
    assert W.ROLE_OPTIONS[W.GYNECOLOGY] == {"orads", "orads_print", "orads_order", "orads_pathology",   # v0.143.0
                                            "gyn_uterus_map"}                                  # v0.151.0 diagram
    assert {"orads", "orads_print"} <= W.ROLE_OPTIONS[W.IMAGING]
    assert W._WORKS_HERE[W.GYNECOLOGY] == {"gynecologist"}


def test_routing_refusal_and_visibility(db):
    u = users(db)
    try:
        assert W.opens_gynecology(u["gin"]) and not W.opens_gynecology(u["rad"])
        assert not W.opens_gynecology(u["admin"]) and not W.opens_gynecology(u["rez"])
        W.set_current(W.GYNECOLOGY)
        assert W.refusal(u["gin"]) is None and W.refusal(u["admin"]) is None
        assert W.refusal(u["rez"]) and W.refusal(u["pat"]) and W.refusal(u["rad"])
        assert not W.opens_gynecology(u["rez"])                      # specialists only (Bojan, 10 Dec 2026)
        W.set_current(W.IMAGING)
        assert auth.ui_visible(u["rad"], "orads") and auth.ui_visible(u["rad"], "orads_print")
        assert W.refusal(u["gin"])                                    # the imaging PC is the radiologist's
        W.set_current(W.PATHOLOGIST)
        assert not auth.ui_visible(u["pat"], "orads") and not auth.ui_visible(u["rez"], "orads")
    finally:
        W.set_current(None)
    assert not auth.ui_visible(u["rez"], "orads") and not auth.ui_visible(u["pat"], "orads_print")


def test_store_saves_signs_and_reopens(db):
    u = users(db)
    s = O.OradsStore(db.conn)
    with pytest.raises(O.OradsError):
        s.save(rep(), u["rez"])                                       # residents: no access
    with pytest.raises(O.OradsError):
        s.save(dict(rep(), patient_id="abc"), u["gin"])
    stored = s.save(complete(rep()), u["gin"])
    assert stored["version"] == 1 and stored["category"] == 2 and stored["rules"] == "US v2022"
    assert stored["meno"]["class"] == "pre" and stored["lesions"][0]["calc"] == 2
    stale = dict(stored)
    again = s.save(dict(stored), u["gin"])
    assert again["version"] == 2
    with pytest.raises(O.ConflictError):
        s.save(stale, u["gin2"])
    with pytest.raises(O.OradsError):
        s.finalize(dict(again, lesions=[]), u["gin"])                # incomplete
    final = s.finalize(again, u["gin"], {"gin": "dr Gina Ginić"})
    assert final["status"] == "final" and "Elektronski potpisao: dr Gina Ginić" in final["report_text"]
    assert [x["action"] for x in s.log(final["id"])] == ["created", "saved", "saved", "finalized"]
    with pytest.raises(O.ConflictError):
        s.save(dict(final, status="draft"), u["gin"])
    assert s.of_patient("104242")[0]["id"] == final["id"] and s.list("1042")[0]["category"] == 2
    assert O.may_reopen(u["gin"], final) and not O.may_reopen(u["gin2"], final) and O.may_reopen(u["admin"], final)
    later = datetime.fromisoformat(final["finalized_at"]) + timedelta(days=O.REOPEN_DAYS, seconds=1)
    assert not O.may_reopen(u["gin"], final, now=later) and O.may_reopen(u["admin"], final, now=later)
    with pytest.raises(O.OradsError):
        s.reopen(final["id"], u["gin"], " ")
    back = s.reopen(final["id"], u["gin"], "pogrešna strana")
    assert back["status"] == "draft" and back["report_text"] is None
    assert s.log(final["id"])[-1]["reason"] == "pogrešna strana"


def test_signed_report_keeps_its_menopausal_status(db):
    u = users(db)
    s = O.OradsStore(db.conn)
    final = s.finalize(complete(rep("01.2026")), u["gin"])
    assert final["meno"] == {"class": "pre", "text": final["meno"]["text"]}
    final["answers"]["lmp"] = "01.2019"                              # a changed answer does not change a signed one
    assert O.meno_class(final)[0] == "pre"
    assert O.meno_class(dict(final, status="draft"))[0] == "post_late"


def test_tumour_markers_have_their_own_reference_list(db):
    u = users(db)
    assert [a["name"] for a in O.lab_ranges(db.setting)] == ["CA-125", "HE4"]
    assert all(a["low"] == "" and a["high"] == "" for a in O.lab_ranges(db.setting))     # no invented limits
    with pytest.raises(TL.LabError):
        TL.save_ranges(db.set_setting, u["gin"], O.lab_ranges(db.setting), O.LAB_KEY)       # Administrator only
    rows = O.lab_ranges(db.setting)
    rows[0]["high"] = "35"
    TL.save_ranges(db.set_setting, u["admin"], rows, O.LAB_KEY)
    assert O.lab_ranges(db.setting)[0]["high"] == "35"
    assert [a["id"] for a in TL.ranges(db.setting)][:2] == ["tsh", "ft4"]             # the thyroid list is untouched
    s = O.OradsStore(db.conn)
    r = complete(rep())
    r["lab"] = TL.form_rows([], O.lab_ranges(db.setting))
    r["lab"][0]["value"] = "120"
    stored = s.save(r, u["gin"])
    assert [x["id"] for x in stored["lab"]] == ["ca125"] and stored["lab"][0]["high"] == "35"  # range kept in the row
    assert O.category({"kind": "dermoid", "size_mm": "40"}, stored)[0] == 2                   # no interpretation
    assert "Tumorski markeri: CA-125 120 U/mL (< 35) ↑." in O.report_text(stored)


def test_risk_setting_is_off_by_default(db):
    assert not O.show_risk(db)
    db.set_setting(O.RISK_KEY, "1")
    assert O.show_risk(db)
    assert not O.show_risk(object())
    assert date.fromisoformat(EXAM)
