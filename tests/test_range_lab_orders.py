"""Range PR 3 (schema 22): an order of a range case (11123-11128/26) names the number its block is from.

Bojan: the numbers of a range are indexed together but separate; blocks, labels and immunohistochemistry orders
belong to ONE number. Covers the register (lab_orders.num: required for a range, one of its numbers, kept or moved
when the range is corrected, shown on the paper order, the cards, the registers and the board search), the
pathologist's strip („Broj” next to „Kalup” and in every „Dodaj kalup” block), the paper Uputnica, the IHC rows of the
report („A1 (11124/26)”) and the labels window („Broj” picks the number printed on the labels)."""
import pytest

import lab_support as S
from sinoptik import ihc as I
from sinoptik import lab as L
from sinoptik.db import SCHEMA_VERSION

from test_lab_orders import NOW, _choose, base, lab, protocols, qapp, said, strips  # noqa: E402,F401

RANGE = "11123-11125/26"
NUMS = ["11123/26", "11124/26", "11125/26"]


def _case(db, u, number=RANGE):
    return S.new_case(db, u["pat"], number=number)


def _ihc(db, u, case, num="", block="A1", names=("ER",), **kw):
    ab = S.add_antibodies(db, u["imu"])
    return S.order(db, u["pat"], S.IHC, case=case, block=block, antibodies=[ab[n] for n in names], num=num, **kw)


# ---------------------------------------------------------------- the register
def test_schema_22_has_the_number_column(lab):
    db, _u = lab
    assert SCHEMA_VERSION == 22
    assert "num" in {r[1] for r in db.conn.execute("PRAGMA table_info(lab_orders)")}


def test_upgrade_from_schema_21_adds_the_column_and_keeps_the_orders(base, protocols, tmp_path):
    from sinoptik.db import CaseDB
    db, u = S.fresh(base, tmp_path, protocols)
    case = _case(db, u, "1234/26")
    oid = _ihc(db, u, case)
    db.conn.execute("DROP INDEX IF EXISTS idx_lab_orders_num")     # v0.156.0 (RF3): v0.78 never had this index
    db.conn.execute("ALTER TABLE lab_orders DROP COLUMN num")      # as a database of v0.78 (schema 21) has it
    db.conn.execute("PRAGMA user_version = 21")
    db.conn.commit()
    db.conn.close()
    db = CaseDB(tmp_path / "lab.db", protocols)
    try:
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == 22
        o = db.lab.get(oid)
        assert o["num"] is None and o["block"] == "A1" and o["status"] == "ordered"
    finally:
        db.conn.close()


def test_range_helpers():
    assert L.range_numbers(RANGE) == NUMS
    assert L.range_numbers("11124/26") == [] and L.range_numbers("") == []
    assert L.check_num("11124/26", "") is None and L.check_num("11124/26", "11124/26") is None
    assert L.check_num(RANGE, " 11124/26 ") == "11124/26"
    with pytest.raises(L.LabError, match="izaberite broj iz raspona"):
        L.check_num(RANGE, "")
    with pytest.raises(L.LabError, match="Broj 11129/26 nije u rasponu"):
        L.check_num(RANGE, "11129/26")
    assert L.moved_num("11124/26", RANGE, "11123-11126/26") == "11124/26"       # still in the range
    assert L.moved_num("11124/26", RANGE, "11223-11225/26") == "11224/26"       # same place in the new range
    assert L.moved_num("11125/26", RANGE, "11223-11224/26") is None             # no such place
    assert L.moved_num("11124/26", RANGE, "11124/26") is None                   # no longer a range


def test_order_of_a_range_needs_its_number(lab):
    db, u = lab
    case = _case(db, u)
    with pytest.raises(L.LabError, match="izaberite broj iz raspona"):
        _ihc(db, u, case)
    with pytest.raises(L.LabError, match="nije u rasponu"):
        _ihc(db, u, case, num="11200/26")
    oid = _ihc(db, u, case, num="11124/26")
    o = db.lab.get(oid)
    assert (o["case_number"], o["num"], o["block"]) == (RANGE, "11124/26", "A1")


def test_order_of_one_number_has_none(lab):
    db, u = lab
    case = _case(db, u, "1234/26")
    o = db.lab.get(_ihc(db, u, case))
    assert not o["num"]


def test_check_tells_the_doctor_before_asking_how_to_send(lab):
    db, u = lab
    sid = S.services(db)[S.IHC]
    ab = S.add_antibodies(db, u["imu"])
    with pytest.raises(L.LabError, match="izaberite broj"):
        db.lab.check(sid, block="A1", antibodies=[ab["ER"]], case_number=RANGE, num="")
    db.lab.check(sid, block="A1", antibodies=[ab["ER"]], case_number=RANGE, num="11125/26")
    db.lab.check(sid, block="A1", antibodies=[ab["ER"]], case_number="1234/26")


def test_several_blocks_each_with_its_number(lab):
    db, u = lab
    case = _case(db, u)
    ab = S.add_antibodies(db, u["imu"])
    sid = S.services(db)[S.IHC]
    parts = [("A1", [ab["ER"]]), ("A1", [ab["PR"]])]          # block A1 of two different numbers
    with pytest.raises(L.LabError, match="^Kalup A1: Slučaj"):
        db.lab.check_many(sid, parts, case_number=RANGE, nums=["11123/26", ""])
    db.lab.check_many(sid, parts, case_number=RANGE, nums=["11123/26", "11124/26"])
    ids = db.lab.create_many(case_number=RANGE, service_id=sid, user=u["pat"], parts=parts, case_id=case["case_id"],
                             patient_id=case["patient_id"], pathologist_user="pat", nums=["11123/26", "11124/26"])
    assert [(db.lab.get(i)["num"], db.lab.get(i)["block"]) for i in ids] == [("11123/26", "A1"), ("11124/26", "A1")]


def test_resident_changes_the_number_of_a_proposal(lab):
    db, u = lab
    case = _case(db, u)
    ab = S.add_antibodies(db, u["imu"])
    oid = S.order(db, u["rez"], S.IHC, case=case, block="A1", antibodies=[ab["ER"]], num="11123/26")
    o = db.lab.get(oid)
    with pytest.raises(L.LabError, match="nije u rasponu"):
        db.lab.update_proposal(oid, u["rez"], block="A1", antibodies=[ab["ER"]], num="999/26",
                               expected_rev=o["rev"])
    db.lab.update_proposal(oid, u["rez"], block="A1", antibodies=[ab["ER"]], num="11125/26", expected_rev=o["rev"])
    assert db.lab.get(oid)["num"] == "11125/26"


def test_corrected_range_keeps_or_moves_the_number_and_logs_it(lab):
    db, u = lab
    case = _case(db, u)
    a = _ihc(db, u, case, num="11124/26")
    b = _ihc(db, u, case, num="11125/26", block="B1")
    with db.conn:
        db.lab.case_changed(case["case_id"], case_number="11223-11224/26", patient_id=case["patient_id"],
                            organ=case["organ"], pathologist=case["pathologist"], pathologist_user="pat",
                            user=u["pat"])
    assert db.lab.get(a)["num"] == "11224/26"              # the same place in the corrected range
    assert not db.lab.get(b)["num"]                          # no third number any more: cleared
    logged = [tuple(r) for r in db.conn.execute(
        "SELECT order_id, action FROM lab_log WHERE action=? ORDER BY id", (L.NUM_ACTION,))]
    assert logged == [(a, L.NUM_ACTION), (b, L.NUM_ACTION)]


def test_number_on_the_paper_order_the_registers_and_the_board_search(lab):
    db, u = lab
    case = _case(db, u)
    oid = _ihc(db, u, case, num="11124/26")
    o = db.lab.get(oid)
    html = L.order_html(o)
    assert "Broj" in html and "11124/26" in html
    assert L.block_cell(o) == "11124/26 A1"
    assert L.place_text(o, str) == "11124/26 · kalup A1"
    with db.conn:
        db.conn.execute("UPDATE lab_orders SET status='done', done_at=? WHERE id=?", (NOW, oid))
    for typed in ("11124/26", "11124"):                         # a number of the range finds the order
        assert [x["id"] for x in db.lab.board("imuno", done_number=typed)["done"]] == [oid]


# ---------------------------------------------------------------- the report
def test_ihc_rows_name_the_number_of_the_block():
    order = {"id": 7, "block": "A1", "num": "11124/26", "antibodies": [{"n": 1, "name": "ER"}]}
    assert [r["block"] for r in I.order_lines(order)] == ["A1 (11124/26)"]
    assert [r["block"] for r in I.order_lines({**order, "num": None})] == ["A1"]


# ---------------------------------------------------------------- the pathologist's strip
def test_strip_shows_broj_only_for_a_range(lab, strips):
    db, u = lab
    case = _case(db, u)
    p = strips(db, u["pat"], case)
    _choose(p, S.IHC)
    assert p.num.isVisibleTo(p)
    assert [p.num.itemData(i) for i in range(p.num.count())] == [""] + NUMS
    section = p.add_block()
    assert section.num.isVisibleTo(section) and section.num.count() == 4
    p.win.f_case.setText("1234/26")
    assert not p.num.isVisibleTo(p) and not section.num.isVisibleTo(section)


def test_strip_refuses_a_range_order_without_its_number(lab, strips, said):
    db, u = lab
    case = _case(db, u)
    p = strips(db, u["pat"], case)
    ab = S.add_antibodies(db, u["imu"])
    _choose(p, S.IHC)
    p.block.setText("A1")
    p.grid.set_picked([ab["ER"]])
    p.send()
    assert said.sends == [] and db.lab.for_case(case["case_id"]) == []
    assert any("izaberite broj iz raspona" in w for w in said.warnings)
    p.num.setCurrentIndex(p.num.findData("11124/26"))
    p.send()
    assert len(said.sends) == 1 and said.sends[0][2].endswith("· broj 11124/26 · kalup A1")
    (o,) = db.lab.for_case(case["case_id"])
    assert (o["num"], o["block"]) == ("11124/26", "A1")


def test_strip_sends_two_blocks_of_two_numbers(lab, strips, said):
    db, u = lab
    case = _case(db, u)
    p = strips(db, u["pat"], case)
    ab = S.add_antibodies(db, u["imu"])
    _choose(p, S.IHC)
    p.block.setText("A1")
    p.grid.set_picked([ab["ER"]])
    p.num.setCurrentIndex(p.num.findData("11123/26"))
    section = p.add_block()
    section.block.setText("A1")
    section.grid.set_picked([ab["PR"]])
    section.num.setCurrentIndex(section.num.findData("11125/26"))
    p.send()
    assert said.warnings == []
    orders = sorted(db.lab.for_case(case["case_id"]), key=lambda o: o["id"])
    assert [(o["num"], o["block"]) for o in orders] == [("11123/26", "A1"), ("11125/26", "A1")]
    with pytest.raises(L.LabError, match=r"Kalup A1 \(11123/26\) je upisan dva puta"):
        db.lab.check_many(S.services(db)[S.IHC], [("A1", [ab["ER"]]), ("a1", [ab["PR"]])], case_number=RANGE,
                          nums=["11123/26", "11123/26"])


# ---------------------------------------------------------------- the paper Uputnica
def test_paper_order_of_a_range_names_its_number(lab, qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    import sinoptik.ui.lab_paper as LP
    from sinoptik.ui.lab_paper import PaperOrderDialog
    texts = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: texts.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: texts.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(LP, "ask_expired", lambda parent, expired: True)
    db, u = lab
    ab = S.add_antibodies(db, u["imu"])
    case = _case(db, u)
    d = PaperOrderDialog(db, u["imu"], "imuno")
    d.number.setText(RANGE)
    d._look_up()
    idx = next(i for i in range(d.service.count()) if d.service.itemText(i) == "Imunohistohemija")
    d.service.setCurrentIndex(idx)
    assert d.num.isVisibleTo(d) and d.num.count() == 4
    d.block.setText("A1")
    d.grid.set_picked([ab["ER"]])
    d.save()
    assert texts and "izaberite broj iz raspona" in texts[-1] and d.ids == []
    d.num.setCurrentIndex(d.num.findData("11123/26"))
    d.save()
    assert len(d.ids) == 1
    o = db.lab.get(d.ids[0])
    assert (o["case_id"], o["num"]) == (case["case_id"], "11123/26")
    d.deleteLater()


# ---------------------------------------------------------------- the labels window
def test_labels_of_a_range_carry_the_number_picked(qapp, tmp_path):
    from PySide6.QtCore import QSettings
    from sinoptik import labels as LB
    from sinoptik.ui.labels import LabelDialog
    qs = QSettings(str(tmp_path / "d.ini"), QSettings.IniFormat)
    d = LabelDialog(None, RANGE, cassettes=["1-2"], settings=qs)
    assert d.num.isVisibleTo(d) and [d.num.itemData(i) for i in range(d.num.count())] == [""] + NUMS
    d.refresh()
    assert not d.b_print.isEnabled() and "izaberite broj iz raspona" in d.status.text()
    d.num.setCurrentIndex(d.num.findData("11124/26"))
    d.refresh()
    assert [(x.case_number, x.code) for x in d.labels()] == [("11124/26", "000001"), ("11124/26", "000002")]
    d.tabs.setCurrentIndex(1)
    assert {x.case_number for x in d.labels()} == {"11124/26"}
    d.case.setText("10926/26")
    assert not d.num.isVisibleTo(d)
    assert {x.case_number for x in d.labels()} == {"10926/26"}
    d.close()
    d2 = LabelDialog(None, RANGE, cassettes=["1"], settings=qs, num="11125/26")
    assert [x.case_number for x in d2.labels()] == ["11125/26"]
    assert LB.normalise_case(RANGE) is None                     # a range itself is never printed on a label
    d2.close()
