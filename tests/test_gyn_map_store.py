"""Markers of the uterus diagram of the Ginekologija window (v0.151.0): kept on the O-RADS lesion (site + map, the
derived pos for the imaging window's diagram), linked to the lesion selected, side proposed from the site, side
mismatch as a warning only, unchanged on a signed report, a legend for the print, and the read-only diagram on the
pathology side („Radiologija”).

The diagram module itself (sinoptik/ui/uterus_map.py) is another part of the version; when it is not there yet, a
small stand-in with the same interface is used, so these tests check this part on its own. Expected values are
always asked from the module in use, never written in as numbers of the stand-in."""
import os
import sys
import types

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import gyn_map_store as M  # noqa: E402
from sinoptik import orads as O  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402

PW = "lozinka12345"
LABELS = {"uterus_fundus": "Dno materice", "uterus_corpus": "Telo materice", "cervix": "Grlić materice",
          "tube_r": "Desni jajovod", "tube_l": "Levi jajovod", "ovary_r": "Desni jajnik", "ovary_l": "Levi jajnik",
          "adnexa_r": "Desne adnekse", "adnexa_l": "Leve adnekse", "cul_de_sac": "Duglasov prostor"}


def _stand_in():
    """The interface of ui/uterus_map.py that this part uses (agreed with the coordinator, 15 Dec 2026)."""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QPen
    from PySide6.QtWidgets import QWidget

    mod = types.ModuleType("sinoptik.ui.uterus_map")

    def site_side(site):
        return "R" if str(site).endswith("_r") else "L" if str(site).endswith("_l") else "mid"

    def site_label(site):
        return LABELS.get(site, "")

    def from_orads_position(x, y):
        site = "adnexa_r" if x < 160 else "adnexa_l" if x > 280 else "uterus_corpus"
        return site, x / 440, y / 330

    def to_orads_position(site, fx, fy):
        return fx * 440, fy * 330

    def render(painter, rect, markers, printing=False):
        painter.setPen(QPen(Qt.black, 3))
        painter.drawEllipse(rect.adjusted(rect.width() * 0.3, rect.height() * 0.2, -rect.width() * 0.3,
                                          -rect.height() * 0.2))
        for m in markers:
            c = QPointF(rect.left() + m["x"] * rect.width(), rect.top() + m["y"] * rect.height())
            painter.drawEllipse(c, 14, 14)
            painter.drawText(QRectF(c.x() - 14, c.y() - 14, 28, 28), Qt.AlignCenter, str(m.get("lesion_no") or ""))

    class UterusMap(QWidget):
        def __init__(self, parent=None):
            super().__init__(parent)
            self.markers, self.read_only = [], False

        def set_markers(self, markers):
            self.markers = list(markers)

        def set_read_only(self, on):
            self.read_only = bool(on)

    for f in (site_side, site_label, from_orads_position, to_orads_position, render, UterusMap):
        setattr(mod, f.__name__, f)
    return mod


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def um(qapp, monkeypatch):
    try:
        from sinoptik.ui import uterus_map
        return uterus_map
    except ImportError:
        import sinoptik.ui
        mod = _stand_in()
        monkeypatch.setitem(sys.modules, "sinoptik.ui.uterus_map", mod)
        monkeypatch.setattr(sinoptik.ui, "uterus_map", mod, raising=False)
        return mod


@pytest.fixture
def db(tmp_path):
    d = CaseDB(tmp_path / "g.db", {})
    yield d
    d.conn.close()


def report(*sides) -> dict:
    r = O.blank("104242", "2026-12-15", "gin")
    r["answers"] = {"age": "40", "lmp": "11.2026", "technique": "tv", "adequacy": "adequate", "ascites": "none",
                    "peritoneal": "no"}
    for i, side in enumerate(sides, 1):
        x = O.new_lesion(i)
        x["values"] = {"side": side, "kind": "dermoid", "size_mm": "40"}
        r["lesions"].append(x)
        x["rec"] = O.default_rec(O.offered(r, x))
    return r


def mk(site, x=0.3, y=0.5, n=None, mid="m1"):
    return {"id": mid, "site": site, "x": x, "y": y, "lesion_no": n}


def test_markers_live_on_their_lesion_with_the_derived_place_for_the_imaging_window(um):
    r = report("R", "L")
    out = M.apply_markers(r, [mk("ovary_r", 0.2, 0.45, 1, "a"), mk("ovary_l", 0.8, 0.45, 2, "b")])
    assert "site" not in r["lesions"][0]                      # the report given is not changed
    one, two = out["lesions"]
    assert one["site"] == "ovary_r" and one["map"] == {"id": "a", "x": 0.2, "y": 0.45}
    assert two["site"] == "ovary_l" and two["map"]["id"] == "b"
    x, y = um.to_orads_position("ovary_r", 0.2, 0.45)
    assert one["pos"] == [round(x), round(y)]                  # the O-RADS window's diagram keeps showing it
    back = M.markers_of(out)
    assert [(m["lesion_no"], m["site"], m["x"], m["y"], m["id"]) for m in back] == \
        [(1, "ovary_r", 0.2, 0.45, "a"), (2, "ovary_l", 0.8, 0.45, "b")]
    assert all(set(m) >= {"id", "site", "x", "y", "lesion_no", "group", "signed"} for m in back)
    assert back[0]["group"] == O.group(O.final_category(out["lesions"][0], out)) and back[0]["signed"] is False


def test_the_list_is_the_whole_truth_and_bad_markers_are_not_saved(um):
    r = M.apply_markers(report("R", "L"), [mk("ovary_r", n=1), mk("ovary_l", n=2, mid="b")])
    out = M.apply_markers(r, [mk("adnexa_r", 0.25, 0.6, 1, "c"), mk("cervix", n=None, mid="free"),
                              mk("ovary_l", n=7, mid="x"), mk("nowhere", n=2), {"site": "ovary_l", "x": "a", "y": 1,
                                                                                 "lesion_no": 2}])
    one, two = out["lesions"]
    assert one["site"] == "adnexa_r" and one["map"]["id"] == "c"
    assert not {"site", "map", "pos"} & set(two)               # its marker taken away: no copy left anywhere
    assert [m["lesion_no"] for m in M.markers_of(out)] == [1]
    # x and y are fractions of the drawing: kept inside 0..1
    edge = M.apply_markers(report("R"), [mk("ovary_r", -0.5, 1.7, 1)])["lesions"][0]["map"]
    assert (edge["x"], edge["y"]) == (0.0, 1.0)
    # a marker without an id gets one, and keeps it
    got = M.apply_markers(report("R"), [{"site": "ovary_r", "x": 0.2, "y": 0.4, "lesion_no": 1}])
    mid = got["lesions"][0]["map"]["id"]
    assert mid and M.markers_of(M.apply_markers(got, M.markers_of(got)))[0]["id"] == mid


def test_a_lesion_placed_in_the_imaging_window_shows_on_the_uterus_diagram(um):
    r = report("R", "mid")
    r["lesions"][0]["pos"] = [95, 161]
    r["lesions"][1]["pos"] = ["x", None]                     # broken: left out
    (m,) = M.markers_of(r)
    site, fx, fy = um.from_orads_position(95.0, 161.0)
    assert (m["lesion_no"], m["site"]) == (1, site) and (m["x"], m["y"]) == (round(fx, 4), round(fy, 4))
    kept = M.apply_markers(r, M.markers_of(r))["lesions"][0]   # saved from the uterus diagram: now site + map
    assert kept["site"] == site and kept["map"]["x"] == round(fx, 4) and kept.get("pos")


def test_link_marker_takes_the_selected_lesion_and_proposes_its_side(um):
    r = report("R", "L")
    m, side = M.link_marker(r, mk("ovary_l", n=None), 2)
    assert m["lesion_no"] == 2 and side == um.site_side("ovary_l") == "L"
    m, side = M.link_marker(r, mk("ovary_r", n=1), None)         # moved: keeps its lesion
    assert m["lesion_no"] == 1 and side == "R"
    m, side = M.link_marker(r, mk("cul_de_sac", n=None), None)   # nothing selected: on screen only
    assert m["lesion_no"] is None and side is None
    m, side = M.link_marker(r, mk("uterus_corpus", n=None), 9)   # a number the report has not got
    assert m["lesion_no"] is None and side is None
    m, side = M.link_marker(r, mk("uterus_corpus", n=None), 1)
    assert side == um.site_side("uterus_corpus") == "mid"


def test_side_mismatch_is_a_warning_only_and_changes_no_category(um):
    r = report("R", "L", "mid")
    out = M.apply_markers(r, [mk("ovary_l", n=1), mk("ovary_l", n=2, mid="b"), mk("ovary_r", n=3, mid="c")])
    warn = M.side_warnings(out)
    assert len(warn) == 1 and warn[0].startswith("Promena 1:") and "desno" in warn[0] \
        and um.site_label("ovary_l") in warn[0]
    assert O.report_category(out) == O.report_category(r)          # the O-RADS category does not move
    assert [O.category(x["values"], out) for x in out["lesions"]] == [O.category(x["values"], r) for x in r["lesions"]]
    assert O.missing(out) == O.missing(r)                           # and signing is not blocked by it
    assert M.side_warnings(report("R")) == []


def test_legend_lines_by_lesion_number(um):
    lines = M.legend_lines([mk("ovary_l", n=2), mk("ovary_r", n=1), mk("cervix", n=None)])
    assert lines == [f"1 – {um.site_label('ovary_r')}", f"2 – {um.site_label('ovary_l')}"]
    assert lines[0] == "1 – Desni jajnik"


def test_store_saves_loads_and_never_changes_a_signed_report(db, um):
    s = O.OradsStore(db.conn)
    gin = db.users.create("gin", "Gina Ginić", "gynecologist", PW, title="dr", must_change=False)
    stored = s.save(report("R", "L"), gin)
    after = M.save_markers(db.conn, stored["id"], [mk("ovary_r", 0.21, 0.5, 1)], gin)
    assert after["version"] == stored["version"] + 1 and after["lesions"][0]["site"] == "ovary_r"
    assert [(m["lesion_no"], m["site"], m["x"]) for m in M.load_markers(db.conn, stored["id"])] == [(1, "ovary_r", 0.21)]
    assert [x["action"] for x in s.log(stored["id"])] == ["created", "saved"]
    # the O-RADS window saving the report again keeps the markers (they are part of the lesion)
    again = s.save(after, gin)
    assert M.load_markers(db.conn, stored["id"])[0]["site"] == "ovary_r" and again["lesions"][0]["map"]
    signed = s.finalize(again, gin)
    assert signed["status"] == "final"
    with pytest.raises(M.GynMapError):
        M.save_markers(db.conn, stored["id"], [mk("ovary_l", n=1)], gin)
    with pytest.raises(M.GynMapError):
        M.apply_markers(signed, [])
    assert M.load_markers(db.conn, stored["id"])[0]["site"] == "ovary_r"
    assert M.load_markers(db.conn, 999) == []
    with pytest.raises(M.GynMapError):
        M.save_markers(db.conn, 999, [], gin)


def test_pathology_sees_the_diagram_read_only(db, um):
    from sinoptik.ui.radiology_tab import RadiologyPanel
    s = O.OradsStore(db.conn)
    gin = db.users.create("gin", "Gina Ginić", "gynecologist", PW, title="dr", must_change=False)
    r = s.save(report("R", "L"), gin)
    r = M.save_markers(db.conn, r["id"], [mk("ovary_r", 0.2, 0.5, 1), mk("ovary_l", 0.8, 0.5, 2, "b")], gin)
    s.finalize(r, gin)
    plain = s.finalize(s.save(dict(report("R"), patient_id="105555"), gin), gin)
    read_only = []
    orig = um.UterusMap.set_read_only
    um_cls = um.UterusMap

    def spy(self, on):
        read_only.append(bool(on))
        return orig(self, on)
    import pytest as _p
    mp = _p.MonkeyPatch()
    mp.setattr(um_cls, "set_read_only", spy)
    panel = RadiologyPanel(db)
    try:
        assert panel.set_patient("104242") == 1
        assert not panel.gyn_box.isHidden() and panel.gyn_map is not None
        assert read_only == [True]
        assert f"1 – {um.site_label('ovary_r')}" in panel.gyn_legend.text()
        assert panel.set_patient(plain["patient_id"]) == 1          # a report without markers: no diagram
        assert panel.gyn_box.isHidden()
        panel.set_patient("")
        assert panel.gyn_box.isHidden()
    finally:
        mp.undo()
        panel.deleteLater()
