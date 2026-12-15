"""The uterus and adnexa diagram of the Ginekologija window (v0.151.0, sinoptik/ui/uterus_map.py): a stylised coronal
view, own drawing from theme tokens, the patient's right („D”) on the viewer's left. A click places a numbered marker
and its site follows where the click lands; a click on a marker selects it, a drag moves it, Delete removes it; read
only selects but changes nothing. render() draws the same picture without a widget (for printing: light colours on
white whatever the look on screen). Helpers to and from the O-RADS diagram keep the two drawings in agreement."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def light_again(qapp):
    yield
    from sinoptik.ui import theme
    if theme.scheme() != theme.LIGHT:
        theme.apply(theme.LIGHT)


def _map(qapp):
    from sinoptik.ui.uterus_map import UterusMap
    m = UterusMap()
    m.resize(660, 570)
    return m


def _click(widget, x, y):
    """A left click at a point of the drawing (drawing units)."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    QTest.mouseClick(widget, Qt.LeftButton, Qt.NoModifier, widget.to_widget(x, y).toPoint())


def _drag(widget, a, b):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication

    def send(kind, pt, buttons):
        p = widget.to_widget(*pt)
        e = QMouseEvent(kind, QPointF(p), widget.mapToGlobal(p), Qt.LeftButton, buttons, Qt.NoModifier)
        QApplication.sendEvent(widget, e)
    send(QEvent.MouseButtonPress, a, Qt.LeftButton)
    mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    send(QEvent.MouseMove, mid, Qt.LeftButton)
    send(QEvent.MouseMove, b, Qt.LeftButton)
    send(QEvent.MouseButtonRelease, b, Qt.NoButton)


# ------------------------------------------------------------------------------------------------ the sites
def test_every_site_is_found_where_it_is_drawn_patient_right_on_the_viewer_left():
    from sinoptik.ui import uterus_map as U
    for site, (x, y) in U.SITE_HOME.items():
        assert U.site_at(x, y) == site, site
    assert U.site_at(90, 171) == "ovary_r" and U.site_at(350, 171) == "ovary_l"      # D on the viewer's left
    assert U.site_at(220, 80) == "uterus_fundus" and U.site_at(220, 160) == "uterus_corpus"
    assert U.site_at(220, 240) == "cervix" and U.site_at(150, 300) == "cul_de_sac"
    assert U.site_at(40, 100) == "adnexa_r" and U.site_at(400, 100) == "adnexa_l"
    for x, y in ((220, 5), (-3, 160), (220, U.H - 2), (220, 365), (U.W + 5, 100)):
        assert U.site_at(x, y) is None                     # above, outside or below the drawing: nothing


def test_the_tube_and_the_ovary_come_before_the_adnexal_area_around_them():
    from sinoptik.ui import uterus_map as U
    for s in ("R", "L"):
        pt = U._TUBES[s].pointAtPercent(0.6)
        assert U.site_at(pt.x(), pt.y()) == f"tube_{s.lower()}"
        assert U.site_at(pt.x(), pt.y() + 20) == f"adnexa_{s.lower()}"
        c = U.OVARY[s].center()
        assert U.site_at(c.x(), c.y()) == f"ovary_{s.lower()}"


def test_labels_and_sides_of_the_sites():
    from sinoptik.ui import uterus_map as U
    assert set(U.SITES) == set(U.LABELS) == set(U.SITE_HOME) and len(U.SITES) == 10
    assert U.site_label("ovary_r") == "Desni jajnik" and U.site_label("cul_de_sac") == "Duglasov prostor"
    assert U.site_label("cervix") == "Grlić materice" and U.site_label("x") == ""
    assert [U.site_side(s) for s in ("tube_r", "adnexa_l", "uterus_fundus", "cul_de_sac")] == ["R", "L", "mid", "mid"]
    assert U.site_side("nowhere") is None
    fx, fy = U.site_home("cervix")
    assert 0 < fx < 1 and 0 < fy < 1 and U.site_home("x") is None


def test_the_side_of_a_site_matches_the_o_rads_diagram():
    """A marker placed here shows on the O-RADS diagram on the same side, and an older O-RADS place lands on a site
    of the same side here."""
    from sinoptik.ui import orads_map as OM
    from sinoptik.ui import uterus_map as U
    for site, (x, y) in U.SITE_HOME.items():
        ox, oy = U.to_orads_position(site, x / U.W, y / U.H)
        assert OM.side_at(ox, oy) == U.site_side(site), site
    for (ox, oy), side in (((95, 161), "R"), ((345, 161), "L"), ((220, 150), "mid"), ((220, 250), "mid"),
                           ((60, 90), "R"), ((420, 260), "L"), ((159, 40), "R")):
        site, fx, fy = U.from_orads_position(ox, oy)
        assert U.site_side(site) == side and 0 <= fx <= 1 and 0 <= fy <= 1, (ox, oy, site)
        assert U.site_at_fraction(fx, fy) == site
    assert U.from_orads_position(95, 161)[0] == "ovary_r" and U.from_orads_position(345, 161)[0] == "ovary_l"
    assert U.to_orads_position("tube_l", "x", None) == U.to_orads_position("tube_l", *U.site_home("tube_l"))


# ------------------------------------------------------------------------------------------------ the widget
def test_a_click_places_a_numbered_marker_with_its_site(qapp):
    m = _map(qapp)
    placed, picked, changed = [], [], []
    m.markerPlaced.connect(placed.append)
    m.markerSelected.connect(picked.append)
    m.changed.connect(lambda: changed.append(1))
    _click(m, 350, 171)
    _click(m, 220, 160)
    _click(m, 220, 5)                                      # above the drawing: nothing
    assert [p["site"] for p in placed] == ["ovary_l", "uterus_corpus"]
    assert [p["lesion_no"] for p in placed] == [1, 2] and len(changed) == 2 and picked == []
    first = placed[0]
    assert set(first) == {"id", "site", "x", "y", "lesion_no"}
    assert abs(first["x"] - 350 / 440) < 0.01 and abs(first["y"] - 171 / 380) < 0.01
    assert m.selected() == placed[1]["id"] and [k["id"] for k in m.markers()] == [p["id"] for p in placed]
    _click(m, 350, 171)                                    # a click on a marker selects it, places nothing
    assert picked == [first["id"]] and len(placed) == 2 and m.selected() == first["id"]


def test_set_markers_keeps_copies_and_numbers_go_on(qapp):
    m = _map(qapp)
    given = [{"id": "a", "site": "cervix", "x": 0.5, "y": 0.62, "lesion_no": 4, "group": "malignant", "signed": True},
             {"site": "ovary_r", "x": 0.2, "y": 0.45, "lesion_no": 1}]
    m.set_markers(given)
    out = m.markers()
    assert out[0]["id"] == "a" and out[1]["id"] and out[0]["group"] == "malignant"
    out[0]["site"] = "x"
    assert m.markers()[0]["site"] == "cervix" and given[1].get("id") is None   # copies both ways
    assert m.next_lesion_no() == 5
    m.set_selected("a")
    assert m.selected() == "a"
    m.set_selected("nope")
    assert m.selected() is None
    m.set_markers([{"id": "z", "site": "tube_l", "x": "bad", "y": None, "lesion_no": 1}])   # a bad place: its site
    m.grab()


def test_a_drag_moves_the_marker_and_its_site_follows(qapp):
    from sinoptik.ui import uterus_map as U
    m = _map(qapp)
    m.set_markers([{"id": "a", "site": "ovary_r", "x": 90 / U.W, "y": 171 / U.H, "lesion_no": 1}])
    moved, changed = [], []
    m.markerMoved.connect(moved.append)
    m.changed.connect(lambda: changed.append(1))
    _drag(m, (90, 171), (220, 240))
    assert len(moved) == 1 and moved[0]["site"] == "cervix" and moved[0]["id"] == "a" and changed == [1]
    assert abs(moved[0]["x"] - 220 / U.W) < 0.01 and m.markers()[0]["site"] == "cervix"
    _drag(m, (220, 240), (220, 5))      # through the corpus and off the drawing: stays where it last was on a site
    last = m.markers()[0]
    assert last["site"] == "uterus_corpus" and abs(last["y"] - 122.5 / U.H) < 0.01 and len(moved) == 2
    _click(m, 220, 122.5)                                  # a click without a move is no move
    assert len(moved) == 2 and m.selected() == "a"


def test_delete_removes_the_selected_marker(qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    m = _map(qapp)
    removed = []
    m.markerRemoved.connect(removed.append)
    _click(m, 90, 171)
    _click(m, 350, 171)
    gone = m.selected()
    QTest.keyClick(m, Qt.Key_Delete)
    assert removed == [gone] and [k["site"] for k in m.markers()] == ["ovary_r"] and m.selected() is None
    QTest.keyClick(m, Qt.Key_Delete)                       # nothing selected: nothing removed
    assert removed == [gone]


def test_read_only_selects_but_never_changes(qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    m = _map(qapp)
    m.set_markers([{"id": "a", "site": "ovary_l", "x": 350 / 440, "y": 171 / 380, "lesion_no": 1}])
    m.set_read_only(True)
    assert m.read_only()
    placed, picked, moved, removed = [], [], [], []
    m.markerPlaced.connect(placed.append)
    m.markerSelected.connect(picked.append)
    m.markerMoved.connect(moved.append)
    m.markerRemoved.connect(removed.append)
    _click(m, 90, 171)
    _drag(m, (350, 171), (220, 160))
    QTest.keyClick(m, Qt.Key_Delete)
    assert placed == [] and moved == [] and removed == [] and picked == ["a"]
    assert m.markers()[0]["site"] == "ovary_l" and len(m.markers()) == 1
    m.set_read_only(False)
    _click(m, 90, 171)
    assert len(placed) == 1


# ------------------------------------------------------------------------------------------------ painting
def _image(w=440, h=380):
    from PySide6.QtGui import QImage
    img = QImage(w, h, QImage.Format_ARGB32)
    img.fill(0)
    return img


def test_render_needs_no_widget_and_prints_light_on_white_also_in_the_dark_look(qapp, light_again):
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor, QPainter
    from sinoptik.ui import theme
    from sinoptik.ui import uterus_map as U
    marks = [{"id": "a", "site": "ovary_r", "x": 90 / U.W, "y": 171 / U.H, "lesion_no": 1, "group": "malignant",
              "signed": True}]
    theme.apply(theme.DARK)
    img = _image(880, 760)
    p = QPainter(img)
    U.render(p, QRectF(0, 0, 880, 760), marks, printing=True)
    p.end()
    assert img.pixelColor(4, 4) == QColor(255, 255, 255)                    # paper: white, whatever the look
    skin = QColor(theme.TOKENS[theme.LIGHT]["map_skin"])
    assert img.pixelColor(int(220 * 2), int(150 * 2)) == skin                # the uterus in the light colour
    mk = QColor(theme.TOKENS[theme.LIGHT]["mk_malignant"])
    assert img.pixelColor(int(90 * 2) - 12, int(171 * 2) + 6) == mk          # the marker, coloured by the group
    img2 = _image(880, 760)
    p = QPainter(img2)
    U.render(p, QRectF(0, 0, 880, 760), marks)                              # on screen: the dark look
    p.end()
    assert img2.pixelColor(4, 4) == theme.color("base")
    assert img2.pixelColor(int(220 * 2), int(150 * 2)) == theme.color("map_skin")


def test_the_widget_paints_in_both_looks(qapp, light_again):
    from sinoptik.ui import theme
    m = _map(qapp)
    m.set_markers([{"id": "a", "site": "cervix", "x": 0.5, "y": 0.62, "lesion_no": 1, "group": "benign"},
                   {"id": "b", "site": "adnexa_l", "x": 0.86, "y": 0.58, "lesion_no": 2, "group": "odd"}])
    m.set_selected("a")
    for look in (theme.LIGHT, theme.DARK):
        theme.apply(look)
        assert not m.grab().isNull()


def test_the_diagram_uses_only_theme_tokens():
    from pathlib import Path

    import re
    from sinoptik.ui import theme
    src = (Path(__file__).resolve().parents[1] / "sinoptik" / "ui" / "uterus_map.py").read_text(encoding="utf-8")
    used = set(re.findall(r"""c\(f?["']([a-z_{}]+)["']\)""", src))
    used = {u for u in used if "{" not in u} | {f"mk_{g}" for g in ("benign", "probably", "suspicious", "malignant",
                                                                     "known", "none")}
    assert used and all(u in theme.TOKENS[theme.LIGHT] for u in used), used - set(theme.TOKENS[theme.LIGHT])
