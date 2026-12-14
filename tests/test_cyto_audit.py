"""Cytology templates checked against the WHO cytopathology reporting-system books, read whole on 14 Dec 2026
(thread "Check cytology templates against WHO books"; text copies in the project's smernice/ostalo/, report in
provera-pravila/citologija.md). Every decision path the books fix is written here as an executable case:

- WHO Lung 2022, Tables 1.04 (sputum, bronchial washing, bronchial brushing) and 1.05 (FNAB): ROM per specimen type;
- WHO Pancreaticobiliary 2022, Table 1.01 (pancreas FNAB) and Table 1.02 (bile duct brushing, no PaN-low/-high data);
- WHO Lymph Node, Spleen, and Thymus 2024, Table 1.04; ch 1.1.1.6: no ROM can be defined for spleen and thymus;
- WHO Soft Tissue, Table 1.01 (one harmonised table, six categories incl. STNUMP);
- all five books: one reason for a non-diagnostic result, the mandatory caveat for benign material that may not
  represent the lesion, the differential diagnosis for Atypical and Suspicious.

The risk of malignancy stays behind the Administrator setting cyto_print_rom (off by default); with it off nothing of
this is suggested or printed (tested at the end)."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import cyto  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
WHO = ("cy_lung", "cy_pancreatobiliary", "cy_lymph_node", "cy_soft_tissue", "cy_breast")


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


class _Settings:
    def __init__(self, **values):
        self.values = dict(values)

    def setting(self, key, default=None):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value


@pytest.fixture
def rom_on(protocols):
    cyto.load_settings(_Settings(**{cyto.ROM_KEY: "1"}), protocols)
    yield
    cyto.load_settings(_Settings(), protocols)


def rom(pid, category, **answers):
    return cyto.rom_text(pid, category, answers=dict(answers, category=category))


def suggestion(protocols, pid, **answers):
    return protocols[pid].suggestions(answers).get("rom_note", (None,))[0]


# ------------------------------------------------------------------ pancreaticobiliary (two clear errors fixed)
@pytest.mark.parametrize("category, figure", [
    ("nd", "5–25 %"), ("benign", "0–15 %"), ("atypical", "30–40 %"), ("pan_low", "5–20 %"), ("pan_high", "60–95 %"),
    ("suspicious", "80–100 %"), ("malignant", "99–100 %")])
def test_pancreas_fnab_table_1_01(category, figure):
    for procedure in ("eus_solid", "eus_cyst", "eus_fnb", "percutaneous", None):
        text = rom("cy_pancreatobiliary", category, procedure=procedure)
        assert f": {figure}." in text and "punkcija pankreasa" in text, (procedure, text)
    assert "0–14 %" not in rom("cy_pancreatobiliary", "atypical")           # frequency of the category, not its ROM
    assert "97–100 %" not in rom("cy_pancreatobiliary", "malignant")        # one study's range, not the estimate


@pytest.mark.parametrize("category, figure", [
    ("nd", "28–69 %"), ("benign", "26–55 %"), ("atypical", "25–77 %"), ("suspicious", "74–100 %"),
    ("malignant", "96–100 %")])
def test_bile_duct_brushing_table_1_02(category, figure):
    text = rom("cy_pancreatobiliary", category, procedure="bile_brush")
    assert f": {figure}." in text and "četkanje žučnih puteva" in text


def test_bile_duct_brushing_has_no_pan_figures():
    for category in ("pan_low", "pan_high"):
        text = rom("cy_pancreatobiliary", category, procedure="bile_brush")
        assert text.startswith("Preporuka (") and "%" not in text and "kriterijumi" in text
    assert "FISH" in rom("cy_pancreatobiliary", "atypical", procedure="bile_brush")


def test_pancreas_management_wording():
    assert "operabilnih" in rom("cy_pancreatobiliary", "pan_high")
    assert "preoperativna terapija" in rom("cy_pancreatobiliary", "suspicious")
    assert "kliničkom stadijumu" in rom("cy_pancreatobiliary", "malignant")


# ------------------------------------------------------------------ lymph node, spleen, thymus
@pytest.mark.parametrize("category, figure", [
    ("nd", "34 % (17–67 %)"), ("benign", "5 % (2–16 %)"), ("atypical", "65 % (29–77 %)"),
    ("suspicious", "93 % (88–100 %)"), ("malignant", "100 % (98–100 %)")])
def test_lymph_node_table_1_04(category, figure):
    for site in ("lymph_node", "other", None):
        assert f": {figure}." in rom("cy_lymph_node", category, specimen_site=site)


@pytest.mark.parametrize("site", ["spleen", "thymus"])
@pytest.mark.parametrize("category", ["nd", "benign", "atypical", "suspicious", "malignant"])
def test_spleen_and_thymus_get_no_rom(site, category):
    text = rom("cy_lymph_node", category, specimen_site=site)
    assert text.startswith("Preporuka (") and "%" not in text and "nije utvrđen" in text
    assert text.split(": ", 1)[1] == rom("cy_lymph_node", category).split("Preporuka: ", 1)[1]   # same advice


def test_lymph_node_excision_for_hodgkin_and_t_cell():
    assert "Hodžkinov ili T-ćelijski limfom" in rom("cy_lymph_node", "suspicious")
    assert "Hodžkinovog i T-ćelijskih limfoma" in rom("cy_lymph_node", "malignant")


# ------------------------------------------------------------------ lung: per specimen, none without one
LUNG = {
    "sputum": ("0–100 %", "0–42 %", "86–100 %", "100 %", "100 %"),
    "bronchial_wash": ("38–81 %", "38–42 %", "62–86 %", "83–100 %", "98–100 %"),
    "bronchial_brush": ("0–75 %", "32–38 %", "79–100 %", "75–100 %", "94–100 %"),
    "ebus": ("43–53 %", "19–64 %", "46–55 %", "75–88 %", "87–100 %"),
    "ttna": ("43–53 %", "19–64 %", "46–55 %", "75–88 %", "87–100 %"),
    "eus": ("43–53 %", "19–64 %", "46–55 %", "75–88 %", "87–100 %"),
}


@pytest.mark.parametrize("procedure", sorted(LUNG))
def test_lung_tables_1_04_and_1_05(procedure):
    for category, figure in zip(("nd", "benign", "atypical", "suspicious", "malignant"), LUNG[procedure]):
        assert f": {figure}." in rom("cy_lung", category, procedure=procedure), (procedure, category)


@pytest.mark.parametrize("procedure", ["bal", "other", None])
def test_lung_without_a_row_gives_advice_only(procedure):
    for category in ("nd", "benign", "atypical", "suspicious", "malignant"):
        text = rom("cy_lung", category, procedure=procedure)
        assert text.startswith("Preporuka (") and "%" not in text


def test_lung_management_wording():
    assert "3–6 meseci" in rom("cy_lung", "benign", procedure="ebus")
    assert "nije jedina osnova za lečenje" in rom("cy_lung", "suspicious", procedure="ebus")
    assert "drugo mišljenje" in rom("cy_lung", "atypical", procedure="sputum")
    assert "pre definitivnog lečenja" in rom("cy_lung", "malignant", procedure="bronchial_brush")


# ------------------------------------------------------------------ soft tissue Table 1.01
@pytest.mark.parametrize("category, figure", [
    ("nd", "30 % (9–42 %)"), ("benign", "2 % (0–4 %)"), ("atypical", "40 %"), ("stnump", "51 %"),
    ("suspicious", "68 % (71–80 %)"), ("malignant", "98 % (91–100 %)")])
def test_soft_tissue_table_1_01(category, figure):
    assert f": {figure}." in rom("cy_soft_tissue", category)


def test_soft_tissue_management_wording():
    assert "kompletna resekcija" in rom("cy_soft_tissue", "stnump")
    assert "duboke ili rastuće" not in rom("cy_soft_tissue", "stnump")     # not in the book
    assert "multidisciplinarnog tima" in rom("cy_soft_tissue", "malignant")


# ------------------------------------------------------------------ report items the books ask for
def _nd(p):
    return next(o.id for o in p.item("category").options if o.id in ("nd", "insufficient"))


@pytest.mark.parametrize("pid", WHO)
def test_reason_caveat_and_differential_shown_where_the_books_want_them(protocols, pid):
    p = protocols[pid]
    nd = _nd(p)
    reason, caveat, diff = p.item("nd_reason"), p.item("benign_caveat"), p.item("differential")
    assert p.is_visible(reason, {"category": nd}) and not p.is_visible(reason, {"category": "benign"})
    assert p.is_visible(caveat, {"category": "benign"}) and not p.is_visible(caveat, {"category": "malignant"})
    for cat in ("atypical", "suspicious"):
        assert p.is_visible(diff, {"category": cat})
    for cat in (nd, "benign", "malignant"):
        assert not p.is_visible(diff, {"category": cat})
    assert not any(i.required for i in (reason, caveat, diff))            # drafts of open cases stay valid
    text = p.render_text({"category": "benign", "benign_caveat": ["not_representative"]})
    assert "Materijal možda ne predstavlja leziju viđenu na imidžingu" in text


def test_soft_tissue_stnump_names_the_neoplasm(protocols):
    p = protocols["cy_soft_tissue"]
    assert p.is_visible(p.item("differential"), {"category": "stnump"})
    sub = p.item("sub_stnump")
    assert p.is_visible(sub, {"category": "stnump"}) and not p.is_visible(sub, {"category": "atypical"})
    assert {"dfsp", "imt", "afh", "myoepithelial", "pecoma", "sft"} <= {o.id for o in sub.options}


def test_new_sub_diagnoses(protocols):
    ids = lambda pid, item: {o.id for o in protocols[pid].item(item).options}  # noqa: E731
    assert {"nscc_fav_adeno", "nscc_fav_scc", "nscc_ne", "lymphoma"} <= ids("cy_lung", "sub_malignant")
    assert {"ipnb", "iopn", "itpn"} <= ids("cy_pancreatobiliary", "sub_pan")
    assert "pancreatoblastoma" in ids("cy_pancreatobiliary", "sub_malignant")
    assert "cholangitis" in ids("cy_pancreatobiliary", "sub_benign")
    assert {"lymphoma", "metastasis"} <= ids("cy_lymph_node", "sub_suspicious")
    assert "ct" in ids("cy_lymph_node", "procedure")
    lung = protocols["cy_lung"].item("sub_malignant")
    assert next(o for o in lung.options if o.id == "carcinoid").label.startswith("Dobro diferentovani neuroendokrini tumor, NOS")
    assert next(o for o in lung.options if o.id == "nsclc_nos").label.endswith("(NSCC-NOS)")


# ------------------------------------------------------------------ the notes say the same as the suggestions
@pytest.mark.parametrize("pid", WHO)
def test_note_b_figures_match_the_rom_table(protocols, pid, rom_on):
    b = protocols[pid].notes["B"]["text"]
    table = cyto.ROM[pid][1]
    for _cat, (figure, _advice) in table.items():
        if figure:
            assert figure in b, (pid, figure)
    assert "0–14 %" not in b and "97–100 %" not in b


def test_old_wrong_texts_are_gone(protocols, rom_on):
    assert "Objavljeni rizici maligniteta su iz radova pre izlaska knjige" not in protocols["cy_soft_tissue"].notes["B"]["text"]
    assert "Za slezinu i timus rizik maligniteta nije utvrđen." in protocols["cy_lymph_node"].notes["B"]["text"]


# ------------------------------------------------------------------ nothing of the risk shows with the setting off
@pytest.mark.parametrize("pid", WHO)
def test_rom_off_by_default(protocols, pid):
    cyto.load_settings(_Settings(), protocols)
    p = protocols[pid]
    assert suggestion(protocols, pid, category="malignant", procedure="ebus") is None
    assert "%" not in p.notes["B"]["text"] and "rizik maligniteta" not in p.notes["B"]["text"].lower()
    assert "Rizik maligniteta" not in p.render_text({"category": "malignant", "rom_note": "x"})


def test_suggestion_uses_the_case_answers(protocols, rom_on):
    s = suggestion(protocols, "cy_lymph_node", category="benign", specimen_site="spleen")
    assert s.startswith("Preporuka (") and "%" not in s
    s = suggestion(protocols, "cy_pancreatobiliary", category="atypical", procedure="bile_brush")
    assert "25–77 %" in s
    assert "46–55 %" in suggestion(protocols, "cy_lung", category="atypical", procedure="ttna")


# ------------------------------------------------------------------ breast: WHO 2026 (successor of Yokohama 2020)
@pytest.mark.parametrize("category, figure", [
    ("insufficient", "0–60,9 %"), ("benign", "0–11,7 %"), ("atypical", "13,0–40,0 %"), ("suspicious", "45,8–100 %"),
    ("malignant", "91,1–100 %")])
def test_breast_table_1_01(category, figure):
    text = rom("cy_breast", category)
    assert f": {figure}." in text and "(SZO 2026)" in text


def test_breast_template_follows_who_2026(protocols, rom_on):
    p = protocols["cy_breast"]
    assert "SZO 2026" in p.title and p.source.startswith("WHO Reporting System for Breast Cytopathology")
    assert [o.id for o in p.item("category").options] == ["insufficient", "benign", "atypical", "suspicious", "malignant"]
    assert "lečenje prema kliničkom stadijumu" in rom("cy_breast", "malignant")      # not "core biopsy before treatment"
    assert "ekscizi" in rom("cy_breast", "suspicious")
    b = p.notes["B"]["text"]
    for figure in ("0–60,9 %", "0–11,7 %", "13,0–40,0 %", "45,8–100 %", "91,1–100 %"):
        assert figure in b
    assert "7 grupa sa po najmanje 20 epitelnih ćelija" in p.notes["A"]["text"]
    sus = p.item("sub_suspicious")
    assert p.is_visible(sus, {"category": "suspicious"}) and not p.is_visible(sus, {"category": "malignant"})
    assert p.is_visible(p.item("nd_reason"), {"category": "insufficient"})
    labels = {o.id: o.label for o in p.item("sub_malignant").options}
    assert labels["nst"] == "Karcinom, nespecijalni tip (NST)" and "carcinoma_nos" in labels   # FNAB cannot prove invasion
    old = {"fibroadenoma", "fibrocystic", "cyst", "fat_necrosis", "mastitis", "lymph_node", "other"}
    assert old <= {o.id for o in p.item("sub_benign").options}                                # saved answers keep ids


# ------------------------------------------------------------------ one term for the first category (Bojan 14 Dec)
@pytest.mark.parametrize("pid, term", [
    ("cy_lung", "Nedijagnostički"), ("cy_pancreatobiliary", "Nedijagnostički"), ("cy_breast", "Nedijagnostički"),
    ("cy_lymph_node", "Insuficijentan"), ("cy_soft_tissue", "Insuficijentan")])
def test_first_category_uses_one_term(protocols, pid, term):
    """Every WHO book: a department chooses ONE of Insufficient / Inadequate / Non-diagnostic;
    the lymph node and soft tissue books discourage Non-diagnostic. Option ids stay as they were."""
    p = protocols[pid]
    first = p.item("category").options[0]
    assert first.id in ("nd", "insufficient") and first.label == term
    assert f"| {term} |" in p.notes["B"]["text"]
    if term == "Insuficijentan":
        assert "Nedijagnostički" not in p.notes["B"]["text"]
