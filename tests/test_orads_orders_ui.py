"""O-RADS orders to pathology in the windows (v0.143.0): the order dialog (biopsy or fluid, GIN / IMG number, fields
of the kind, read only once received, the log), the paper, the reception at Histolab and at the Citologija bench,
the O-RADS window (the order button on each lesion and for the ascites, the order lines, the result badge of a signed
case on the card and on the diagram marker, the „Patologija” tab), pathology's „Radiologija” tab and the laboratory
board's „Prijem O-RADS uzoraka…”."""
import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import orads as O  # noqa: E402
from sinoptik import orads_orders as R  # noqa: E402
from sinoptik import order_links as L  # noqa: E402
from sinoptik.auth import ui_visible  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PW = "lozinka12345"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture
def db(tmp_path, protocols):
    d = CaseDB(tmp_path / "orui.db", protocols)
    yield d
    d.conn.close()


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


def users(db):
    u = db.users
    return {"admin": u.create("admin", "Ana Admin", "admin", PW, must_change=False),
            "gin": u.create("gin", "Gina Ginić", "gynecologist", PW, title="dr", must_change=False),
            "rad": u.create("rad", "Rada Radić", "radiologist", PW, title="dr", must_change=False),
            "pat": u.create("pat", "Petar Patolog", "pathologist", PW, title="dr", must_change=False),
            "cyto": u.create("cyto", "Tea Citolog", "technician", PW, must_change=False, lab="cyto"),
            "histo": u.create("histo", "Hana Histolab", "technician", PW, must_change=False, lab="histo")}


def saved_report(db, user, final=False):
    r = O.blank("104242", "2026-12-10", user.username)
    r["answers"] = {"age": "58", "lmp": "01.2019", "technique": "tv", "adequacy": "adequate",
                    "ascites": "moderate", "peritoneal": "no"}
    x = O.new_lesion(1)
    x["values"] = {"side": "L", "kind": "multi_solid", "colour": "3", "size_mm": "64"}
    x["rec"] = O.default_rec(O.offered(r, x))
    r["lesions"] = [x]
    s = O.OradsStore(db.conn)
    if final:
        return s.finalize(r, user, {user.username: user.display})
    return s.save(r, user)


def sign(db, number, answers):
    cid = db.conn.execute("SELECT id FROM cases WHERE case_number=?", (number,)).fetchone()[0]
    db.conn.execute("UPDATE cases SET status='final', finalized_at='2026-12-11T10:00:00', report_text='Potpisan "
                    "izveštaj', answers=? WHERE id=?", (json.dumps(answers), cid))
    db.conn.commit()
    return cid


def received_fluid(db, protocols, u, report, number="1501/26", signed=True):
    s = R.OradsOrderStore(db.conn)
    o = s.save(dict(R.blank(report, None, R.FLUID), taken_at="2026-12-10T09:00"), u["gin"], series=R.GIN)
    s.receive(o["id"], db.users, "cyto", PW, 1, case_number=number)
    db.save(None, {"case_number": number, "patient_id": "104242"}, protocols["cy_serous"], {}, "tekst", "draft")
    if signed:
        sign(db, number, {"category": "mal"})
    return s.get(o["id"])


# ---------------------------------------------------------------- the order dialog
def test_order_dialog_biopsy_then_fluid_and_the_number(db, qapp, quiet):
    from sinoptik.ui.orads_orders import NO_LESION, OradsOrderDialog
    u = users(db)
    report = saved_report(db, u["gin"])
    d = OradsOrderDialog(db, u["gin"], report, n=1, series=R.GIN)
    try:
        assert d.kind.currentData() == R.BIOPSY and d.lesion.currentData() == 1
        assert not d.rows["o_procedure"].isHidden() and d.rows["o_fluid"].isHidden()
        assert d.rows["o_fixative_other"].isHidden() and not d.formalin.isHidden()
        assert "Jajnik – biopsija" in d.proto.text() and "Histolab" in d.proto.text()
        assert d.clinical.toPlainText().startswith("promena 1, levo") and "postmenopauza" in d.clinical.toPlainText()
        assert d.save_btn.isEnabled() and d.hitno.isHidden()          # Hitno: a pathologist or the Administrator
        d.rows["o_fixative"].set_value("Drugo (navesti)")
        d._changed()
        assert not d.rows["o_fixative_other"].isHidden() and not d.save_btn.isEnabled()
        assert "Drugi fiksativ" in d.missing.text()
        d.rows["o_fixative"].set_value(R.FORMALIN)
        d.kind.setCurrentIndex(d.kind.findData(R.FLUID))                  # the fluid: its rows, the ascites possible
        assert d.rows["o_procedure"].isHidden() and not d.rows["o_fluid"].isHidden() and d.formalin.isHidden()
        assert d.lesion.itemText(0) == NO_LESION and "Citologija" in d.proto.text()
        d.lesion.setCurrentIndex(0)
        assert d.rows["o_fluid"].value() == R.ASCITES and "ascites" in d.clinical.toPlainText()
        d.rows["o_volume"].set_value("200")
        d.taken.set_value("2026-12-10T09:00")
        assert d.save(print_after=False)
    finally:
        d.deleteLater()
    o = d.order
    assert o["number"].startswith("GIN-") and o["kind"] == R.FLUID and o["lesion_n"] is None
    assert o["answers"]["o_fluid"] == R.ASCITES and o["answers"]["o_volume"] == "200"
    assert "o_procedure" not in o["answers"] and o["formalin_at"] is None
    d2 = OradsOrderDialog(db, u["gin"], report, order=o)
    try:
        assert not d2.kind.isEnabled() and not d2.cancel_btn.isHidden() and not d2.print_btn.isHidden()
        assert any("napisana" in line for line in d2.log_lines())
    finally:
        d2.deleteLater()
    R.OradsOrderStore(db.conn).receive(o["id"], db.users, "cyto", PW, 1, case_number="1501/26")
    d3 = OradsOrderDialog(db, u["gin"], report, order=R.OradsOrderStore(db.conn).get(o["id"]))
    try:
        assert d3.save_btn.isHidden() and d3.cancel_btn.isHidden() and not d3.state.isHidden()
        assert "primila uzorak" in d3.state.text() and d3.close_btn.text() == "Zatvori"
        assert any("uzorak primljen" in line for line in d3.log_lines())
    finally:
        d3.deleteLater()


def test_radiologist_gets_an_img_number(db, qapp, quiet):
    from sinoptik.ui.orads_orders import OradsOrderDialog
    u = users(db)
    report = saved_report(db, u["rad"])
    d = OradsOrderDialog(db, u["rad"], report, n=1, series=R.series_for(u["rad"]))
    try:
        assert d.save()
    finally:
        d.deleteLater()
    assert d.order["number"].startswith("IMG-")


def test_paper_paints_black_on_white(db, qapp):
    from PySide6.QtGui import QImage, QPainter
    from sinoptik.ui.orads_orders import order_title, paint_label, paint_order
    u = users(db)
    report = saved_report(db, u["gin"])
    s = R.OradsOrderStore(db.conn)
    o = s.save(dict(R.blank(report, 1), taken_at="2026-12-10T09:00"), u["gin"], series=R.GIN)
    assert order_title(o) == "UPUTNICA ZA PATOLOGIJU (BIOPSIJA)"
    assert order_title(dict(o, kind=R.FLUID)) == "UPUTNICA ZA CITOLOŠKU ANALIZU"
    for size, paint in (((420, 594), lambda p: paint_order(p, 2.0, o, {"gin": "dr Gina Ginić"})),
                        ((112, 60), lambda p: paint_label(p, 2.0, o))):
        img = QImage(*size, QImage.Format_RGB32)
        img.fill(0xFFFFFF)
        p = QPainter(img)
        paint(p)
        p.end()
        dark = sum(1 for x in range(0, size[0], 2) for y in range(0, size[1], 2) if img.pixelColor(x, y).value() < 80)
        assert dark > 20


# ---------------------------------------------------------------- the reception
def test_reception_lists_only_what_the_bench_receives(db, qapp, quiet):
    from sinoptik.ui.orads_orders import OradsReceiveDialog, kinds_for, receive_line
    u = users(db)
    report = saved_report(db, u["gin"])
    s = R.OradsOrderStore(db.conn)
    bx = s.save(dict(R.blank(report, 1), taken_at="2026-12-10T09:00", answers=dict(R.blank(report, 1)["answers"],
                                                                                   o_cores=3)), u["gin"], series=R.GIN)
    fl = s.save(dict(R.blank(report, None, R.FLUID), taken_at="2026-12-10T09:10"), u["gin"], series=R.GIN)
    assert kinds_for(u["histo"]) == (R.BIOPSY,) and kinds_for(u["cyto"]) == (R.FLUID,)
    assert kinds_for(u["admin"]) == (R.BIOPSY, R.FLUID) and kinds_for(u["gin"]) == ()
    assert "biopsija → Histolab" in receive_line(bx) and "3 uzoraka" in receive_line(bx)
    d = OradsReceiveDialog(db, u["histo"])
    try:
        assert d.list.count() == 1 and d.current()["id"] == bx["id"] and d.count.value() == 3
        assert d.who.currentData() == "histo"
        d.pid.setText(fl["number"])
        d.find()
        assert d.list.count() == 0                                   # the fluid is not Histolab's
        d.pid.setText("104242")
        d.find()
        assert d.list.count() == 1
        d.password.setText(PW)
        assert not d.confirm()                                       # the PH number is required
        assert "broj slučaja" in d.result.text()
        d.case_number.setText("2201/26")
        d.password.setText(PW)
        assert d.confirm()
        assert "Primljeno po uputnici" in d.result.text() and "čeka slučaj 2201/26" in d.result.text()
    finally:
        d.deleteLater()
    assert s.get(bx["id"])["stage"] == "received" and L.case_of(db.conn, R.ORADS, bx["id"])["case_number"] == "2201/26"
    d = OradsReceiveDialog(db, u["cyto"])
    try:
        assert d.list.count() == 1 and d.current()["id"] == fl["id"]
        d.case_number.setText("1501/26")
        d.password.setText(PW)
        assert d.confirm() and "tabli Citologije" in d.result.text()
    finally:
        d.deleteLater()
    assert s.get(fl["id"])["stage"] == "received"


# ---------------------------------------------------------------- the O-RADS window
@pytest.fixture
def window(db, qapp, quiet):
    from sinoptik.ui.orads_window import OradsWindow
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


def test_window_order_button_lines_result_badge_and_pathology_tab(db, protocols, window, monkeypatch):
    from sinoptik.ui import orads_orders as UI
    u = users(db)
    report = saved_report(db, u["gin"], final=True)
    w = window(u["gin"])
    assert w.path_tab is not None and w.tabs.indexOf(w.path_tab) >= 0
    w.open_report(report["id"])
    card = w.form.card(1)
    assert not card.order_btn.isHidden() and not w.form.fluid_btn.isHidden()
    assert w.path_pick.count() == 0 and "nema uputnica" in w.path_panel.line.text()

    def run(dlg):
        dlg.taken.set_value("2026-12-10T09:00")
        dlg.save()
        return 1
    monkeypatch.setattr(UI.OradsOrderDialog, "exec", run)
    w.order_pathology(1)                                            # the biopsy of lesion 1
    orders = R.OradsOrderStore(db.conn).of_report(report["id"])
    assert len(orders) == 1 and orders[0]["kind"] == R.BIOPSY and orders[0]["number"].startswith("GIN-")
    assert orders[0]["number"] in card.orders_line.text() and card.result_line.isHidden()
    monkeypatch.setattr(w, "_pick_order", lambda mine: None)        # an open order: a new one is wanted
    w.order_pathology(None)                                         # the ascites
    fl = next(o for o in R.OradsOrderStore(db.conn).of_report(report["id"]) if o["kind"] == R.FLUID)
    assert fl["number"] in w.form.fluid_orders.text() and w.path_pick.count() == 2
    s = R.OradsOrderStore(db.conn)
    s.receive(orders[0]["id"], db.users, "histo", PW, 1, case_number="2201/26")
    db.save(None, {"case_number": "2201/26", "patient_id": "104242"}, protocols["ovary_ft_perit"], {}, "tekst", "draft")
    sign(db, "2201/26", {})
    w._tick()                                                       # a case signed meanwhile
    lines = R.results_of_report(db.conn, report["id"], protocols)
    assert lines.get(1) and lines[1][0].startswith("PH 2201/26: ")
    assert not card.result_line.isHidden() and "PH 2201/26" in card.result_line.text()
    assert "povezano sa slučajem 2201/26" in card.orders_line.text()
    pt = next(p for p in w.map.points if p["n"] == 1)
    assert pt["result"].startswith("PH 2201/26")
    w.map.resize(440, 330)
    w.map.set_points(w.map.points)
    n, c, _r = w.map._hits[0]
    assert "PH 2201/26" in w.map.tip_at(c.x(), c.y()) and w.map.tip_at(5, 5) == ""
    w.path_pick.setCurrentIndex(w.path_pick.findData(orders[0]["id"]))
    assert "Potpisan izveštaj" in w.path_panel.text.toPlainText()


def test_window_order_button_needs_the_permission(db, window):
    u = users(db)
    report = saved_report(db, u["gin"])
    w = window(u["pat"])                                            # never opens O-RADS, has no order right
    w.open_report(report["id"])
    assert w.form.card(1).order_btn.isHidden() and w.form.fluid_btn.isHidden()
    assert not ui_visible(u["pat"], "orads_order") and not ui_visible(u["pat"], "orads_pathology")
    assert ui_visible(u["gin"], "orads_order") and ui_visible(u["rad"], "orads_pathology")


# ---------------------------------------------------------------- pathology's „Radiologija” tab
def test_radiology_tab_lists_the_orads_orders_and_links(db, protocols, qapp, quiet):
    from sinoptik.ui.radiology_tab import RadiologyPanel
    u = users(db)
    report = saved_report(db, u["gin"], final=True)
    s = R.OradsOrderStore(db.conn)
    o = s.save(dict(R.blank(report, 1), taken_at="2026-12-10T09:00"), u["gin"], series=R.GIN)
    p = RadiologyPanel(db, user=u["pat"])
    try:
        assert p.set_patient("104242") == 1
        assert not p.orders.isHidden() and o["number"] in p.orders.text() and "biopsija → Histolab" in p.orders.text()
        assert "nije povezano sa slučajem" in p.orders.text()
        assert not p.new_btn.isHidden() and p.new_menu.actions()[0].text().startswith(f"Uputnica {o['number']}")
        assert not p.hitno_btn.isHidden()                           # waiting for the laboratory, a pathologist
        assert p.switch_hitno(p._orders[0], True) and s.get(o["id"])["hitno"] == 1
        cid = db.save(None, {"case_number": "2301/26", "patient_id": "104242"}, protocols["ovary_ft_perit"], {},
                      "tekst", "draft")
        p.case_ref = (cid, "2301/26")
        p._show()
        assert not p.link_btn.isHidden()
        assert p.link_order(p._orders[0])
        assert L.case_of(db.conn, R.ORADS, o["id"])["case_number"] == "2301/26"
        assert "povezano sa slučajem 2301/26" in p.orders.text()
    finally:
        p.deleteLater()


# ---------------------------------------------------------------- the laboratory board
def test_lab_board_reception_action(db, qapp, quiet):
    from sinoptik.ui.lab_window import LabWindow
    u = users(db)
    boards = []
    try:
        for name, shown in (("histo", True), ("cyto", True)):
            w = LabWindow(db, u[name], standalone=False)
            boards.append(w)
            assert w.a_orads.isVisible() is shown
    finally:
        for b in boards:
            b.close()
