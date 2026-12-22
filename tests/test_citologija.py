"""Cytology templates (protocols/cy_*.json, category "Citologija")."""
import os
from pathlib import Path

import pytest

from sinoptik import cyto, nt_codes
from sinoptik.engine import CATEGORY_ORDER, CHOICE, load_all

ROOT = Path(__file__).resolve().parents[1]
CY = tuple(sorted(f.stem for f in (ROOT / "protocols").glob("cy_*.json")))


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


class _Settings:
    """Stands in for CaseDB's shared settings table."""
    def __init__(self, **values):
        self.values = dict(values)

    def setting(self, key, default=None):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value


@pytest.fixture
def switched_on(protocols):
    """Both Administrator settings on, for the tests of the data behind them; back off afterwards."""
    db = _Settings(**{cyto.ROM_KEY: "1", cyto.ICD10_KEY: "1"})
    cyto.load_settings(db, protocols)
    yield db
    cyto.load_settings(_Settings(), protocols)


def test_templates_load(protocols):
    assert cyto.CATEGORY in CATEGORY_ORDER
    found = sorted(pid for pid, p in protocols.items() if p.category == cyto.CATEGORY)
    assert found == sorted(CY)
    for pid in CY:
        p = protocols[pid]
        assert pid.startswith("cy_") and p.kind == "Citologija"
        assert p.sections[-1].id == nt_codes.SECTION_ID           # MKB-10 section as in nt_ templates
        assert not any(s.id == "icd_codes" for s in p.sections)    # no ICD-O section
        cat = p.item(cyto.CATEGORY_ITEM)
        assert cat.type == CHOICE and cat.required
        assert p.render_text({}).startswith("CITOLOŠKI NALAZ")


def test_every_category_has_rom_or_advice(protocols):
    assert set(CY) <= set(cyto.ROM)
    for pid in CY:
        p = protocols[pid]
        system, table = cyto.ROM[pid]
        assert {o.id for o in p.item(cyto.CATEGORY_ITEM).options} == set(table)
        for oid in table:
            assert cyto.rom_text(pid, oid)


def test_rom_and_codes_off_by_default(protocols):
    """Bojan, 2 Dec 2026: no risk of malignancy and no MKB-10 code in the cytology reports."""
    assert cyto.ENABLED == {cyto.ROM_KEY: False, cyto.ICD10_KEY: False}
    for pid in CY:
        p = protocols[pid]
        hidden = {s.id for s in p.sections if not p.is_visible(s, {})}
        assert hidden == {"rom_sec", nt_codes.SECTION_ID}, pid
        assert p.item("rom_note") and p.item("icd10")               # the data stays in the template
    t = protocols["cy_thyroid"]
    answers = {"category": "vi", "sub_vi": "ptc", "rom_note": "Rizik maligniteta: 97 %", "icd10": "C73"}
    assert not {"rom_note", "icd10"} & set(t.suggestions(answers))
    assert cyto.suggest_rom({"category": "vi"}, t) is None
    text = t.render_text(answers)
    assert "Rizik" not in text and "C73" not in text and "MKB" not in text
    assert "Papilarni karcinom" in text


def test_administrator_settings_turn_them_back_on(protocols):
    db = _Settings()
    cyto.load_settings(db, protocols)
    t = protocols["cy_thyroid"]
    try:
        cyto.set_enabled(db, cyto.ROM_KEY, True, protocols)
        assert db.values[cyto.ROM_KEY] == "1" and cyto.ENABLED[cyto.ICD10_KEY] is False
        assert "rom_note" in t.suggestions({"category": "iii"}) and "icd10" not in t.suggestions({"category": "iii"})
        cyto.set_enabled(db, cyto.ICD10_KEY, True, protocols)
        assert t.suggestions({"category": "vi", "sub_vi": "ptc"})["icd10"][0] == "C73"
        assert "C73" in t.render_text({"category": "vi", "sub_vi": "ptc", "icd10": "C73"})
        cyto.set_enabled(db, cyto.ROM_KEY, False, protocols)
        assert "rom_note" not in t.suggestions({"category": "iii"})
        with pytest.raises(KeyError):
            cyto.set_enabled(db, "other", True, protocols)
    finally:
        cyto.load_settings(_Settings(), protocols)
    assert not t.is_visible(t.sections[-1], {})


def test_settings_dialog_writes_the_shared_settings(protocols, tmp_path):
    """CY1: a tick writes nothing; „Sačuvaj” writes the changed switch with the user and an audit line; „Otkaži”
    leaves both as they were."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from sinoptik import audit_store
    from sinoptik.db import CaseDB
    from sinoptik.ui.cyto_settings import AUDIT_ACTION, CytologySettingsDialog
    QApplication.instance() or QApplication([])
    db = CaseDB(tmp_path / "c.db", protocols)

    class Admin:
        username = "admin"
    d = CytologySettingsDialog(db, protocols, user=Admin())
    try:
        assert not any(b.isChecked() for b in d.boxes.values())
        d.boxes[cyto.ICD10_KEY].setChecked(True)
        assert db.setting(cyto.ICD10_KEY) is None and not cyto.ENABLED[cyto.ICD10_KEY]    # nothing until Save
        d.save()
        assert db.setting(cyto.ICD10_KEY) == "1" and db.setting(cyto.ROM_KEY) is None
        assert cyto.ENABLED[cyto.ICD10_KEY] and not cyto.ENABLED[cyto.ROM_KEY]
        rows = db.conn.execute("SELECT user, snapshot, reason FROM audit WHERE action=?", (AUDIT_ACTION,)).fetchall()
        assert len(rows) == 1 and rows[0][0] == "admin" and "MKB-10" in rows[0][2] and "uključeno" in rows[0][2]
        assert "MKB-10" in audit_store.unpack(rows[0][1])
        d2 = CytologySettingsDialog(db, protocols, user=Admin())
        assert d2.boxes[cyto.ICD10_KEY].isChecked()
        d2.boxes[cyto.ICD10_KEY].setChecked(False)
        d2.reject()                                     # Otkaži
        assert db.setting(cyto.ICD10_KEY) == "1"
        d2.deleteLater()
    finally:
        cyto.load_settings(_Settings(), protocols)
        d.deleteLater()


def test_rom_suggestion_follows_category(protocols, switched_on):
    p = protocols["cy_thyroid"]
    assert "rom_note" not in p.suggestions({})
    text, _ = p.suggestions({"category": "iii"})["rom_note"]
    assert text == ("Rizik maligniteta (Betezda 2023, odrasli): 22 % (13–30 %). Preporuka: Ponovna punkcija, "
                    "molekularno testiranje, dijagnostička lobektomija ili praćenje.")
    assert "99 %" in protocols["cy_serous"].suggestions({"category": "mal"})["rom_note"][0]


def test_subcategories_follow_category(protocols):
    p = protocols["cy_thyroid"]
    shown = {it.id for _, it in p.visible_items({"category": "vi"})}
    assert "sub_vi" in shown and "sub_iii" not in shown and "ptc_subtype" not in shown
    shown = {it.id for _, it in p.visible_items({"category": "vi", "sub_vi": "ptc"})}
    assert "ptc_subtype" in shown
    s = protocols["cy_serous"]
    assert [it.id for it in s.missing_required({"specimen_site": "peritoneal", "category": "mal"})] == ["mal_type"]


def test_codes_follow_site(protocols):
    s = protocols["cy_serous"]
    base = {"category": "mal", "mal_type": "secondary", "mal_secondary": "adenocarcinoma"}
    assert nt_codes.collect(s, {**base, "specimen_site": "pleural_left"}, "icd10")[0][0] == "C78.2"
    assert nt_codes.collect(s, {**base, "specimen_site": "pelvic_washing"}, "icd10")[0][0] == "C78.6"
    meso = {"category": "mal", "mal_type": "primary", "mal_primary": "mesothelioma"}
    assert nt_codes.collect(s, {**meso, "specimen_site": "pleural_right"}, "icd10")[0][0] == "C45.0"
    assert nt_codes.collect(s, {**meso, "specimen_site": "peritoneal"}, "icd10")[0][0] == "C45.1"
    assert nt_codes.collect(s, {"category": "aus", "specimen_site": "peritoneal"}, "icd10")[0][0] == "R85.6"
    t = protocols["cy_thyroid"]
    assert nt_codes.collect(t, {"category": "vi", "sub_vi": "ptc"}, "icd10") == [("C73", "Papilarni karcinom štitaste žlezde")]
    assert nt_codes.collect(t, {"category": "i", "sub_i": "cyst_fluid"}, "icd10") == []


def test_all_codes_well_formed(protocols):
    for pid in CY:
        for it in protocols[pid].items():
            for o in it.options:
                if o.icd10:
                    assert nt_codes.ICD10_RE.match(o.icd10), (pid, it.id, o.id)


def test_codes_follow_site_in_other_templates(protocols):
    def first(pid, answers):
        return nt_codes.collect(protocols[pid], answers, "icd10")[0][0]
    if "cy_salivary" in protocols:
        assert first("cy_salivary", {"category": "vi", "specimen_site": "parotid_left"}) == "C07"
        assert first("cy_salivary", {"category": "iva", "specimen_site": "submandibular_right"}) == "D11.7"
    if "cy_urine" in protocols:
        assert first("cy_urine", {"category": "hguc", "procedure": "voided"}) == "C67.9"
        assert first("cy_urine", {"category": "hguc", "procedure": "upper_wash"}) == "C68.9"
    if "cy_other_fluid" in protocols:
        assert first("cy_other_fluid", {"category": "atypical", "specimen_site": "csf"}) == "R83.6"
    if "cy_pancreatobiliary" in protocols:
        assert first("cy_pancreatobiliary", {"category": "malignant", "sub_malignant": "pdac",
                                             "procedure": "bile_brush"}) == "C24.0"
        assert first("cy_pancreatobiliary", {"category": "pan_high", "procedure": "eus_cyst"}) == "D01.7"
        assert first("cy_pancreatobiliary", {"category": "pan_low", "procedure": "bile_brush"}) == "D13.5"
    if "cy_soft_tissue" in protocols:
        assert first("cy_soft_tissue", {"category": "stnump"}) == "D48.1"


def test_rom_only_where_verified():
    # no verified figure for these systems: management advice only (WHO lung 2022 and soft tissue books, read whole
    # 14 Dec 2026, give figures: lung per specimen type, none until one is chosen; soft tissue Table 1.01).
    # Urine has the Paris 2nd edition ROHM ranges since the literature check of 21 Dec 2026 (Wojcik 2026 Table 3).
    for pid in ("cy_cervix", "cy_anal", "cy_other_fluid"):
        if pid in cyto.ROM:
            assert all(rom is None for rom, _ in cyto.ROM[pid][1].values()), pid
            assert cyto.rom_text(pid, next(iter(cyto.ROM[pid][1]))).startswith("Preporuka (")
    assert cyto.rom_text("cy_lung", "malignant").startswith("Preporuka (")       # no specimen chosen: advice only


def test_bethesda_result_for_other_windows(protocols):
    p = protocols[cyto.THYROID]
    for o in p.item("category").options:                       # the helper's labels match the template
        roman, label = cyto.BETHESDA[o.id]
        assert o.label == f"{roman} – {label}"
    assert cyto.bethesda_result({}) is None and cyto.bethesda_result(None) is None
    assert cyto.bethesda_result({"category": "x"}) is None
    r = cyto.bethesda_result({"category": "iii", "sub_iii": "nuclear", "sub_vi": "ptc"}, p)
    assert r == {"category": "iii", "roman": "III", "label": "Atipija neodređenog značaja (AUS)"}   # category only
    assert cyto.bethesda_result({"category": "vi", "sub_vi": "meta", "sub_vi:meta": "karcinom bubrega"}) == \
        {"category": "vi", "roman": "VI", "label": "Maligno"}


def test_cytology_gross_section(protocols):
    from sinoptik import gross
    for pid in CY:
        p = protocols[pid]
        assert gross.applies(p)
        assert p.sections[0].id == gross.SECTION_ID, pid
        assert [i.id for i in p.sections[0].items] == ["gross_fixative", "gross_label", "gross_description", "gross_by"]
    text = protocols["cy_serous"].render_text({"gross_fixative": "fresh", "gross_description": "250 mL bistre tečnosti"})
    assert "MAKROSKOPSKI OPIS" in text and "Nefiksirano (sveža tečnost)" in text and "250 mL" in text


def test_betezda_spelling_on_screen_and_in_print():
    """Bojan, 3 Dec 2026: "Betezda" in every Serbian text; only the English book title in "source" keeps "Bethesda"."""
    import json
    for pid in CY:
        data = json.loads((ROOT / "protocols" / f"{pid}.json").read_text(encoding="utf-8"))
        data.pop("source", None)
        assert "Bethesda" not in json.dumps(data, ensure_ascii=False), pid
    assert not any("Bethesda" in system for system, _ in cyto.ROM.values())
    assert "Bethesda" not in (ROOT / "protocols" / "napomene" / "colorectal_bx.json").read_text(encoding="utf-8")
