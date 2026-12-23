"""Fix group 4, third C (code review of v0.152.1): the look and the order panels.

- THEME1: a diagram closed before a change of look raises no error (a bound slot, not a lambda);
- TH3: the dark look draws field edges the same whether the program started dark or switched to it, at least 3:1;
- TH2: lists survive a status they do not know, lot logic follows the status and not the text, the thyroid
  pictograms of the old look are dropped, an intramammary lymph node with a clock position is drawn there;
- DUP1: the four order panels share one base and one print rule (the order sheet and its sticker: who writes that
  order type and the Administrator; a resident never, a pathologist who only reads it never);
- C44: the size fields of the imaging rules take only a plain number above 0 (at most 999 mm): „nan”, „inf”, zero
  and negative are refused while typing and named in the report's „Nedostaje” list.
Turned from the review's proof scripts theme_demo.py and theme_edges.py (pregled-koda/skripte)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import imaging as I  # noqa: E402
from sinoptik import lirads as LR  # noqa: E402
from sinoptik import orads as O  # noqa: E402
from sinoptik import thyroid as T  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PW = "lozinka12345"


@pytest.fixture(scope="module")
def app():
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication
    a = QApplication.instance() or QApplication([])
    for w in a.topLevelWidgets():        # windows left by earlier test files: a look switch would restyle them all
        w.hide()
        w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    a.setStyle("Fusion")
    return a


@pytest.fixture(autouse=True)
def _back_to_light():
    yield
    from sinoptik.ui import theme
    if theme.mode() != theme.LIGHT or theme.scheme() != theme.LIGHT:
        theme.apply(theme.LIGHT)


# ------------------------------------------------------------------------------------------------ THEME1
def _diagrams():
    from sinoptik.ui.breast_map import BreastMap
    from sinoptik.ui.lirads_map import LiverMap
    from sinoptik.ui.orads_map import OradsMap
    from sinoptik.ui.thyroid_map import ThyroidMap, TransverseView
    from sinoptik.ui.uterus_map import UterusMap
    return {"LiverMap": LiverMap, "OradsMap": OradsMap, "ThyroidMap": lambda: ThyroidMap("gland"),
            "TransverseView": TransverseView, "UterusMap": UterusMap, "BreastMap": lambda: BreastMap("R")}


@pytest.mark.parametrize("name", sorted(_diagrams()))
def test_a_closed_diagram_raises_nothing_at_a_change_of_look(app, monkeypatch, name):
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QVBoxLayout, QWidget
    from sinoptik.ui import theme
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda t, v, tb: errors.append(f"{t.__name__}: {v}"))
    for _ in range(3):                    # three windows of the kind opened and closed, then one switch
        win = QWidget()
        QVBoxLayout(win).addWidget(_diagrams()[name]())
        win.show()
        app.processEvents()
        win.close()
        win.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        app.processEvents()
    theme.apply(theme.DARK)
    app.processEvents()
    theme.apply(theme.LIGHT)
    app.processEvents()
    assert errors == []


def test_liver_and_ovary_maps_share_one_marker_base():
    from sinoptik.ui.lirads_map import LiverMap
    from sinoptik.ui.marker_map import MarkerMap
    from sinoptik.ui.orads_map import OradsMap
    assert issubclass(LiverMap, MarkerMap) and issubclass(OradsMap, MarkerMap)
    for cls in (LiverMap, OradsMap):
        own = set(vars(cls))
        assert not own & {"paintEvent", "mousePressEvent", "event", "set_points", "marker_at", "_layout"}


def test_diagrams_follow_the_look_with_a_bound_slot_not_a_lambda():
    for f in ("thyroid_map.py", "uterus_map.py", "marker_map.py", "breast_map.py"):
        text = (ROOT / "sinoptik" / "ui" / f).read_text(encoding="utf-8")
        assert "changed.connect(lambda" not in text, f


# ------------------------------------------------------------------------------------------------ TH3
EDGES = r'''
import json, sys
sys.path.insert(0, sys.argv[3])
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget
app = QApplication([]); app.setStyle("Fusion")
from sinoptik.ui import theme
theme.set_look(None if sys.argv[2] == "-" else sys.argv[2])
if sys.argv[1] == "dark-first":
    theme.apply(theme.DARK)
else:                                     # the sign-in window in light, then the user's own dark look
    theme.apply(theme.LIGHT); theme.apply(theme.DARK)
w = QWidget(); lay = QVBoxLayout(w); lay.addWidget(QPushButton("x"))
ws = {"lineedit": QLineEdit("t"), "combo": QComboBox(), "spin": QSpinBox()}
ws["combo"].addItems(["a"])
for x in ws.values():
    x.setFocusPolicy(Qt.NoFocus); lay.addWidget(x)
w.resize(300, 200); w.show(); app.processEvents()
win = theme.hex("window"); out = {}
for k, x in ws.items():
    img = x.grab().toImage(); c = win
    for yy in range(min(6, img.height())):
        c = QColor(img.pixel(img.width() // 2, yy)).name()
        if c != win:
            break
    out[k] = [c, theme.contrast(c, win)]
print("EDGES" + json.dumps(out))
'''


def _edges(tmp_path, order, look):
    script = tmp_path / "edges.py"
    script.write_text(EDGES, encoding="utf-8")
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    run = subprocess.run([sys.executable, str(script), order, look or "-", str(ROOT)], capture_output=True, text=True,
                         timeout=120, env=env)
    line = next(x for x in run.stdout.splitlines() if x.startswith("EDGES"))
    return json.loads(line[5:])


@pytest.mark.parametrize("look", [None, "scanner"])
def test_dark_field_edges_are_the_same_after_a_light_start(tmp_path, look):
    from sinoptik.ui import theme
    assert look is None or look in theme.WORKPLACE_LOOKS
    first = _edges(tmp_path, "dark-first", look)
    switched = _edges(tmp_path, "light-then-dark", look)
    assert first == switched
    for kind, (colour, ratio) in first.items():
        assert ratio >= 3.0, (kind, colour, ratio)


def test_every_workplace_look_is_covered_by_the_edge_check():
    from sinoptik.ui import theme
    assert set(theme.WORKPLACE_LOOKS) == {"scanner"}       # a new look: add it to the test above


# ------------------------------------------------------------------------------------------------ TH2
def test_lists_survive_a_status_they_do_not_know(app):
    from PySide6.QtWidgets import QTableWidgetItem
    from sinoptik.ui import lot_checks, reagent_rotation, theme
    for mod in (lot_checks, reagent_rotation):
        src = (ROOT / "sinoptik" / "ui" / f"{mod.__name__.rsplit('.', 1)[1]}.py").read_text(encoding="utf-8")
        assert 'TONES[s["status"]]' not in src and 'TONE[r["status"]]' not in src
    it = QTableWidgetItem("x")
    theme.set_item_tone(it, reagent_rotation.TONES.get("nepoznat"))       # no colour, no error


def test_diagnostics_head_survives_an_unknown_state():
    src = (ROOT / "sinoptik" / "ui" / "diagnostics.py").read_text(encoding="utf-8")
    assert "Rad je moguć, ali pogledajte upozorenja." in src


def test_lot_line_tone_follows_the_status_not_the_text(app):
    from PySide6.QtWidgets import QVBoxLayout, QWidget
    from sinoptik import lot_checks as C
    from sinoptik.ui import lot_checks as ui
    bad = ui.LotLine("Lot 12: tekst bez reči upozorenja", C.BAD)
    looks_bad = ui.LotLine("Lot 13: ne koristiti (verifikacija nije prošla), samo tekst", C.PENDING)
    assert bad.status == C.BAD and str(bad).startswith("Lot 12")
    host = QWidget()
    box = QVBoxLayout(host)
    try:
        ui.staining_line(box, bad)
        ui.staining_line(box, looks_bad)
        tones = [box.itemAt(i).widget().property("tone") for i in range(box.count())]
        assert tones == ["alarm", "warn"]
    finally:
        host.deleteLater()


def test_thyroid_pictograms_of_the_old_look_are_dropped(app):
    from sinoptik.ui import theme, tirads_icons
    key = next(iter(tirads_icons.DRAW))
    tirads_icons.pixmap(key, "x")
    assert tirads_icons._cache and all(k[0] == theme.LIGHT for k in tirads_icons._cache)
    theme.apply(theme.DARK)
    tirads_icons.pixmap(key, "x")
    assert tirads_icons._cache and all(k[0] == theme.DARK for k in tirads_icons._cache)


def test_intramammary_node_with_a_clock_is_drawn_at_its_clock(app):
    from sinoptik.ui.breast_map import BreastMap
    intra = next(k for k, v in I.BASIN_ZONES.items() if v == "intra")
    f = {"n": 1, "kind": I.LN_KIND, "values": {"ln_basin": intra, "clock": "10", "nipple_mm": "30",
                                                "finding_cat": "3"}}
    pt = I.map_point({}, f)
    assert pt["basin"] == "intra" and pt["clock"] == 10 and pt["mm"] == 30
    nowhere = I.map_point({}, {**f, "values": {**f["values"], "clock": ""}})
    assert nowhere is not None and "clock" not in nowhere
    m = BreastMap("R")
    try:
        m.resize(420, 360)
        m.set_points([pt, nowhere], None)
        m.grab()
        assert [n for n, _p in m._hits] == [1]                 # drawn once: at its clock
        hit = m._hits[0][1]
        want = m.point_for(10, 30)
        assert abs(hit.x() - want.x()) < 0.5 and abs(hit.y() - want.y()) < 0.5
    finally:
        m.deleteLater()


# ------------------------------------------------------------------------------------------------ DUP1
@pytest.fixture
def db(tmp_path):
    from sinoptik.db import CaseDB
    from sinoptik.engine import load_all
    d = CaseDB(tmp_path / "dup1.db", load_all(ROOT / "protocols"))
    yield d
    d.conn.close()


def _users(db):
    u = db.users
    return {"admin": u.create("admin", "Ana Admin", "admin", PW, must_change=False),
            "rad": u.create("rad", "Rada Radić", "radiologist", PW, title="dr", must_change=False),
            "gin": u.create("gin", "Gina Ginić", "gynecologist", PW, title="dr", must_change=False),
            "nm": u.create("nm", "Nina Nuklearna", "nuclear", PW, title="dr", must_change=False),
            "pat": u.create("pat", "Petar Patolog", "pathologist", PW, title="dr", must_change=False),
            "res": u.create("res", "Rade Rezident", "resident", PW, must_change=False),
            "tech": u.create("tech", "Hana Histolab", "technician", PW, must_change=False, lab="histo")}


def _order_modules():
    from sinoptik import imaging_orders, lirads_orders, orads_orders, thyroid_orders
    from sinoptik.ui import imaging_orders as ui_img
    from sinoptik.ui import lirads_orders as ui_lr
    from sinoptik.ui import orads_orders as ui_or
    from sinoptik.ui import thyroid_orders as ui_nm
    return [(imaging_orders, ui_img, ui_img.OrderDialog, ui_img.ReceiveDialog, "rad"),
            (lirads_orders, ui_lr, ui_lr.LiradsOrderDialog, ui_lr.LiradsReceiveDialog, "rad"),
            (orads_orders, ui_or, ui_or.OradsOrderDialog, ui_or.OradsReceiveDialog, "gin"),
            (thyroid_orders, ui_nm, ui_nm.NmOrderDialog, ui_nm.NmReceiveDialog, "nm")]


def test_the_four_order_panels_share_one_base():
    from sinoptik.ui import order_base as B
    for _store, ui, dialog, receive, _writer in _order_modules():
        assert issubclass(dialog, B.OrderDialogBase) and issubclass(receive, B.ReceiveDialogBase)
        for name in ("save", "collect", "print_sheet", "print_sticker", "show_log", "cancel_order"):
            assert name not in vars(dialog), (dialog.__name__, name)
        assert "confirm" not in vars(receive) and "find" not in vars(receive)
    from sinoptik.ui import imaging_orders
    assert imaging_orders.take_newer is B.take_newer               # the v0.155.0 „load newer” lives once


def test_print_rule_writer_and_admin_yes_resident_and_reader_no(db):
    from sinoptik.ui.order_base import may_print_order
    u = _users(db)
    for store, _ui, _d, _r, writer in _order_modules():
        assert may_print_order(u[writer], store.may_order), store.__name__
        assert may_print_order(u["admin"], store.may_order), store.__name__
        assert not may_print_order(u["res"], store.may_order), store.__name__
        assert not may_print_order(u["pat"], store.may_order), store.__name__
        assert not may_print_order(u["tech"], store.may_order), store.__name__


def test_print_page_refuses_who_may_not_print(db, monkeypatch, app):
    from PySide6.QtWidgets import QMessageBox, QWidget
    from sinoptik.ui import order_base as B
    u = _users(db)
    said = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: said.append(a[2])))
    monkeypatch.setattr(B, "_printer", lambda *a, **k: pytest.fail("the print dialog must not open"))
    for store, ui, _d, _r, _writer in _order_modules():
        for who in ("res", "pat"):
            parent = QWidget()
            parent.user = u[who]
            try:
                assert ui.print_order(parent, {"id": 1, "number": "IMG-1/26"}) is False
                assert ui.print_label(parent, {"id": 1, "number": "IMG-1/26"}) is False
            finally:
                parent.deleteLater()
    assert said and set(said) == {B.NOT_ALLOWED_PRINT}


def test_order_dialog_print_button_only_for_writer_and_admin(db, app, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from sinoptik import orads_orders as R
    from sinoptik.ui.orads_orders import OradsOrderDialog
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    u = _users(db)
    r = O.blank("104242", "2026-12-10", "gin")
    r["answers"] = {"age": "58", "lmp": "01.2019", "technique": "tv", "adequacy": "adequate",
                    "ascites": "moderate", "peritoneal": "no"}
    x = O.new_lesion(1)
    x["values"] = {"side": "L", "kind": "multi_solid", "colour": "3", "size_mm": "64"}
    x["rec"] = O.default_rec(O.offered(r, x))
    r["lesions"] = [x]
    report = O.OradsStore(db.conn).save(r, u["gin"])
    d = OradsOrderDialog(db, u["gin"], report, n=1, series=R.GIN)
    try:
        d.kind.setCurrentIndex(d.kind.findData(R.FLUID))
        d.lesion.setCurrentIndex(0)
        d.rows["o_volume"].set_value("200")
        d.taken.set_value("2026-12-10T09:00")
        assert d.save(print_after=False)
        order = d.order
    finally:
        d.deleteLater()
    seen = {}
    for who in ("gin", "admin", "pat", "res"):
        dlg = OradsOrderDialog(db, u[who], report, order=R.OradsOrderStore(db.conn).get(order["id"]))
        try:
            seen[who] = not dlg.print_btn.isHidden()
            assert not dlg.log_btn.isHidden()                       # „Dnevnik uputnice” in every order panel
        finally:
            dlg.deleteLater()
    assert seen == {"gin": True, "admin": True, "pat": False, "res": False}


# ------------------------------------------------------------------------------------------------ C44
@pytest.mark.parametrize("text", ["nan", "NaN", "inf", "-inf", "1e3", "1_0", "12 mm", "", None, True, "abc"])
def test_number_takes_only_a_plain_number(text):
    assert I.number(text) is None


@pytest.mark.parametrize("text,value", [("12", 12.0), ("12,5", 12.5), (" 7.5 ", 7.5), ("-3", -3.0), (40, 40.0)])
def test_number_still_reads_plain_numbers(text, value):
    assert I.number(text) == value


@pytest.mark.parametrize("text", ["0", "0,0", "-4", "nan", "inf", "1000", "1e2"])
def test_a_size_is_above_zero_and_at_most_999_mm(text):
    assert I.size_mm(text) is None and I.bad_size(text)


def test_good_sizes_pass_and_empty_is_not_a_bad_size():
    assert I.size_mm("0,5") == 0.5 and I.size_mm("999") == 999.0
    assert not I.bad_size("") and not I.bad_size(None) and not I.bad_size(["12", "", None])
    assert I.bad_size(["12", "0", "8"])


def test_age_nan_no_longer_crashes_the_thyroid_report():
    r = T.blank("104242")
    r["answers"]["age_years"] = "nan"
    assert T.age_of(r) is None
    r["answers"]["age_years"] = "inf"
    assert T.age_of(r) is None


def _gap_texts(gaps):
    return [t for _k, t in gaps if I.SIZE_RULE in t]


def test_breast_report_names_a_bad_size():
    r = I.blank("104242", "us", "R")
    f = I.new_finding(1)
    f["values"] = {"size_mm": ["0", "5", "4"], "nipple_mm": "inf", "clock": "10", "finding_cat": "3"}
    r["findings"] = [f]
    gaps = _gap_texts(I.missing(r))
    assert any(t.startswith("Nalaz 1: veličina") for t in gaps) and any("bradavice" in t for t in gaps)
    f["values"].update(size_mm=["6", "5", "4"], nipple_mm="30")
    assert _gap_texts(I.missing(r)) == []


def test_thyroid_report_names_a_bad_size():
    r = T.blank("104242")
    n = T.new_nodule(1)
    n["values"] = {"size_mm": ["12", "-1", "8"]}
    r["nodules"] = [n]
    assert any(t.startswith("Čvor 1:") for t in _gap_texts(T.missing(r)))


def test_liver_report_names_a_bad_size():
    r = LR.blank("104242")
    o = LR.new_obs(1)
    o["values"] = {"size_mm": "nan"}
    r["observations"] = [o]
    assert any(t.startswith("Opservacija 1:") for t in _gap_texts(LR.missing(r)))
    o["values"] = {"size_mm": "inf"}
    assert (LR.number(o["values"]["size_mm"]) or 0) < 20          # never „20 mm or more” from a pasted „inf”


def test_ovary_report_names_a_bad_size():
    r = O.blank("104242", "2026-12-10", "gin")
    x = O.new_lesion(1)
    x["values"] = {"size_mm": "0", "dims_mm": ["inf", "3", "2"]}
    r["lesions"] = [x]
    gaps = _gap_texts(O.missing(r))
    assert sum(t.startswith("Promena 1:") for t in gaps) == 2
    assert O.dims_of(x["values"])[0] is None                       # „inf” is not a dimension


def test_size_boxes_refuse_signs_exponents_and_words(app):
    from PySide6.QtGui import QValidator
    from sinoptik.ui.mm_field import MmValidator, REFUSED
    v = MmValidator()
    state = lambda t: v.validate(t, len(t))[0]                     # noqa: E731
    for t in ("nan", "inf", "-1", "1e3", "+5", "12mm", "1000", "12,55"):
        assert state(t) == QValidator.Invalid, t
    for t in ("0", "0,", "0,0"):
        assert state(t) == QValidator.Intermediate, t
    for t in ("", "12", "12,5", "0,5", "999"):
        assert state(t) == QValidator.Acceptable, t
    assert "broj veći od 0" in REFUSED


def test_the_four_rule_forms_use_the_shared_size_box():
    for f in ("thyroid_window.py", "lirads_window.py", "imaging_window.py"):
        text = (ROOT / "sinoptik" / "ui" / f).read_text(encoding="utf-8")
        assert "QDoubleValidator" not in text and "mm_field.size_box(e)" in text, f
    orads = (ROOT / "sinoptik" / "ui" / "orads_window.py").read_text(encoding="utf-8")
    assert "from .thyroid_window import FieldRow" in orads          # O-RADS uses the thyroid rows and their box
