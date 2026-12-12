"""v0.125.0 – the recheck against the newest ETA, ATA and ACR guidelines (Bojan, 7 Dec 2026: "Recheck all with ETA,
ATA and ACR latest guidelines"; list in /mnt/project-files/nuklearna-medicina/tirads-pregled-pravila.md, coordinator's
decisions RC1-RC7 and RD1-RD6). Rules version 3; a report signed under rules 1 or 2 keeps its calculation."""
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import thyroid as T  # noqa: E402
from sinoptik import thyroid_cytology as C  # noqa: E402
from sinoptik import thyroid_lab as TL  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402

DOC = SimpleNamespace(username="nm", can=lambda a: a in (T.PERM_EDIT, T.PERM_SIGN))


def _nod(**values) -> dict:
    v = {"lobe": ["right"], "third": ["lower"], "size_mm": ["18", "12", "10"], "composition": "solid",
         "echogenicity": "isoechoic", "shape": "oval", "margin": "smooth", "foci": ["none"]}
    v.update(values)
    return v


def _report(*nodules, age="52", systems="eu", **extra) -> dict:
    r = T.blank("104242", "2026-12-07", "nm", systems)
    r["answers"] = {"age_years": age, "indication": "palpable", "cmp": "none"}
    r["nodules"] = []
    for i, v in enumerate(nodules, 1):
        f = T.new_nodule(i)
        f["values"] = dict(v)
        r["nodules"].append(f)
    for f in r["nodules"]:
        f["rec"] = T.default_rec(r, f["n"]) or ["Kontrola."]
    r.update(extra)
    return r


# ---------------------------------------------------------------- RD1: ACR margin 3 only for obvious ETE
def test_acr_scores_only_obvious_ete():
    assert T.acr_points(_nod(ete="obvious"))[1]["margin"] == 3
    assert T.acr_points(_nod(ete="suspected"))[1]["margin"] == 0
    assert T.acr_points(_nod(margin="lobulated", ete="suspected"))[1]["margin"] == 2
    assert T.acr_points(_nod(ete="suspected", _rules=2))[1]["margin"] == 3        # signed under rules 2
    assert T.acr_points(_nod(margin="ete"))[1]["margin"] == 3                      # the old margin option
    assert T.recommend_eu(_nod(ete="suspected", size_mm=["8", "5", "5"]), 3)[-1][0] == T.FNA   # EU unchanged


def test_a_report_signed_under_rules_2_keeps_its_score(tmp_path):
    d = CaseDB(tmp_path / "nm.db", {})
    store = T.NmStore(d.conn)
    r = _report(_nod(margin="lobulated", ete="suspected"), nodes_clear=True)
    r["nodules"][0]["rec"] = ["Kontrola."]
    signed = store.finalize(store.save(r, DOC), DOC)
    import json
    data = json.loads(d.conn.execute("SELECT data FROM nm_reports WHERE id=?", (signed["id"],)).fetchone()[0])
    assert data["rules"] == T.RULES >= 3                    # 4 since v0.126.0
    data["rules"] = 2                                       # as v0.123.0/v0.124.0 signed it
    d.conn.execute("UPDATE nm_reports SET data=? WHERE id=?", (json.dumps(data), signed["id"]))
    d.conn.commit()
    old = store.get(signed["id"])
    assert old["nodules"][0]["values"]["_rules"] == 2
    assert T.evaluate(old)[1]["acr_parts"]["margin"] == 3
    assert T.evaluate(store.get(store.save(_report(_nod(margin="lobulated", ete="suspected")), DOC)["id"]))[1][
        "acr_parts"]["margin"] == 2
    d.conn.close()


# ---------------------------------------------------------------- RC1: worrisome area for a small EU-TIRADS 5 nodule
def test_small_eu5_next_to_the_trachea_gets_consider_fna():
    v = _nod(echogenicity="marked_hypo", size_mm=["8", "6", "7"], trachea="yes")
    recs = T.recommend_eu(v, 5)
    assert recs[-1] == (T.FNA, "Punkciju razmotriti: suspektan limfni čvor, sumnja na ekstratireoidno širenje ili "
                               "položaj uz traheju / u predelu povratnog laringealnog živca (ETA 2023).")
    assert [k for k, _t in T.recommend_eu(dict(v, trachea="no"), 5)] == [T.FOLLOW]
    old = T.recommend_eu(dict(v, _rules=2), 5)
    assert [k for k, _t in old] == [T.FOLLOW]                                     # rules 2: as before
    assert T.recommend_eu(dict(v, trachea="no", _rules=2), 5, nodes_suspicious=True)[-1][1] == \
        "Punkciju razmotriti: suspektan limfni čvor ili sumnja na ekstratireoidno širenje."


# ---------------------------------------------------------------- RC2, RC3, RC7: after cytology (screen only)
def _res(cat, roman):
    return {"category": cat, "roman": roman, "label": "Benigno" if cat == "ii" else "Nalaz"}


def test_small_nodule_alternatives_after_bethesda_iv_v_vi():
    r = _report(_nod(echogenicity="marked_hypo", size_mm=["9", "7", "8"]))
    f = r["nodules"][0]
    assert "aktivno praćenje (ETA 2023)" in C.management_note(r, f, _res("iv", "IV"))
    vi = C.management_note(r, f, _res("vi", "VI"))
    assert vi.startswith("Betezda VI: preporučuje se operacija (ETA 2023).") and "minimalno invazivno lečenje" in vi
    big = _report(_nod(echogenicity="marked_hypo", size_mm=["14", "7", "8"]))
    assert "aktivno" not in C.management_note(big, big["nodules"][0], _res("vi", "VI"))
    ete = _report(_nod(echogenicity="marked_hypo", size_mm=["9", "7", "8"], ete="suspected"))
    assert "aktivno" not in C.management_note(ete, ete["nodules"][0], _res("v", "V"))
    eu3 = _report(_nod(size_mm=["9", "7", "8"]))
    assert "aktivno" not in C.management_note(eu3, eu3["nodules"][0], _res("iv", "IV"))   # IV: EU-5 only
    assert "minimalno" in C.management_note(eu3, eu3["nodules"][0], _res("v", "V"))     # V/VI: EU 3-5


def test_two_benign_results_need_no_repeat_fna():
    r = _report(_nod(echogenicity="marked_hypo"))
    f = r["nodules"][0]
    one = C.management_notes(r, f, [_res("ii", "II")])
    assert one == ["EU-TIRADS 5 i benigna citologija (Betezda II): ponoviti punkciju u roku od 3 meseca "
                   "(EU-TIRADS 2017; ETA 2023)."]
    assert C.management_notes(r, f, [_res("ii", "II"), _res("ii", "II")]) == [C.TWO_BENIGN]
    assert C.management_notes(_report(_nod(), age="12"), f, [_res("ii", "II")] * 2) == []
    assert C.management_notes(r, f, []) == []


# ---------------------------------------------------------------- RD2: ATA 2015 pattern (screen only)
@pytest.mark.parametrize("values, pattern", [
    ({"composition": "pure_cyst", "echogenicity": "anechoic"}, "benign"),
    ({"composition": "spongiform_entire"}, "very_low"),
    ({"echogenicity": "mild_hypo", "margin": "irregular"}, "high"),
    ({"echogenicity": "marked_hypo", "foci": ["punctate"]}, "high"),
    ({"echogenicity": "mild_hypo", "shape": "taller"}, "high"),
    ({"composition": "mixed_cystic", "echogenicity": "mild_hypo", "ete": "obvious"}, "high"),
    ({"echogenicity": "mild_hypo"}, "intermediate"),
    ({"echogenicity": "isoechoic"}, "low"),
    ({"echogenicity": "hyperechoic", "margin": "ill_defined", "foci": ["macro"]}, "low"),
    ({"echogenicity": "mild_hypo", "margin": "ill_defined"}, None),               # not clean: no line
    ({"composition": "mixed_solid", "echogenicity": "isoechoic"}, None),          # eccentric part unknown
    ({"echogenicity": "isoechoic", "foci": ["punctate"]}, None),                  # not in the table
    ({"echogenicity": "undetermined"}, None),
    ({"echogenicity": "isoechoic", "foci": ["rim"]}, None),
    ({"echogenicity": "isoechoic", "shape": "irregular"}, None),
    ({"composition": "spongiform_mostly", "margin": "irregular"}, None),
    ({"echogenicity": None}, None),
])
def test_ata_pattern(values, pattern):
    assert T.ata_pattern(_nod(**values)) == pattern


def test_ata_line_names_the_cut_off_and_is_never_printed():
    high = _nod(echogenicity="mild_hypo", margin="irregular")
    assert T.ata_line(high) == ("ATA 2015 (samo na ekranu, ne boduje se): visoka suspektnost – punkcija od ≥ 10 mm; "
                                "čvor 18 mm ispunjava kriterijum.")
    low = _nod(size_mm=["12", "8", "9"])
    assert T.ata_line(low).endswith("niska suspektnost – punkcija od ≥ 15 mm; čvor 12 mm ne ispunjava kriterijum – "
                                    "razmotriti kontrolni ultrazvuk za 12–24 meseca.")
    sp = _nod(composition="spongiform_entire", size_mm=["9", "8", "7"])
    assert "rutinsko praćenje nije potrebno" in T.ata_line(sp) and "(ili praćenje bez punkcije)" in T.ata_line(sp)
    assert "ne pre 24 meseca" in T.ata_line(_nod(composition="spongiform_entire", size_mm=["15", "8", "7"]))
    assert T.ata_line(high, child=True) == "" and T.ata_line(_nod(echogenicity="mild_hypo", margin="ill_defined")) == ""
    assert T.ata_line(_nod(composition="pure_cyst", echogenicity="anechoic")).endswith("punkcija nije potrebna; "
                                                                                       "praćenje nije rutinski potrebno.")
    assert "ATA" not in T.report_text(_report(high))


# ---------------------------------------------------------------- RD3, RD4: laboratory hints (screen only)
def _lab(tsh=None, ctn=None):
    rows = []
    if tsh is not None:
        rows.append(dict(TL.row_from({"id": "tsh", "name": "TSH", "unit": "mIU/L", "low": "0,4", "high": "4"}),
                         value=tsh))
    if ctn is not None:
        rows.append(dict(TL.row_from({"id": "ctn", "name": "Kalcitonin", "unit": "pg/mL", "high": "10"}), value=ctn))
    return rows


def test_low_tsh_hint_only_without_scintigraphy():
    hint = "TSH ispod referentnog opsega: ponoviti određivanje; scintigrafija pre punkcije (ETA 2023; ATA 2015)."  # v0.127.0
    assert T.lab_hints(_report(_nod(), lab=_lab(tsh="0,05"))) == [hint]
    assert T.lab_hints(_report(_nod(scintigraphy="not_done"), lab=_lab(tsh="<0,01"))) == [hint]
    assert T.lab_hints(_report(_nod(scintigraphy="hot"), lab=_lab(tsh="0,05"))) == []
    assert T.lab_hints(_report(_nod(), lab=_lab(tsh="2,1"))) == []
    assert T.lab_hints(_report(lab=_lab(tsh="0,05"))) == []                        # no nodule
    manual = [dict(TL.row_from({"id": "tsh", "name": "TSH"}), value="0,05", out=True)]
    assert T.lab_hints(_report(_nod(), lab=manual)) == []                          # no direction without limits


def test_raised_calcitonin_hint_without_bands():
    hints = T.lab_hints(_report(_nod(), lab=_lab(ctn="35")))
    assert hints == ["Povišen kalcitonin: niska kategorija TIRADS ne isključuje medularni karcinom; povišenu vrednost "
                     "potvrditi ponovljenim merenjem i isključiti netireoidne uzroke (ETA 2026)."]
    assert "pg/mL" not in hints[0] and "%" not in hints[0]
    assert T.lab_hints(_report(_nod(), lab=_lab(ctn="5"))) == []
    text = T.report_text(_report(_nod(), lab=_lab(ctn="35")))
    assert "medularni" not in text                                                 # never printed


# ---------------------------------------------------------------- RD6: PET-positive nodule
def test_pet_positive_nodule_over_10_mm_gets_fna_regardless():
    r = _report(_nod(size_mm=["14", "8", "9"], pet=["yes"]), systems="both")      # v0.146.0: ticked per nodule
    r["answers"]["indication"] = "pet"
    ev = T.evaluate(r)[1]
    assert ev["acr"] == 3 and ev["rec_acr"] == [(T.FNA, T.PET_LINE_10)]        # rules 8 wording (≥ 10 mm)
    small = _report(_nod(size_mm=["9", "8", "7"], pet=["yes"]))
    small["answers"]["indication"] = "pet"
    assert T.PET_LINE not in [t for _k, t in T.evaluate(small)[1]["rec_acr"]]
    plain = _report(_nod(size_mm=["14", "8", "9"]))
    assert T.PET_LINE not in [t for _k, t in T.evaluate(plain)[1]["rec_acr"]]
    big = _report(_nod(size_mm=["30", "8", "9"], pet=["yes"]))
    big["answers"]["indication"] = "pet"
    assert T.evaluate(big)[1]["rec_acr"] == [(T.FNA, "Indikovana punkcija (FNA): čvor ≥ 25 mm.")]
    assert "pet" in [o.id for o in T.INDICATION[1].options]
    assert T.evaluate(dict(r, answers=dict(r["answers"], age_years="12")))[1]["rec_acr"] == []   # a child


# ---------------------------------------------------------------- RC4, RC5, RC6: wording
def test_hints_and_comment():
    assert "najsumnjiviji (ACR)" in T.MARGIN.hint
    assert "preispitati izbor spongiformnog sastava" in T.COMPOSITION.hint
    assert "speckle" in T.FOCI.hint and "u solidnom tkivu nije znak benignosti" in T.FOCI.hint
    assert "samo kod očigledne invazije" in T.ETE.hint
    src = open(T.__file__, encoding="utf-8").read()
    assert "wait for a check of the quotes" not in src and "checked against the primary text on 7 Dec 2026" in src


# ---------------------------------------------------------------- the window
@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(tmp_path, qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    for name in ("warning", "information"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    from sinoptik.ui.thyroid_window import ThyroidWindow
    d = CaseDB(tmp_path / "nm.db", {})
    w = ThyroidWindow(d, None, standalone=False)
    yield w
    w.dirty = False
    w.close()
    w.deleteLater()
    d.conn.close()


def test_window_ata_line_lab_hints_and_punctured_nodule(win):
    import sinoptik.ui.thyroid_window as TW
    r = _report(_nod(echogenicity="mild_hypo", margin="irregular", size_mm=["14", "8", "9"]), lab=_lab(tsh="0,05"))
    win.load(r)
    card = win.form.cards[0]
    assert card.ata_line.text().startswith("ATA 2015 (samo na ekranu") and not card.ata_line.isHidden()
    assert win.form.lab.hints.text().startswith("TSH ispod referentnog opsega") and not win.form.lab.hints.isHidden()
    acr_lines = [b.property("line") for b in card.rec_boxes if str(b.property("line")).startswith("ACR")]
    assert acr_lines                                                    # EU prints: ACR lines on screen
    printed = win.text.toPlainText()
    card.set_results([_res("ii", "II")])
    win._changed()
    assert TW.PUNCTURED in card.bt_note.text()
    assert not [b for b in card.rec_boxes if str(b.property("line")).startswith("ACR")]
    assert win.text.toPlainText() == printed                            # nothing printed changed
    card.set_results([])
    win._changed()
    assert [b for b in card.rec_boxes if str(b.property("line")).startswith("ACR")]


def test_window_keeps_acr_lines_when_acr_prints(win):
    import sinoptik.ui.thyroid_window as TW
    win.load(_report(_nod(echogenicity="mild_hypo", size_mm=["16", "8", "9"]), systems="both"))
    card = win.form.cards[0]
    printed = win.text.toPlainText()
    card.set_results([_res("ii", "II")])
    win._changed()
    assert TW.PUNCTURED in card.bt_note.text()
    assert [b for b in card.rec_boxes if str(b.property("line")).startswith("ACR")]
    assert win.text.toPlainText() == printed
