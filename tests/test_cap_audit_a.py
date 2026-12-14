"""CAP audit, third A (14 Dec 2026): breast, gynaecology and urology templates checked item by item against the CAP
PDFs kept in /mnt/project-files/smernice/cap/ (report: /mnt/project-files/provera-pravila/cap-a.md).

What the tests pin:
- every checked template is marked "-sr2" and no longer "auto_converted"; its final "comment" item is optional;
- pTNM suffixes: every T / N suffix option id of every template is in calculators.T_SUFFIX / N_SUFFIX and prints;
- a "pT / pN not assigned" option carries no X code, and the pTNM line leaves that category out but stays well formed;
- urology "option B" (coordinator 14 Dec 10:16): the converter split one CAP question into one REQUIRED question per
  group; a new required selector now comes first, each group is shown (and required) only when ticked in it, and an old
  draft keeps its stored group answer, hidden until that group is ticked;
- the decision paths that were wrong in the converted files (prostate Gleason 8+ percentages and EPE location, testis
  mixed germ cell components, ureter / renal pelvis CIS margin list, urethra title line)."""
import re
from pathlib import Path

import pytest

from sinoptik import calculators as C
from sinoptik.engine import load_all

ROOT = Path(__file__).resolve().parents[1]
PS = load_all(ROOT / "protocols")

MINE = ("breast_bmk breast_dcis breast_dcis_bx breast_invasive_bx breast_invasive_res breast_phyllodes "
        "cervix cervix_bx gynecologic_bmk ovary_ft_perit trophoblast uterus uterus_sarc vagina vulva "
        "bladder bladder_bx_turbt kidney kidney_bx penis prostate prostate_needle_case_bx prostate_needle_specimen_bx "
        "prostate_turp testis testis_rpl ureterrenalpelvis_bx ureterrenalpelvis_res urethra urethra_bx").split()

# template -> {selector: groups}; urology option B
SELECTORS = {
    "bladder": {"histologic_type_groups": ("urothelial", "squamous", "glandular", "m_llerian", "neuroendocrine"),
                "histologic_grade_system": ("for_urothelial_carcinoma_other_variants",
                                            "for_squamous_cell_carcinoma_or_adenocarc", "other")},
    "bladder_bx_turbt": {"histologic_type_groups": ("urothelial", "squamous", "glandular", "m_llerian", "neuroendocrine"),
                         "histologic_grade_system": ("for_urothelial_carcinoma_other_subtypes",
                                                     "for_squamous_cell_carcinoma_or_adenocarc", "other")},
    "kidney": {"histologic_type_groups": ("clear_cell_tumors", "papillary_renal_tumors", "other")},
    "kidney_bx": {"histologic_type_groups": ("clear_cell_tumors", "papillary_renal_tumors", "other")},
    "penis": {"histologic_type_groups": ("histologic_type", "other_histologic_type")},
    "prostate": {"histologic_type_groups": ("glandular", "squamous", "neuroendocrine")},
    "prostate_needle_case_bx": {"histologic_type_groups": ("glandular", "squamous", "neuroendocrine")},
    "prostate_needle_specimen_bx": {"histologic_type_groups": ("glandular", "squamous", "neuroendocrine")},
    "prostate_turp": {"histologic_type_groups": ("glandular", "squamous", "neuroendocrine")},
    "testis": {"histologic_type_groups": ("the_germinoma_family_of_tumors", "mixed_germ_cell_tumors",
                                          "malignant_sex_cord_stromal_tumors")},
    "ureterrenalpelvis_bx": {"histologic_type_groups": ("urothelial", "squamous", "other"),
                             "histologic_grade_system": ("for_urothelial_carcinoma_other_variants", "other_2")},
    "ureterrenalpelvis_res": {"histologic_type_groups": ("urothelial", "squamous", "other"),
                              "histologic_grade_system": ("for_urothelial_carcinoma_other_subtypes", "other_2")},
    "urethra": {"tumor_site_groups": ("male_genital_organs", "female_genital_organs", "other"),
                "histologic_type_groups": ("urothelial", "squamous", "other_2"),
                "histologic_grade_system": ("for_urothelial_carcinoma_other_subtypes", "other_3"),
                "tumor_extent_groups": ("male", "female", "other_4")},
    "urethra_bx": {"tumor_site_groups": ("male", "female", "other"),
                   "histologic_type_groups": ("urothelial", "squamous", "other_2"),
                   "histologic_grade_system": ("for_urothelial_carcinoma_other_subtypes", "other_3"),
                   "tumor_extent_groups": ("male_2", "female_2", "other_4")},
}
OPTIONAL_SELECTORS = {("urethra", "tumor_site_groups")}          # CAP: +Tumor Site in the urethra resection
OLD_ONLY_GROUPS = {("testis", "mixed_germ_cell_tumors")}         # kept for old drafts; the new multi question is required


def visible_ids(p, a):
    return {it.id for _, it in p.visible_items(a)}


def missing_ids(p, a):
    return [it.id for it in p.missing_required(a)]


def reveal(p, item_id, a):
    """Answer the simple {"item": x, "in": [...]} show_if chain (item and section) that hides item_id."""
    it = p.item(item_id)
    for cond in (next(s.show_if for s in p.sections if it in s.items), it.show_if):
        if cond and "item" in cond and cond.get("in") and not p.is_visible(it, a):
            parent = p.item(cond["item"])
            reveal(p, parent.id, a)
            a[parent.id] = [cond["in"][0]] if parent.type == "multi" else cond["in"][0]
    return a


# ---------------------------------------------------------------- marking and comment
@pytest.mark.parametrize("pid", MINE)
def test_checked_template_marked_sr2(pid):
    p = PS[pid]
    assert p.version.endswith("-sr2"), p.version
    assert not p.auto_converted


@pytest.mark.parametrize("pid", MINE)
def test_final_comment_not_required(pid):
    p = PS[pid]
    comments = [it for it in p.items() if it.id == "comment"]
    assert comments, "template has no final comment item"
    assert not comments[0].required


# ---------------------------------------------------------------- pTNM suffixes and descriptors
def test_every_suffix_option_id_is_mapped():
    missing = []
    for pid, p in PS.items():
        for base, table in (("t_suffix", C.T_SUFFIX), ("n_suffix", C.N_SUFFIX)):
            for it in C.suffix_items(p, base):
                missing += [(pid, it.id, o.id) for o in it.options if o.id not in table]
    assert not missing


def _staged(pid, t_option=None, n_option=None, **extra):
    """Answers with one coded pT (and optionally pN) answer, every show_if parent filled in."""
    p = PS[pid]
    a = dict(extra)
    for letter, want in (("T", t_option), ("N", n_option)):
        if letter == "N" and want is None:
            continue
        for it in p.items():
            coded = [o for o in it.options if (o.code or "").startswith("p" + letter)]
            if not coded:
                continue
            reveal(p, it.id, a)
            if not p.is_visible(it, a):
                continue
            plain_codes = [o for o in coded if "(" not in o.code] or coded
            a[it.id] = want if want in [o.id for o in it.options] else plain_codes[-1].id
            break
    return p, a


@pytest.mark.parametrize("pid, suffix_item, option, expect", [
    ("bladder", "t_suffix", "multiple_primary_synchronous_t", "(m)"),
    ("urethra", "t_suffix", "multiple_primary_synchronous_t", "(m)"),
    ("prostate", "t_suffix", "multiple_primary_synchronous_t", "(m)"),
    ("breast_dcis", "n_suffix", "sentinel_node_evaluated_if_6_o", "(sn)"),
    ("breast_dcis", "n_suffix", "nodal_metastasis_confirmed_by", "(f)"),
    ("uterus", "n_suffix", "sentinel_node_procedure", "(sn)"),
    ("uterus", "n_suffix", "fna_or_core_biopsy", "(f)"),
    ("vulva", "n_suffix", "fna_or_core_needle_biopsy", "(f)"),
    ("cervix", "n_suffix", "item", "(sn)(i-)"),
    ("cervix", "n_suffix", "item_2", "(sn)(i+)"),
])
def test_suffix_prints(pid, suffix_item, option, expect):
    p, a = _staged(pid, n_option="__coded__")
    reveal(p, suffix_item, a)
    base = C.tnm_core(p, a)
    it = p.item(suffix_item)
    a[suffix_item] = [option] if it.type == "multi" else option
    core = C.tnm_core(p, a)
    assert core and expect in core, core
    letter = "T" if suffix_item == "t_suffix" else "N"
    assert re.search(letter + r"[0-9a-z]*" + re.escape(expect), core), core
    a[suffix_item] = ["not_applicable"] if it.type == "multi" else "not_applicable"
    assert C.tnm_core(p, a) == base and expect not in base


def test_vagina_descriptors_y_r_m():
    p, a = _staged("vagina")
    reveal(p, "tnm_descriptors", a)
    a["tnm_descriptors"] = ["y", "m"]
    core = C.tnm_core(p, a)
    assert core.startswith("ypT") and "(m)" in core, core
    a["tnm_descriptors"] = ["r"]
    assert C.tnm_core(p, a).startswith("rpT")


@pytest.mark.parametrize("pid", ["trophoblast", "uterus_sarc"])
def test_descriptor_y_prefix(pid):
    p, a = _staged(pid)
    reveal(p, "tnm_descriptors", a)
    a["tnm_descriptors"] = ["y"]
    assert C.tnm_core(p, a).startswith("yp")


# ---------------------------------------------------------------- "not assigned" carries no X code
def _not_assigned(o):
    return "not_assigned" in o.id or "not assigned" in (o.label_en or o.label or "").lower()


@pytest.mark.parametrize("pid", MINE)
def test_not_assigned_option_has_no_code(pid):
    bad = [(it.id, o.id, o.code) for it in PS[pid].items() for o in it.options if _not_assigned(o) and o.code]
    assert not bad


TNM_RE = re.compile(r"^r?y?p(T[0-9A-Za-z]*(\([A-Za-z+\-]+\))*)?(N[0-9A-Za-z]*(\([A-Za-z+\-]+\))*)?(M[0-9a-z]*)?$")


@pytest.mark.parametrize("pid", sorted(PS))
def test_tnm_line_well_formed_when_t_or_n_left_out(pid):
    """Every template: a "not assigned" pT (or pN) answer leaves its category out of the pTNM line; what is left starts
    with "p" once and has no "X", "None" or doubled letters."""
    p = PS[pid]
    t_items = [it for it in p.items() if any((o.code or "").startswith("pT") for o in it.options)]
    n_items = [it for it in p.items() if any((o.code or "").startswith("pN") for o in it.options)]
    if not t_items and not n_items:
        return
    for t_item in t_items or [None]:
        for n_item in n_items or [None]:
            for t_na in (True, False):
                a = {}
                for it, na in ((t_item, t_na), (n_item, not t_na)):
                    if it is None:
                        continue
                    reveal(p, it.id, a)
                    plain = [o for o in it.options if not o.code]
                    coded = [o for o in it.options if o.code]
                    a[it.id] = (plain[0] if na and plain else coded[-1]).id
                if not all(p.is_visible(it, a) for it in (t_item, n_item) if it is not None):
                    continue
                core = C.tnm_core(p, a)
                if core is None:
                    continue
                assert TNM_RE.match(core), (pid, a, core)
                assert "X" not in core and "None" not in core and "pp" not in core, core


def test_compact_tnm_leaves_category_out():
    assert C.compact_tnm("", "", "pN1", "") == "pN1"
    assert C.compact_tnm("", "pT2", "", "pM1") == "pT2M1"
    assert C.compact_tnm("y", "", "pN0", "") == "ypN0"


def test_urethra_pt_not_assigned_leaves_t_out():
    p = PS["urethra"]
    a = {"pt_category": "for_the_prostatic_urethra", "pt_category_3": "pt_not_assigned",
         "pn_category": "pn1_single_regional_lymph_node"}
    assert C.tnm_core(p, a) == "pN1"
    a["pt_category_3"] = "pt2_tumor_invades_the_prostati"
    assert C.tnm_core(p, a) == "pT2N1"


# ---------------------------------------------------------------- urology option B selectors
@pytest.mark.parametrize("pid", sorted(SELECTORS))
def test_selector_first_groups_hidden_until_ticked(pid):
    p = PS[pid]
    missing = missing_ids(p, {})
    for sel, groups in SELECTORS[pid].items():
        s = p.item(sel)
        assert s.required == ((pid, sel) not in OPTIONAL_SELECTORS)
        assert set(groups) <= {o.id for o in s.options}
        if s.required:
            assert sel in missing
        for g in [o.id for o in s.options]:
            assert g not in missing, f"{g} must not be asked before its group is ticked"
            assert g not in visible_ids(p, {})
            assert p.item(g).required or (pid, g) in OLD_ONLY_GROUPS


@pytest.mark.parametrize("pid", sorted(SELECTORS))
def test_old_draft_keeps_hidden_group_answer(pid):
    p = PS[pid]
    for sel, groups in SELECTORS[pid].items():
        g = groups[0]
        answer = p.item(g).options[0].id
        old = {g: answer}                                  # a draft saved before v0.150.0
        assert g not in visible_ids(p, old)
        assert old[g] == answer
        s = p.item(sel)
        ticked = dict(old, **{sel: [g] if s.type == "multi" else g})
        assert g in visible_ids(p, ticked)
        assert g not in missing_ids(p, ticked)            # its stored answer counts again
        assert sel not in missing_ids(p, ticked)


@pytest.mark.parametrize("pid", sorted(SELECTORS))
def test_selector_ticked_group_unanswered_is_missing(pid):
    p = PS[pid]
    for sel, groups in SELECTORS[pid].items():
        s = p.item(sel)
        a = {sel: [groups[0]] if s.type == "multi" else groups[0]}
        assert groups[0] in missing_ids(p, a)


def test_bladder_grade_suggestion_with_selectors():
    p = PS["bladder"]
    a = {"histologic_type_groups": ["urothelial"], "urothelial": "urothelial_carcinoma_micropapi",
         "histologic_grade_system": "for_urothelial_carcinoma_other_variants"}
    assert p.suggestions(a).get("for_urothelial_carcinoma_other_variants", ("",))[0] == "high_grade"


# ---------------------------------------------------------------- decision paths fixed in the converted files
GG8 = ("grade_group_4", "grade_group_4_2", "grade_group_4_3", "grade_group_5", "grade_group_5_2", "grade_group_5_3")


def test_prostate_pattern_4_5_percent_only_for_gleason_8_and_above():
    p = PS["prostate"]
    for gg in ("grade_group_1", "grade_group_2", "grade_group_3"):
        assert "if_gleason_score_is_greater_than_7_speci" not in visible_ids(p, {"grade": gg})
    for gg in GG8:
        assert "if_gleason_score_is_greater_than_7_speci" in visible_ids(p, {"grade": gg})


def test_prostate_epe_location_for_present_epe():
    p = PS["prostate"]
    for v, shown in (("not_identified", False), ("present_focal", True), ("present_nonfocal", True),
                     ("cannot_be_determined", False)):
        assert ("location_of_extraprostatic_extension" in visible_ids(p, {"extraprostatic_extension": v})) == shown


def test_testis_mixed_components_new_and_old():
    p = PS["testis"]
    sel = {"histologic_type_groups": ["mixed_germ_cell_tumors"]}
    assert "mixed_germ_cell_tumor_components" in missing_ids(p, sel)
    assert "mixed_germ_cell_tumors" not in missing_ids(p, sel)          # old single answer: optional
    old = dict(sel, mixed_germ_cell_tumors="mixed_germ_cell_tumor_seminoma")
    assert "mixed_germ_cell_tumors" in visible_ids(p, old)              # old draft still shows its answer
    new = dict(old, mixed_germ_cell_tumor_components=["mixed_germ_cell_tumor_seminoma",
                                                      "mixed_germ_cell_tumor_teratoma"])
    new["mixed_germ_cell_tumor_components:mixed_germ_cell_tumor_seminoma"] = "60"   # % per component (CAP)
    new["mixed_germ_cell_tumor_components:mixed_germ_cell_tumor_teratoma"] = "40"
    assert "mixed_germ_cell_tumors" not in visible_ids(p, new)
    assert not {"mixed_germ_cell_tumor_components", "mixed_germ_cell_tumors"} & set(missing_ids(p, new))


def test_utuc_cis_margin_list():
    p = PS["ureterrenalpelvis_res"]
    a = {"margin_status_for_carcinoma_in_situ_non": "carcinoma_in_situ_non_invasive_hg"}
    assert "margin_involved_by_carcinoma_in_situ_hg" in missing_ids(p, a)
    a["margin_involved_by_carcinoma_in_situ_hg"] = ["proximal_ureteral", "bladder_cuff"]
    a["margin_involved_by_carcinoma_in_situ_hg:proximal_ureteral"] = "fokalno"
    a["margin_involved_by_carcinoma_in_situ_hg:bladder_cuff"] = "en face"
    assert "margin_involved_by_carcinoma_in_situ_hg" not in missing_ids(p, a)
    old = {"margin_status_for_carcinoma_in_situ_non": "carcinoma_in_situ_non_invasive_2"}
    assert "margin_involved_by_carcinoma_in_situ_hg" not in visible_ids(p, old)


def test_urethra_bx_title_line_not_asked():
    p = PS["urethra_bx"]
    assert "this_case_summary_is_recommended_for_rep" not in visible_ids(p, {})
    assert "this_case_summary_is_recommended_for_rep" not in missing_ids(p, {})


@pytest.mark.parametrize("pid, items", [
    ("urethra", ("denoted_here", "denoted_here_2", "denoted_here_3", "specify_in_millimeters",
                 "specify_in_millimeters_2", "specify_in_centimeters", "specify_in_centimeters_2")),
    ("ureterrenalpelvis_res", ("specify_in_millimeters", "specify_in_centimeters_2")),
])
def test_optional_per_cap(pid, items):
    p = PS[pid]
    assert not [i for i in items if p.item(i).required]


# ---------------------------------------------------------------- shared code (Bojan's allow card, 14 Dec 13:21)
def test_konzilijum_her2_ish_reads_the_result_item():
    """The konzilijum list read the breast ISH heading (never has a value): HER2 ISH never showed."""
    from sinoptik import konzilijum as K
    a = {"test_performed": ["her2_by_in_situ_hybridization"], "ratio_less_than_2_0_and_less_than_4_0_he": "positive"}
    out = K.markers(PS, "breast_bmk", a)
    ish = [x for x in out if x.startswith("HER2 ISH:")]
    assert ish and "Pozitivan" in ish[0], out
    g = {"her2_in_situ_hybridization_testing_statu": "her2_in_situ_hybridization_tes",
         "number_of_observers_and_number_of_tumor": "negative"}
    assert any(x.startswith("HER2 ISH:") for x in K.markers(PS, "gynecologic_bmk", g))


def test_positivity_p53_every_abnormal_and_subclonal_answer_counts():
    """CAP nests the p53 patterns under plain parents (abnormal / subclonal_abnormal, added in v0.150.0): every
    abnormal or subclonal answer of the p53 questions must count in "Stope pozitivnosti"."""
    from sinoptik import positivity as P
    seen = 0
    for m in P.MARKERS:
        for s in m.sources:
            if s.cats is not P._P53:
                continue
            for pid in s.protocols:
                for o in PS[pid].item(s.item).options:
                    if o.id.startswith("subclonal"):
                        assert s.cats.get(o.id) == "subclonal", (pid, o.id)
                        seen += 1
                    elif o.id.startswith("abnormal"):
                        assert s.cats.get(o.id) == "aberrant", (pid, o.id)
    assert seen and P._P53["subclonal_abnormal"] == "subclonal"
