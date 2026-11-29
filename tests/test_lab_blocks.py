"""v0.56: immunohistochemistry on several blocks of a case in one sending („Dodaj kalup”).

Covers the register (Lab.create_many, Lab.check_many: one order per block, all written or none, the same block
twice refused), the strip (the button and its place, BlockSection and „Ukloni kalup”, sending several blocks with
one question, one notice about expired antibodies, printing every order, a resident's proposals, an error naming
its block, editing a proposal stays one block) and the report („Imunofenotip” per block, one block as before)."""
import pytest

import lab_support as S
from sinoptik import case_sections as CS
from sinoptik import ihc as I
from sinoptik import lab as L

import sinoptik.ui.lab_orders as LO  # noqa: E402
from sinoptik.ui.lab_orders import BlockSection  # noqa: E402
# the fixtures and helpers of the strip's tests (pytest finds fixtures imported into the module)
from test_lab_orders import NOW, _choose, _rows, base, lab, protocols, qapp, said, strips  # noqa: E402,F401


def _ihc(db, u, p, names=("ER", "PR"), block="A1"):
    ab = S.add_antibodies(db, u["imu"])
    _choose(p, S.IHC)
    p.block.setText(block)
    p.grid.set_picked([ab[n] for n in names])
    return ab


def _second(p, ab, names=("Ki-67",), block="B2") -> BlockSection:
    section = p.add_block()
    assert section is not None
    section.block.setText(block)
    section.grid.set_picked([ab[n] for n in names])
    return section


def _parts(db, u, case, *parts, user="pat", **kw):
    ab = S.add_antibodies(db, u["imu"])
    return db.lab.create_many(case_number=case["case_number"], service_id=S.services(db)[S.IHC], user=u[user],
                              case_id=case["case_id"], patient_id=case["patient_id"], organ=case["organ"],
                              pathologist=case["pathologist"], pathologist_user=case["pathologist_user"],
                              parts=[(b, [ab[n] for n in names]) for b, names in parts],
                              proposed=not u[user].can("lab_order"), **kw)


# ---------------------------------------------------------------- the register
def test_create_many_makes_one_order_per_block_with_its_antibodies(lab):
    db, u = lab
    case = S.new_case(db, u["pat"])
    ids = _parts(db, u, case, ("A1", ("CK7", "CK20")), ("B2", ("Ki-67", "CK7")))
    orders = {o["id"]: o for o in db.lab.for_case(case["case_id"])}
    assert sorted(orders) == ids and len(ids) == 2
    assert [(orders[i]["block"], [a["name"] for a in orders[i]["antibodies"]]) for i in ids] == [
        ("A1", ["CK7", "CK20"]), ("B2", ["Ki-67", "CK7"])]       # the same antibody on another block is fine
    assert all(orders[i]["status"] == "ordered" and orders[i]["ordered_at"] == NOW for i in ids)
    assert sorted(o["id"] for o in db.lab.board("imuno")["ordered"]) == ids
    logged = db.conn.execute("SELECT order_id, action FROM lab_log WHERE action='naručeno' ORDER BY id").fetchall()
    assert [tuple(r) for r in logged] == [(ids[0], "naručeno"), (ids[1], "naručeno")]


def test_create_many_writes_nothing_when_one_block_is_wrong(lab):
    db, u = lab
    case = S.new_case(db, u["pat"])
    S.add_antibodies(db, u["imu"])
    stamp = db.lab.stamp()
    with pytest.raises(L.LabError, match="^Kalup B2: Izaberite bar jedno antitelo."):
        _parts(db, u, case, ("A1", ("CK7",)), ("B2", ()))
    with pytest.raises(L.LabError, match="^Kalup br. 2: Upišite broj kalupa."):
        _parts(db, u, case, ("A1", ("CK7",)), ("  ", ("CK20",)))
    assert db.lab.for_case(case["case_id"]) == [] and db.lab.stamp() == stamp


def test_create_many_refuses_the_same_block_twice(lab):
    db, u = lab
    case = S.new_case(db, u["pat"])
    with pytest.raises(L.LabError, match="Kalup A1 je upisan dva puta"):
        _parts(db, u, case, ("A1", ("CK7",)), (" a1 ", ("CK20",)))
    assert db.lab.for_case(case["case_id"]) == []


def test_several_blocks_only_for_immunohistochemistry(lab):
    db, u = lab
    case = S.new_case(db, u["pat"])
    sid = S.services(db)[("imuno", S.BLOCK_VIEW)]
    with pytest.raises(L.LabError, match="samo imunohistohemija"):
        db.lab.check_many(sid, [("A1", ()), ("B2", ())])
    with pytest.raises(L.LabError, match="samo imunohistohemija"):
        db.lab.create_many(case_number="1/26", service_id=sid, user=u["pat"], parts=[("A1", ()), ("B2", ())])
    assert db.lab.for_case(case["case_id"]) == []


def test_one_block_errors_say_nothing_more_than_before(lab):
    db, u = lab
    sid = S.services(db)[S.IHC]
    with pytest.raises(L.LabError, match="^Izaberite bar jedno antitelo.$"):
        db.lab.check_many(sid, [("A1", ())])
    with pytest.raises(L.LabError, match="^Upišite broj kalupa.$"):
        db.lab.create(case_number="1/26", service_id=sid, user=u["pat"], block="", antibodies=())


def test_resident_proposes_several_blocks(lab):
    db, u = lab
    case = S.new_case(db, u["pat"])
    ids = _parts(db, u, case, ("A1", ("CK7",)), ("B2", ("CK20",)), user="rez")
    orders = db.lab.for_case(case["case_id"])
    assert sorted(o["id"] for o in orders) == ids and {o["status"] for o in orders} == {"proposed"}
    assert db.lab.board("imuno")["ordered"] == []                      # the laboratory waits for the pathologist


# ---------------------------------------------------------------- the strip
def test_dodaj_kalup_shows_only_for_immunohistochemistry_under_the_menus(lab, strips):
    db, u = lab
    p = strips(db, u["pat"], S.new_case(db, u["pat"]))
    assert p.add_block_btn.isHidden()
    _ihc(db, u, p)
    assert not p.add_block_btn.isHidden() and p.add_block_btn.text() == "Dodaj kalup"
    left = p.body.layout().itemAt(0).layout()
    # below the antibody menus (and their „+”), at the left edge
    order = [left.itemAt(i).widget() or left.itemAt(i).layout() for i in range(left.count())]
    assert order.index(p.blocks_area) == order.index(p.grid_area) + 1
    row = order[order.index(p.blocks_area) + 1]
    assert row.itemAt(0).widget() is p.add_block_btn
    _choose(p, S.LEVELS)
    assert p.add_block_btn.isHidden()


def test_resident_gets_the_button_too(lab, strips):
    db, u = lab
    p = strips(db, u["rez"], S.new_case(db, u["pat"]))
    _ihc(db, u, p)
    assert not p.add_block_btn.isHidden()


def test_added_block_has_its_own_field_and_menus_and_leaves_while_empty(lab, strips):
    db, u = lab
    p = strips(db, u["pat"], S.new_case(db, u["pat"]))
    ab = _ihc(db, u, p)
    section = p.add_block()
    assert p.extra == [section] and not p.blocks_area.isHidden()
    assert section.grid is not p.grid and len(section.grid.items) == len(p.grid.items)
    assert section.remove.isEnabled()
    section.grid.set_picked([ab["Ki-67"]])
    assert not section.remove.isEnabled()                              # it has an antibody: it stays
    p.remove_block(section)
    assert p.extra == [section]
    section.grid.reset()
    assert section.remove.isEnabled()
    section.remove.click()
    assert p.extra == [] and p.blocks_area.isHidden()


def test_pathologist_sends_two_blocks_with_one_question(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    ab = _ihc(db, u, p, names=("CK7", "CK20"), block="A1")
    _second(p, ab, names=("Ki-67", "CK7"), block="B2")
    p.send()
    assert len(said.sends) == 1
    lab_, _name, what = said.sends[0]
    assert lab_ == "imuno"
    assert what == ("Kalupa: 2, svaki ide kao posebna narudžbenica.\n"
                    "Slučaj 1234/26 · Imunohistohemija: 1. CK7, 2. CK20 · kalup A1\n"
                    "Slučaj 1234/26 · Imunohistohemija: 1. Ki-67, 2. CK7 · kalup B2")
    orders = sorted(db.lab.for_case(case["case_id"]), key=lambda o: o["id"])
    assert [(o["block"], [a["name"] for a in o["antibodies"]], o["status"]) for o in orders] == [
        ("A1", ["CK7", "CK20"], "ordered"), ("B2", ["Ki-67", "CK7"], "ordered")]
    assert p.extra == [] and p.block.text() == "" and p.service.currentIndex() == 0      # the form is cleared
    assert len(_rows(p)) == 2
    assert p.win.statusBar().currentMessage() == "Narudžbenice za kalupe A1, B2 su poslate u Imunolab."
    assert said.warnings == []


def test_not_answering_the_question_sends_no_block(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    ab = _ihc(db, u, p)
    section = _second(p, ab)
    said.send_reply = None
    p.send()
    assert db.lab.for_case(case["case_id"]) == [] and p.extra == [section]


def test_print_prints_every_block(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    p.win.settings.setValue("lab_printer_imuno", "Imuno-stampac")
    ab = _ihc(db, u, p)
    _second(p, ab)
    said.send_reply = "print"
    p.send()
    ids = sorted(o["id"] for o in db.lab.for_case(case["case_id"]))
    assert said.printed == [(ids[0], "Imuno-stampac"), (ids[1], "Imuno-stampac")]
    assert p.win.statusBar().currentMessage().endswith("i odštampane.")


def test_one_notice_for_expired_antibodies_of_all_blocks(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    ab = _ihc(db, u, p, names=("ER",))
    db.lab.set_antibody_details(ab["ER"], u["imu"], lot="E1", expires="25.11.2026.")
    db.lab.set_antibody_details(ab["CD3"], u["imu"], lot="C1", expires="20.11.2026.")
    notices = []
    monkeypatch.setattr(LO, "ask_expired", lambda _w, expired: notices.append([e[0] for e in expired]) or True)
    monkeypatch.setattr(L, "today", lambda: "2026-11-26")
    _second(p, ab, names=("CD3", "ER"))
    p.send()
    assert notices == [["ER", "CD3"]]
    assert len(db.lab.for_case(case["case_id"])) == 2


def test_cancelled_expired_notice_sends_nothing(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    ab = _ihc(db, u, p)
    db.lab.set_antibody_details(ab["Ki-67"], u["imu"], lot="K1", expires="25.11.2026.")
    monkeypatch.setattr(LO, "ask_expired", lambda _w, expired: not expired)
    monkeypatch.setattr(L, "today", lambda: "2026-11-26")
    _second(p, ab)
    p.send()
    assert db.lab.for_case(case["case_id"]) == [] and said.sends == []


def test_error_in_an_added_block_names_it_and_sends_nothing(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    _ihc(db, u, p)
    section = p.add_block()
    section.block.setText("B2")
    section.grid.rows[0][1].setEditText("nepostojeće")
    p.send()
    assert said.warnings and said.warnings[0].startswith("Kalup B2: „nepostojeće” nije na spisku antitela.")
    assert db.lab.for_case(case["case_id"]) == [] and said.sends == []


def test_empty_added_block_is_refused_with_a_way_out(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    _ihc(db, u, p)
    p.add_block()
    p.send()
    assert said.warnings == ["Kalup br. 2: Upišite broj kalupa."]
    assert db.lab.for_case(case["case_id"]) == []


def test_same_block_in_two_places_is_refused(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    ab = _ihc(db, u, p, block="A1")
    _second(p, ab, block="a1")
    p.send()
    assert said.warnings and "Kalup A1 je upisan dva puta" in said.warnings[0]
    assert db.lab.for_case(case["case_id"]) == []


def test_resident_proposes_two_blocks_without_the_printing_question(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["rez"], case)
    ab = _ihc(db, u, p)
    _second(p, ab)
    p.send()
    assert said.sends == []
    orders = sorted(db.lab.for_case(case["case_id"]), key=lambda o: o["id"])
    assert [(o["block"], o["status"]) for o in orders] == [("A1", "proposed"), ("B2", "proposed")]
    assert p.win.statusBar().currentMessage() == ("Predlozi za kalupe A1, B2 čekaju potvrdu patologa "
                                                  "(dr Petar Petrović).")


def test_one_block_is_sent_as_before(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    _ihc(db, u, p, block="A3")
    section = p.add_block()
    p.remove_block(section)                          # added by mistake and taken away
    p.send()
    assert said.sends == [("imuno", "", "Slučaj 1234/26 · Imunohistohemija: 1. ER, 2. PR · kalup A3")]
    assert p.win.statusBar().currentMessage() == "Narudžbenica je poslata u Imunolab."


def test_editing_a_proposal_stays_one_block(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["rez"], case)
    ab = _ihc(db, u, p)
    _second(p, ab)
    p.send()
    first = min(db.lab.for_case(case["case_id"]), key=lambda o: o["id"])
    p.edit(first)
    assert p.extra == [] and p.add_block_btn.isHidden() and p.add_block() is None
    p.reset_form()
    _choose(p, S.IHC)
    assert not p.add_block_btn.isHidden()


# ---------------------------------------------------------------- the report
def r(antibody, result="", percent=None, intensity="", block="A1", note=""):
    return {"block": block, "antibody": antibody, "clone": "", "result": result, "percent": percent,
            "intensity": intensity, "note": note}


def test_report_with_one_block_is_as_before():
    rows = [r("CK7", "pozitivan", intensity="jak"), r("CK20", "negativan")]
    assert I.report_line(rows) == "Imunofenotip: CK7 pozitivan (jak); CK20 negativan."
    assert CS.lines({CS.IHC_KEY: I.value(rows)}) == ["", "Imunofenotip: CK7 pozitivan (jak); CK20 negativan."]


def test_report_with_several_blocks_has_a_line_per_block_in_the_order_ordered():
    rows = [r("CK7", "pozitivan", intensity="jak", block="B2"), r("CK20", "negativan", block="B2"),
            r("Ki-67", "fokalno", 20, "slab", block="A1"), r("CK7", "negativan", block="A1")]
    assert I.blocks_of(rows) == ["B2", "A1"]
    assert I.report_line(rows) == ("Imunofenotip (kalup B2): CK7 pozitivan (jak); CK20 negativan.\n"
                                   "Imunofenotip (kalup A1): Ki-67 fokalno pozitivan (20%, slab); CK7 negativan.")
    assert CS.lines({CS.IHC_KEY: I.value(rows)}) == [
        "", "Imunofenotip (kalup B2): CK7 pozitivan (jak); CK20 negativan.",
        "Imunofenotip (kalup A1): Ki-67 fokalno pozitivan (20%, slab); CK7 negativan."]


def test_block_still_being_stained_says_nothing_yet():
    rows = [r("CK7", "pozitivan", intensity="jak", block="A1"), r("Ki-67", block="B2")]
    assert I.report_line(rows) == "Imunofenotip (kalup A1): CK7 pozitivan (jak)."
    assert I.report_line([r("Ki-67", block="B2"), r("CK7", block="A1")]) == ""


def test_blocks_are_the_same_whatever_the_spaces_and_letter_case():
    rows = [r("CK7", "pozitivan", intensity="jak", block="A1"), r("CK20", "negativan", block=" a1 ")]
    assert I.blocks_of(rows) == ["A1"]
    assert I.report_line(rows) == "Imunofenotip: CK7 pozitivan (jak); CK20 negativan."


def test_strip_offers_the_rows_of_both_blocks_to_the_report(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    ab = _ihc(db, u, p, names=("CK7",), block="A1")
    _second(p, ab, names=("CK7",), block="B2")
    p.send()
    v = I.synced(None, db.lab.for_case(case["case_id"]))
    assert [(x["block"], x["antibody"]) for x in v["rows"]] == [("A1", "CK7"), ("B2", "CK7")]
    assert len(_rows(p)) == 2
