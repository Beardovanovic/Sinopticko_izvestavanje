"""The liver diagram of the LI-RADS window (v0.144.0, plan step 7): the Couinaud segments a click gives, markers
numbered and coloured by category group, a click placing the selected observation and setting its segment, a click
on a marker selecting it, the place kept for the screen only (never printed), all three report kinds."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import lirads as LR  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402

from tests.test_lirads import _complete, _exam, _obs, _to, _tra, _uo, _us, _users  # noqa: E402


@pytest.fixture
def db(tmp_path):
    d = CaseDB(tmp_path / "lrm.db", {})
    yield d
    d.conn.close()


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def quiet(monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))


def _win(db, user):
    from sinoptik.ui.lirads_window import LiradsWindow
    return LiradsWindow(db, user)


def test_every_segment_has_its_place(qapp):
    from sinoptik.ui import lirads_map as M
    seg_ids = [o.id for o in LR.SEGMENTS.options]
    assert sorted(M.HOME) == sorted(seg_ids) == sorted(M.LABEL)       # I, II, III, IVa, IVb, V, VI, VII, VIII
    for seg in seg_ids:                                                # the name and the unplaced marker inside it
        assert M.segment_at(*M.HOME[seg]) == seg == M.segment_at(*M.LABEL[seg]), seg
    assert M.segment_at(5, 5) is None and M.segment_at(430, 280) is None    # outside the liver
    assert M.segment_at(-10, 100) is None and M.segment_at(M.W + 10, 100) is None
    # front view: the patient's right lobe (VI, VII) on the viewer's left, the left lateral sector (II, III) right
    assert M.HOME["VII"][0] < M.HOME["VIII"][0] < M.HOME["IVa"][0] < M.HOME["II"][0]
    # upper segments above the portal plane, lower below
    for up, low in (("VII", "VI"), ("VIII", "V"), ("IVa", "IVb"), ("II", "III")):
        assert M.HOME[up][1] < M.HOME[low][1]


def test_obs_point_place_counts_only_inside_its_segments(qapp):
    from sinoptik.ui import lirads_map as M
    r = _complete()                                                    # observation 1: LR-5 in VII
    ev = LR.evaluate(r)
    o = r["observations"][0]
    p = M.obs_point(r, o, ev)
    assert p["n"] == 1 and p["seg"] == "VII" and p["pos"] is None and p["group"] == "malignant"
    o["pos"] = [80, 95]                                                # inside VII
    assert M.obs_point(r, o, ev)["pos"] == (80.0, 95.0)
    o["pos"] = [338, 84]                                               # in II: not one of its segments
    assert M.obs_point(r, o, ev)["pos"] is None
    o["pos"] = "junk"
    assert M.obs_point(r, o, ev)["pos"] is None
    o["values"]["segments"] = []
    assert M.obs_point(r, o, ev) is None                               # no segment, no marker
    # ultrasound: coloured by what the observation adds; treatment response: by its LR-TR category
    u = _us()
    u["observations"] = [_uo(1, size_mm="12")]
    assert M.obs_point(u, u["observations"][0], LR.evaluate(u))["group"] == LR.group("US-3")
    t = _tra()
    t["observations"] = [_to(1, treatment="rfa", masslike="absent")]
    assert M.obs_point(t, t["observations"][0], LR.evaluate(t))["group"] == LR.group("LR-TR Nonviable")


def test_map_widget_clicks(qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from sinoptik.ui import lirads_map as M
    m = M.LiverMap()
    m.resize(440, 300)
    placed, picked = [], []
    m.placed.connect(lambda x, y, s: placed.append(s))
    m.picked.connect(picked.append)
    QTest.mouseClick(m, Qt.LeftButton, pos=m.to_widget(*M.HOME["V"]).toPoint())
    assert placed == []                                                # not placing: nothing
    m.set_placing(True)
    QTest.mouseClick(m, Qt.LeftButton, pos=m.to_widget(*M.HOME["V"]).toPoint())
    QTest.mouseClick(m, Qt.LeftButton, pos=m.to_widget(5, 5).toPoint())      # outside: nothing
    assert placed == ["V"]
    m.set_points([{"n": 3, "seg": "II", "pos": None, "size": 20, "group": "suspicious"}], 3)
    QTest.mouseClick(m, Qt.LeftButton, pos=m.to_widget(*M.HOME["II"]).toPoint())
    assert picked == [3] and placed == ["V"]                           # a marker click picks, never places
    assert not m.grab().isNull()


def test_click_places_and_sets_segment(db, qapp, quiet):
    u = _users(db)
    w = _win(db, u["rad"])
    from sinoptik.ui import lirads_map as M
    assert w.tabs.tabText(w.tabs.indexOf(w.map_panel)) == "Šema" and w.place_btn.isChecked()
    assert w.map.placing
    w._map_placed(*M.HOME["VIII"], "VIII")                           # none selected: a new observation
    card = w.form.card(1)
    assert card is not None and card.rows["segments"].value() == ["VIII"] and w.selected == 1
    assert card.obs["pos"] == list(M.HOME["VIII"]) and "izabrana na šemi" in card.title()
    w._map_placed(*M.HOME["V"], "V")                                 # the selected one moves to V
    assert len(w.form.cards) == 1 and card.rows["segments"].value() == ["V"]
    card.rows["segments"].set_value(["V", "VI"])
    card._row_changed()
    w._map_placed(*M.HOME["VI"], "VI")                               # already ticked: the others stay
    assert sorted(card.rows["segments"].value()) == ["V", "VI"] and card.obs["pos"] == list(M.HOME["VI"])
    w.map_new_btn.click()                                              # a second one, placed by the next click
    assert w.selected == 2
    w._map_placed(*M.HOME["II"], "II")
    assert w.form.card(2).rows["segments"].value() == ["II"]
    assert [p["n"] for p in w.map.points] == [1, 2]
    w.select_obs(1)
    assert w.selected == 1 and w.map.selected == 1 and "izabrana" not in w.form.card(2).title()
    r = w.collect()
    assert "pos" not in LR.report_text(r) and "Šema" not in LR.report_text(r)
    assert all("(" + str(x) not in LR.report_text(r) for x in M.HOME["VI"])


def test_place_saved_reloaded_and_signed_read_only(db, qapp, quiet, monkeypatch):
    from sinoptik.ui import lirads_map as M
    from sinoptik.ui import lirads_window as LW
    monkeypatch.setattr(LW, "confirm_password", lambda *a, **k: True)
    u = _users(db)
    s = LR.LiradsStore(db.conn)
    r = _complete()
    r["observations"][0]["pos"] = [80, 95]
    rid = s.save(r, u["rad"])["id"]
    w = _win(db, u["rad"])
    w.open_report(rid)
    assert w.map.points[0]["pos"] == (80.0, 95.0) and w.map.points[0]["group"] == "malignant"
    assert w.collect()["observations"][0]["pos"] == [80, 95]
    s.finalize(s.get(rid), u["rad"])
    w.open_report(rid)
    assert not w.map.placing and not w.map_new_btn.isEnabled()
    w._map_placed(*M.HOME["II"], "II")                               # signed: nothing changes
    assert w.form.card(1).rows["segments"].value() == ["VII"] and len(w.form.cards) == 1
    w.select_obs(1)                                                    # picking still works
    assert w.selected == 1
    assert "ne menja" in w.map_pick_label.text()


def test_takeover_keeps_the_place(qapp):
    diag = _exam()
    diag["id"] = 7
    diag["exam_date"] = "2026-06-01"
    diag["observations"] = [_obs(1, size_mm="24", aphe="nonrim", washout="nonperipheral")]
    diag["observations"][0]["pos"] = [80, 95]
    assert LR.tra_observations_from(diag)[0]["pos"] == [80, 95]
    assert LR.observations_from(diag, "2026-12-10")[0]["pos"] == [80, 95]
    t = _tra()
    t["observations"] = [_to(1, treatment="rfa")]
    t["observations"][0]["pos"] = [81, 96]
    assert LR.tra_observations_from(t)[0]["pos"] == [81, 96]


@pytest.mark.parametrize("kind", [LR.KIND_US, LR.KIND_TRA])
def test_map_in_other_kinds(db, qapp, quiet, kind):
    from sinoptik.ui import lirads_map as M
    u = _users(db)
    w = _win(db, u["rad"])
    w.a_new_kind[kind].trigger()
    w._map_placed(*M.HOME["III"], "III")
    card = w.form.card(1)
    assert card.rows["segments"].value() == ["III"] and w.map.points[0]["seg"] == "III"
    shown = [sw.text() for sw in w.map_legend if not sw.isHidden()]
    assert shown == (["US-1", "US-2", "US-3"] if kind == LR.KIND_US
                     else ["Nonviable", "Nonprogressing", "Equivocal", "Viable"])


def test_dark_theme_paints(db, qapp, quiet):
    from sinoptik.ui import theme
    u = _users(db)
    w = _win(db, u["rad"])
    from sinoptik.ui import lirads_map as M
    w._map_placed(*M.HOME["IVb"], "IVb")
    w.map.resize(440, 300)
    old = theme.mode()
    try:
        assert theme.apply("dark") == "dark"
        assert not w.map.grab().isNull()
    finally:
        theme.apply(old)
