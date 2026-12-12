"""LI-RADS CT/MR jetre, the windows (plan step 4, 10 Dec 2026): who sees „LI-RADS…”, the form calculating the
category live, the doctor's category with its reason, „Preuzmi lezije”, signing, the Administrator's settings, print
HTML, and the signed report read only in the pathologist's „Radiologija” tab."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import lirads as LR  # noqa: E402
from sinoptik import workplace as W  # noqa: E402
from sinoptik.auth import ui_visible  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402

from tests.test_lirads import PW, _complete, _exam, _obs, _users  # noqa: E402


@pytest.fixture
def db(tmp_path):
    d = CaseDB(tmp_path / "lrw.db", {})
    yield d
    d.conn.close()


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def quiet(monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    said = []
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: said.append(("warning", a[2]))))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: said.append(("info", a[2]))))
    return said


def _win(db, user):
    from sinoptik.ui.lirads_window import LiradsWindow
    return LiradsWindow(db, user)


def test_who_may_write_and_where(db):
    u = _users(db)
    for k in ("admin", "rad"):
        assert ui_visible(u[k], "lirads") and LR.may_edit(u[k]), k
    for k in ("rez", "pat"):
        assert not ui_visible(u[k], "lirads") and not LR.may_edit(u[k]), k
    assert "lirads" in W.ROLE_OPTIONS[W.IMAGING]
    assert all("lirads" not in W.ROLE_OPTIONS[r] for r in W.ROLE_OPTIONS if r != W.IMAGING)


def test_imaging_window_button_opens_one_lirads_window(db, qapp, quiet):
    from sinoptik.ui.imaging_window import ImagingWindow
    u = _users(db)
    w = ImagingWindow(db, u["rad"], standalone=False)
    assert w.a_lirads.isVisible()
    lw = w.open_lirads()
    assert lw is not None and lw.windowTitle().endswith("LI-RADS – jetra")
    assert w.open_lirads() is lw                                # raised, not a second one
    lw.dirty = False
    lw.close()
    w.close()


def test_toolbar_action_hidden_for_a_resident_like_level(db, qapp):
    from sinoptik.ui.imaging_window import ImagingWindow
    u = _users(db)
    w_rad = ImagingWindow(db, u["rad"], standalone=False)
    w_pat = ImagingWindow(db, u["pat"], standalone=False)     # (only the Administrator opens it in practice)
    assert w_rad.a_lirads.isVisible() is True
    assert w_pat.a_lirads.isVisible() is False
    for w in (w_rad, w_pat):
        w.close()


def test_form_calculates_live_and_signs(db, qapp, quiet, monkeypatch):
    from sinoptik.ui import lirads_window as LW
    monkeypatch.setattr(LW, "confirm_password", lambda *a, **k: True)
    u = _users(db)
    w = _win(db, u["rad"])
    w.f_patient.setText("104242")
    rows = w.form.rows
    rows["age_years"].set_value("62")
    rows["risk"].set_value(["cirrhosis"])
    rows["modality"].set_value("ct")
    rows["phases"].set_value(["arterial", "pvp", "delayed"])
    rows["adequacy"].set_value("adequate")
    card = w.form.add_obs()
    assert card.n == 1
    card.rows["segments"].set_value(["VII"])
    card.rows["size_mm"].set_value("23")
    card.rows["aphe"].set_value("nonrim")
    card.rows["washout"].set_value("nonperipheral")
    card._row_changed()
    assert card.badge.text() == "LR-5" and card.badge.property("cat") == "malignant"
    assert "Hepatocelularni karcinom" in card.advice.text()
    assert "Kategorija: LR-5" in w.text.toPlainText()
    assert w.dirty
    # the doctor's own category needs a reason
    card.final.setCurrentIndex(card.final.findData("LR-4"))
    assert not card.reason.isHidden()
    assert any("razlog promene" in w.missing_list.item(i).text() for i in range(w.missing_list.count()))
    card.reason.setText("artefakt")
    card._row_changed()
    assert "razlog lekara: artefakt" in w.text.toPlainText()
    assert w.save()
    assert w.report["id"] is not None and w.report["lr_max"] == "LR-4"
    w.finalize()
    assert w.report["status"] == "final", quiet
    assert not w.a_save.isEnabled() and w.a_reopen.isEnabled()
    assert "Elektronski potpisao" in w.text.toPlainText()
    assert "NACRT" not in w._html()
    w.close()


def test_not_applicable_banner(db, qapp, quiet):
    u = _users(db)
    w = _win(db, u["rad"])
    w.form.rows["age_years"].set_value("15")
    w.form.rows["risk"].set_value(["hbv"])
    w._changed()
    assert "mlađi od 18" in w.form.na.text()
    card = w.form.add_obs()
    card.rows["size_mm"].set_value("25")
    card._row_changed()
    assert card.badge.text() == "bez kategorije" and not card.final.isEnabled()
    w.dirty = False
    w.close()


def test_take_previous_and_resident_has_no_access(db, qapp, quiet):
    u = _users(db)
    s = LR.LiradsStore(db.conn)
    first = _exam()
    first["exam_date"] = "2026-08-01"
    first["observations"] = [_obs(1, size_mm="9.6", aphe="nonrim"), _obs(2, segments=["II"], size_mm="30")]
    s.finalize(first, u["rad"])
    w = _win(db, u["rad"])
    w.f_patient.setText("104242")
    w.form.rows["risk"].set_value(["cirrhosis"])
    assert w.take_previous() == 2
    assert [c.n for c in w.form.cards] == [1, 2]
    c1 = w.form.card(1)
    assert c1.rows["prev_size_mm"].value() == "9.6" and c1.rows["prev_date"].value() == "2026-08-01"
    c1.rows["size_mm"].set_value("15")
    c1.rows["aphe"].set_value("nonrim")
    c1._row_changed()
    assert c1.badge.text() == "LR-5" and "prag rasta ispunjen" in c1.prev.text()
    w.dirty = False
    w.close()
    from sinoptik.ui import lirads_window as LW
    assert LW.open_window(db, u["rez"]) is None
    assert any("specijalista" in t for _k, t in quiet)


def test_admin_settings_afp_and_risk(db, qapp, quiet, monkeypatch):
    from sinoptik.ui import lirads_window as LW
    u = _users(db)
    w = _win(db, u["admin"])
    assert hasattr(w, "a_risk")
    monkeypatch.setattr(LW.AfpDialog, "exec", lambda self: LW.QDialog.Accepted)
    monkeypatch.setattr(LW.AfpDialog, "values", lambda self: ("µg/L", "", "7"))
    assert w.edit_afp()
    assert w.form.afp.row["high"] == "7"
    w.form.afp.value.setText("12")
    w._changed()
    assert "iznad" in w.form.afp.flag.text()
    w.form.rows["risk"].set_value(["cirrhosis"])
    card = w.form.add_obs()
    card.rows["size_mm"].set_value("25")
    card.rows["aphe"].set_value("nonrim")
    card.rows["washout"].set_value("nonperipheral")
    card._row_changed()
    assert not card.risk.text()
    w.a_risk.setChecked(True)
    assert "HCC 94 %" in card.risk.text()
    assert "94 %" not in w.text.toPlainText() and "94 %" not in w._html()
    w.dirty = False
    w.close()
    w2 = _win(db, u["rad"])
    assert not hasattr(w2, "a_risk")                       # the radiologist has no settings menu
    w2.close()


def test_radiologija_tab_shows_signed_lirads_read_only(db, qapp):
    from sinoptik.ui.radiology_tab import RadiologyPanel
    u = _users(db)
    s = LR.LiradsStore(db.conn)
    s.save(dict(_complete(), patient_id="555"), u["rad"])                 # a draft: never shown
    p = RadiologyPanel(db)
    assert p.set_patient("555") == 0
    signed = s.finalize(_complete(), u["rad"], {"rad": "dr Ivana Ivić"})
    assert p.set_patient("104242") == 1
    assert "LI-RADS LR-5" in p.pick.itemText(0)
    assert p.text.toPlainText() == signed["report_text"]
    assert not p.map.isVisibleTo(p) and not p.breast_box.isVisibleTo(p)
    assert p.text.isReadOnly()
    for k in ("pat", "rez", "admin"):
        assert ui_visible(u[k], "radiology"), k                         # imaging_view, as BI-RADS


def test_choices_fit_their_room_no_sideways_scrolling(db, qapp):
    """Choice columns are measured: a row never asks for more room than it has (an exam row keeps room for its comment
    box), so the form fits the window's default width without a sideways scroll bar."""
    from sinoptik.ui import lirads_window as LW
    u = _users(db)
    w = _win(db, u["rad"])
    w.form.add_obs()
    rows = list(w.form.rows.values()) + list(w.form.cards[0].rows.values())
    seen = 0
    for row in rows:
        ch = row.choices
        if ch is None:
            continue
        seen += 1
        room = LW.CHOICES_W - (LW.COMMENT_W + 10 if row._comment else 0)
        widest = max(b.sizeHint().width() for b in ch.buttons.values())
        assert ch.cols == 1 or ch.cols * widest + (ch.cols - 1) * 14 <= room, row.field.key
    assert seen >= 15
    assert w.form.rows["risk"].choices.cols == 1               # the long reasons stand one under the other
    assert w.form.cards[0].rows["segments"].choices.cols > 1   # the short segment names share a line
    w.dirty = False
    w.close()


# ================================================================ US surveillance v2024 (plan step 5)
def test_us_report_in_the_same_window(db, qapp, quiet, monkeypatch):
    from sinoptik.ui import lirads_window as LW
    monkeypatch.setattr(LW, "confirm_password", lambda *a, **k: True)
    u = _users(db)
    w = _win(db, u["rad"])
    assert set(w.a_new_kind) == {LR.KIND_CTMR, LR.KIND_US, LR.KIND_TRA}
    w.a_new_kind[LR.KIND_US].trigger()
    assert w.form.kind == LR.KIND_US and w.f_rules.text() == "LI-RADS US praćenje v2024"
    assert not w.a_take.isEnabled()                               # „Preuzmi lezije” is for CT/MR
    w.f_patient.setText("104242")
    rows = w.form.rows
    rows["age_years"].set_value("58")
    rows["risk"].set_value(["hbv"])
    rows["vis"].set_value("C")
    w._changed()
    assert rows["vis_reason"].isVisibleTo(w.form) and rows["visc_risk"].isVisibleTo(w.form)
    assert not rows["thrombus_flow"].isVisibleTo(w.form)
    rows["vis_reason"].set_value(["habitus"])
    card = w.form.add_obs()
    card.rows["segments"].set_value(["VI"])
    card.rows["size_mm"].set_value("8")
    card._row_changed()
    assert card.badge.text() == "US-2" and card.rows["followed"].isVisibleTo(card)
    assert not card.final.isVisibleTo(card)                        # the category belongs to the examination
    box = w.form.summary
    assert box.badge.text() == "US-2" and box.advice.text() == LR.US_ADVICE_VISC
    rows["visc_risk"].set_value(["bmi"])
    w._changed()
    assert box.advice.text() == LR.US_ADVICE_VISC_ALT
    box.final.setCurrentIndex(box.final.findData("US-3"))
    assert not box.reason.isHidden()
    assert any("Razlog promene" in w.missing_list.item(i).text() for i in range(w.missing_list.count()))
    box.reason.setText("sumnja na veću promenu")
    w._changed()
    assert "razlog lekara: sumnja na veću promenu" in w.text.toPlainText()
    w.finalize()
    assert w.report["status"] == "final" and w.report["kind"] == "us" and w.report["lr_max"] == "US-3", quiet
    assert w.report["summary"]["cat_calc"] == "US-2"
    assert "UZ praćenje" in w.list.item(0).text()
    w.new_exam(ask=False, kind=LR.KIND_CTMR)
    assert w.form.kind == LR.KIND_CTMR and w.a_take.isEnabled()
    w.open_report(w.report["id"] or w.store.list()[0]["id"])
    assert w.form.kind == LR.KIND_US and w.form.summary.badge.text() == "US-3"
    w.close()


def test_us_report_shown_in_radiologija_tab(db, qapp):
    from sinoptik.ui.radiology_tab import RadiologyPanel
    from tests.test_lirads import _uo, _us
    u = _users(db)
    s = LR.LiradsStore(db.conn)
    r = _us()
    r["observations"] = [_uo(1, size_mm="14")]
    signed = s.finalize(r, u["rad"], {"rad": "dr Ivana Ivić"})
    p = RadiologyPanel(db)
    assert p.set_patient("104242") == 1
    assert p.pick.itemText(0).startswith("UZ jetre (praćenje)") and "US-3" in p.pick.itemText(0)
    assert p.text.toPlainText() == signed["report_text"]


def test_us_choices_fit_their_room(db, qapp):
    from sinoptik.ui import lirads_window as LW
    u = _users(db)
    w = _win(db, u["rad"])
    w.new_exam(ask=False, kind=LR.KIND_US)
    w.form.add_obs()
    for row in list(w.form.rows.values()) + list(w.form.cards[0].rows.values()):
        ch = row.choices
        if ch is None:
            continue
        room = LW.CHOICES_W - (LW.COMMENT_W + 10 if row._comment else 0)
        widest = max(b.sizeHint().width() for b in ch.buttons.values())
        assert ch.cols == 1 or ch.cols * widest + (ch.cols - 1) * 14 <= room, row.field.key
    w.dirty = False
    w.close()


# ================================================================ treatment response v2024 (plan step 6)
def test_tra_report_takes_treated_lesions_and_calculates(db, qapp, quiet, monkeypatch):
    from sinoptik.ui import lirads_window as LW
    monkeypatch.setattr(LW, "confirm_password", lambda *a, **k: True)
    u = _users(db)
    s = LR.LiradsStore(db.conn)
    diag = _exam()
    diag["exam_date"] = "2026-06-01"
    diag["observations"] = [_obs(1, size_mm="24", aphe="nonrim", washout="nonperipheral"),
                            _obs(2, segments=["II"], size_mm="8", benign="definite", benign_entity="cyst")]
    s.finalize(diag, u["rad"])
    w = _win(db, u["rad"])
    w.a_new_kind[LR.KIND_TRA].trigger()
    assert w.form.kind == LR.KIND_TRA and w.f_rules.text() == "LI-RADS CT/MR odgovor na lečenje v2024"
    assert w.a_take.isEnabled() and w.form.no_obs.isHidden()
    w.f_patient.setText("104242")
    rows = w.form.rows
    rows["age_years"].set_value("62")
    rows["risk"].set_value(["cirrhosis"])
    rows["modality"].set_value("mri_eca")
    rows["phases"].set_value(["arterial", "pvp", "delayed", "dwi"])
    rows["adequacy"].set_value("adequate")
    assert w.take_previous() == 1                                 # the LR-5, not the cyst
    card = w.form.card(1)
    assert card.rows["pre_cat"].value() == "LR-5" and card.rows["pre_size_mm"].value() == "24"
    names = [card.final.itemData(i) for i in range(card.final.count())]
    assert "LR-TR Nonprogressing" in names and "LR-5" not in names
    card.rows["treatment"].set_value("tare")
    card.rows["treat_date"].set_value("2026-07-01")
    card.rows["masslike"].set_value("present")
    card._row_changed()
    assert card.rows["trend"].isVisibleTo(card) and card.rows["af_new"].isVisibleTo(card)
    card.rows["trend"].set_value("stable")
    card.rows["mass_mm"].set_value("18")
    card._row_changed()
    assert card.badge.text() == "LR-TR Nonprogressing"
    assert card.advice.text() == LR.TRA_ADVICE["LR-TR Nonprogressing"]
    card.rows["treatment"].set_value("rfa")
    card._row_changed()
    assert card.badge.text() == "LR-TR Viable" and not card.rows["trend"].isVisibleTo(card)
    card.rows["noneval"].set_value(True)
    card._row_changed()
    assert card.badge.text() == "LR-TR Nonevaluable" and not card.rows["masslike"].isVisibleTo(card)
    assert any("razlog zašto" in w.missing_list.item(i).text() for i in range(w.missing_list.count()))
    card.rows["noneval_reason"].set_value(["motion"])
    card._row_changed()
    w.finalize()
    assert w.report["status"] == "final" and w.report["lr_max"] == "LR-TR Nonevaluable", quiet
    assert "posle lečenja" in w.list.item(0).text()
    w.close()


def test_tra_choices_fit_their_room(db, qapp):
    from sinoptik.ui import lirads_window as LW
    u = _users(db)
    w = _win(db, u["rad"])
    w.new_exam(ask=False, kind=LR.KIND_TRA)
    w.form.add_obs()
    for row in list(w.form.rows.values()) + list(w.form.cards[0].rows.values()):
        ch = row.choices
        if ch is None:
            continue
        room = LW.CHOICES_W - (LW.COMMENT_W + 10 if row._comment else 0)
        widest = max(b.sizeHint().width() for b in ch.buttons.values())
        assert ch.cols == 1 or ch.cols * widest + (ch.cols - 1) * 14 <= room, row.field.key
    w.dirty = False
    w.close()


def test_gadobenate_shows_hbp_boxes_only_with_an_hbp(db, qapp, quiet):
    # Bojan's card 12 Dec 2026: HBP features with gadobenate when the HBP (1-3 h) was done; TP stays gadoxetate only
    u = _users(db)
    w = _win(db, u["rad"])
    rows = w.form.rows
    rows["age_years"].set_value("62")
    rows["risk"].set_value(["cirrhosis"])
    rows["modality"].set_value("mri_gdb")
    rows["phases"].set_value(["arterial", "pvp", "delayed"])
    card = w.form.add_obs()
    card._row_changed()
    hbp = card.rows["af_mal"].choices.buttons["hbp"]
    tp = card.rows["af_mal"].choices.buttons["tp"]
    assert hbp.isHidden() and tp.isHidden()
    rows["phases"].set_value(["arterial", "pvp", "delayed", "hbp"])
    card._row_changed()
    assert not hbp.isHidden() and tp.isHidden()
    assert not card.rows["af_ben"].choices.buttons["hbp"].isHidden()
    assert not card.rows["targetoid"].choices.buttons["hbp"].isHidden()
    assert not rows["hbp_ok"].isHidden()
    w.close()
