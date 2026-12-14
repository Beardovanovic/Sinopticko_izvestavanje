"""CAP templates checked item by item against the CAP PDFs (third B of the rules recheck group, 14 Dec 2026):
the 27 digestive and 10 head-and-neck templates, read whole from /mnt/project-files/smernice/cap/.
Report: /mnt/project-files/provera-pravila/cap-b.md.

What the converter got wrong and the check fixed, pinned here so it cannot come back:
- a margin-distance or size block was a header plus REQUIRED "Specify in cm / mm / Other" questions; now ONE question
  that carries the header's wording and whether CAP requires it;
- "pT / pN not assigned" carried no category, "subgroup cannot be determined" lost its pT4 / pN2 / pN3;
- histologic type split into a header plus REQUIRED per-group questions; now one required group selector and each
  group's list shows only for the selected group (coordinator's rule of 14 Dec 10:16 / 10:20);
- junk REQUIRED items made from CAP group titles (stomach "carcinoma", mucosal melanoma / salivary pT groups, salivary
  "Other" type) were folded into the list they belong to; drafts started on the old template still open and print."""
import json
from pathlib import Path

import pytest

from sinoptik import engine
from sinoptik import template_versions as tv

ROOT = Path(__file__).resolve().parents[1] / "protocols"

FILES = """cap_ampulla cap_anus_bx_tde cap_anus cap_appendix_net cap_appendix cap_bileductde cap_bileductih cap_bileductph
cap_colorectal_bmk cap_colorectal_bx cap_colorectal_net kolon_rektum_resekcija cap_dna_mmr_bmk cap_duodamp_net cap_esophagus
cap_gist_bmk cap_gist_bx cap_gist cap_gallbladder cap_jejunum_ileum_net cap_liver_hcc cap_panc_endo cap_panc_exo
cap_small_int cap_stomach_net cap_stomach cap_gastric_her2biomarker17_1001 cap_hn_bmk cap_hn_hpv_assoc_oropharynx_res
cap_hn_hpv_ind_oropharynx_hypopharynx cap_hn_larynx cap_hn_mucosalmelanoma_res cap_hn_nasal cap_hn_nasopharynx_res
cap_hn_oral cap_hn_salivary_res cap_hn_skin_cutaneous""".split()

# templates whose type (or procedure / site) list became one group selector
SELECTORS = {
    "bileductih": ["histologic_type"],
    "hn_larynx": ["histologic_type"],
    "hn_nasal": ["histologic_type"],
    "hn_nasopharynx_res": ["histologic_type"],
    "hn_oral": ["histologic_type"],
    "hn_skin_cutaneous": ["histologic_type"],
    "hn_salivary_res": ["procedure", "tumor_site"],
}


def _raw(name):
    return json.loads((ROOT / f"{name}.json").read_text(encoding="utf-8"))


RAW = {n: _raw(n) for n in FILES}
IDS = [RAW[n]["id"] for n in FILES]


@pytest.fixture(scope="module")
def P():
    return engine.load_all(str(ROOT))


def _num(item, opt, value):
    return {item: opt, f"{item}:{opt}": value}


def _sug(p, answers, item):
    s = p.suggestions(answers).get(item)
    return s[0] if s else None


def _code(p, answers, item):
    oid = _sug(p, answers, item)
    return p.item(item).option(oid).code if oid else None


# ------------------------------------------------------------------ every checked template
@pytest.mark.parametrize("name", FILES)
def test_marked_checked(name):
    d = RAW[name]
    assert d["version"].endswith("-sr2"), d["version"]
    assert d["auto_converted"] is False


@pytest.mark.parametrize("name", FILES)
def test_comment_is_optional(name):
    for s in RAW[name]["sections"]:
        for it in s["items"]:
            if it["id"] == "comment":
                assert not it.get("required"), name


@pytest.mark.parametrize("name", FILES)
def test_stage_codes(name):
    """"Not assigned" is no category; "subgroup cannot be determined" keeps its main category."""
    for s in RAW[name]["sections"]:
        for it in s["items"]:
            if it.get("show_if") == {"item": "pt_category", "in": []}:
                continue                                    # hidden legacy item (HPV-independent oropharynx)
            for o in it.get("options", []):
                en = o.get("label_en") or ""
                if "not assigned" in en or "nije dodeljen" in (o.get("label") or ""):
                    assert not o.get("code"), (name, it["id"], o["id"])
                if "subgroup cannot" in en or "subcategory cannot" in en:
                    assert o.get("code") == en.split(" ")[0], (name, it["id"], o["id"])


@pytest.mark.parametrize("name", FILES)
def test_no_split_specify_questions(name):
    """The margin / size blocks are one question each, worded as the CAP question, not "Specify in mm"."""
    for s in RAW[name]["sections"]:
        for it in s["items"]:
            assert not (it.get("label_en") or "").startswith("Specify in "), (name, it["id"])


def test_every_template_loads_and_renders(P):
    for pid in IDS:
        p = P[pid]
        p.missing_required({})
        p.render_text({})
        p.suggestions({})


# ------------------------------------------------------------------ group selector pattern
@pytest.mark.parametrize("pid", sorted(SELECTORS))
def test_group_selector(P, pid):
    p = P[pid]
    for sel in SELECTORS[pid]:
        groups = [o.id for o in p.item(sel).options]
        missing = {m.id for m in p.missing_required({})}
        assert sel in missing
        assert not missing & set(groups), "with no group chosen only the selector is asked"
        for g in groups:
            assert p.item(g).show_if == {"item": sel, "in": [g]}
            ans = {sel: [g] if p.item(sel).type == "multi" else g}
            assert p.is_visible(p.item(g), ans)
            if p.item(g).required:
                assert g in {m.id for m in p.missing_required(ans)}
            for other in groups:
                if other != g:
                    assert not p.is_visible(p.item(other), ans)


def test_old_group_answer_comes_back_when_group_is_ticked(P):
    p = P["hn_larynx"]
    old = {"neuroendocrine": "neuroendocrine_tumor_grade_1"}       # draft from before the selector existed
    assert not p.is_visible(p.item("neuroendocrine"), old)
    now = dict(old, histologic_type="neuroendocrine")
    assert p.is_visible(p.item("neuroendocrine"), now)
    assert "neuroendocrine" not in {m.id for m in p.missing_required(now)}


# ------------------------------------------------------------------ removed junk items: old drafts still work
REMOVED = {
    "stomach": {"carcinoma": "other_histologic_type_not_list"},
    "hn_mucosalmelanoma_res": {"pt3": "limited_to_mucosa_and_or_submu", "pt4a": "bone", "pt4b": "dura",
                               "other": "cannot_be_determined"},
    "hn_salivary_res": {"other_2": "carcinoma_type_cannot_be_deter", "pt3": "extraparenchymal_soft_tissue",
                        "pt4a": "facial_nerve", "pt4b": "skull_base", "other_3": "other"},
}


@pytest.mark.parametrize("pid", sorted(REMOVED))
def test_old_draft_with_removed_items(P, pid):
    p = P[pid]
    old_answers = dict(REMOVED[pid])
    for iid in old_answers:
        assert _safe_item(p, iid) is None
    p.render_text(old_answers)
    p.missing_required(old_answers)
    p.suggestions(old_answers)
    # the template-versions screen lists the answers the new template can no longer show
    stub = {"sections": [{"id": "x", "title": "Tumor", "items": [
        {"id": iid, "label": iid, "type": "choice", "options": [{"id": oid, "label": oid}]}
        for iid, oid in old_answers.items()]}]}
    rows = tv.orphan_answers(old_answers, stub, tv.canonical(p))
    assert {r["item"] for r in rows} == set(old_answers)
    assert all(r["why"] == "stavka je uklonjena" for r in rows)
    tv.diff(stub, tv.canonical(p))


def _safe_item(p, iid):
    try:
        return p.item(iid)
    except Exception:
        return None


@pytest.mark.parametrize("pid", sorted(REMOVED))
def test_removed_options_live_on(P, pid):
    """Each option of a removed junk item is now an option of the list it belongs to."""
    p = P[pid]
    all_opts = {(it.id, o.id) for it in p.items() for o in it.options}
    home = {"stomach": "histologic_type", "hn_mucosalmelanoma_res": "tumor_extent"}.get(pid)
    for iid, oid in REMOVED[pid].items():
        assert _safe_item(p, iid) is None
        where = home or ("histologic_type" if iid == "other_2" else "macroscopic_tumor_extent")
        assert (where, oid) in all_opts, (pid, iid, oid)


# ------------------------------------------------------------------ template by template
def test_stomach_types(P):
    p = P["stomach"]
    ids = [o.id for o in p.item("histologic_type").options]
    assert "mixed_adenocarcinoma_neuroendo_2" in ids and "other_histologic_type_not_list" in ids
    c = p.item("cohesive_cellular_histological_component")
    assert c.show_if == {"item": "adenocarcinoma_classification", "in": ["mixed_carcinoma_and_signet_rin"]}


def test_gastric_her2_probe_assay(P):
    p = P["cp_gastric_her2biomarker17_1001"]
    it = p.item("ish_probe_assay")
    assert it is not None and len(it.options) == 2


def test_hpv_independent_pt4(P):
    p = P["hn_hpv_ind_oropharynx_hypopharynx"]
    codes = {o.code for o in p.item("pt_category_2").options}
    assert {"pT4a", "pT4b", "pT4"} <= codes
    legacy = p.item("does_not_constitute_invasion_of_larynx")
    assert not legacy.required
    assert not p.is_visible(legacy, {"pt_category": "hpv_independent_oropharynx"})


def test_mucosal_melanoma_extent_is_one_list(P):
    p = P["hn_mucosalmelanoma_res"]
    it = p.item("tumor_extent")
    assert it.type == "multi" and not it.required
    txt = p.render_text({"tumor_extent": ["cartilage", "bone"]})
    assert "(pT4a)" in txt


def test_salivary_extent_and_type(P):
    p = P["hn_salivary_res"]
    ext = p.item("macroscopic_tumor_extent")
    assert ext.type == "multi"
    assert {"no_gross_extraparenchymal_exte", "extraparenchymal_soft_tissue", "facial_nerve", "skull_base"} <= \
        {o.id for o in ext.options}
    a = dict(_num("tumor_size", "greatest_dimension_in_centimet", "35"),
             macroscopic_tumor_extent=["no_gross_extraparenchymal_exte"])
    assert _code(p, a, "pt_category") == "pT2"
    a["macroscopic_tumor_extent"] = ["facial_nerve"]
    assert _sug(p, a, "pt_category") is None          # no size-based pT when the tumour goes beyond the gland


def test_oral_tumour_bed_block(P):
    p = P["hn_oral"]
    bed = {"tumor_bed_margin_status": "tumor_bed_margins_assessed"}
    assert "item" in {m.id for m in p.missing_required(bed)}
    assert p.item("item").label == p.item("tumor_bed_margin_status_for_non_invasive").label
    assert p.is_visible(p.item("specify_in_millimeters_4"), dict(bed, item="all_tumor_bed_margins_negative"))
    assert not p.item("specify_in_millimeters_4").required


# ------------------------------------------------------------------ decision paths (pT examples at the borders)
def test_oral_pt_by_size_and_doi(P):
    p = P["hn_oral"]

    def pt(size, doi):
        a = dict(_num("tumor_size", "greatest_dimension_in_centimet", size),
                 **_num("tumor_depth_of_invasion", "specify_depth_in_millimeters", doi))
        return _code(p, a, "doi_is_depth_of_invasion_and_not_tumor_t")
    assert pt("20", "5") == "pT1"
    assert pt("20", "6") == "pT2"
    assert pt("25", "10") == "pT2"
    assert pt("25", "12") == "pT3"
    assert pt("45", "10") == "pT3"
    assert pt("45", "11") == "pT4a"


def test_stomach_net_pt_border(P):
    p = P["stomach_net"]
    base = {"tumor_extent": "invades_submucosa"}
    assert _code(p, dict(base, **_num("tumor_size", "greatest_dimension_in_centimet", "10")), "pt_category") == "pT1"
    assert _code(p, dict(base, **_num("tumor_size", "greatest_dimension_in_centimet", "11")), "pt_category") == "pT2"


def test_hpv_associated_pt_border(P):
    p = P["hn_hpv_assoc_oropharynx_res"]
    for size, want in (("20", "pT1"), ("21", "pT2"), ("40", "pT2"), ("41", "pT3")):
        assert _code(p, _num("tumor_size", "greatest_dimension_in_centimet", size), "pt_category") == want, size


def test_skin_pt_by_size_and_depth(P):
    p = P["hn_skin_cutaneous"]
    sz = lambda v: _num("tumor_size", "greatest_dimension_in_centimet", v)
    assert _code(p, sz("20"), "pt_category") == "pT1"
    assert _code(p, sz("40"), "pt_category") == "pT2"
    assert _code(p, sz("41"), "pt_category") == "pT3"
    deep = dict(sz("15"), **_num("tumor_depth_of_invasion", "specify_depth_in_millimeters", "7"))
    assert _code(p, deep, "pt_category") == "pT3"


# every item id the check removed (merged margin/size blocks, split mitotic-rate blocks, junk group items):
# a draft that still holds answers under them opens, prints and gets suggestions without error
ALL_REMOVED = {
 "ampulla": [
  "specify_in_millimeters",
  "other"
 ],
 "anus_bx_tde": [
  "specify_in_millimeters",
  "other",
  "specify_in_millimeters_2",
  "other_2"
 ],
 "anus": [
  "specify_in_millimeters",
  "other"
 ],
 "appendix_net": [
  "mitotic_rate_and_or_ki_67_labeling_index",
  "mitotic_rate",
  "mitotically_active_part_of_the_tumor_e_g",
  "power_fields_and_divide_the_resulting_nu",
  "specify_in_millimeters",
  "other"
 ],
 "appendix": [
  "specify_in_millimeters",
  "other"
 ],
 "bileductde": [
  "specify_in_millimeters",
  "other"
 ],
 "bileductih": [
  "specify_in_millimeters",
  "other_2"
 ],
 "bileductph": [
  "specify_in_millimeters",
  "other"
 ],
 "colorectal_bx": [
  "other",
  "other_2"
 ],
 "colorectal_net": [
  "mitotic_rate_and_or_ki_67_labeling_index",
  "mitotic_rate",
  "mitotically_active_part_of_the_tumor_e_g",
  "power_fields_and_divide_the_resulting_nu",
  "specify_in_millimeters",
  "other"
 ],
 "duodamp_net": [
  "mitotic_rate_and_or_ki_67_labeling_index",
  "specify_in_millimeters",
  "other"
 ],
 "esophagus": [
  "specify_in_millimeters",
  "other"
 ],
 "gist": [
  "specify_in_millimeters",
  "other"
 ],
 "gallbladder": [
  "specify_in_millimeters",
  "other",
  "specify_in_millimeters_2",
  "other_2"
 ],
 "jejunum_ileum_net": [
  "mitotic_rate_and_or_ki_67_labeling_index",
  "mitotic_rate",
  "mitotically_active_part_of_the_tumor_e_g",
  "power_fields_and_divide_the_resulting_nu",
  "specify_in_millimeters",
  "other"
 ],
 "liver_hcc": [
  "specify_in_millimeters",
  "other"
 ],
 "panc_endo": [
  "mitotic_rate_and_or_ki_67_labeling_index",
  "specify_in_millimeters",
  "other"
 ],
 "panc_exo": [
  "specify_in_millimeters",
  "other"
 ],
 "small_int": [
  "specify_in_millimeters",
  "other_2"
 ],
 "stomach_net": [
  "mitotic_rate_and_or_ki_67_labeling_index",
  "mitotic_rate",
  "mitotically_active_part_of_the_tumor_e_g",
  "power_fields_and_divide_the_resulting_nu",
  "specify_in_millimeters",
  "other"
 ],
 "stomach": [
  "carcinoma",
  "specify_in_millimeters",
  "other"
 ],
 "hn_mucosalmelanoma_res": [
  "pt3",
  "pt4a",
  "pt4b",
  "other"
 ],
 "hn_salivary_res": [
  "other_2",
  "pt3",
  "pt4a",
  "pt4b",
  "other_3"
 ]
}


@pytest.mark.parametrize("pid", sorted(ALL_REMOVED))
def test_drafts_with_any_removed_id(P, pid):
    p = P[pid]
    old = {iid: "x" for iid in ALL_REMOVED[pid]}
    for iid in ALL_REMOVED[pid]:
        assert _safe_item(p, iid) is None
    p.render_text(old)
    p.missing_required(old)
    p.suggestions(old)
    rows = tv.orphan_answers(old, None, tv.canonical(p))
    assert rows == []          # unknown to both versions: ignored, the answers stay stored in the case
