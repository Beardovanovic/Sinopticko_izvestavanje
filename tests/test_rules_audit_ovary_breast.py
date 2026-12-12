"""Rules audit by test cases (Bojan, 11 Dec 2026 23:20: "Go over all chats, artifacts, used pdf for guidelines ...").
Every decision path of O-RADS US v2022, O-RADS MRI and BI-RADS v2025 as the program runs it, checked on WHOLE
examinations (several lesions, both ovaries, exam-level fields, sizes at and 1 mm around every threshold, menopause at
the 12-month and 5-year boundaries, missing fields) against the ACR texts kept in
/mnt/project-files/smernice/jajnik-dojka/ (page or table named at each test). Report of the audit:
/mnt/project-files/provera-pravila/jajnik-dojka.md.

Where the program departs from the guideline text on purpose ("our reading", waiting for Bojan's answer on a card),
the test pins today's behaviour and says so; when he answers, the test changes with the code."""
from sinoptik import imaging as I
from sinoptik import orads as O

EXAM = "2026-12-10"
PRE, POST_EARLY, POST_LATE = "05.2026", "03.2024", "01.2019"


# ================================================================ O-RADS US v2022: helpers
def us(lmp=PRE, age="40", **answers) -> dict:
    r = O.blank("104242", EXAM, "gin")
    r["answers"] = dict({"age": age, "lmp": lmp, "technique": "tv", "adequacy": "adequate", "ascites": "none",
                         "peritoneal": "no"}, **answers)
    return r


def add(r, side="L", **values):
    x = O.new_lesion(len(r["lesions"]) + 1)
    x["values"] = dict({"side": side}, **values)
    r["lesions"].append(x)
    return x


def codes(r, x):
    return [c for c, _t in O.offered(r, x)]


def one(lmp=PRE, age="40", **values):
    r = us(lmp, age)
    return O.category(dict(values, side="R"), r)[0]


# ---------------------------------------------------------------- menopause (Assessment Categories, glossary; GC 4)
def test_menopause_boundaries_one_month_around_each_threshold():
    # exam 10.12.2026: 11 months = pre, 12 = early post, 59 = early, 60 = late ("≥1 year amenorrhea; early <5 yrs")
    assert [O.meno_class(us(lmp))[0] for lmp in ("01.2026", "12.2025", "01.2022", "12.2021")] == \
        ["pre", "post_early", "post_early", "post_late"]
    # the day counts when it is typed: one day short of 12 months is still premenopause
    assert O.meno_class(us("11.12.2025"))[0] == "pre" and O.meno_class(us("10.12.2025"))[0] == "post_early"
    # status unknown or uterus absent: age >50 post, >50 and <55 early, >=55 late (ACR ">50", so 50 = pre)
    ages = {a: O.meno_class(us("", str(a), meno_unknown=["yes"]))[0] for a in (50, 51, 54, 55)}
    assert ages == {50: "pre", 51: "post_early", 54: "post_early", 55: "post_late"}


# ---------------------------------------------------------------- every row of the risk table (Assessment Categories p.1)
def test_size_thresholds_one_millimetre_around_each():
    simple = {"kind": "uni", "fluid": "simple", "wall": "smooth"}
    assert [one(size_mm=s, **simple) for s in ("29", "30", "31")] == [1, 1, 2]          # follicle <=3 cm
    assert [one(POST_EARLY, size_mm=s, **simple) for s in ("30", "31")] == [2, 2]       # no follicle after menopause
    assert [one(size_mm=s, **simple) for s in ("99", "100", "101")] == [2, 3, 3]        # uni smooth >=10 cm = 3
    bi = {"kind": "bi", "wall": "smooth"}
    assert [one(size_mm=s, **bi) for s in ("99", "100")] == [2, 3]
    multi = {"kind": "multi", "wall": "smooth", "colour": "3"}
    assert [one(size_mm=s, **multi) for s in ("99", "100")] == [3, 4]                   # multi smooth >=10 cm, CS<4 = 4
    for kind in ("haemorrhagic", "dermoid", "endometrioma"):
        assert [one(size_mm=s, kind=kind) for s in ("99", "100")] == [2, 3]             # typical benign >=10 cm = 3
    for kind in ("paraovarian", "inclusion", "hydrosalpinx"):
        assert one(size_mm="250", kind=kind) == 2                                         # extraovarian: any size


def test_every_risk_row_with_solid_tissue_and_colour_score():
    solid = {"kind": "solid", "contour": "smooth", "size_mm": "40"}
    assert one(colour="1", **solid) == 3 and one(colour="1", shadow="yes", **solid) == 3
    assert one(colour="2", shadow="yes", **solid) == 3 and one(colour="3", shadow="no", **solid) == 4
    assert one(colour="4", shadow="yes", **solid) == 5 and one(colour="1", **dict(solid, contour="irregular")) == 5
    assert one(kind="uni_solid", papillary="pp_1_3", size_mm="40") == 4
    assert one(kind="uni_solid", papillary="pp_4", size_mm="40") == 5
    for kind in ("bi_solid", "multi_solid"):
        assert [one(kind=kind, colour=str(c), size_mm="40") for c in (1, 2, 3, 4)] == [4, 4, 5, 5]
    assert one(kind="uni", fluid="nonsimple", wall="irregular", size_mm="20") == 3   # unilocular irregular any size
    assert one(kind="bi", wall="irregular", size_mm="20") == 4                       # bilocular irregular any size
    assert one(kind="multi", wall="irregular", colour="1", size_mm="20") == 4
    assert one(kind="multi", wall="smooth", colour="4", size_mm="20") == 4


# ---------------------------------------------------------------- whole examinations (GC 3: the highest lesion leads)
def test_two_ovaries_several_lesions_the_highest_category_leads_and_each_keeps_its_own_advice():
    r = us(POST_EARLY, "58")
    a = add(r, "R", kind="dermoid", size_mm="30")
    b = add(r, "L", kind="uni", fluid="simple", wall="smooth", size_mm="31")
    c = add(r, "L", kind="multi", wall="smooth", colour="2", size_mm="45")
    assert [O.final_category(x, r) for x in (a, b, c)] == [2, 2, 3]
    assert O.report_category(r) == 3
    assert codes(r, b) == ["2_fu12", "2_surv"]                                          # post, simple >3 to <10 cm
    assert codes(r, c) == ["3", "3_surv"]
    assert "Ukupna kategorija O-RADS 3" in O.report_text(r)


def test_classic_benign_footnote_dagger_applies_to_every_line_that_carries_it():
    # Classic Benign Lesions table: dermoid <=3 cm "May consider follow-up US in 12 months†"; † = "If stable,
    # consider US follow-up at 24 months ... increased risk in endometriomas following menopause and those present
    # greater than 10 years" (the same footnote on the premenopausal endometrioma line).
    r = us()
    assert codes(r, add(r, kind="dermoid", size_mm="30")) == ["dermoid_small", "classic_surv"]
    assert codes(r, add(r, kind="dermoid", size_mm="31")) == ["dermoid", "classic_surv"]
    assert codes(r, add(r, kind="endometrioma", size_mm="40")) == ["endo_pre", "classic_surv", "endo_note"]
    late = us(POST_LATE, "62")
    assert codes(late, add(late, kind="endometrioma", size_mm="40")) == ["endo_post", "classic_surv", "endo_note"]


def test_haemorrhagic_cyst_by_menopause_and_five_centimetres():
    r = us()
    assert [codes(r, add(r, kind="haemorrhagic", size_mm=s)) for s in ("50", "51")] == [["haem_small"],
                                                                                        ["haem_large"]]
    early = us(POST_EARLY, "56")
    assert codes(early, add(early, kind="haemorrhagic", size_mm="40")) == ["haem_post"]
    late = us(POST_LATE, "64")
    assert O.final_category(add(late, kind="haemorrhagic", size_mm="40"), late) is None   # "should not occur"


def test_the_exam_level_fields_do_not_leak_into_another_exam_and_lesion_fields_stay_with_their_lesion():
    r1, r2 = us(pregnant=["yes"]), us()
    x1 = add(r1, kind="bi", wall="irregular", size_mm="40")
    x2 = add(r2, kind="bi", wall="irregular", size_mm="40")
    assert codes(r1, x1) == ["4", "modifier"] and codes(r2, x2) == ["4"]
    r = us()
    a = add(r, "R", kind="multi", wall="smooth", colour="4", size_mm="40")
    b = add(r, "L", kind="multi", wall="smooth", size_mm="40")                          # no colour score of its own
    assert O.final_category(a, r) == 4 and O.final_category(b, r) is None
    assert ("l2.colour" in {k for k, _t in O.missing(r)}) and "l1.colour" not in {k for k, _t in O.missing(r)}


# ---------------------------------------------------------------- departures from the text: wait for Bojan's card
def test_departure_inadequate_exam_turns_every_lesion_into_zero():
    # ACR O-RADS 0: "Lesion features relevant for risk stratification cannot be accurately characterized due to
    # technical factors" (a lesion-level reason). The program asks adequacy for the whole exam and then scores EVERY
    # lesion 0, even a well-seen irregular solid lesion (ACR: O-RADS 5). Our reading (orads-stavke.md, section 7).
    r = us(adequacy="inadequate")
    x = add(r, kind="solid", contour="irregular", colour="4", size_mm="60")
    assert O.final_category(x, r) == 0 and O.report_category(r) == 0


def test_departure_ascites_keeps_the_lesion_at_three_or_four_while_the_report_says_five():
    # Algorithm and Report Template (O-RADS 3 and 4 management): unexplained ascites / peritoneal nodules "upgrades
    # O-RADS 3 and 4 lesions to O-RADS 5". The program keeps the lesion's own 3/4 and its advice line, and adds 5 only
    # to the report category (our reading 13), so a low-risk advice line prints under ZAKLJUČAK O-RADS 5.
    r = us(ascites="ascites")
    x = add(r, kind="multi", wall="smooth", colour="2", size_mm="50")
    assert O.final_category(x, r) == 3 and O.report_category(r) == 5
    assert codes(r, x) == ["3", "3_surv"]


def test_gap_ovaries_not_seen_or_absent_have_no_not_applicable():
    # GC 2: "Most nonvisualized and all absent ovaries are classified as 'O-RADS: not applicable'". The form has no
    # such choice: with no lesion ticked the report says O-RADS 1 (normal ovary), or 0 when inadequate.
    r = us()
    r["no_lesions"] = True
    assert O.report_category(r) == 1
    assert not any("ne primenjuje" in o.label for o in O.ADEQUACY.options)


def test_gap_only_the_largest_diameter_no_average_linear_dimension_no_take_over():
    # GC 7 and the Report Template: three dimensions and the average linear dimension ([L+W+H]/3) for interval change;
    # Bojan's answer 21 (odgovori-pitanja.md): take over lesions from an earlier BRPIS report and calculate growth.
    assert O.SIZE.kind == "mm" and not hasattr(O, "average_linear")


# ================================================================ O-RADS MRI
def mr(lmp=PRE, age="40", **answers) -> dict:
    r = O.blank("104242", EXAM, "rad", kind=O.MR)
    r["answers"] = dict({"age": age, "lmp": lmp, "uterus": "present", "sequences": list(O.SEQ_ALL),
                         "contrast": "dce", "adequacy": "adequate", "ascites": "none", "peritoneal": "no"}, **answers)
    return r


def mscore(r, **values):
    return O.category(dict(values, side="R"), r)[0]


def test_mri_solid_tissue_by_time_intensity_curve_and_whole_exam():
    solid = {"mr_kind": "multi", "mr_solid": "yes", "mr_signal": "other", "size_mm": "60"}
    r = mr()
    assert [mscore(r, mr_tic=t, **solid) for t in ("low", "intermediate", "high")] == [3, 4, 5]
    assert mscore(r, mr_signal="dark", **{k: v for k, v in solid.items() if k != "mr_signal"}) == 2
    whole = mr()
    O_lesions = [dict(solid, mr_tic="low"), {"mr_kind": "uni", "mr_solid": "no", "mr_fluid": "simple",
                                             "mr_wall": "smooth", "size_mm": "40"}]
    for v in O_lesions:
        x = O.new_lesion(len(whole["lesions"]) + 1)
        x["values"] = dict(v, side="L")
        whole["lesions"].append(x)
    assert O.report_category(whole) == 3
    whole["answers"]["peritoneal"] = "yes"
    assert O.report_category(whole) == 5                          # peritoneal carcinomatosis: O-RADS MRI 5


def test_mri_mural_nodule_hint_follows_the_lexicon():
    # O-RADS MRI Lexicon, solid tissue: "Mural nodule: Enhancing solid component, measuring >3mm".
    assert "veći od 3 mm" in O.MR_SOLID.hint and "3 mm ili veći" not in O.MR_SOLID.hint


# ================================================================ BI-RADS v2025 (imaging centre)
def breast(modality="us", final="2", findings=(), **answers) -> dict:
    r = I.blank("104242", modality, "R", "2026-12-10", "rad")
    comp = {"us": {"us_pattern": "Heterogen"}, "mg": {"mg_density": I.MG_COMPOSITION[0].options[1]},
            "mr": {"mr_fgt": I.MR_COMPOSITION[0].options[1], "mr_bpe": I.MR_COMPOSITION[1].options[0]}}[modality]
    labels = dict(I.CATEGORIES)
    r["answers"] = dict({"ind_kind": "Dijagnostička obrada", "cmp": "Nema prethodnih pregleda",
                         "cat_final": labels[final], "rec": ["Biopsija (tkivna dijagnoza)"]}, **comp, **answers)
    for n, cat in enumerate(findings, 1):
        f = I.new_finding(n, "Masa")
        f["values"] = {"clock": "10 h", "finding_cat": labels[cat]}
        r["findings"].append(f)
    return r


def blocked(r) -> bool:
    return any("najsuspektnijeg" in t for _k, t in I.missing(r))


def test_final_category_is_never_below_the_most_suspicious_finding():
    assert blocked(breast(final="3", findings=("2", "4B")))
    assert not blocked(breast(final="4B", findings=("2", "4B")))
    assert not blocked(breast(final="5", findings=("3", "4C")))


def test_known_cancer_with_a_separate_suspicious_finding_may_be_four_or_five():
    # BI-RADS MRI 2013 p.142 (category 6): "In the event that the breast with known cancer has a separate suspicious
    # MRI finding that requires biopsy for diagnosis, the appropriate category 4 or 5 assessment should be rendered,
    # and this would be the overall assessment". v2025 What's New p.8: category 6 MAY also be used for additional
    # close findings (within 2 cm, extent not +2 cm, management unchanged) - the radiologist's call either way.
    assert not blocked(breast("mr", final="4A", findings=("6", "4A")))
    assert not blocked(breast("mr", final="5", findings=("6", "5")))
    assert not blocked(breast("mr", final="6", findings=("6", "4A")))     # additional close finding
    assert not blocked(breast("mg", final="6", findings=("6",)))
    assert blocked(breast("mg", final="3", findings=("6", "4A")))         # still never below the suspicious one


def test_no_risk_percentage_is_printed_on_the_report():
    # Standing rule (Bojan 9 Dec): no risk-of-malignancy percentage on any report by default.
    for final in ("3", "4A", "4B", "4C", "5"):
        text = I.report_text(breast(final=final, findings=(final,)))
        assert "PROCENA: BI-RADS" in text and "%" not in text, final


def test_category_six_management_is_the_v2025_wording():
    # v2025 summary forms: "Clinical follow-up with surgeon and/or oncologist, and definitive local therapy (usually
    # surgery) when clinically appropriate".
    assert "Klinička kontrola i konačno lokalno lečenje (BI-RADS 6)" in I.RECOMMENDATION[0].options


def test_lexicon_terms_follow_the_v2025_summary_forms():
    us_nml = {f.key: f.options for f in I.US_FINDINGS["Nemasena lezija"]}
    # US non-mass lesion (v2025 form C): distribution regional/focal/linear/segmental; echo hyperechoic/heterogeneous/
    # hypoechoic; posterior features none/enhancement/shadowing
    assert set(us_nml["us_nml_dist"]) == {"Fokalni", "Linearni", "Segmentni", "Regionalni"}
    assert set(us_nml["us_nml_echo"]) == {"Hipoehogen", "Heterogen", "Hiperehogen"}
    assert us_nml["us_nml_post"] == ("Bez", "Pojačanje", "Senka")
    # MRI implant location (v2025 form J): prepectoral / retropectoral
    impl = {f.key: f.options for f in I.MR_FINDINGS["Implantat"]}
    assert impl["mr_impl_pos"] == ("Prepektoralni", "Retropektoralni")
    # mammography mass shape lobulated is back, margin microlobulated is gone (v2025 form A)
    mg = {f.key: f.options for f in I.MG_FINDINGS["Masa"]}
    assert "Lobuliran" in mg["mg_shape"] and not any("ikrolob" in o for o in mg["mg_margin"])
