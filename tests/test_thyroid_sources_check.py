"""The three sources Bojan uploaded on 13 Dec 2026 (answer to card Q5 of the recheck by test cases), each read whole:
ATA 2015 paediatric guideline (Francis et al., Thyroid 2015;25:716), ATA 2026 pregnancy and postpartum guideline
(Korevaar et al., Thyroid 2026;36:481) and The Bethesda System for Reporting Thyroid Cytopathology, 3rd ed. (Ali and
VanderLaan, 2023). Findings and quotations: /mnt/project-files/provera-pravila/tireoidea.md (section "Tri izvora od
13. decembra"); the files are in /mnt/project-files/smernice/tireoidea/.

Fixed here (clear differences from the text):
- Bethesda Table 1.1 VI: "High-grade follicular cell-derived non-anaplastic thyroid carcinoma" (the template said
  „Folikularni karcinom visokog gradusa”, which is another tumour) and "Carcinoma with mixed features (specify)" (missing).
- Bethesda Ch. 2 adequacy exceptions: atypia, solid nodules with inflammation (lymphocytic or granulomatous thyroiditis,
  abscess), abundant colloid.
- Bethesda Table 1.2: V and VI "lobectomy or near-total thyroidectomy"; footnote i (metastasis: surgery may not be
  indicated) in the note, under the Betezda badge at Nuklearna medicina and, from rules 9, in the printed line of an
  earlier Betezda V/VI entered by hand. Table 1.3 (children) added to note B. NIFTP: "When such NIFTP are suspected,
  they should be put in the FN diagnostic category, with a facultative comment".
- Calcitonin on screen: ATA 2026 "can increase as much as two to three times the upper limit of normal during pregnancy
  and remain elevated during the postpartum period, especially if breastfeeding"; ATA 2015 paediatric "calcitonin
  reference ranges in children have not yet been widely validated"."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import cyto  # noqa: E402
from sinoptik import thyroid as T  # noqa: E402
from sinoptik import thyroid_cytology as C  # noqa: E402
from sinoptik import thyroid_lab as TL  # noqa: E402
from sinoptik.engine import Protocol  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent / "protocols"
EU4 = {"composition": "solid", "echogenicity": "mild_hypo", "shape": "oval", "margin": "smooth", "foci": ["none"]}
EU5 = {"composition": "solid", "echogenicity": "marked_hypo", "shape": "oval", "margin": "smooth", "foci": ["none"]}


@pytest.fixture
def rom_off():
    before = cyto.ENABLED[cyto.ROM_KEY]
    cyto.ENABLED[cyto.ROM_KEY] = False
    yield
    cyto.ENABLED[cyto.ROM_KEY] = before


def _template() -> Protocol:
    return Protocol.load(str(ROOT / "cy_thyroid.json"))


def _f(n: int, base: dict, size: float, **extra) -> dict:
    f = T.new_nodule(n)
    f["values"] = {"lobe": ["right"], "third": ["middle"], **base, "size_mm": [str(size)] * 3, **extra}
    return f


def _exam(*nodules, age="52", status="draft", rules=None, lab=None, **answers) -> dict:
    r = T.blank("104242", "2026-12-13", "nm", "both")
    r["answers"] = {"age_years": age, "indication": "palpable", "cmp": "none", **answers}
    r["nodules"] = list(nodules)
    r["nodes"] = []
    r["status"] = status
    if lab is not None:
        r["lab"] = lab
    if rules is not None:                       # what NmStore._row gives for a report signed under older rules
        r["rules"] = rules
        for x in r["nodules"]:
            x["values"]["_rules"] = rules
    return r


def _ctn(value: str) -> list[dict]:
    return [dict(TL.row_from({"id": "ctn", "name": "Kalcitonin", "unit": "pg/mL", "high": "10"}), value=value)]


# ---------------------------------------------------------------- Bethesda 2023 names in the cytology template
def test_malignant_subtypes_follow_bethesda_table_1_1():
    vi = _template().item("sub_vi")
    labels = {o.id: o.label for o in vi.options}
    assert [o.id for o in vi.options] == ["ptc", "hgfdc", "mtc", "atc", "scc", "mixed", "meta", "lymphoma", "other"]
    assert labels["hgfdc"].startswith("Visokogradusni neanaplastični karcinom porekla folikulskih ćelija")
    assert "Folikularni karcinom" not in labels["hgfdc"]
    mixed = next(o for o in vi.options if o.id == "mixed")
    assert mixed.label == "Karcinom mešovitih obeležja (navesti)" and mixed.input == "text"


def test_a_case_with_mixed_features_prints_its_words():
    p = _template()
    text = p.render_text({"category": "vi", "sub_vi": "mixed", "sub_vi__text": "medularni i folikulski"})
    assert "Karcinom mešovitih obeležja" in text or "medularni i folikulski" in text


def test_adequacy_note_names_every_bethesda_exception():
    a = _template().notes["A"]["text"]
    for words in ("atipije", "Hashimoto", "granulomatozni", "apsces", "obilan koloid", "nedijagnostičkim"):
        assert words in a, words


def test_note_b_management_footnote_children_and_niftp(rom_off):
    b = _template().notes["B"]["text"]
    assert b.count("lobektomija ili skoro totalna tireoidektomija") == 2
    assert "metastaz" in b and "možda nije indikovana" in b
    assert "Deca (Betezda 2023" in b and "| III AUS | ponovna punkcija ili hirurška resekcija |" in b
    assert "| IV Folikularna neoplazma | hirurška resekcija |" in b
    assert "%" not in b and "rizik maligniteta" not in b.lower()            # Admin switch off: no percentage
    assert "posumnja na NIFTP" in b and "kategoriju IV" in b


def test_note_b_with_the_switch_on_shows_both_risk_columns(rom_off):
    p = _template()
    cyto.ENABLED[cyto.ROM_KEY] = True
    cyto.apply(p)
    b = p.notes["B"]["text"]
    assert "| VI Maligno | 97 % (97–100 %) |" in b and "| VI Maligno | 98 % (86–100 %) |" in b
    assert "Rizik maligniteta (deca)" in b


def test_rom_suggestion_names_near_total_thyroidectomy():
    assert cyto.rom_text("cy_thyroid", "v").endswith("Preporuka: Molekularno testiranje, lobektomija ili skoro totalna "
                                                     "tireoidektomija.")
    assert cyto.rom_text("cy_thyroid", "vi").endswith("Preporuka: Lobektomija ili skoro totalna tireoidektomija.")


# ---------------------------------------------------------------- Nuklearna medicina: Betezda V/VI line
@pytest.mark.parametrize("cat, roman", [("v", "V"), ("vi", "VI")])
def test_v_vi_line_under_the_badge_names_a_metastasis(cat, roman):
    r = _exam(_f(1, EU5, 15))
    f = dict(r["nodules"][0], final_eu=5)
    line = C.management_note(r, f, {"category": cat, "roman": roman, "label": "x"})
    assert line == f"Betezda {roman}: preporučuje se operacija (ETA 2023). {C.META_NOTE}"
    preg = _exam(_f(1, EU5, 15), pregnancy=["pregnant"], trimester="2")
    assert C.management_note(preg, f, {"category": cat, "roman": roman}).endswith(C.META_NOTE + " " + C.PREG_SURGERY)
    assert C.management_note(_exam(_f(1, EU5, 15), age="12"), f, {"category": cat, "roman": roman}) == ""
    for other in ("i", "ii", "iii", "iv"):
        assert C.META_NOTE not in C.management_note(r, f, {"category": other, "roman": "x"})


def test_earlier_betezda_vi_prints_the_metastasis_words_from_rules_9():
    """Whole examination: nodule 1 has an earlier Betezda VI entered by hand, nodule 2 none. Only nodule 1 gets the
    words, in both systems; a report signed under rules 8 keeps its line as signed."""
    exam = _exam(_f(1, EU5, 15, prior_bethesda="vi"), _f(2, EU4, 18))
    ev = T.evaluate(exam)
    for key in ("rec_eu", "rec_acr"):
        line = [t for k, t in ev[1][key] if k == T.SURGERY]
        assert line and line[0].startswith(T.PRIOR + "Betezda VI") and C.META_NOTE in line[0], (key, ev[1][key])
        assert not any(C.META_NOTE in t for _k, t in ev[2][key])
    assert T.RULES == 9 and T.blank()["rules"] == 9
    old = T.evaluate(_exam(_f(1, EU5, 15, prior_bethesda="vi"), status="final", rules=8))[1]
    assert any(k == T.SURGERY for k, _t in old["rec_eu"])
    assert not any(C.META_NOTE in t for _k, t in old["rec_eu"] + old["rec_acr"])


def test_earlier_betezda_v_child_gets_no_adult_line():
    ev = T.evaluate(_exam(_f(1, EU5, 15, prior_bethesda="v"), age="12"))[1]
    assert not any(C.META_NOTE in t for _k, t in ev["rec_eu"] + ev["rec_acr"])


# ---------------------------------------------------------------- calcitonin on screen
def test_raised_calcitonin_in_pregnancy_breastfeeding_and_children():
    base = T.lab_hints(_exam(_f(1, EU4, 18), lab=_ctn("35")))
    assert len(base) == 1 and C.META_NOTE not in base[0]
    assert T.CTN_PREGNANCY not in base[0] and T.CTN_CHILD not in base[0]
    preg = T.lab_hints(_exam(_f(1, EU4, 18), lab=_ctn("35"), pregnancy=["pregnant"], trimester="1"))
    assert preg == [base[0] + " " + T.CTN_PREGNANCY]
    feed = T.lab_hints(_exam(_f(1, EU4, 18), lab=_ctn("35"), pregnancy=["breastfeeding"]))
    assert feed == [base[0] + " " + T.CTN_PREGNANCY]
    child = T.lab_hints(_exam(_f(1, EU4, 18), lab=_ctn("35"), age="15"))
    assert child == [base[0] + " " + T.CTN_CHILD]
    assert T.lab_hints(_exam(_f(1, EU4, 18), lab=_ctn("5"), pregnancy=["pregnant"])) == []
    for hint in (T.CTN_PREGNANCY, T.CTN_CHILD):
        assert "%" not in hint and "pg/mL" not in hint
    text = T.report_text(_exam(_f(1, EU4, 18), lab=_ctn("35"), pregnancy=["pregnant"], trimester="1"))
    assert "2–3 puta" not in text                                                   # on screen only, never printed


# ---------------------------------------------------------------- Bojan's answers on cards S1-S3 (13 Dec 2026)
def _tsh(value: str) -> list[dict]:
    return [dict(TL.row_from({"id": "tsh", "name": "TSH", "unit": "mIU/L", "low": "0,4", "high": "4"}), value=value)]


@pytest.mark.parametrize("trimester, value, hint", [
    ("1", "0,25", None),                          # S2: 0.1-0.4 is normal in trimesters I-II (ATA 2026 Rec Table 1)
    ("2", "0,1", None),
    ("1", "0,05", "early"),
    ("2", "<0,01", "early"),
    ("3", "0,25", "pregnant"),                    # trimester III: the laboratory's range (ATA: non-pregnant suffices)
    ("", "0,25", "pregnant"),                     # trimester not given: the laboratory's range
])
def test_s2_low_tsh_in_early_pregnancy_means_below_0_1(trimester, value, hint):
    exam = _exam(_f(1, EU4, 18), lab=_tsh(value), pregnancy=["pregnant"], trimester=trimester)
    hints = T.lab_hints(exam)
    if hint is None:
        assert hints == []
    elif hint == "early":
        assert hints == [T.TSH_EARLY_PREGNANCY] and "Scintigrafija je kontraindikovana" in hints[0]
    else:
        assert len(hints) == 1 and hints[0].startswith("TSH ispod referentnog opsega") and "trudnoći" in hints[0]
    not_pregnant = T.lab_hints(_exam(_f(1, EU4, 18), lab=_tsh("0,25")))
    assert len(not_pregnant) == 1 and "scintigrafija pre punkcije" in not_pregnant[0]
    text = T.report_text(exam)
    assert "0,1 mU/L" not in text                                                  # on screen only


def test_s2_scintigraphy_done_or_no_nodule_gives_no_hint():
    assert T.lab_hints(_exam(lab=_tsh("0,05"), pregnancy=["pregnant"], trimester="1")) == []
    hot = _exam(_f(1, EU4, 18, scintigraphy="hot"), lab=_tsh("0,05"), pregnancy=["pregnant"], trimester="1")
    assert T.lab_hints(hot) == []


def test_s1_an_18_year_old_stays_an_adult():
    assert not T.is_child(_exam(_f(1, EU4, 18), age="18")) and T.is_child(_exam(_f(1, EU4, 18), age="17"))


def test_s3_child_tick_filled_from_the_order_and_children_table_used(rom_off):
    p = _template()
    item = p.item("age_group")
    assert [o.id for o in item.options] == ["child"] and not item.required
    order = {"answers": {"o_guidance": "Ultrazvuk"}, "nodule_n": 1}
    assert C.prefill(order, _exam(_f(1, EU4, 18), age="15"))["age_group"] == ["child"]
    assert "age_group" not in C.prefill(order, _exam(_f(1, EU4, 18), age="18"))
    assert set(C.prefill(order, _exam(_f(1, EU4, 18), age="15"))) <= set(C.PREFILLED)
    assert cyto.suggest_rom({"category": "iv", "age_group": ["child"]}, p) is None    # Admin switch off: nothing
    cyto.ENABLED[cyto.ROM_KEY] = True
    child = cyto.suggest_rom({"category": "iv", "age_group": ["child"]}, p)[0]
    adult = cyto.suggest_rom({"category": "iv"}, p)[0]
    assert child == "Rizik maligniteta (Betezda 2023, deca): 50 % (28–100 %). Preporuka: Hirurška resekcija."
    assert "odrasli" in adult and "Molekularno testiranje" in adult
    assert cyto.rom_text("cy_thyroid", "iii", child=True).endswith("Ponovna punkcija ili hirurška resekcija.")
    assert cyto.rom_text("cy_breast", "b1", child=True) == cyto.rom_text("cy_breast", "b1")  # thyroid only
    assert "Uzrast pacijenta: Mlađi od 18 godina" in p.render_text({"category": "iv", "age_group": ["child"]})
