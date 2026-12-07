"""Building blocks of the Nuklearna medicina window (NM-2a): the TI-RADS pictograms, the thyroid and neck diagrams,
the transverse view, the theme tokens they paint with, and the print rules of thyroid.py (EU-only print, no system
prefix on a line of a system the report does not print, residents print nothing)."""
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import thyroid as T  # noqa: E402

ICON_FIELDS = (T.COMPOSITION, T.ECHOGENICITY, T.SHAPE, T.MARGIN, T.FOCI, T.NODE_FEATURES)


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _painted(pm) -> int:
    """How many pixels of the pixmap are not transparent."""
    img = pm.toImage()
    return sum(1 for y in range(img.height()) for x in range(img.width()) if img.pixelColor(x, y).alpha() > 0)


# ---------------------------------------------------------------- pictograms
def test_every_option_of_the_pictogram_fields_has_its_own_drawing(qapp):
    from sinoptik.ui import theme, tirads_icons
    theme.apply("light")
    for f in ICON_FIELDS:
        images = {}
        for o in f.options:
            pm = tirads_icons.pixmap(f.key, o.id)
            assert pm is not None and pm.width() == tirads_icons.SIZE, (f.key, o.id)
            assert _painted(pm) > 20, (f.key, o.id)                      # something is drawn
            images[o.id] = pm.toImage()
            assert tirads_icons.icon(f.key, o.id) is not None
        ids = list(images)
        for i, a in enumerate(ids):                                       # no two options look the same
            for b in ids[i + 1:]:
                assert images[a] != images[b], (f.key, a, b)
    assert tirads_icons.pixmap("indication", "palpable") is None         # fields without pictograms
    assert tirads_icons.pixmap("shape", "taller", size=56).width() == 56


def test_pictograms_follow_the_theme(qapp):
    from sinoptik.ui import theme, tirads_icons
    try:
        theme.apply("light")
        light = tirads_icons.pixmap("echogenicity", "isoechoic").toImage()
        theme.apply("dark")
        dark = tirads_icons.pixmap("echogenicity", "isoechoic").toImage()
        assert light != dark
    finally:
        theme.apply("light")


def test_icon_tokens_exist_in_both_looks():
    from sinoptik.ui import theme
    for token in ("ic_tissue", "ic_muscle", "ic_dark", "ic_bright", "ic_line"):
        assert token in theme.TOKENS[theme.LIGHT] and token in theme.TOKENS[theme.DARK], token
    for pair in (("ic_line", "base"), ("ic_bright", "ic_tissue"), ("ic_tissue", "ic_dark")):
        assert pair in theme.EDGES, pair


# ---------------------------------------------------------------- the diagrams
def test_gland_diagram_hits_lobes_thirds_and_the_isthmus(qapp):
    from sinoptik.ui.thyroid_map import ISTHMUS, ThyroidMap
    m = ThyroidMap("gland")
    for lobe in ("right", "left"):
        for third in ("upper", "middle", "lower"):
            c = m.third_rect(lobe, third).center()
            assert m.hit(c.x(), c.y()) == (lobe, third)
    c = ISTHMUS.center()
    assert m.hit(c.x(), c.y()) == ("isthmus", "")
    assert m.hit(-50, -50) is None
    # the patient's right lobe is on the viewer's left
    assert m.lobe_rect("right").center().x() < m.lobe_rect("left").center().x()


def test_neck_diagram_hits_every_level_on_both_sides(qapp):
    from sinoptik.ui.thyroid_map import NECK, ThyroidMap
    m = ThyroidMap("neck")
    seen = set()
    for lvl, side, r in NECK:
        assert m.hit(r.center().x(), r.center().y()) == (lvl, side)
        seen.add((lvl, side))
    assert {lvl for lvl, _s in seen} == {"I", "II", "III", "IV", "V", "VI"}
    assert ("III", "right") in seen and ("III", "left") in seen and ("VI", "central") in seen


def test_markers_from_nodules_and_lymph_nodes(qapp):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtCore import Qt
    from sinoptik.ui.thyroid_map import ThyroidMap, gland_point, node_point
    r = T.blank("104242", "2026-12-03", "nm")
    f = T.new_nodule(1)
    f["values"] = {"lobe": "right", "third": "lower", "size_mm": ["12", "9", "14"], "composition": "solid",
                   "echogenicity": "marked_hypo", "shape": "oval", "margin": "smooth", "foci": ["none"]}
    p = gland_point(r, f)
    assert p == {"n": 1, "lobe": "right", "third": "lower", "parts": [("right", "lower")], "size": 14.0,
                 "group": T.group(5), "cyst": False}
    assert gland_point(r, T.new_nodule(2)) is None                        # not placed yet
    cyst = dict(T.new_nodule(3), values={"lobe": "left", "composition": "pure_cyst"})
    assert gland_point(r, cyst)["cyst"] is True
    x = T.new_node(1)
    x["values"] = {"level": "III", "side": "right", "node_features": ["no_hilum", "micro"]}
    assert node_point(x)["group"] == "malignant" and node_point(T.new_node(2)) is None
    # a click places in placing mode, and a click on a marker picks it
    m = ThyroidMap("gland")
    m.resize(400, 420)
    m.set_points([p], selected=1)
    m.grab()                                                              # paints, so the markers have places
    placed, picked = [], []
    m.placed.connect(lambda a, b: placed.append((a, b)))
    m.picked.connect(picked.append)
    c = m.anchor(p)
    pos = QPointF(c.x() * m._k + m._ox, c.y() * m._k + m._oy)
    m.mousePressEvent(QMouseEvent(QMouseEvent.MouseButtonPress, pos, pos, Qt.LeftButton, Qt.LeftButton,
                                  Qt.NoModifier))
    assert picked == [1] and not placed
    m.set_placing(True)
    t = m.third_rect("left", "upper").center()
    pos = QPointF(t.x() * m._k + m._ox, t.y() * m._k + m._oy)
    m.mousePressEvent(QMouseEvent(QMouseEvent.MouseButtonPress, pos, pos, Qt.LeftButton, Qt.LeftButton,
                                  Qt.NoModifier))
    assert placed == [("left", "upper")]


def test_transverse_view_shows_taller_than_wide(qapp):
    from sinoptik.ui.thyroid_map import TransverseView
    v = TransverseView()
    assert v.ratio_text() == "Izaberite čvor."
    v.set_nodule(1, ["", "", ""])
    assert v.ratio_text().startswith("Poprečni presek")
    v.set_nodule(2, ["10", "12", "14"])
    assert v.ratio_text() == "Čvor 2: AP/T = 1,2 – viši nego širi"
    v.set_nodule(2, ["14", "10", "14"])
    assert v.ratio_text() == "Čvor 2: AP/T = 0,7"
    v.resize(300, 150)
    assert not v.grab().isNull()


# ---------------------------------------------------------------- print rules
def test_a_line_of_a_system_not_printed_loses_its_prefix():
    eu = T.blank(systems="eu")
    both = T.blank(systems="both")
    acr = T.blank(systems="acr")
    line = "ACR TI-RADS: Kontrolni ultrazvuk posle 1, 2, 3 i 5 godina."
    assert T.rec_print(eu, line) == "Kontrolni ultrazvuk posle 1, 2, 3 i 5 godina."
    assert T.rec_print(both, line) == line and T.rec_print(acr, line) == line
    assert T.rec_print(acr, "EU-TIRADS: Kontrolni ultrazvuk za godinu dana.") == "Kontrolni ultrazvuk za godinu dana."
    assert T.rec_print(eu, "  Kontrola kod endokrinologa. ") == "Kontrola kod endokrinologa."


def test_only_a_specialist_or_the_administrator_prints():
    def user(*perms):
        return SimpleNamespace(username="x", can=lambda a: a in perms)
    assert T.PERM_PRINT == "nm_print"
    assert T.may_print(user(T.PERM_PRINT)) and not T.may_print(user(T.PERM_EDIT))
    assert T.may_print(None)                                              # tools without a signed-in user


def test_printed_page_keeps_the_spacing_of_the_header_line():
    r = T.blank("104242", "2026-12-03", "nm")
    html = T.report_html(r)
    assert "ID pacijenta: 104242&nbsp; " in html and "NACRT" in html
