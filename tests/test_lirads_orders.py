"""LI-RADS liver biopsy orders (v0.145.0, plan step 8, LI-RADS half): from a saved LI-RADS report (CT/MR, ultrasound
surveillance, treatment response) the radiologist orders a needle biopsy of one observation, received at Histolab.
Numbers IMG-nnnn/yy shared with the imaging centre and the O-RADS IMG orders; stages, the reception with the
technician's password and the PH number, cancel and undo with a reason, „Hitno”, the log, the paper; the case may
have only the liver biopsy template, CAP HCC or CAP intrahepatic bile ducts; the signed report comes back read only
with a short result line on the observation and its diagram marker. One source in order_sources. No names, no MKB,
no risk percentage."""
import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import hitno as H  # noqa: E402
from sinoptik import imaging_orders as IO  # noqa: E402
from sinoptik import lirads as LR  # noqa: E402
from sinoptik import lirads_orders as R  # noqa: E402
from sinoptik import order_links as L  # noqa: E402
from sinoptik import order_sources as OS  # noqa: E402
from sinoptik import workplace as W  # noqa: E402
from sinoptik.auth import PERMISSIONS, UI_OPTIONS, ui_visible  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

from tests.test_lirads import _exam, _obs  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PW = "lozinka12345"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture
def db(tmp_path, protocols):
    d = CaseDB(tmp_path / "lro.db", protocols)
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


def users(db):
    u = db.users
    return {"admin": u.create("admin", "Ana Admin", "admin", PW, must_change=False),
            "rad": u.create("rad", "Ivana Ivić", "radiologist", PW, title="dr", must_change=False),
            "gin": u.create("gin", "Gina Ginić", "gynecologist", PW, title="dr", must_change=False),
            "pat": u.create("pat", "Petar Patolog", "pathologist", PW, title="dr", must_change=False),
            "rez": u.create("rez", "Rada Rezident", "resident", PW, must_change=False),
            "cyto": u.create("cyto", "Tea Citolog", "technician", PW, must_change=False, lab="cyto"),
            "histo": u.create("histo", "Hana Histolab", "technician", PW, must_change=False, lab="histo")}


def report_of(db, user, final=False):
    r = _exam()
    r["afp"] = {"id": "afp", "name": "AFP", "value": "48", "unit": "µg/L", "low": "", "high": "7", "date": ""}
    r["observations"] = [_obs(1, size_mm="24", aphe="nonrim", washout="nonperipheral"),
                         _obs(2, segments=["II", "III"], size_mm="12")]
    s = LR.LiradsStore(db.conn)
    if final:
        return s.finalize(r, user, {user.username: user.display})
    return s.save(r, user)


def sign(db, number, answers=None):
    cid = db.conn.execute("SELECT id FROM cases WHERE case_number=?", (number,)).fetchone()[0]
    db.conn.execute("UPDATE cases SET status='final', finalized_at='2026-12-11T10:00:00', report_text='Potpisan "
                    "izveštaj', answers=? WHERE id=?", (json.dumps(answers or {}), cid))
    db.conn.commit()
    return cid


def case(db, protocols, number, protocol="liver_hcc"):
    return db.save(None, {"case_number": number, "patient_id": "104242"}, protocols[protocol], {}, "tekst", "draft")


# ---------------------------------------------------------------- numbers, the source, permissions
def test_numbers_stage_and_the_source(protocols):
    assert R.number_text({"year": 2026, "seq": 7}) == "IMG-0007/26"
    assert R.parse_number(" img 7/26 ") == (2026, 7) and R.parse_number("GIN-0007/26") is None
    assert R.stage({}) == "ordered" and R.stage({"taken_at": "x"}) == "taken"
    assert R.stage({"status": "cancelled", "received_at": "y"}) == "cancelled"
    s = OS.get(R.LIRADS)
    assert s is not None and s.order_table == "lirads_orders" and s.log_table == "lirads_order_log"
    assert s.tab == "Radiologija" and s.hitno and s.cyto_rank is None
    assert L.allowed_for_order(R.LIRADS, {}) == {"nt_liver_bx", "liver_hcc", "bileductih"}
    assert {"liver_hcc", "bileductih"} <= set(protocols)
    assert "lirads_orders" in H.tables() and OS.table_labels()["lirads_orders"] == "LI-RADS uputi"
    assert ("lirads_orders", "1=1") in IO.IMG_TABLES


def test_permissions_specialists_only():
    assert PERMISSIONS["lirads_order"] == {"admin", "radiologist"}
    assert PERMISSIONS["lirads_pathology_view"] == {"admin", "radiologist"}
    assert UI_OPTIONS["lirads_order"] == ("lirads_order",) and UI_OPTIONS["lirads_pathology"] == ("lirads_pathology_view",)
    assert {"lirads_order", "lirads_pathology"} <= W.ROLE_OPTIONS[W.IMAGING]


def test_a_new_order_takes_the_observation_and_the_clinical_line(db):
    u = users(db)
    report = report_of(db, u["rad"])
    o = R.LiradsOrderStore(db.conn).new_for(report["id"], 1)
    assert o["obs"].startswith("Opservacija 1 – ") and "24 mm" in o["obs"] and o["obs"].endswith("LR-5")
    clin = o["answers"]["o_clinical"]
    assert clin.startswith("LR-5; opservacija 1") and "CT/MR" in clin and "AFP 48" in clin
    assert o["answers"]["o_procedure"] == R.PROCEDURES[0] and o["answers"]["o_fixative"] == R.FORMALIN
    assert o["answers"]["o_target"] == R.TARGETS[0] and o["obs_n"] == 1
    two = R.blank(report, 2)
    assert "II" in two["obs"] and two["obs_n"] == 2
    assert "%" not in clin and "MKB" not in clin


def test_missing_fields():
    gaps = dict(R.order_missing({"answers": {}}))
    assert {"patient_id", "report_id", "obs_n", "o_procedure", "o_target", "o_guidance", "o_fixative"} <= set(gaps)
    ok = {"patient_id": "1", "report_id": 1, "obs_n": 1,
          "answers": {"o_procedure": R.PROCEDURES[0], "o_target": R.TARGETS[0], "o_guidance": R.GUIDANCE[0],
                      "o_fixative": R.FORMALIN}}
    assert not R.order_missing(ok)
    other = dict(ok, answers=dict(ok["answers"], o_fixative=R.OTHER_FIX))
    assert set(dict(R.order_missing(other))) == {"o_fixative_other"}
    bad = dict(ok, taken_at="2026-12-10T10:00:00", formalin_at="2026-12-10T09:00:00")
    assert "formalin_at" in dict(R.order_missing(bad))


# ---------------------------------------------------------------- saving and numbering
def test_who_may_order_and_img_numbers(db):
    u = users(db)
    report = report_of(db, u["rad"])
    s = R.LiradsOrderStore(db.conn)
    o = s.new_for(report["id"], 1)
    for k in ("rez", "pat", "gin"):
        with pytest.raises(R.OrderError):
            s.save(o, u[k])
    first = s.save(o, u["rad"])
    assert first["number"].startswith("IMG-0001/") and first["stage"] == "ordered" and first["_source"] == R.LIRADS
    second = s.save(R.blank(report, 2), u["admin"])
    assert second["number"].startswith("IMG-0002/") and second["obs_n"] == 2
    assert [x["action"] for x in s.log(first["id"])] == ["created"]
    assert [x["number"] for x in s.of_report(report["id"])] == [first["number"], second["number"]]
    assert s.by_number(first["number"])["id"] == first["id"]


def test_the_img_series_is_shared_with_the_imaging_centre_and_orads(db):
    from sinoptik import orads_orders as RO
    u = users(db)
    report = report_of(db, u["rad"])
    s = R.LiradsOrderStore(db.conn)
    a = s.save(s.new_for(report["id"], 1), u["rad"])
    year = a["year"]
    IO.OrderStore(db.conn)
    RO.OradsOrderStore(db.conn)
    assert IO.next_seq(db.conn, year) == 2                             # the imaging centre goes on from IMG-0002
    db.conn.execute("INSERT INTO imaging_orders (year, seq, patient_id, report_id, finding_n, side, status, data, "
                    "version) VALUES (?,?,?,?,?,?,'open','{}',1)", (year, 2, "104242", 1, 1, "R"))
    db.conn.commit()
    b = s.save(R.blank(report, 1), u["rad"])
    assert b["number"].startswith("IMG-0003/")
    assert IO.img_taken_elsewhere(db.conn, year, 3, "imaging_orders")
    assert IO.img_taken_elsewhere(db.conn, year, 2, R.TABLE)
    assert not IO.img_taken_elsewhere(db.conn, year, 9, R.TABLE)


def test_change_conflict_wrong_patient_and_observation(db):
    u = users(db)
    report = report_of(db, u["rad"])
    s = R.LiradsOrderStore(db.conn)
    saved = s.save(s.new_for(report["id"], 1), u["rad"])
    taken = s.save(dict(saved, taken_at="2026-12-10T09:00:00", formalin_at="2026-12-10T09:05:00"), u["rad"])
    assert taken["stage"] == "taken" and taken["version"] == 2
    with pytest.raises(R.OrderConflict):
        s.save(saved, u["rad"])                                        # an old version
    with pytest.raises(R.OrderError):
        s.save(dict(R.blank(report, 1), patient_id="5"), u["rad"])
    with pytest.raises(R.OrderError):
        s.save(dict(R.blank(report, 1), obs_n=9), u["rad"])
    assert OS.get(R.LIRADS).fixation(taken) == {"removed_at": "2026-12-10T09:00:00",
                                                "formalin_in": "2026-12-10T09:05:00"}
    bg = s.save(dict(R.blank(report, 1), answers=dict(R.blank(report, 1)["answers"], o_bg_cores="2")), u["rad"])
    assert "o_bg_cores" not in bg["answers"]                           # only with the background liver taken too
    zero = s.save(dict(R.blank(report, 1), answers=dict(R.blank(report, 1)["answers"], o_cores=0)), u["rad"])
    assert "o_cores" not in zero["answers"]                            # the empty spin box of the dialog


def test_hitno_only_by_a_pathologist_or_admin(db):
    u = users(db)
    report = report_of(db, u["rad"])
    s = R.LiradsOrderStore(db.conn)
    with pytest.raises(R.OrderError):
        s.save(s.new_for(report["id"], 1), u["rad"], hitno=True)
    a = s.save(s.new_for(report["id"], 1), u["rad"])
    b = s.save(s.new_for(report["id"], 2), u["rad"])
    with pytest.raises(R.OrderError):
        s.set_hitno(b["id"], u["rad"], True)
    assert s.set_hitno(b["id"], u["pat"], True) and not s.set_hitno(b["id"], u["pat"], True)
    assert [x["id"] for x in s.waiting()][0] == b["id"]                # urgent first
    assert R.stage_line(s.get(b["id"])).startswith("HITNO · IMG-0002/")
    assert [x["action"] for x in s.log(b["id"])][-1] == H.ON_ACTION and a["id"] != b["id"]


# ---------------------------------------------------------------- the reception
def test_histolab_receives_with_the_ph_number_and_allowed_templates(db, protocols):
    u = users(db)
    report = report_of(db, u["rad"])
    s = R.LiradsOrderStore(db.conn)
    a = s.save(s.new_for(report["id"], 1), u["rad"])
    with pytest.raises(R.OrderError):
        s.receive(a["id"], db.users, "histo", PW, 2, case_number="")       # the PH number is required
    with pytest.raises(R.OrderError):
        s.receive(a["id"], db.users, "cyto", PW, 2, case_number="1201/26")  # not the cytology bench
    with pytest.raises(R.OrderError):
        s.receive(a["id"], db.users, "histo", "kriva", 2, case_number="1201/26")
    got = s.receive(a["id"], db.users, "histo", PW, 2, "dva cilindra", "1201/26")
    assert got["stage"] == "received" and got["received_by"] == "histo" and got["received_count"] == 2
    assert L.case_of(db.conn, R.LIRADS, a["id"])["case_number"] == "1201/26"
    with pytest.raises(R.OrderError):
        s.receive(a["id"], db.users, "histo", PW, 2, case_number="1201/26")  # already received
    with pytest.raises(Exception):
        case(db, protocols, "1201/26", "cy_serous")                           # not a template the order allows
    c = case(db, protocols, "1201/26", "bileductih")
    assert L.links_of_case(db.conn, c)[0]["source"] == R.LIRADS


def test_cancel_and_undo_receive(db):
    u = users(db)
    report = report_of(db, u["rad"])
    s = R.LiradsOrderStore(db.conn)
    a = s.save(s.new_for(report["id"], 1), u["rad"])
    with pytest.raises(R.OrderError):
        s.cancel(a["id"], u["rad"], " ")
    c = s.cancel(a["id"], u["rad"], "pacijent odustao")
    assert c["stage"] == "cancelled" and c["cancel_reason"] == "pacijent odustao"
    with pytest.raises(R.OrderError):
        s.receive(a["id"], db.users, "histo", PW, 1, case_number="1401/26")
    b = s.save(s.new_for(report["id"], 1), u["rad"])
    s.receive(b["id"], db.users, "histo", PW, 1, case_number="1402/26")
    with pytest.raises(R.OrderError):
        s.cancel(b["id"], u["rad"], "kasno")
    with pytest.raises(R.OrderError):
        s.undo_receive(b["id"], u["rad"], "greška")
    back = s.undo_receive(b["id"], u["admin"], "pogrešna uputnica")
    assert back["stage"] == "ordered" and L.case_of(db.conn, R.LIRADS, b["id"]) is None
    assert [x["action"] for x in s.log(b["id"])][:2] == ["created", "received"]


# ---------------------------------------------------------------- the case and the result back
def test_new_case_from_the_order_and_the_signed_result_line(db, protocols):
    u = users(db)
    report = report_of(db, u["rad"])
    s = R.LiradsOrderStore(db.conn)
    a = s.save(s.new_for(report["id"], 1), u["rad"])
    s.receive(a["id"], db.users, "histo", PW, 1, case_number="1501/26")
    start = L.order_start(db.conn, s.get(a["id"]), R.LIRADS)
    assert start["protocol"] == R.BIOPSY_PROTOCOL == "nt_liver_bx" and start["case_number"] == "1501/26"
    assert start["answers"]["clinical_data"].startswith(f"Uputnica {a['number']}: LR-5")
    assert R.result_line(db.conn, a["id"], protocols) == ""                  # nothing before signing
    case(db, protocols, "1501/26")
    assert R.result_line(db.conn, a["id"], protocols) == ""
    sign(db, "1501/26")
    line = R.result_line(db.conn, a["id"], protocols)
    assert line.startswith("PH 1501/26: ") and len(line) <= len("PH 1501/26: ") + R.RESULT_MAX
    assert R.results_of_report(db.conn, report["id"], protocols) == {1: [line]}
    assert L.signed_report(db.conn, R.LIRADS, a["id"])["state"] == "final"
    assert "%" not in line


def test_paper_lines_and_sticker(db):
    u = users(db)
    report = report_of(db, u["rad"])
    s = R.LiradsOrderStore(db.conn)
    o = s.new_for(report["id"], 1)
    o["answers"].update(o_cores="2", o_needle="18 G", o_target=R.TARGETS[1], o_bg_cores="1")
    a = s.save(dict(o, taken_at="2026-12-10T09:00:00"), u["rad"])
    lines = R.order_lines(a, {"rad": "dr Ivana Ivić"})
    text = "\n".join(lines)
    assert lines[0].startswith("LI-RADS → Patologija (Histolab)") and a["number"] in lines[0]
    assert "ID pacijenta: 104242" in text and "dr Ivana Ivić, radiologija" in text
    assert "Perkutana iglena biopsija (core), navođenje: ultrazvuk, igla 18 G" in text
    assert "Uzima se: opservacija i posebno pozadinska jetra; cilindara iz opservacije: 2; cilindara pozadinske " \
           "jetre (posebna posuda): 1" in text
    assert "Šablon patologije: šablon „Jetra – iglena biopsija”" in text and "Klinički podaci: LR-5" in text
    assert "%" not in text.replace("10 % puferisani", "") and "MKB" not in text
    assert R.label_lines(a)[0] == "ID 104242 · opservacija 1 · jetra"       # RO5: the number is in the bar code


# ---------------------------------------------------------------- the dialogs
def test_order_dialog_saves_with_an_img_number(db, qapp, quiet):
    from sinoptik.ui.lirads_orders import LiradsOrderDialog
    u = users(db)
    report = report_of(db, u["rad"])
    d = LiradsOrderDialog(db, u["rad"], report, n=2)
    try:
        assert d.obs.currentData() == 2 and d.obs.count() == 2
        assert "Jetra – iglena biopsija" in d.proto.text() and "Histolab" in d.proto.text()
        assert d.rows["o_bg_cores"].isHidden() and d.rows["o_fixative_other"].isHidden()
        assert d.save_btn.isEnabled() and d.hitno.isHidden()          # Hitno: a pathologist or the Administrator
        d.rows["o_target"].set_value(R.TARGETS[1])
        d._changed()
        assert not d.rows["o_bg_cores"].isHidden()
        d.rows["o_fixative"].set_value(R.OTHER_FIX)
        d._changed()
        assert not d.save_btn.isEnabled() and "Drugi fiksativ" in d.missing.text()
        d.rows["o_fixative"].set_value(R.FORMALIN)
        d.obs.setCurrentIndex(d.obs.findData(1))
        assert d.clinical.toPlainText().startswith("LR-5; opservacija 1")
        d.taken.set_value("2026-12-10T09:00")
        assert d.save(print_after=False)
    finally:
        d.deleteLater()
    o = d.order
    assert o["number"].startswith("IMG-") and o["obs_n"] == 1 and o["answers"]["o_target"] == R.TARGETS[1]
    d2 = LiradsOrderDialog(db, u["rad"], report, order=o)
    try:
        assert not d2.cancel_btn.isHidden() and not d2.print_btn.isHidden()
        assert any("napisana" in line for line in d2.log_lines())
    finally:
        d2.deleteLater()
    R.LiradsOrderStore(db.conn).receive(o["id"], db.users, "histo", PW, 2, case_number="1601/26")
    d3 = LiradsOrderDialog(db, u["rad"], report, order=R.LiradsOrderStore(db.conn).get(o["id"]))
    try:
        assert d3.save_btn.isHidden() and d3.cancel_btn.isHidden() and not d3.state.isHidden()
        assert "primio uzorak" in d3.state.text() and d3.close_btn.text() == "Zatvori"
    finally:
        d3.deleteLater()


def test_paper_paints_black_on_white(db, qapp):
    from PySide6.QtGui import QImage, QPainter
    from sinoptik.ui.lirads_orders import paint_label, paint_order
    u = users(db)
    report = report_of(db, u["rad"])
    s = R.LiradsOrderStore(db.conn)
    o = s.save(dict(s.new_for(report["id"], 1), taken_at="2026-12-10T09:00"), u["rad"])
    for size, paint in (((420, 594), lambda p: paint_order(p, 2.0, o, {"rad": "dr Ivana Ivić"})),
                        ((112, 60), lambda p: paint_label(p, 2.0, o))):
        img = QImage(*size, QImage.Format_RGB32)
        img.fill(0xFFFFFF)
        p = QPainter(img)
        paint(p)
        p.end()
        dark = sum(1 for x in range(0, size[0], 2) for y in range(0, size[1], 2) if img.pixelColor(x, y).value() < 80)
        assert dark > 20


def test_reception_dialog_at_histolab(db, qapp, quiet):
    from sinoptik.ui.lirads_orders import LiradsReceiveDialog, receive_line
    u = users(db)
    report = report_of(db, u["rad"])
    s = R.LiradsOrderStore(db.conn)
    o = s.new_for(report["id"], 1)
    o["answers"].update(o_cores="3")
    a = s.save(dict(o, taken_at="2026-12-10T09:00"), u["rad"])
    assert "biopsija jetre → Histolab" in receive_line(a) and "cilindara: 3" in receive_line(a)
    assert R.may_receive(u["histo"]) and R.may_receive(u["admin"]) and not R.may_receive(u["cyto"])
    assert not R.may_receive(u["rad"])
    d = LiradsReceiveDialog(db, u["histo"])
    try:
        assert d.list.count() == 1 and d.current()["id"] == a["id"] and d.who.currentData() == "histo"
        d.pid.setText(a["number"])
        d.find()
        assert d.list.count() == 1
        d.pid.setText("999")
        d.find()
        assert d.list.count() == 0 and "Nema LI-RADS uputnice" in d.result.text()
        d.pid.setText("104242")
        d.find()
        d.password.setText(PW)
        assert not d.confirm() and "broj slučaja" in d.result.text()
        d.case_number.setText("2201/26")
        d.password.setText(PW)
        assert d.confirm() and "čeka slučaj 2201/26" in d.result.text()
    finally:
        d.deleteLater()
    assert s.get(a["id"])["stage"] == "received"


def test_lab_board_reception_action(db, qapp, quiet):
    from sinoptik.ui.lab_window import LabWindow
    u = users(db)
    boards = []
    try:
        for name, shown in (("histo", True), ("cyto", False)):
            w = LabWindow(db, u[name], standalone=False)
            boards.append(w)
            assert w.a_lirads.isVisible() is shown, name
    finally:
        for b in boards:
            b.close()


# ---------------------------------------------------------------- the LI-RADS window
@pytest.fixture
def window(db, qapp, quiet):
    from sinoptik.ui.lirads_window import LiradsWindow
    out = []

    def make(user):
        w = LiradsWindow(db, user)
        out.append(w)
        return w
    yield make
    for w in out:
        w.dirty = False
        w.close()
        w.deleteLater()


def test_window_order_button_lines_result_badge_and_pathology_tab(db, protocols, window, monkeypatch):
    from sinoptik.ui import lirads_orders as UI
    u = users(db)
    report = report_of(db, u["rad"], final=True)
    w = window(u["rad"])
    assert w.path_tab is not None and w.tabs.tabText(w.tabs.indexOf(w.path_tab)) == "Patologija"
    w.open_report(report["id"])
    card = w.form.card(1)
    assert not card.order_btn.isHidden()                             # also on a signed report
    assert w.path_pick.count() == 0 and "nema uputnica" in w.path_panel.line.text()

    def run(dlg):
        dlg.taken.set_value("2026-12-10T09:00")
        dlg.save()
        return 1
    monkeypatch.setattr(UI.LiradsOrderDialog, "exec", run)
    w.order_biopsy(1)
    orders = R.LiradsOrderStore(db.conn).of_report(report["id"])
    assert len(orders) == 1 and orders[0]["number"].startswith("IMG-") and orders[0]["obs_n"] == 1
    assert orders[0]["number"] in card.orders_line.text() and card.result_line.isHidden()
    assert w.path_pick.count() == 1
    monkeypatch.setattr(w, "_pick_order", lambda mine: False)        # an open order: the doctor closes the menu
    w.order_biopsy(1)
    assert len(R.LiradsOrderStore(db.conn).of_report(report["id"])) == 1
    s = R.LiradsOrderStore(db.conn)
    s.receive(orders[0]["id"], db.users, "histo", PW, 1, case_number="2301/26")
    case(db, protocols, "2301/26")
    sign(db, "2301/26")
    w._tick()                                                        # a case signed meanwhile
    assert not card.result_line.isHidden() and "PH 2301/26" in card.result_line.text()
    assert "povezano sa slučajem 2301/26" in card.orders_line.text()
    pt = next(p for p in w.map.points if p["n"] == 1)
    assert pt["result"].startswith("PH 2301/26")
    assert next(p for p in w.map.points if p["n"] == 2)["result"] == ""
    w.map.resize(440, 300)
    w.map.set_points(w.map.points)
    _n, c, _r = next(h for h in w.map._hits if h[0] == 1)
    assert "PH 2301/26" in w.map.tip_at(c.x(), c.y()) and w.map.tip_at(2, 2) == ""
    w.map.grab()                                                     # paints the „P” tag without error
    w.path_pick.setCurrentIndex(w.path_pick.findData(orders[0]["id"]))
    assert "Potpisan izveštaj" in w.path_panel.text.toPlainText()


def test_window_draft_report_is_saved_before_the_order(db, window, monkeypatch):
    from sinoptik.ui import lirads_orders as UI
    u = users(db)
    w = window(u["rad"])
    w.new_exam(ask=False, kind=LR.KIND_CTMR)
    w.f_patient.setText("104242")
    rows = w.form.rows
    rows["age_years"].set_value("62")
    rows["risk"].set_value(["cirrhosis"])
    rows["modality"].set_value("ct")
    rows["phases"].set_value(["arterial", "pvp", "delayed"])
    rows["adequacy"].set_value("adequate")
    card = w.form.add_obs()
    card.rows["segments"].set_value(["VI"])
    card.rows["size_mm"].set_value("15")
    seen = []
    monkeypatch.setattr(UI.LiradsOrderDialog, "exec", lambda dlg: seen.append(dlg.report["id"]) or 0)
    w.order_biopsy(card.n)
    assert w.report.get("id") is not None and seen == [w.report["id"]] and not w.dirty


def test_window_order_button_needs_the_permission(db, window):
    u = users(db)
    report = report_of(db, u["rad"])
    w = window(u["pat"])                                             # never opens LI-RADS, has no order right
    w.open_report(report["id"])
    assert w.form.card(1).order_btn.isHidden() and w.path_tab is None
    assert not ui_visible(u["pat"], "lirads_order") and not ui_visible(u["rez"], "lirads_pathology")
    assert ui_visible(u["rad"], "lirads_order") and ui_visible(u["admin"], "lirads_pathology")


# ---------------------------------------------------------------- pathology's „Radiologija” tab
def test_radiology_tab_lists_the_lirads_orders_and_links(db, protocols, qapp, quiet):
    from sinoptik.ui.radiology_tab import RadiologyPanel
    u = users(db)
    report = report_of(db, u["rad"], final=True)
    s = R.LiradsOrderStore(db.conn)
    o = s.save(dict(s.new_for(report["id"], 1), taken_at="2026-12-10T09:00"), u["rad"])
    p = RadiologyPanel(db, user=u["pat"])
    try:
        assert p.set_patient("104242") == 1
        assert not p.orders.isHidden() and o["number"] in p.orders.text()
        assert "biopsija jetre → Histolab" in p.orders.text() and "nije povezano sa slučajem" in p.orders.text()
        assert not p.new_btn.isHidden() and p.new_menu.actions()[0].text().startswith(f"Uputnica {o['number']}")
        assert not p.hitno_btn.isHidden()                            # waiting for the laboratory, a pathologist
        assert p.switch_hitno(p._orders[0], True) and s.get(o["id"])["hitno"] == 1
        cid = case(db, protocols, "2401/26")
        p.case_ref = (cid, "2401/26")
        p._show()
        assert not p.link_btn.isHidden()
        assert p.link_order(p._orders[0])
        assert L.case_of(db.conn, R.LIRADS, o["id"])["case_number"] == "2401/26"
        assert "povezano sa slučajem 2401/26" in p.orders.text()
    finally:
        p.deleteLater()
