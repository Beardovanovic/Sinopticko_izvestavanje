"""v0.60.1: the laboratory enters an order a doctor wrote on a paper Uputnica („Nova narudžbenica sa uputnice…”).

Covers the register (Lab.create_many(paper=True): permission, own laboratory only, the doctor required, the mark
„sa uputnice” with who entered it, the case's orders, the register column, the printed order, cancelling by the
technician who entered it), the permission tables (auth.UI_OPTIONS, workplace roles) and the dialog on the board
(finding the case by its number, a number of no case, Histolab and Imunolab analyses, „Dodaj kalup", the doctor
from the list or typed)."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import auth as A  # noqa: E402
from sinoptik import lab as L  # noqa: E402
from sinoptik import workplace as W  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

NOW = "2026-11-29T21:05:00"


@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("lab") / "base.db", protocols)


@pytest.fixture
def lab(base, protocols, tmp_path, monkeypatch):
    monkeypatch.setattr(L, "_now", lambda: NOW)
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    db.conn.close()


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def said(qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    texts = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: texts.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: texts.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: texts.append(a[2]) or QMessageBox.Yes)
    import sinoptik.ui.lab_paper as LP
    monkeypatch.setattr(LP, "ask_expired", lambda parent, expired: True)
    return texts


def _paper(db, user, service=S.IHC, case=None, doctor="dr Petar Petrović", doctor_user="pat", parts=None,
           **kw):
    case = case or {"case_id": None, "case_number": "555/26", "patient_id": "0042", "organ": ""}
    return db.lab.create_many(case_number=case["case_number"], service_id=S.services(db)[service], user=user,
                              case_id=case["case_id"], patient_id=case["patient_id"], organ=case.get("organ", ""),
                              pathologist=doctor, pathologist_user=doctor_user, parts=parts or [("A1", ())],
                              paper=True, **kw)


# ---------------------------------------------------------------- the register
def test_technician_enters_a_paper_order_of_his_laboratory(lab):
    db, u = lab
    ab = S.add_antibodies(db, u["imu"])
    case = S.new_case(db, u["pat"], number="1234/26")
    ids = _paper(db, u["imu"], case=case, parts=[("A1", [ab["ER"], ab["PR"]]), ("B2", [ab["Ki-67"]])])
    assert len(ids) == 2
    orders = {o["id"]: o for o in db.lab.for_case(case["case_id"])}
    assert sorted(orders) == ids                   # on the case like any other order
    o = orders[ids[0]]
    assert (o["status"], o["ordered_by"], o["pathologist"], o["pathologist_user"]) == (
        "ordered", "imu", "dr Petar Petrović", "pat")
    assert o["paper"] == {"doctor": "dr Petar Petrović", "doctor_user": "pat", "by": "Mara Marković", "at": NOW}
    assert L.paper_line(o) == "Sa uputnice (dr Petar Petrović) · upisala laboratorija: Mara Marković, 29.11.2026. 21:05"
    assert "Sa uputnice (dr Petar Petrović)" in L.order_html(o)
    assert [x["id"] for x in db.lab.board("imuno")["ordered"]] == ids


def test_histolab_paper_order_without_a_case_in_sinoptik(lab):
    db, u = lab
    [oid] = _paper(db, u["his"], service=S.LEVELS, doctor="dr Neko Spolja", doctor_user=None, levels=4)
    o = db.lab.get(oid)
    assert (o["case_id"], o["case_number"], o["patient_id"], o["levels"], o["lab"]) == (None, "555/26", "0042", 4,
                                                                                         "histo")
    assert o["paper"]["doctor"] == "dr Neko Spolja" and o["paper"]["doctor_user"] is None
    header, rows = db.lab.registry()
    assert rows[0][header.index("Sa uputnice")] == "dr Neko Spolja"
    assert rows[0][header.index("Naručio")] == "Hana Histić"


def test_an_ordinary_order_has_no_paper_mark(lab):
    db, u = lab
    ab = S.add_antibodies(db, u["imu"])
    oid = S.order(db, u["pat"], block="A1", antibodies=[ab["ER"]])
    o = db.lab.get(oid)
    assert o["paper"] is None and L.paper_line(o) == "" and "Uputnica" not in L.order_html(o)
    header, rows = db.lab.registry()
    assert rows[0][header.index("Sa uputnice")] == ""


def test_paper_order_needs_the_permission_and_the_own_laboratory(lab):
    db, u = lab
    S.add_antibodies(db, u["imu"])
    for who in ("pat", "rez"):
        with pytest.raises(L.LabError, match="nije dozvoljeno"):
            _paper(db, u[who], service=S.LEVELS, levels=2)
    with pytest.raises(L.LabError, match="upisuje Imunolab"):
        _paper(db, u["his"], service=("imuno", S.BLOCK_VIEW))
    with pytest.raises(L.LabError, match="upisuje Histolab"):
        _paper(db, u["imu"], service=S.LEVELS, levels=2)
    assert _paper(db, u["oba"], service=S.LEVELS, levels=2)          # both laboratories
    assert _paper(db, u["admin"], service=("imuno", S.BLOCK_VIEW))


def test_paper_order_needs_the_doctor_and_the_usual_fields(lab):
    db, u = lab
    S.add_antibodies(db, u["imu"])
    with pytest.raises(L.LabError, match="lekara koji je naručio"):
        _paper(db, u["his"], service=S.LEVELS, doctor="   ", levels=2)
    with pytest.raises(L.LabError, match="bar jedno antitelo"):
        _paper(db, u["imu"])
    with pytest.raises(L.LabError, match="broj kalupa"):
        _paper(db, u["his"], service=S.LEVELS, parts=[("", ())], levels=2)
    assert db.lab.board()["ordered"] == []


def test_technician_cancels_his_own_paper_order_until_taken(lab):
    db, u = lab
    [oid] = _paper(db, u["his"], service=S.LEVELS, levels=2)
    o = db.lab.get(oid)
    assert L.may_cancel(u["his"], o) and not L.may_cancel(u["oba"], o)
    with pytest.raises(L.LabError):
        db.lab.cancel(oid, u["oba"])
    [other] = _paper(db, u["his"], service=S.LEVELS, levels=3)
    db.lab.take(other, u["oba"])
    assert not L.may_cancel(u["his"], db.lab.get(other))
    db.lab.cancel(oid, u["his"])
    assert db.lab.get(oid)["status"] == "cancelled"


def test_permission_tables():
    assert A.PERMISSIONS["lab_paper"] == {"admin", "technician"}
    assert A.UI_OPTIONS["lab_paper_order"] == ("lab_paper",)
    assert "lab_paper_order" in W.ROLE_OPTIONS[W.MAKROSKOP] and "lab_paper_order" in W.ROLE_OPTIONS[W.LAB]
    assert "lab_paper_order" not in W.ROLE_OPTIONS[W.PATHOLOGIST]


# ---------------------------------------------------------------- the dialog
def _pick(combo, text):
    i = next(i for i in range(combo.count()) if combo.itemText(i) == text)
    combo.setCurrentIndex(i)


def test_find_case_by_any_number_of_its_range(lab):
    from sinoptik.ui.lab_paper import find_case
    db, u = lab
    S.new_case(db, u["pat"], number="110-114/26", patient="0777")
    case, why = find_case(db, "112 / 26")
    assert why == "" and (case["case_number"], case["patient_id"], case["pathologist"], case["pathologist_user"]) == (
        "110-114/26", "0777", "dr Petar Petrović", "pat")
    assert case["organ"]
    assert find_case(db, "999/26") == (None, "")
    assert find_case(db, "abc")[0] is None and find_case(db, "abc")[1]


def test_dialog_fills_the_case_and_enters_ihc_on_two_blocks(lab, said):
    from sinoptik.ui.lab_paper import PaperOrderDialog
    db, u = lab
    ab = S.add_antibodies(db, u["imu"])
    case = S.new_case(db, u["pat"], number="1234/26", patient="0012345")
    d = PaperOrderDialog(db, u["imu"], "imuno")
    assert [d.service.itemText(i) for i in range(1, d.service.count())] == ["Imunohistohemija", "Kalup(i) na uvid",
                                                                           "Prekalupljivanje", L.SENDOUT]
    d.number.setText("1234/26")
    d._look_up()
    assert d.patient.text() == "0012345" and d.patient.isReadOnly()
    assert d.doctor.currentText() == "dr Petar Petrović"
    _pick(d.service, "Imunohistohemija")
    d.block.setText("A1")
    d.grid.set_picked([ab["ER"], ab["PR"]])
    second = d.add_block()
    second.block.setText("B2")
    second.grid.set_picked([ab["CD20"]])
    d.save()
    assert said == [] and d.result() == d.DialogCode.Accepted and len(d.ids) == 2
    orders = db.lab.for_case(case["case_id"])
    assert sorted((o["block"], [a["name"] for a in o["antibodies"]]) for o in orders) == [
        ("A1", ["ER", "PR"]), ("B2", ["CD20"])]
    assert all(o["paper"]["doctor_user"] == "pat" for o in orders)
    d.deleteLater()


def test_dialog_for_histolab_without_a_case_and_a_typed_doctor(lab, said):
    from sinoptik.ui.lab_paper import NO_CASE, PaperOrderDialog
    db, u = lab
    d = PaperOrderDialog(db, u["his"], "both")
    assert all(d.service.itemData(i)["lab"] == "histo" for i in range(1, d.service.count()))
    d.number.setText("88/26")
    d._look_up()
    assert d.case_note.text() == NO_CASE and not d.patient.isReadOnly()
    d.patient.setText("0055")
    d.doctor.setEditText("dr Ivan Ivić")
    _pick(d.service, S.LEVELS[1])
    assert not d.add_block_btn.isVisibleTo(d)
    d.block.setText("A2")
    d.levels.setValue(5)
    d.save()
    assert said == [] and len(d.ids) == 1
    o = db.lab.get(d.ids[0])
    assert (o["case_number"], o["patient_id"], o["block"], o["levels"], o["pathologist"], o["pathologist_user"]) == (
        "88/26", "0055", "A2", 5, "dr Ivan Ivić", None)
    d.deleteLater()


def test_dialog_refuses_a_bad_number_and_a_missing_doctor(lab, said):
    from sinoptik.ui.lab_paper import PaperOrderDialog
    db, u = lab
    d = PaperOrderDialog(db, u["his"])
    _pick(d.service, S.LEVELS[1])
    d.block.setText("A1")
    d.number.setText("12345678")
    d.save()
    assert "nije broj slučaja" in said[-1]
    d.number.setText("12/26")
    d.save()
    assert said[-1] == "Upišite lekara koji je naručio na uputnici."
    assert d.ids == [] and db.lab.board()["ordered"] == []
    d.deleteLater()


def test_board_shows_the_action_only_where_allowed(lab, said, qapp):
    from sinoptik.ui.lab_window import LabWindow
    db, u = lab
    made = []
    try:
        for who, shown in (("imu", True), ("his", True), ("admin", True)):
            w = LabWindow(db, u[who], standalone=False)
            made.append(w)
            assert w.a_paper.isVisible() is shown or w.a_paper.isVisibleTo(w) is shown
        [oid] = _paper(db, u["his"], service=S.LEVELS, levels=2)
        w = LabWindow(db, u["his"], standalone=False)
        made.append(w)
        card = next(c for c in w.columns["ordered"].cards if c.order["id"] == oid)
        from PySide6.QtWidgets import QLabel
        assert any("Sa uputnice" in lb.text() for lb in card.findChildren(QLabel))
        assert "more" in card.buttons
        w.cancel_paper(oid, card.order)
        assert db.lab.get(oid)["status"] == "cancelled"
    finally:
        for w in made:
            w.close()
