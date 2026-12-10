"""Own perinatal (fetus and newborn) and paediatric autopsy templates in the group „Obdukcija”.

Bojan, 10 Dec 2026: "You can add them." They behave like the adult CAP autopsy template: no ICD-O suggestion,
no organ check, no RFZO „Pregled” line, no Makroskopski opis box; whole-body lengths in cm, organ weights in g,
no name fields. They hold no reference ranges and calculate nothing."""
from pathlib import Path

import pytest

from sinoptik import gross, icdo, organ_check, rfzo_pregled, units
from sinoptik.engine import load_all

ROOT = Path(__file__).resolve().parents[1]
PERI, PED = "autopsy_perinatal", "autopsy_pediatric"


@pytest.fixture(scope="module")
def P():
    return load_all(ROOT / "protocols")


def test_both_templates_are_in_the_autopsy_group(P):
    peri, ped = P[PERI], P[PED]
    assert peri.title == "Obdukcija – perinatalna (fetus i novorođenče)"
    assert ped.title == "Obdukcija – pedijatrijska"
    for p in (peri, ped):
        assert p.category == p.kind == "Obdukcija"
        assert p.source.startswith("BRPIS – šablon za") and p.cap_file is None and not p.auto_converted
        assert p.render_text({}).startswith("OBDUKCIONI NALAZ")
    group = sorted(pid for pid, p in P.items() if p.category == "Obdukcija")
    assert group == ["autopsy_adult", "autopsy_adult_cns", PED, PERI]


def test_left_out_like_the_adult_autopsy(P):
    groups = organ_check.load_groups()
    for pid in (PERI, PED):
        p = P[pid]
        assert not icdo.applies(p) and not any(s.id == "icd_codes" for s in p.sections)
        assert not rfzo_pregled.applies(pid)
        assert groups.of(pid) is None and pid in groups.left_out
        assert not gross.applies(p) and not any(s.id == gross.SECTION_ID for s in p.sections)


def test_sections_follow_the_design(P):
    peri = [s.title for s in P[PERI].sections]
    assert peri == ["Identifikacija i saglasnost", "Klinički i akušerski podaci", "Fotografisanje i snimanje",
                    "Spoljašnji pregled – mere", "Spoljašnji pregled – opšti izgled i maceracija",
                    "Dismorfološki pregled po regijama", "Unutrašnji pregled po organskim sistemima", "Mase organa",
                    "Centralni nervni sistem", "Posteljica, pupčanik i plodovi ovojci", "Dodatna ispitivanja",
                    "Patohistološki nalaz", "Zaključak i uzrok smrti", "Komentari"]
    ped = [s.title for s in P[PED].sections]
    assert ped == ["Identifikacija i saglasnost", "Anamneza i okolnosti smrti", "Fotografisanje i snimanje",
                   "Spoljašnji pregled", "Unutrašnji pregled po organskim sistemima", "Mase organa",
                   "Centralni nervni sistem i oči", "Dodatna ispitivanja", "Patohistološki nalaz",
                   "Zaključak i uzrok smrti", "Komentari"]


def test_units_whole_body_in_cm_the_rest_in_mm_and_g(P):
    peri, ped = P[PERI], P[PED]
    for i in ("crown_heel_length", "crown_rump_length", "head_circumference", "chest_circumference",
              "abdominal_circumference"):
        assert peri.item(i).unit == "cm" and (PERI, i) in units.KEEP_CM
    for i in ("body_length", "head_circumference"):
        assert ped.item(i).unit == "cm" and (PED, i) in units.KEEP_CM
    assert peri.item("foot_length").unit == peri.item("cord_length").unit == "mm"
    assert peri.item("body_weight").unit == "g" and ped.item("body_weight").unit == "kg"
    for p in (peri, ped):
        weights = [it for it in p.items() if it.id.endswith("_weight") and it.id != "body_weight"]
        assert len(weights) >= 10 and all(it.unit == "g" for it in weights)
        assert "brain_weight" in {it.id for it in weights} and "heart_weight" in {it.id for it in weights}


def test_no_name_fields(P):
    for pid in (PERI, PED):
        for it in P[pid].items():
            ids = [it.id] + [o.id for o in it.options]
            labels = [it.label] + [o.label for o in it.options]
            assert not any("name" in i for i in ids), (pid, it.id)
            assert not any("Ime" in s or "prezime " in s for s in labels), (pid, it.id)
        ident = P[pid].item("unique_identifiers_reviewed")
        assert "hospital_patient_id" in [o.id for o in ident.options] and ident.hint == "bez imena i prezimena"


def test_no_reference_ranges_and_nothing_calculated(P):
    for pid in (PERI, PED):
        p = P[pid]
        assert not any(it.suggest or it.check or it.auto for it in p.items())
        a = {"body_weight": "2500", "crown_heel_length": "48", "heart_weight": "20", "brain_weight": "380"}
        assert p.suggestions(a) == {} and p.warnings(a) == {}


def test_only_the_few_essentials_are_required(P):
    assert [it.id for it in P[PERI].missing_required({})] == ["case_category", "mode_of_death", "cod_1a"]
    assert [it.id for it in P[PED].missing_required({})] == ["age_group", "cod_category", "cod_1a"]


def test_perinatal_questions_show_only_when_they_apply(P):
    p = P[PERI]

    def vis(a):
        return {it.id for _, it in p.visible_items(a)}
    assert not {"survival_time", "apgar", "resuscitation", "neonatal_course", "chorionicity", "twin_placenta"} & vis({})
    assert {"survival_time", "apgar", "resuscitation", "neonatal_course"} <= vis({"mode_of_death": "neonatal"})
    assert {"chorionicity", "twin_placenta"} <= vis({"plurality": "twin"})
    assert "brain_removal" not in vis({"cns_examined": "not_consented"})
    assert "brain_removal" in vis({"cns_examined": "examined"})


def test_paediatric_questions_show_only_when_they_apply(P):
    p = P[PED]

    def vis(a):
        return {it.id for _, it in p.visible_items(a)}
    sleep = {"sleep_surface", "position_placed", "position_found", "co_sleeping", "airway_covered", "wedging",
             "sleep_other", "risk_factors"}
    assert not sleep & vis({"age_group": "child"})
    assert sleep <= vis({"age_group": "infant"}) and sleep <= vis({"age_group": "neonate"})
    assert "san_diego" not in vis({"cod_category": "explained"})
    assert "san_diego" in vis({"cod_category": "sids"})


def test_perinatal_report_text(P):
    p = P[PERI]
    a = {"case_category": "stillbirth", "mode_of_death": "antepartum", "ga_weeks": "38", "ga_days": "2",
         "body_weight": "2950", "crown_heel_length": "49", "foot_length": "78", "maceration": "grade1",
         "int_heart": "unremarkable", "heart_weight": "21", "cord_insertion": "velamentous",
         "placenta_histology": ["fvm"], "placenta_histology:fvm": "globalna, visok stepen",
         "sum_malformation": "absent", "cod_1a": "Fetalna vaskularna malperfuzija posteljice"}
    assert p.missing_required(a) == []
    txt = p.render_text(a)
    for line in ("Vrsta slučaja: Mrtvorođenje", "Vreme nastanka smrti: Antepartalno (pre početka porođaja)",
                 "Telesna masa: 2950 g", "Teme–peta dužina: 49 cm", "Dužina stopala: 78 mm",
                 "Stepen maceracije: I – ljuštenje kože na manjim površinama", "Masa srca: 21 g",
                 "Pripoj pupčanika: Velamentozni", "Urođena anomalija: Nije nađeno",
                 "Uzrok smrti Ia (neposredni uzrok): Fetalna vaskularna malperfuzija posteljice",
                 "Prema: BRPIS – šablon za perinatalnu obdukciju"):
        assert line in txt, line
    assert "Srce i veliki krvni sudovi: Bez osobenosti (uobičajene građe, bez makroskopski vidljivih promena)" in txt
    assert "globalna, visok stepen" in txt


def test_paediatric_report_text(P):
    p = P[PED]
    a = {"age_group": "infant", "position_found": "prone", "body_weight": "6.4", "body_length": "64",
         "brain_weight": "720", "cod_category": "sids", "san_diego": "ib", "cod_1a": "Sindrom iznenadne smrti odojčeta"}
    assert p.missing_required(a) == []
    txt = p.render_text(a)
    for line in ("Uzrasna grupa: Odojče (do navršenih 12 meseci)", "Položaj u kome je dete pronađeno: Na stomaku",
                 "Telesna masa: 6,4 kg", "Telesna dužina ili visina: 64 cm", "Masa mozga: 720 g",
                 "Kategorija uzroka smrti: Sindrom iznenadne smrti odojčeta (SIDS)",
                 "Kategorija SIDS (San Diego definicija): IB", "Prema: BRPIS – šablon za pedijatrijsku obdukciju"):
        assert line in txt, line
