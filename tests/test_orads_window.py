"""The O-RADS ultrasound window (v0.137.0, Bojan 10 Dec 2026): the gynaecologist's own window and the button in the
imaging centre, writing a report with lesions, the calculated and the doctor's category, signing, tumour markers with
the Administrator's ranges, and the signed report in pathology's „Radiologija” tab (read only, text only)."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import orads as O  # noqa: E402
from sinoptik import thyroid_lab as TL  # noqa: E402
from sinoptik import workplace as W  # noqa: E402
from sinoptik.auth import ui_visible  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PW = "lozinka12345"


@pytest.fixture
def db(tmp_path):
    d = CaseDB(tmp_path / "o.db", {})
    yield d
    d.conn.close()


def _users(db):
    u = db.users
    return {"admin": u.create("admin", "Ana Admin", "admin", PW, must_change=False),
            "gin": u.create("gin", "Gina Ginić", "gynecologist", PW, title="dr", must_change=False),
            "rad": u.create("rad", "Rada Radić", "radiologist", PW, title="dr", must_change=False),
            "rez": u.create("rez", "Rade Rezident", "resident", PW, title="dr", must_change=False),
            "pat": u.create("pat", "Petar Patolog", "pathologist", PW, title="dr", must_change=False)}


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def quiet(monkeypatch):
    """No modal box may block a test: answers Yes, and records warnings and notes."""
    from PySide6.QtWidgets import QMessageBox
    said = []
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: said.append(("warning", a[2]))))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: said.append(("info", a[2]))))
    return said


@pytest.fixture
def made(db, qapp, quiet):
    from sinoptik.ui.orads_window import OradsWindow
    out = []

    def make(user, **kw):
        w = OradsWindow(db, user, standalone=kw.pop("standalone", False), **kw)
        out.append(w)
        return w
    yield make
    for w in out:
        w.dirty = False
        w.close()
        w.deleteLater()


def _fill(w, lmp="05.2026", age="40"):
    w.f_patient.setText("104242")
    rows = w.form.rows
    for key, value in (("age", age), ("lmp", lmp), ("technique", "tv"), ("adequacy", "adequate"),
                       ("ascites", "none"), ("peritoneal", "no")):
        rows[key].set_value(value)
    w._changed()


def _lesion(w, **values):
    card = w.form.add_lesion()
    for k, v in values.items():
        card.rows[k].set_value(v)
    card.collect()
    w._changed()
    return card


def test_window_writes_calculates_saves_and_signs(db, made, monkeypatch):
    from sinoptik.ui import orads_window as OW
    u = _users(db)
    w = made(u["gin"])
    assert w.form.meno_note.isHidden() or w.form.meno_note.text()
    _fill(w)
    assert "premenopauza" in w.form.meno_note.text()
    card = _lesion(w, side="L", kind="multi", wall="smooth", colour="2", size_mm="50")
    assert card.badge.text() == "O-RADS 3" and w.total.text() == "O-RADS 3"
    assert card.rows["fluid"].isHidden() and not card.rows["colour"].isHidden()
    assert "Promena 1 (levo)" in w.text.toPlainText() and "O-RADS 3" in w.text.toPlainText()
    assert w.save()
    stored = O.OradsStore(db.conn).get(w.report["id"])
    assert stored["category"] == 3 and stored["lesions"][0]["calc"] == 3 and stored["meno"]["class"] == "pre"
    monkeypatch.setattr(OW, "confirm_password", lambda *a, **k: True)
    w.finalize()
    assert w.report["status"] == "final" and not w.a_save.isEnabled() and not w.state_banner.isHidden()
    assert "Elektronski potpisao: dr Gina Ginić" in w.text.toPlainText()


def test_the_doctor_changes_a_category_only_with_a_reason(db, made, monkeypatch, quiet):
    from sinoptik.ui import orads_window as OW
    u = _users(db)
    w = made(u["rad"])
    _fill(w)
    card = _lesion(w, side="R", kind="dermoid", size_mm="40")
    assert card.badge.text() == "O-RADS 2"
    card.pick.setCurrentIndex(card.pick.findData(4))
    w._changed()
    assert card.badge.text() == "O-RADS 4" and not card.reason.isHidden()
    assert any(k == "l1.final" for k, _t in O.missing(w.collect()))
    monkeypatch.setattr(OW, "confirm_password", lambda *a, **k: pytest.fail("no signature without a reason"))
    w.finalize()
    assert w.report["status"] == "draft" and quiet and quiet[-1][0] == "warning"
    card.reason.setText("rast od prethodnog pregleda")
    card._pick_changed()
    w._changed()
    assert "izračunato: O-RADS 2; promenjeno: rast od prethodnog pregleda" in w.text.toPlainText()


def test_an_inadequate_exam_and_a_child(db, made):
    u = _users(db)
    w = made(u["gin"])
    _fill(w)
    w.form.rows["adequacy"].set_value("inadequate")
    w._changed()
    assert w.total.text() == "O-RADS 0" and not O.missing(w.collect())
    w.form.rows["adequacy"].set_value("adequate")
    w.form.rows["age"].set_value("15")
    w.form.rows["lmp"].set_value("")
    w._changed()
    card = _lesion(w, side="R", kind="solid", contour="irregular", colour="4", size_mm="40")
    assert card.badge.text() == "O-RADS –" and O.NOT_SCORED in card.calc_line.text()
    assert O.PAED_NOTE in w.text.toPlainText()


def test_tumour_markers_and_the_administrators_ranges(db, made, monkeypatch):
    from sinoptik.ui import orads_window as OW
    u = _users(db)
    rows = O.lab_ranges(db.setting)
    rows[0]["high"] = "35"
    TL.save_ranges(db.set_setting, u["admin"], rows, O.LAB_KEY)
    w = made(u["gin"])
    w.new_exam(ask=False)
    assert [r.row["id"] for r in w.form.lab._rows] == ["ca125", "he4"]
    assert w.form.lab.title() == O.LAB_TITLE
    w.form.lab.row("ca125").value.setText("80")
    w.form.lab._changed()
    assert w.form.lab.row("ca125").flag.text() == "iznad referentnog opsega"
    _fill(w)
    _lesion(w, side="R", kind="dermoid", size_mm="40")
    assert "Tumorski markeri: CA-125 80 U/mL (< 35) ↑." in w.text.toPlainText()
    assert w.total.text() == "O-RADS 2"                                   # markers change nothing
    assert not hasattr(w, "a_ranges")                                     # the Administrator's menu only
    a = made(u["admin"])
    assert a.a_ranges.text().startswith("Referentni opsezi (tumorski markeri)")
    seen = {}
    monkeypatch.setattr(OW, "open_ranges", lambda *args, **kw: seen.update(kw) or False)
    a.edit_ranges()
    assert seen == {"key": O.LAB_KEY, "base": O.LAB_ANALYTES, "title": O.LAB_RANGES_TITLE}


def test_risk_bands_on_screen_only_when_the_administrator_says(db, made):
    u = _users(db)
    a = made(u["admin"])
    _fill(a)
    _lesion(a, side="R", kind="bi", wall="irregular", size_mm="40")
    assert "10 %" not in a.total.toolTip()
    a.a_risk.setChecked(True)
    assert db.setting(O.RISK_KEY) == "1" and "10 % do < 50 %" in a.total.toolTip()
    assert "10 % do < 50 %" not in a.text.toPlainText()                   # never in the report text
    g = made(u["gin"])
    assert g.risk and not hasattr(g, "a_risk")
    a.a_risk.setChecked(False)
    assert db.setting(O.RISK_KEY) == "0"


def test_who_opens_what(db, made, qapp):
    u = _users(db)
    assert W.opens_gynecology(u["gin"]) and not W.opens_gynecology(u["rad"]) and not W.opens_gynecology(u["rez"])
    main = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "workplace.opens_gynecology(user)" in main and "OradsWindow(db, user, standalone=True" in main
    try:
        W.set_current(W.IMAGING)
        from sinoptik.ui.imaging_window import ImagingWindow
        iw = ImagingWindow(db, u["rad"], standalone=False)
        try:
            assert iw.a_orads.isVisible()                             # a QAction: visible flag
            iw.show_orads()
            assert iw._orads_win is not None and iw._orads_win.user is u["rad"]
            iw._orads_win.dirty = False
            iw._orads_win.close()
        finally:
            iw.close()
            iw.deleteLater()
    finally:
        W.set_current(None)
    w = made(u["rez"])
    assert not w.a_new.isEnabled() and not w.a_final.isVisible() and not w.a_print.isVisible()      # QActions
    assert not ui_visible(u["pat"], "orads") and not ui_visible(u["rez"], "orads")


def test_pathology_sees_the_signed_report_read_only(db, qapp):
    from sinoptik.ui.radiology_tab import RadiologyPanel
    u = _users(db)
    s = O.OradsStore(db.conn)
    r = O.blank("104242", "2026-12-10", "gin")
    r["answers"] = {"age": "40", "lmp": "05.2026", "technique": "tv", "adequacy": "adequate", "ascites": "none",
                    "peritoneal": "no"}
    x = O.new_lesion(1)
    x["values"] = {"side": "R", "kind": "dermoid", "size_mm": "40"}
    x["rec"] = O.default_rec(O.offered(r, x))
    r["lesions"] = [x]
    s.save(O.blank("104242", "2026-12-11", "gin") | {"answers": {"age": "40"}}, u["gin"])      # a draft: never shown
    s.finalize(r, u["gin"], {"gin": "dr Gina Ginić"})
    p = RadiologyPanel(db)
    try:
        assert p.set_patient("104242") == 1
        assert p.pick.currentText() == "O-RADS ultrazvuk 10.12.2026. · dr Gina Ginić · O-RADS 2"
        assert p.text.toPlainText().startswith(O.HEADING) and "Elektronski potpisao: dr Gina Ginić" in p.text.toPlainText()
        assert p.breast_box.isHidden() and p.orders.isHidden() and p.copy_btn.isEnabled()
        assert p.set_patient("555") == 0 and "O-RADS" in p.head.text()
    finally:
        p.deleteLater()
