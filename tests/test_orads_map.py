"""The O-RADS diagram (v0.140.0, plan step 7): uterus with the right and left adnexa, front view, own drawing from
theme tokens. A click places the selected lesion and sets its side; markers are numbered as the lesions and coloured
by the category group; a click on a marker selects the lesion in the form. On screen only: never printed. Works for
the ultrasound and the MRI report."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import orads as O  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402

PW = "lozinka12345"


@pytest.fixture
def db(tmp_path):
    d = CaseDB(tmp_path / "o.db", {})
    yield d
    d.conn.close()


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


def _users(db):
    u = db.users
    return {"gin": u.create("gin", "Gina Ginić", "gynecologist", PW, title="dr", must_change=False),
            "rad": u.create("rad", "Rada Radić", "radiologist", PW, title="dr", must_change=False)}


def _fill(w, lmp="05.2026", age="40"):
    w.f_patient.setText("104242")
    rows = w.form.rows
    for key, value in (("age", age), ("lmp", lmp), ("technique", "tv"), ("adequacy", "adequate"),
                       ("ascites", "none"), ("peritoneal", "no")):
        if key in rows:
            rows[key].set_value(value)
    w._changed()


def _click(widget, x, y):
    """A left click at a point of the drawing (drawing units)."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    QTest.mouseClick(widget, Qt.LeftButton, Qt.NoModifier, widget.to_widget(x, y).toPoint())


# ------------------------------------------------------------------------------------------------ the drawing
def test_the_side_follows_the_zone_patient_right_on_the_viewer_left():
    from sinoptik.ui import orads_map as M
    assert M.side_at(90, 160) == "R" and M.side_at(350, 160) == "L" and M.side_at(220, 150) == "mid"
    assert M.side_at(220, 5) is None and M.side_at(-3, 160) is None and M.side_at(90, M.H - 2) is None


def test_a_marker_is_numbered_coloured_by_category_and_kept_on_its_side():
    from sinoptik.ui import orads_map as M
    report = O.blank(kind="us")
    report["answers"] = {"age": "40", "lmp": "05.2026", "adequacy": "adequate"}
    x = O.new_lesion(2)
    x["values"] = {"side": "L", "kind": "solid", "contour": "irregular", "colour": "4", "size_mm": "40"}
    x["pos"] = [340, 150]
    p = M.lesion_point(report, x)
    assert p["n"] == 2 and p["side"] == "L" and p["pos"] == (340.0, 150.0) and p["group"] == "malignant"
    x["values"]["side"] = "R"                        # the side changed in the form: the marker goes to that side
    assert M.lesion_point(report, x)["pos"] is None
    x["values"]["side"] = ""
    assert M.lesion_point(report, x) is None          # no side yet: no marker
    x["values"]["side"] = "mid"
    x["final"], x["reason"] = 2, "poznat nalaz"
    assert M.lesion_point(report, x)["group"] == "benign"
    child = dict(report, answers={"age": "15"})
    assert M.lesion_point(child, dict(x, final=None))["group"] == "none"     # under 18: no category, grey


def test_a_click_places_and_a_click_on_a_marker_picks(qapp):
    from sinoptik.ui.orads_map import OradsMap, lesion_point
    m = OradsMap()
    m.resize(660, 495)
    placed, picked = [], []
    m.placed.connect(lambda x, y, side: placed.append((x, y, side)))
    m.picked.connect(picked.append)
    _click(m, 90, 200)
    assert placed == []                              # not in placing mode: nothing placed
    m.set_placing(True)
    _click(m, 90, 200)
    _click(m, 220, 240)
    assert [s for _x, _y, s in placed] == ["R", "mid"] and abs(placed[0][0] - 90) < 1 and abs(placed[0][1] - 200) < 1
    report = O.blank(kind="us")
    x = O.new_lesion(1)
    x["values"] = {"side": "L"}
    m.set_points([lesion_point(report, x)])
    _click(m, 345, 161)                              # the home of the left side, where the marker sits
    assert picked == [1] and len(placed) == 2
    m.grab()                                         # paints without an error (theme tokens only)


def test_markers_of_one_side_do_not_cover_each_other(qapp):
    from sinoptik.ui.orads_map import OradsMap
    m = OradsMap()
    m.set_points([{"n": n, "side": "R", "pos": None, "size": 20, "group": "none"} for n in (1, 2, 3)])
    centres = [(c.x(), c.y()) for _n, c, _r in m._hits]
    assert len(set(centres)) == 3


# ------------------------------------------------------------------------------------------------ in the window
def test_a_click_on_the_diagram_places_the_lesion_and_sets_its_side(db, made):
    u = _users(db)
    w = made(u["gin"])
    _fill(w)
    assert w.tabs.tabText(w.tabs.indexOf(w.map_panel)) == "Šema" and w.map.placing
    _click(w.map, 350, 160)                          # nothing selected: a new lesion on the left
    assert len(w.form.cards) == 1 and w.selected == 1 and w.dirty
    card = w.form.cards[0]
    assert card.rows["side"].value() == "L" and card.lesion["pos"] == [350, 160]
    assert card.title() == "Promena 1 – izabrana na šemi"
    for k, v in (("kind", "multi"), ("wall", "smooth"), ("colour", "2"), ("size_mm", "50")):
        card.rows[k].set_value(v)
    card.collect()
    w._changed()
    assert w.map.points[0]["group"] == "probably" and w.map.selected == 1
    _click(w.map, 90, 150)                           # the selected lesion moves to the right side
    assert len(w.form.cards) == 1 and card.rows["side"].value() == "R"
    text = w.text.toPlainText()
    assert "Promena 1 (desno)" in text and "90" not in text.replace("1990", "")      # the place is never printed
    r = w.collect()
    bare = dict(r, lesions=[{k: v for k, v in x.items() if k != "pos"} for x in r["lesions"]])
    assert O.report_text(r, {}) == O.report_text(bare, {}) and O.report_html(r, {}) == O.report_html(bare, {})
    assert w.save()
    stored = O.OradsStore(db.conn).get(w.report["id"])
    assert stored["lesions"][0]["pos"] == [90, 150] and stored["lesions"][0]["values"]["side"] == "R"


def test_new_lesion_button_card_button_and_marker_select(db, made):
    u = _users(db)
    w = made(u["gin"])
    _fill(w)
    w.map_new_btn.click()
    assert len(w.form.cards) == 1 and w.selected == 1
    _click(w.map, 220, 150)
    assert w.form.cards[0].rows["side"].value() == "mid"
    w.form.add_btn.click()                           # „Dodaj promenu” selects the new lesion
    assert w.selected == 2
    _click(w.map, 345, 200)
    assert w.form.cards[1].rows["side"].value() == "L" and w.form.cards[0].rows["side"].value() == "mid"
    w.tabs.setCurrentIndex(0)
    w.form.cards[0].map_btn.click()                  # „Na šemi” on the card: selects it, shows the diagram
    assert w.selected == 1 and w.tabs.currentWidget() is w.map_panel
    _n, c, _r = next(h for h in w.map._hits if h[0] == 2)
    _click(w.map, c.x(), c.y())                      # a click on marker 2 selects lesion 2 and moves nothing
    assert w.selected == 2 and w.form.cards[1].title().endswith("izabrana na šemi")
    assert w.form.cards[1].lesion["pos"] == [345, 200]
    w.form.remove_lesion(w.form.cards[1])
    w._changed()
    assert w.selected is None and len(w.map.points) == 1


def test_the_diagram_works_for_the_mri_report(db, made):
    u = _users(db)
    w = made(u["rad"])
    w.new_exam(ask=False, kind=O.MR)
    assert w.form.kind == O.MR
    _click(w.map, 90, 160)
    card = w.form.cards[0]
    assert card.rows["side"].value() == "R" and card.lesion["pos"] == [90, 160]
    assert w.map_legend[0][1].text() == "O-RADS MRI 2" and w.map.points[0]["side"] == "R"
    w.form.cards[0].map_btn.click()
    assert w.selected == 1


def test_a_signed_report_is_not_moved_on_the_diagram(db, made, monkeypatch):
    from sinoptik.ui import orads_window as OW
    u = _users(db)
    w = made(u["gin"])
    _fill(w)
    _click(w.map, 350, 160)
    card = w.form.cards[0]
    for k, v in (("kind", "multi"), ("wall", "smooth"), ("colour", "2"), ("size_mm", "50")):
        card.rows[k].set_value(v)
    card.collect()
    w._changed()
    monkeypatch.setattr(OW, "confirm_password", lambda *a, **k: True)
    w.finalize()
    assert w.report["status"] == "final" and not w.map.placing and not w.map_new_btn.isEnabled()
    w._map_placed(90.0, 160.0, "R")                  # even a stray signal changes nothing
    assert w.form.cards[0].rows["side"].value() == "L" and len(w.form.cards) == 1
    _click(w.map, 350, 160)                          # the marker still selects the lesion
    assert w.selected == 1
    assert "Šema" not in w.report["report_text"]
