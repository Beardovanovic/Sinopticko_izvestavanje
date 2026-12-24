"""The workplace window „Ginekologija” (v0.151.0, Bojan 15 Dec 2026: „Generate me gynaecology environment with orads and
uterus diagram”): who opens it, what each level and workplace sees, the O-RADS form reused, and the slot of the uterus
diagram with its markers going in and out of the report. The diagram (ui/uterus_map.py) and the marker store
(gyn_map_store.py) are the other two thirds of the version; here they are stand-ins with the agreed interface, so the
window is tested on its own."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import auth as A  # noqa: E402
from sinoptik import orads as O  # noqa: E402
from sinoptik import workplace as W  # noqa: E402
from sinoptik.auth import ui_visible  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PW = "lozinka12345"


@pytest.fixture
def db(tmp_path):
    d = CaseDB(tmp_path / "g.db", {})
    yield d
    d.conn.close()


@pytest.fixture(autouse=True)
def no_role():
    W.set_current(None)
    yield
    W.set_current(None)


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
    from PySide6.QtWidgets import QMessageBox
    said = []
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: said.append(("warning", a[2]))))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: said.append(("info", a[2]))))
    return said


# ---------------------------------------------------------------- stand-ins for the other two thirds
def _fake_map_class():
    from PySide6.QtCore import Signal
    from PySide6.QtWidgets import QWidget

    class FakeUterusMap(QWidget):
        markerPlaced = Signal(dict)
        markerSelected = Signal(object)
        SIDE = {"ovary_r": "R", "tube_r": "R", "adnexa_r": "R", "ovary_l": "L", "tube_l": "L", "adnexa_l": "L"}

        def __init__(self, parent=None):
            super().__init__(parent)
            self._m: list[dict] = []
            self.read_only = False

        def set_markers(self, markers):
            self._m = [dict(m) for m in markers]

        def markers(self):
            return [dict(m) for m in self._m]

        def set_read_only(self, ro):
            self.read_only = bool(ro)

        def site_side(self, site):
            return self.SIDE.get(site, "mid")

        def from_orads_position(self, x, y):
            return {"site": "ovary_r" if x < 300 else "ovary_l", "x": 0.2 if x < 300 else 0.8, "y": 0.5}

        def click(self, site, x=0.5, y=0.5):         # what a click on the drawing does
            m = {"id": f"m{len(self._m) + 1}", "site": site, "x": x, "y": y, "lesion_no": None}
            self._m.append(m)
            self.markerPlaced.emit(dict(m))

    return FakeUterusMap


class FakeStore:
    """The agreed gyn_map_store API: the markers live in the report's lesions (lesion["site"], lesion["map"])."""

    calls: list = []

    @staticmethod
    def markers_of(report):
        out = []
        for x in report.get("lesions") or []:
            m = x.get("map")
            if m:
                out.append({"id": m["id"], "site": x.get("site"), "x": m["x"], "y": m["y"], "lesion_no": x.get("n")})
        return out

    @staticmethod
    def apply_markers(report, markers):
        by_n = {m.get("lesion_no"): m for m in markers if m.get("lesion_no") is not None}
        for x in report.get("lesions") or []:
            m = by_n.get(x.get("n"))
            if m is None:
                x.pop("map", None)
                x.pop("site", None)
            else:
                x["site"] = m["site"]
                x["map"] = {"id": m["id"], "x": m["x"], "y": m["y"]}
        return report

    @classmethod
    def link_marker(cls, report, marker, selected):
        cls.calls.append(("link", marker.get("site"), selected))
        m = dict(marker)
        if m.get("lesion_no") is None:
            m["lesion_no"] = selected
        side = {"ovary_r": "R", "ovary_l": "L"}.get(m.get("site"), "mid")
        return m, side

    @staticmethod
    def side_warnings(report):
        return [f"Promena {x['n']}: strana se ne slaže sa mestom na šemi" for x in report.get("lesions") or []
                if x.get("site") == "ovary_r" and (x.get("values") or {}).get("side") == "L"]


@pytest.fixture
def parts(monkeypatch):
    from sinoptik.ui import gyn_window as G
    FakeStore.calls = []
    cls = _fake_map_class()
    monkeypatch.setattr(G, "uterus_map_class", lambda: cls)
    monkeypatch.setattr(G, "map_store", lambda: FakeStore)
    return cls


@pytest.fixture
def made(db, qapp, quiet):
    from sinoptik.ui.gyn_window import GynWindow
    out = []

    def make(user, **kw):
        w = GynWindow(db, user, standalone=kw.pop("standalone", False), **kw)
        out.append(w)
        return w
    yield make
    for w in out:
        w.dirty = False
        w.close()
        w.deleteLater()


def _fill(w):
    w.f_patient.setText("104242")
    for key, value in (("age", "40"), ("lmp", "05.2026"), ("technique", "tv"), ("adequacy", "adequate"),
                       ("ascites", "none"), ("peritoneal", "no")):
        w.form.rows[key].set_value(value)
    w._changed()


def _complete(card):
    for k, v in (("kind", "multi"), ("wall", "smooth"), ("colour", "2"), ("size_mm", "50")):
        card.rows[k].set_value(v)
    card.collect()


# ---------------------------------------------------------------- who opens it, who sees what
def test_the_gynaecologist_signs_in_to_the_ginekologija_window(db):
    u = _users(db)
    assert W.opens_gynecology(u["gin"])
    assert not any(W.opens_gynecology(u[k]) for k in ("admin", "rad", "rez", "pat"))
    main = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "workplace.opens_gynecology(user)" in main and "GynWindow(db, user, standalone=True" in main
    assert main.index("opens_gynecology") < main.index('user.role == "radiologist"')
    assert "OradsWindow(db, user, standalone=True" not in main
    W.set_current(W.GYNECOLOGY)
    assert W.refusal(u["gin"]) is None
    assert W.refusal(u["rez"]) and W.refusal(u["rad"]) and W.refusal(u["pat"])      # nothing for them here
    assert W.refusal(u["admin"]) is None
    W.set_current(W.PATHOLOGIST)
    assert W.refusal(u["gin"]) and "Ginekologija" in W.refusal(u["gin"])            # sent to the gynaecology PC


def test_options_of_the_window_by_level_and_workplace(db):
    u = _users(db)
    assert ui_visible(u["gin"], "gyn_uterus_map") and ui_visible(u["admin"], "gyn_uterus_map")
    for k in ("rad", "rez", "pat"):
        assert not ui_visible(u[k], "gyn_uterus_map"), k
    assert ui_visible(u["admin"], "gynecology_admin")
    assert not any(ui_visible(u[k], "gynecology_admin") for k in ("gin", "rad", "rez", "pat"))
    assert A.PERMISSIONS["gyn_map"] == {"admin", "gynecologist"}              # specialists only, no residents
    W.set_current(W.GYNECOLOGY)
    for opt in ("orads", "orads_print", "orads_order", "orads_pathology", "gyn_uterus_map"):
        assert ui_visible(u["gin"], opt), opt
    assert not ui_visible(u["gin"], "imaging") and not ui_visible(u["gin"], "lirads")
    W.set_current(W.IMAGING)
    assert not ui_visible(u["gin"], "gyn_uterus_map")                         # not offered on the imaging PC
    assert "gyn_uterus_map" in W.ROLE_OPTIONS[W.GYNECOLOGY]
    assert not any("gyn_uterus_map" in opts for role, opts in W.ROLE_OPTIONS.items() if role != W.GYNECOLOGY)
    assert "gynecology_admin" not in set().union(*W.ROLE_OPTIONS.values())    # the Administrator only


def test_the_administrator_opens_it_from_the_reporting_window():
    src = (ROOT / "sinoptik" / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert '"gynecology_admin": [self.a_gyn]' in src
    assert "GynWindow(self.db, self.user, standalone=False, parent=self)" in src
    # unsaved report asks before closing: the window is registered with the reporting window and closes with it
    # (fix group 6, lockguard.close_owned in MainWindow.closeEvent)
    assert '("_imaging_win", "_gyn_win", "_nuclear_win"' in src
    assert "lockguard.register(win, self)" in src


def test_radiologists_keep_the_o_rads_window_with_its_own_diagram(db, qapp, quiet):
    from sinoptik.ui.orads_map import OradsMap
    from sinoptik.ui.orads_window import OradsWindow
    src = (ROOT / "sinoptik" / "ui" / "imaging_window.py").read_text(encoding="utf-8")
    assert "OradsWindow(self.db, self.user, standalone=False" in src and "GynWindow" not in src
    u = _users(db)
    w = OradsWindow(db, u["rad"], standalone=False)
    try:
        assert isinstance(w.map, OradsMap)
    finally:
        w.dirty = False
        w.close()


# ---------------------------------------------------------------- the window
def test_window_is_the_o_rads_form_with_the_uterus_slot(db, made, parts):
    from sinoptik.ui import gyn_window as G
    from sinoptik.ui.orads_window import OradsWindow, ReportForm
    u = _users(db)
    w = made(u["gin"])
    assert isinstance(w, OradsWindow) and isinstance(w.form, ReportForm)
    assert w.windowTitle() == "BRPIS – Ginekologija"
    assert any(lab.text().strip() == G.SUBTITLE for lab in w.toolbar.findChildren(type(w.status_label)))
    tabs = [w.tabs.tabText(i) for i in range(w.tabs.count())]
    assert tabs[:2] == ["Nalaz", "Šema"] and "Patologija" in tabs
    assert w.uterus_slot.objectName() == G.UTERUS_SLOT and isinstance(w.uterus_map, parts)
    assert w.uterus_map.parent() is w.uterus_slot and w.map is w.uterus_map
    assert not w.a_new_mr.isVisible()                                        # the Ginekolog writes no MRI
    a = made(u["admin"])
    assert isinstance(a.uterus_map, parts)


def test_without_the_diagram_file_the_slot_says_so(db, made, monkeypatch):
    from sinoptik.ui import gyn_window as G
    monkeypatch.setattr(G, "uterus_map_class", lambda: None)
    monkeypatch.setattr(G, "map_store", lambda: None)
    u = _users(db)
    w = made(u["gin"])
    assert w.uterus_map is None
    assert any(G.NO_MAP == lab.text() for lab in w.uterus_slot.findChildren(type(w.status_label)))
    _fill(w)
    card = w.form.add_lesion()
    card.rows["side"].set_value("R")
    _complete(card)
    w._changed()
    assert w.save() and w.report["id"]                                       # the O-RADS report works as before


def test_a_click_links_a_marker_to_the_selected_lesion_and_its_side(db, made, parts):
    u = _users(db)
    w = made(u["gin"])
    _fill(w)
    card = w.form.add_lesion()
    w.select_lesion(card.lesion["n"], show_map=False)
    assert not w.uterus_map.read_only
    w.uterus_map.click("ovary_l", 0.8, 0.5)
    assert FakeStore.calls[-1] == ("link", "ovary_l", 1)
    assert card.rows["side"].value() == "L" and w.dirty
    m = w.markers()
    assert len(m) == 1 and m[0]["lesion_no"] == 1 and m[0]["site"] == "ovary_l"
    w.select_lesion(None, show_map=False)                                     # nothing selected: a new lesion
    w.uterus_map.click("ovary_r", 0.2, 0.5)
    assert len(w.form.cards) == 2 and w.form.cards[1].rows["side"].value() == "R"
    assert [x["lesion_no"] for x in w.markers()] == [1, 2] and w.selected == 2
    w.uterus_map.markerSelected.emit("m1")
    assert w.selected == 1


def test_markers_go_into_the_report_and_come_back(db, made, parts, monkeypatch):
    from sinoptik.ui import orads_window as OW
    u = _users(db)
    w = made(u["gin"])
    _fill(w)
    card = w.form.add_lesion()
    w.select_lesion(card.lesion["n"], show_map=False)
    w.uterus_map.click("ovary_l", 0.8, 0.5)
    _complete(card)
    w._changed()
    m = w.markers()[0]
    assert m["group"] == O.group(3)                                         # colour of the lesion's category
    assert w.save()
    stored = O.OradsStore(db.conn).get(w.report["id"])
    assert stored["lesions"][0]["site"] == "ovary_l" and stored["lesions"][0]["map"]["id"] == "m1"
    w2 = made(u["gin"])
    w2.open_report(stored["id"])
    assert [(x["site"], x["lesion_no"]) for x in w2.markers()] == [("ovary_l", 1)]
    w2.new_exam(ask=False)
    assert w2.markers() == []
    monkeypatch.setattr(OW, "confirm_password", lambda *a, **k: True)
    w.finalize()
    assert w.report["status"] == "final" and w.uterus_map.read_only
    signed = O.OradsStore(db.conn).get(w.report["id"])
    assert signed["lesions"][0]["map"]["id"] == "m1"
    before = w.markers()
    w.uterus_map.click("ovary_r")                                             # a signed report does not change
    assert w.markers() == before and not w.dirty


def test_removing_a_lesion_unlinks_its_marker_and_warnings_show(db, made, parts):
    u = _users(db)
    w = made(u["gin"])
    _fill(w)
    card = w.form.add_lesion()
    w.select_lesion(1, show_map=False)
    w.uterus_map.click("ovary_r", 0.2, 0.5)
    card.rows["side"].set_value("L")                                        # the doctor overrides the side
    card.collect()
    w._changed()
    assert "strana se ne slaže" in w.map_pick_label.text()
    w.form.remove_lesion(card)
    w._changed()
    assert w.markers()[0]["lesion_no"] is None


def test_old_reports_bring_their_clicked_places(db, made, parts):
    u = _users(db)
    w = made(u["gin"])
    _fill(w)
    card = w.form.add_lesion()
    card.rows["side"].set_value("R")
    _complete(card)
    card.lesion["pos"] = [150, 200]                                        # placed on the old diagram
    w._changed()
    w.uterus_map.set_markers([])
    assert w.save()
    rid = w.report["id"]
    w.new_exam(ask=False)
    w.open_report(rid)
    assert [(x["site"], x["lesion_no"]) for x in w.markers()] == [("ovary_r", 1)]


def test_residents_have_no_access(db, made, parts):
    u = _users(db)
    w = made(u["rez"])
    assert w.uterus_map is None
    assert not O.may_edit(u["rez"], w.report)


# ---------------------------------------------------------------- with third B's real diagram
def _click_site(qapp, um, site):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from sinoptik.ui import uterus_map as UM
    um.resize(440, 380)
    fx, fy = UM.site_home(site)
    p = um.to_widget(fx * UM.W, fy * UM.H)
    QTest.mouseClick(um, Qt.LeftButton, Qt.NoModifier, QPoint(round(p.x()), round(p.y())))
    qapp.processEvents()


def test_the_real_uterus_diagram_in_the_window(db, made, qapp, monkeypatch):
    from sinoptik.ui import gyn_window as G
    from sinoptik.ui import uterus_map as UM
    monkeypatch.setattr(G, "map_store", lambda: None)                         # third C's part stands aside here
    u = _users(db)
    w = made(u["gin"])
    assert isinstance(w.uterus_map, UM.UterusMap) and G.uterus_map_class() is UM.UterusMap
    assert G.map_function(w.uterus_map, "site_side")("ovary_l") == "L"
    _fill(w)
    _click_site(qapp, w.uterus_map, "ovary_l")                               # nothing selected: a new lesion
    assert len(w.form.cards) == 1 and w.form.cards[0].rows["side"].value() == "L"
    m = w.markers()
    assert len(m) == 1 and m[0]["site"] == "ovary_l" and m[0]["lesion_no"] == 1
    assert w.uterus_map.selected() == m[0]["id"]
    _click_site(qapp, w.uterus_map, "ovary_r")                               # lesion 1 selected: its place moves
    m = w.markers()
    assert len(m) == 1 and m[0]["site"] == "ovary_r" and w.form.cards[0].rows["side"].value() == "R"
    w.select_lesion(None, show_map=False)
    _click_site(qapp, w.uterus_map, "cul_de_sac")
    assert len(w.form.cards) == 2 and w.form.cards[1].rows["side"].value() == "mid"
    moved = dict(w.markers()[1], site="adnexa_l", x=0.86, y=0.58)
    w.uterus_map.markerMoved.emit(moved)
    assert w.form.cards[1].rows["side"].value() == "L"
    assert next(x for x in w.markers() if x["lesion_no"] == 2)["site"] == "adnexa_l"
    w.uterus_map.set_selected(moved["id"])
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    QTest.keyClick(w.uterus_map, Qt.Key_Delete)
    assert [x["lesion_no"] for x in w.markers()] == [1] and len(w.form.cards) == 2   # the lesion stays
    w.select_lesion(1, show_map=False)
    assert w.uterus_map.selected() == w.markers()[0]["id"]
    w.report["status"] = "final"
    w._placing()
    assert w.uterus_map.read_only()


def test_old_o_rads_places_show_on_the_real_diagram(db, made, qapp, monkeypatch):
    from sinoptik.ui import gyn_window as G
    from sinoptik.ui import orads_map as OM
    monkeypatch.setattr(G, "map_store", lambda: None)
    u = _users(db)
    w = made(u["gin"])
    r = O.blank("104242", "2026-12-15", "gin")
    r["lesions"] = [{"n": 1, "values": {"side": "R"}, "pos": [60, 170]}]
    marks = w._stored_markers(r)
    assert len(marks) == 1 and marks[0]["lesion_no"] == 1 and marks[0]["site"].endswith("_r")
    assert OM.side_at(60, 170) == "R"


# ---------------------------------------------------------------- all three thirds together
def test_window_with_the_real_diagram_and_store(db, made, qapp, monkeypatch):
    """Third B's diagram and third C's store in the window: a click goes into the report, is saved with it, comes
    back, keeps the old diagram's place in step (pos) and prints with the diagram."""
    from sinoptik import gyn_map_store as S
    from sinoptik.ui import gyn_window as G
    from sinoptik.ui import orads_window as OW
    assert G.map_store() is S
    u = _users(db)
    w = made(u["gin"])
    _fill(w)
    _click_site(qapp, w.uterus_map, "ovary_l")
    card = w.form.cards[0]
    _complete(card)
    w._changed()
    r = w.collect()
    assert r["lesions"][0]["site"] == "ovary_l" and r["lesions"][0]["map"]["id"] == w.markers()[0]["id"]
    assert r["lesions"][0]["pos"]                                            # the imaging window's diagram follows
    assert w.save()
    stored = O.OradsStore(db.conn).get(w.report["id"])
    assert stored["lesions"][0]["site"] == "ovary_l"
    assert [m["site"] for m in S.load_markers(db.conn, stored["id"])] == ["ovary_l"]
    w2 = made(u["gin"])
    w2.open_report(stored["id"])
    assert [(m["site"], m["lesion_no"]) for m in w2.markers()] == [("ovary_l", 1)]
    card = w.form.cards[0]                                                    # the form was loaded again
    card.rows["side"].set_value("R")                                          # differs from the marker: a warning
    card.collect()
    w._changed()
    assert "proverite stranu" in w.map_pick_label.text()
    card.rows["side"].set_value("L")
    card.collect()
    w._changed()
    html = w._html()
    assert "Levi jajnik" in html and "<img" in html
    w.uterus_map.set_selected(w.markers()[0]["id"])
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    QTest.keyClick(w.uterus_map, Qt.Key_Delete)                               # removed: the lesion loses its place
    r = w.collect()
    assert not any(k in r["lesions"][0] for k in ("site", "map", "pos"))
    _click_site(qapp, w.uterus_map, "ovary_l")
    monkeypatch.setattr(OW, "confirm_password", lambda *a, **k: True)
    w.finalize()
    assert w.report["status"] == "final" and w.uterus_map.read_only()
    assert O.OradsStore(db.conn).get(w.report["id"])["lesions"][0]["site"] == "ovary_l"
    w.collect()                                                               # signed: no apply, no error
