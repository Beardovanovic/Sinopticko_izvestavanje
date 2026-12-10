"""O-RADS MRI (v0.139.0, step 3 of the coordinator's plan, 10 Dec 2026): the second kind of O-RADS report in the same
table and window. The score 0-5 of every kind of lesion (ACR O-RADS MRI risk score 2020, rev. 2024, and the ACR FAQ),
contrast and minimum protocol, no uterus, acute symptoms, peritoneal disease, the doctor's own score with a reason,
radiologists and the Administrator only, the text, the store, the window and pathology's „Radiologija” tab."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import auth  # noqa: E402
from sinoptik import orads as O  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402

PW = "lozinka12345"
EXAM = "2026-12-10"


def rep(lmp="05.2026", age="40", **answers) -> dict:
    r = O.blank("104242", EXAM, "rad", kind=O.MR)
    r["answers"] = dict({"age": age, "lmp": lmp, "uterus": "present", "sequences": list(O.SEQ_ALL),
                         "contrast": "dce", "adequacy": "adequate", "ascites": "none", "peritoneal": "no"}, **answers)
    return r


def score(values, r=None):
    return O.category(dict(values, side="R"), r or rep())[0]


def lesion(r, **values):
    x = O.new_lesion(len(r["lesions"]) + 1)
    x["values"] = dict({"side": "L"}, **values)
    r["lesions"].append(x)
    return x


POST = "01.2020"
SOLID = {"mr_kind": "multi", "mr_solid": "yes", "mr_signal": "other", "size_mm": "60"}


# ---------------------------------------------------------------- the score
def test_cysts_without_solid_tissue():
    uni = {"mr_kind": "uni", "mr_solid": "no", "size_mm": "50"}
    assert score(dict(uni, mr_fluid="proteinaceous", mr_wall="none")) == 2            # any fluid, wall not enhancing
    assert score(dict(uni, mr_fluid="simple", mr_wall="smooth")) == 2
    assert score(dict(uni, mr_fluid="endometriotic", mr_wall="smooth")) == 2
    assert score(dict(uni, mr_fluid="haemorrhagic", mr_wall="smooth")) == 3
    assert score(dict(uni, mr_fluid="proteinaceous", mr_wall="smooth")) == 3
    assert score({"mr_kind": "multi", "mr_solid": "no", "size_mm": "50"}) == 3              # smooth septa, no lipid
    assert score({"mr_kind": "paraovarian", "mr_solid": "no", "size_mm": "50"}) == 2
    tube = {"mr_kind": "tube", "mr_solid": "no", "size_mm": "50"}
    assert score(dict(tube, mr_fluid="simple", mr_tube_wall="thin")) == 2
    assert score(dict(tube, mr_fluid="simple", mr_tube_wall="thick")) == 3
    assert score(dict(tube, mr_fluid="haemorrhagic", mr_tube_wall="thin")) == 3
    assert score(dict(uni, mr_fluid="simple")) is None                                      # wall not chosen yet
    assert score({"mr_kind": "uni", "size_mm": "50"}) is None                                # solid tissue not chosen


def test_haemorrhagic_cysts_by_menopause_size_and_wall():
    h = {"mr_kind": "uni", "mr_solid": "no", "mr_fluid": "haemorrhagic"}
    assert score(dict(h, mr_wall="none", size_mm="30")) == 1                                 # premenopausal, 30 mm
    assert score(dict(h, mr_wall="smooth", size_mm="25")) == 1
    assert score(dict(h, mr_wall="none", size_mm="31")) == 2
    assert score(dict(h, mr_wall="smooth", size_mm="31")) == 3
    assert score(dict(h, mr_wall="none", size_mm="20"), rep(POST)) == 2
    assert score(dict(h, mr_wall="smooth", size_mm="20"), rep(POST)) == 3


def test_solid_tissue_curves_dark_tissue_and_contrast():
    assert [score(dict(SOLID, mr_tic=t)) for t in ("low", "intermediate", "high")] == [3, 4, 5]
    assert score({"mr_kind": "solid", "mr_signal": "other", "mr_tic": "high", "size_mm": "40"}) == 5
    assert score(dict(SOLID, mr_signal="dark")) == 2                                         # fibroma-like
    no_dwi = rep(sequences=[s for s in O.SEQ_ALL if s != "dwi"])
    assert score(dict(SOLID, mr_signal="dark"), no_dwi) is None
    non = rep(contrast="nondce")
    assert score(dict(SOLID, mr_enh30="le"), non) == 4 and score(dict(SOLID, mr_enh30="gt"), non) == 5
    assert "mr_enh30" in O.mr_needs(SOLID, non) and "mr_tic" not in O.mr_needs(SOLID, non)
    none = rep(contrast="none")
    assert score(dict(SOLID, mr_tic="low"), none) is None
    assert O.category({"mr_kind": "paraovarian", "mr_solid": "no", "size_mm": "40"}, none)[1] == O.MR_NO_CONTRAST


def test_no_uterus_lipid_physiologic_and_acute():
    gone = rep(uterus="absent")
    assert score(dict(SOLID, mr_tic="low"), gone) == 3
    calc, why = O.category(dict(SOLID, mr_tic="high"), gone)
    assert calc is None and "ručno uz razlog" in why
    assert score(dict(SOLID, mr_enh30="gt"), rep(uterus="absent", contrast="nondce")) is None
    assert score({"mr_kind": "lipid", "mr_lipid_tissue": "none", "size_mm": "60"}) == 2
    assert score({"mr_kind": "lipid", "mr_lipid_tissue": "large", "size_mm": "60"}) == 4
    assert score({"mr_kind": "follicle", "size_mm": "30"}) == 1
    assert score({"mr_kind": "corpus_luteum", "size_mm": "28"}) == 1
    assert score({"mr_kind": "follicle", "size_mm": "35"}) is None
    assert score({"mr_kind": "follicle", "size_mm": "10"}, rep(POST)) is None                # discretion: by hand
    assert score(dict(SOLID, mr_tic="high"), rep(acute=["yes"])) is None
    assert score(dict(SOLID, mr_tic="high"), rep(adequacy="inadequate")) == 0
    assert score(dict(SOLID, mr_tic="high"), rep("", "16")) is None


def test_report_score_peritoneum_and_menopause():
    r = rep()
    assert O.report_category(r) is None
    r["no_lesions"] = True
    assert O.report_category(r) == 1
    r = rep(peritoneal="yes")
    lesion(r, mr_kind="lipid", mr_lipid_tissue="none", size_mm="40")
    assert O.report_category(r) == 5
    r = rep(ascites="ascites")                                                              # ascites alone: no change
    lesion(r, mr_kind="lipid", mr_lipid_tissue="none", size_mm="40")
    assert O.report_category(r) == 2
    assert O.report_category(rep(adequacy="inadequate")) == 0
    acute = rep(acute=["yes"])
    lesion(acute, **SOLID, mr_tic="high")
    assert O.report_category(acute) is None and O.missing(acute) == []
    assert O.mr_meno(rep("03.2024"))[1].endswith(": postmenopauza.")                         # no early / late
    assert O.mr_meno(rep("10.2026"))[0] == "pre"
    assert O.offered(r, r["lesions"][0]) == [] and O.report_offered(r) == []                 # no advice lines


def test_missing_override_and_text():
    r = O.blank("", EXAM, kind=O.MR)
    keys = {k for k, _t in O.missing(r)}
    assert {"patient_id", "age", "lmp", "uterus", "contrast", "adequacy", "ascites", "peritoneal", "sequences",
            "lesions"} <= keys
    r = rep(sequences=["sag_t2", "ax_t2", "dwi", "post_t1"], rec_text="Konsultacija ginekologa onkologa")
    x = lesion(r, mr_kind="uni", size_mm="45")
    assert {k for k, _t in O.missing(r)} == {"l1.mr_solid"}
    x["values"].update(mr_solid="yes", mr_signal="other", mr_tic="intermediate", mr_dx="moguć cistadenofibrom")
    assert O.missing(r) == []
    x["final"] = 5
    assert {k for k, _t in O.missing(r)} == {"l1.final"}
    x["reason"] = "rast u odnosu na ultrazvuk od pre 3 meseca"
    gone = rep(uterus="absent")
    y = lesion(gone, **SOLID, mr_tic="high")
    assert any(k == "l1.mr_kind" and "ručno" in t for k, t in O.missing(gone))
    y["final"], y["reason"] = 5, "jaka rana imbibicija"
    assert O.missing(gone) == []
    text = O.report_text(r, {"rad": "dr Rada Radić"})
    assert text.startswith(O.MR_HEADING) and "Lekar: dr Rada Radić" in text
    assert "Minimalni protokol nije ispunjen (nedostaje: aksijalni T1 u fazi i van faze (do 4 mm))" in text
    assert "Skor: O-RADS MRI 5 – visok rizik (izračunato: O-RADS MRI 4; promenjeno: rast u odnosu" in text
    assert "dijagnoza: moguć cistadenofibrom" in text
    assert "Preporuka: Konsultacija ginekologa onkologa." in text
    assert "ZAKLJUČAK: Ukupni skor O-RADS MRI 5 – visok rizik (O-RADS MRI 2020, rev. 2024)." in text
    assert "PPV" not in text and "%" not in text.replace("80 %", "")
    assert O.cat_text(4, True, r) == "O-RADS MRI 4 – Srednji rizik (PPV oko 50 %)"
    assert "Bez dinamskog snimanja tačnost" in O.report_text(rep(contrast="nondce"))
    none = rep(contrast="none")
    lesion(none, mr_kind="uni", mr_solid="no", mr_fluid="simple", mr_wall="none", size_mm="40")
    assert O.MR_NO_CONTRAST in O.report_text(none) and O.missing(none) == []
    assert O.report_category(dict(rep(contrast="none"), no_lesions=True)) == 1      # normal ovaries need no contrast


# ---------------------------------------------------------------- who, the store
@pytest.fixture
def db(tmp_path):
    d = CaseDB(tmp_path / "m.db", {})
    yield d
    d.conn.close()


def users(db):
    u = db.users
    return {"admin": u.create("admin", "Ana Admin", "admin", PW, must_change=False),
            "rad": u.create("rad", "Rada Radić", "radiologist", PW, title="dr", must_change=False),
            "gin": u.create("gin", "Gina Ginić", "gynecologist", PW, title="dr", must_change=False),
            "pat": u.create("pat", "Petar Patolog", "pathologist", PW, title="dr", must_change=False)}


def complete():
    r = rep()
    lesion(r, mr_kind="lipid", mr_lipid_tissue="none", size_mm="40")
    return r


def test_radiologists_and_the_administrator_only(db):
    assert auth.PERMISSIONS["orads_mri"] == {"admin", "radiologist"}
    u = users(db)
    s = O.OradsStore(db.conn)
    with pytest.raises(O.OradsError):
        s.save(complete(), u["gin"])                                  # the Ginekolog level does not get MRI
    assert O.may_edit(u["gin"]) and not O.may_edit(u["gin"], complete()) and O.may_edit(u["rad"], complete())
    stored = s.save(complete(), u["rad"])
    assert stored["modality"] == O.MR and stored["rules"] == O.MR_RULES and stored["category"] == 2
    assert stored["meno"]["class"] == "pre" and stored["lab"] == []
    us = O.blank("104242", EXAM, "gin")
    us["answers"] = {"age": "40"}
    s.save(us, u["gin"])
    assert [r["modality"] for r in s.list()] == ["us", O.MR] or {r["modality"] for r in s.list()} == {"us", O.MR}
    assert [r["modality"] for r in s.list(kinds=("us",))] == ["us"]
    with pytest.raises(O.OradsError):
        s.finalize(stored, u["gin"])
    final = s.finalize(stored, u["rad"], {"rad": "dr Rada Radić"})
    assert final["report_text"].startswith(O.MR_HEADING) and not O.may_reopen(u["gin"], final)
    assert O.may_reopen(u["rad"], final)


# ---------------------------------------------------------------- the window and the Radiologija tab
@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def made(db, qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui.orads_window import OradsWindow
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    out = []

    def make(user):
        w = OradsWindow(db, user, standalone=False)
        out.append(w)
        return w
    yield make
    for w in out:
        w.dirty = False
        w.close()
        w.deleteLater()


def test_window_writes_and_signs_an_mri_report(db, made, monkeypatch):
    from sinoptik.ui import orads_window as OW
    u = users(db)
    w = made(u["rad"])
    assert w.a_new_mr.isVisible() and w.form.kind == "us"
    w.new_exam(ask=False, kind=O.MR)
    assert w.form.kind == O.MR and w.form.lab.isHidden() and "contrast" in w.form.rows and "technique" not in w.form.rows
    w.f_patient.setText("104242")
    for k, v in (("age", "40"), ("lmp", "05.2026"), ("uterus", "present"), ("sequences", list(O.SEQ_ALL)[:4]),
                 ("contrast", "dce"), ("adequacy", "adequate"), ("ascites", "none"), ("peritoneal", "no")):
        w.form.rows[k].set_value(v)
    w._changed()
    assert not w.form.protocol_note.isHidden() and "Postkontrastni T1" in w.form.protocol_note.text()
    card = w.form.add_lesion()
    for k, v in (("side", "L"), ("mr_kind", "multi"), ("mr_solid", "yes"), ("mr_signal", "other"),
                 ("mr_tic", "high"), ("size_mm", "70")):
        card.rows[k].set_value(v)
    card.collect()
    w._changed()
    assert card.badge.text() == "O-RADS MRI 5" and w.total.text() == "O-RADS MRI 5"
    assert card.recs.isHidden() and card.rec_row.isHidden() and card.rows["mr_fluid"].isHidden()
    assert card.pick.itemText(5) == "O-RADS MRI 4 – Srednji rizik"
    monkeypatch.setattr(OW, "confirm_password", lambda *a, **k: True)
    w.finalize()
    assert w.report["status"] == "final" and w.report["modality"] == O.MR
    assert "Ukupni skor O-RADS MRI 5" in w.text.toPlainText()
    w.new_exam(ask=False)
    assert w.form.kind == "us"
    w.open_report(w.store.list()[0]["id"])
    assert w.form.kind == O.MR and w.list.count() == 1 and "O-RADS MRI 5" in w.list.item(0).text()


def test_the_gynaecologist_neither_writes_nor_sees_mri(db, made):
    u = users(db)
    s = O.OradsStore(db.conn)
    s.finalize(complete(), u["rad"])
    g = made(u["gin"])
    assert not g.a_new_mr.isVisible()
    g.new_exam(ask=False, kind=O.MR)
    assert g.form.kind == "us"
    assert g.list.count() == 1 and g.list.item(0).data(256) is None                        # "Nema pregleda."


def test_pathology_sees_the_signed_mri_report(db, qapp):
    from sinoptik.ui.radiology_tab import RadiologyPanel
    u = users(db)
    O.OradsStore(db.conn).finalize(complete(), u["rad"], {"rad": "dr Rada Radić"})
    p = RadiologyPanel(db)
    try:
        assert p.set_patient("104242") == 1
        assert p.pick.currentText() == "O-RADS MR 10.12.2026. · dr Rada Radić · O-RADS MRI 2"
        assert p.text.toPlainText().startswith(O.MR_HEADING) and p.breast_box.isHidden()
    finally:
        p.deleteLater()
