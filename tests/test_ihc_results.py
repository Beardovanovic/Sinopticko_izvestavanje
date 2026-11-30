"""v0.49: results of immunohistochemistry in the report – one row per ordered antibody, one line „Imunofenotip: …”.

Without Qt: the lists and the rules of a row (what each result asks for), the line of the report, the rows that
follow the laboratory's orders (ordered → in work → finished → not possible, cancelled, a resident's proposal),
the table ihc_results with its log (CaseDB.save, CaseDB.add_addendum), the migration of v0.38 tables (schema
11 → 12), the exports and the antibody sheet of the register."""
import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import case_sections as CS  # noqa: E402
from sinoptik import db as DB  # noqa: E402
from sinoptik import export  # noqa: E402
from sinoptik import ihc as I  # noqa: E402
from sinoptik import ihc_store  # noqa: E402
from sinoptik import lab as L  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

NOW = "2026-11-27T10:00:00"
LATER = "2026-11-27T11:30:00"
EXAMPLE = ("Imunofenotip: CK7 pozitivan (jak), p63 pozitivan (umeren, 80%); CD30 fokalno pozitivan (20%, slab); "
           "CK20, S100 negativan; ER neinterpretabilan.")


# ---------------------------------------------------------------- fixtures and helpers
@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("ihc") / "base.db", protocols)


@pytest.fixture
def clock(monkeypatch):
    """The clocks of the cases, the laboratory and ihc_store stand at NOW; clock["now"] moves them."""
    state = {"now": NOW}
    for mod in (DB, L, ihc_store):
        monkeypatch.setattr(mod, "_now", lambda: state["now"])
    return state


@pytest.fixture
def lab(base, protocols, tmp_path, clock):
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    db.conn.close()


def r(antibody, result="", percent=None, intensity="", note="", block="A3", clone="", **more) -> dict:
    """A row as the report form keeps it; more: order, n."""
    return {"block": block, "antibody": antibody, "clone": clone, "result": result, "percent": percent,
            "intensity": intensity, "note": note, **more}


def example_rows() -> list[dict]:
    # deliberately mixed: the line sorts them into groups, keeping the order within a group
    return [r("ER", "neinterpretabilan"), r("CK20", "negativan"), r("CD30", "fokalno", 20, "slab"),
            r("CK7", "pozitivan", intensity="jak"), r("S100", "negativan"), r("p63", "pozitivan", 80, "umeren")]


def ihc_order(db, u, case=None, names=("CK7", "p63"), block="A3", user=None) -> int:
    """An immunohistochemistry order (status ordered; proposed when the user is a resident)."""
    ids = S.add_antibodies(db, u["imu"], names)
    return S.order(db, user or u["pat"], S.IHC, case, block=block, antibodies=[ids[n] for n in names])


def finished(db, u, case=None, names=("CK7", "p63"), block="A3") -> int:
    """An order the Imunolab finished („Završeno i predato”)."""
    oid = ihc_order(db, u, case, names, block)
    db.lab.take(oid, u["imu"])
    db.lab.finish(oid, u["imu"])
    return oid


def filled(rows, values: dict) -> list[dict]:
    """The rows with values typed in: {antibody: {result, percent, intensity, note}}."""
    return [{**x, **values.get(x["antibody"], {})} for x in rows]


def save(db, user, case: dict, answers: dict, status="draft", text="tekst") -> int:
    p = db.protocols["breast_invasive_res"]
    who = db.users.get(case["pathologist_user"]) if case.get("pathologist_user") else None
    return db.save(case["case_id"], {"case_number": case["case_number"], "patient_id": case["patient_id"],
                                     "assigned_to": case["pathologist_user"],
                                     "pathologist": who.display if who else ""},
                   p, answers, text, status, user=user)


def table_rows(db, case_id) -> dict:
    return ihc_store.results(db.conn, case_id)


def log_rows(db) -> list[dict]:
    return [dict(x) for x in db.conn.execute("SELECT * FROM ihc_result_log ORDER BY id")]


# ================================================================ the line of the report
def test_report_line_example():
    assert I.report_line(example_rows()) == EXAMPLE


def test_report_line_partial_results_mrljasto():
    rows = [r("CD30", "fokalno", 20, "slab"), r("CD10", "mrljasto", 30, "umeren"), r("CK7", "pozitivan", 60, "jak")]
    assert I.report_line(rows) == ("Imunofenotip: CK7 pozitivan (jak, 60%); "
                                   "CD30 fokalno pozitivan (20%, slab), CD10 mrljasto pozitivan (30%, umeren).")
    assert I.result_label("mrljasto") == "Mrljasto (patchy) pozitivan" and I.group_of("mrljasto") == "partial"
    assert I.intensity_word("mozaican") == "mozaičan"


def test_report_line_notes():
    rows = [r("CK7", "pozitivan", intensity="jak", note="membranski"),
            r("p63", "pozitivan", 80, "umeren", note="nuklearno, heterogeno"),
            r("CD30", "fokalno", 5, "slab", note="pojedinačne ćelije"),
            r("CK20", "negativan"), r("CD3", "negativan"), r("S100", "negativan", note="u tumoru"),
            r("ER", "neinterpretabilan", note="dekalcinacija")]
    assert I.report_line(rows) == (
        "Imunofenotip: CK7 pozitivan (jak, membranski), p63 pozitivan (umeren, 80%, nuklearno, heterogeno); "
        "CD30 fokalno pozitivan (5%, slab, pojedinačne ćelije); "
        "CK20, CD3 negativan, S100 negativan (u tumoru); ER neinterpretabilan (dekalcinacija).")


def test_same_antibody_twice_is_named_with_its_block():
    # v0.56: rows of several blocks give a line per block, so the block is said in the title of each line
    rows = [r("CD3", "pozitivan", intensity="jak", block="A3"), r("cd3", "negativan", block="B1"),
            r("CD20", "negativan", block="B1")]
    assert I.report_line(rows) == ("Imunofenotip (kalup A3): CD3 pozitivan (jak).\n"
                                   "Imunofenotip (kalup B1): cd3, CD20 negativan.")
    # one block (e.g. two orders of the same block): one line, the same name marked as before
    same = [r("CD3", "pozitivan", intensity="jak", block="A3"), r("CD3", "negativan", block="A3")]
    assert I.report_line(same) == "Imunofenotip: CD3 [A3] pozitivan (jak); CD3 [A3] negativan."
    # only one of a name: the block is not said
    assert I.report_line(rows[:1]) == "Imunofenotip: CD3 pozitivan (jak)."


def test_incomplete_rows_are_left_out():
    rows = [r("CK7", "pozitivan"),                         # no intensity
            r("CD30", "fokalno", intensity="slab"),        # no percent
            r("CD10", "mrljasto", 30),                     # no intensity
            r("p63"),                                      # no result
            r("S100", note="čeka")]                        # a note alone is no result
    assert I.report_line(rows) == ""
    assert I.report_line(rows + [r("CK20", "negativan")]) == "Imunofenotip: CK20 negativan."
    assert I.report_line([]) == "" and I.report_line(None) == ""


# ================================================================ one row
@pytest.mark.parametrize("given, kept", [
    # what the result does not ask for is dropped
    (r("CK20", "negativan", 40, "jak"), r("CK20", "negativan")),
    (r("ER", "neinterpretabilan", 10, "slab"), r("ER", "neinterpretabilan")),
    (r("CK7", "pozitivan", 50, "jak"), r("CK7", "pozitivan", 50, "jak")),
    (r("CD30", "fokalno", "20%", "slab"), r("CD30", "fokalno", 20, "slab")),
    (r("CD30", "fokalno", " 20 ", "slab"), r("CD30", "fokalno", 20, "slab")),
    # percent 1..100 only
    (r("CK7", "pozitivan", 0, "jak"), r("CK7", "pozitivan", intensity="jak")),
    (r("CK7", "pozitivan", 101, "jak"), r("CK7", "pozitivan", intensity="jak")),
    (r("CK7", "pozitivan", "1000", "jak"), r("CK7", "pozitivan", intensity="jak")),
    (r("CK7", "pozitivan", -5, "jak"), r("CK7", "pozitivan", intensity="jak")),
    (r("CK7", "pozitivan", True, "jak"), r("CK7", "pozitivan", intensity="jak")),
    (r("CK7", "pozitivan", 12.5, "jak"), r("CK7", "pozitivan", intensity="jak")),
    (r("CK7", "pozitivan", 100, "jak"), r("CK7", "pozitivan", 100, "jak")),
    (r("CK7", "pozitivan", 1, "jak"), r("CK7", "pozitivan", 1, "jak")),
    # only codes of the lists
    (r("CK7", "pozitivno", 50, "jak"), r("CK7")),           # a v0.38 word is not a code
    (r("CK7", "pozitivan", intensity="jako"), r("CK7", "pozitivan")),
    # cells and the note are trimmed
    (r("  CK7 ", block=" A 3 ", note="  membranski,   jak "), r("CK7", block="A 3", note="membranski, jak")),
    (r("CK7", note="x" * 90), r("CK7", note="x" * I.MAX_NOTE)),
    # an antibody line is named by both order and n
    (r("CK7", order=4, n=2), r("CK7", order=4, n=2)),
    (r("CK7", order=4), r("CK7")),
    (r("CK7", order=True, n=1), r("CK7")),
    (r("CK7", order="4", n=1), r("CK7")),
    (r(""), None), ("CK7", None), (None, None)])
def test_clean_row(given, kept):
    assert I.clean_row(given) == kept


@pytest.mark.parametrize("row, missing", [
    (r("CK7"), ["rezultat"]),
    (r("CK7", note="x"), ["rezultat"]),
    (r("CK7", "pozitivan"), ["intenzitet"]),                       # percent optional, intensity required
    (r("CK7", "pozitivan", intensity="jak"), []),
    (r("CK7", "pozitivan", 50, "jak"), []),
    (r("CD30", "fokalno"), ["procenat ćelija", "intenzitet"]),     # partial: both required
    (r("CD30", "fokalno", 20), ["intenzitet"]),
    (r("CD30", "mrljasto", intensity="slab"), ["procenat ćelija"]),
    (r("CD30", "mrljasto", 20, "slab"), []),
    (r("CK20", "negativan"), []),
    (r("ER", "neinterpretabilan"), [])])
def test_missing_per_group(row, missing):
    assert I.missing(row) == missing and I.complete(row) == (missing == [])


def test_rules_of_the_groups():
    assert [I.percent_rule(c) for c, *_ in I.RESULTS] == ["optional", "required", "required", None, None]
    assert [I.needs_intensity(c) for c, *_ in I.RESULTS] == [True, True, True, False, False]
    assert I.percent_rule("x") is None and not I.needs_intensity("") and I.group_of(None) is None


def test_blocking_only_unlocked_rows():
    rows = [r("CK7", order=1, n=1), r("p63", "pozitivan", order=1, n=2),     # order 1 done
            r("CD3", order=2, n=1),                                         # order 2 being stained
            r("CD20", order=3, n=1),                                        # order 3 ordered
            r("S100", order=4, n=1),                                        # order 4 not possible
            r("Ki-67", "fokalno"),                                          # a hand row
            r("ER", "negativan")]
    st = {1: {"state": I.DONE, "reason": ""}, 2: {"state": I.STAINING, "reason": "", "staining": {1}},
          3: {"state": I.ORDERED, "reason": ""}, 4: {"state": I.NOT_DONE, "reason": "Nema tkiva"}}
    assert [I.row_state(x, st) for x in rows] == [I.DONE, I.DONE, I.STAINING, I.ORDERED, I.NOT_DONE, I.MANUAL,
                                                   I.MANUAL]
    assert I.blocking(rows, st) == [("CK7", ["rezultat"]), ("p63", ["intenzitet"]),
                                    ("Ki-67", ["procenat ćelija", "intenzitet"])]
    assert I.still_staining(rows, st) == ["CD3", "CD20"]
    # a row of an order the states do not know: done when it has values, otherwise waiting
    assert I.row_state(r("X", "negativan", order=9, n=1), st) == I.DONE
    assert I.row_state(r("X", order=9, n=1), st) == I.ORDERED


def test_value_names_the_reported_orders():
    rows = [r("CK7", "pozitivan", intensity="jak", order=1, n=1), r("p63", order=1, n=2),
            r("CD3", "negativan", order=2, n=1), r("Ki-67", "negativan")]
    v = I.value(rows)
    assert v["v"] == 2 and v["orders"] == [2] and len(v["rows"]) == 4 and "dropped" not in v
    assert I.orders_of(v) == [2] and I.taken_orders(v) == [2]
    assert I.value([]) is None and I.value([r("")]) is None
    assert I.value([], dropped=[5, 5, True]) == {"v": 2, "rows": [], "orders": [], "dropped": [5]}


# ================================================================ v0.38 values in the model
def test_from_v1_maps_results_and_finds_the_lines():
    orders = [{"id": 5, "block": "A1", "antibodies": [{"n": 1, "name": "CD3"}, {"n": 2, "name": "CD20"},
                                                      {"n": 3, "name": "CD3"}]}]
    old = {"rows": [{"block": "A1", "antibody": "cd3", "clone": "LN10", "result": "pozitivno", "note": "40%",
                     "order": 5},
                    {"block": "A1", "antibody": "CD3", "result": "fokalno pozitivno", "order": 5},
                    {"block": "A1", "antibody": "CD20", "result": "nije interpretabilno", "order": 5},
                    {"block": "B2", "antibody": "Ki-67", "result": "negativno"},              # a hand row
                    {"block": "A1", "antibody": "CD56", "result": "možda", "order": 5},       # no such line
                    {"block": "A1", "antibody": "", "result": "pozitivno", "order": 5}],      # no antibody: gone
           "orders": [5, 6]}
    v = I.from_v1(old, orders)
    assert v["rows"] == [r("cd3", "pozitivan", block="A1", clone="LN10", note="40%", order=5, n=1),
                         r("CD3", "fokalno", block="A1", order=5, n=3),
                         r("CD20", "neinterpretabilan", block="A1", order=5, n=2),
                         r("Ki-67", "negativan", block="B2"),
                         r("CD56", block="A1")]
    assert v["dropped"] == [6]                             # an order whose rows were all taken out
    assert I.from_v1("x") is None and I.from_v1({"rows": []}) is None


def test_dropped_order_gives_no_rows_again():
    orders = [{"id": 6, "kind": "antibodies", "status": "done", "block": "A1",
               "antibodies": [{"n": 1, "name": "CD3"}]}]
    v = I.from_v1({"rows": [], "orders": [6]}, orders)
    assert I.rows_for(v, orders) == [] and I.synced(v, orders) == v
    assert I.taken_orders(v) == [6] and I.pending_orders(orders, v) == []


# ================================================================ the rows follow the orders
def test_rows_follow_the_order_through_the_laboratory(lab):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = ihc_order(db, u, case)
    orders = db.lab.for_case(case["case_id"])
    v = I.synced(None, orders)
    assert v == {"v": 2, "rows": [r("CK7", order=oid, n=1), r("p63", order=oid, n=2)], "orders": []}
    st = I.states(orders)
    assert st == {oid: {"state": I.ORDERED, "reason": "", "staining": set()}}
    assert I.still_staining(v["rows"], st) == ["CK7", "p63"] and I.blocking(v["rows"], st) == []

    db.lab.take(oid, u["imu"])                                        # „U radu”: taken, not yet ticked
    st = I.states(db.lab.for_case(case["case_id"]))
    assert st[oid] == {"state": I.STAINING, "reason": "", "staining": set()}
    assert [I.row_state(x, st) for x in v["rows"]] == [I.TAKEN, I.TAKEN]
    assert I.blocking(v["rows"], st) == [] and I.still_staining(v["rows"], st) == ["CK7", "p63"]
    db.lab.set_staining(oid, u["imu"], {2: True})                     # p63 „na bojenju”: red on that row only
    st = I.states(db.lab.for_case(case["case_id"]))
    assert [I.row_state(x, st) for x in v["rows"]] == [I.TAKEN, I.STAINING]
    assert I.blocking(v["rows"], st) == [] and I.still_staining(v["rows"], st) == ["CK7", "p63"]

    db.lab.give_back(oid, u["imu"])                                   # given back: ordered again
    assert I.states(db.lab.for_case(case["case_id"]))[oid]["state"] == I.ORDERED

    db.lab.take(oid, u["imu"])
    db.lab.finish(oid, u["imu"])                                      # green: the rows unlock
    orders = db.lab.for_case(case["case_id"])
    st = I.states(orders)
    assert st[oid]["state"] == I.DONE and I.still_staining(v["rows"], st) == []
    assert I.blocking(v["rows"], st) == [("CK7", ["rezultat"]), ("p63", ["rezultat"])]
    assert I.synced(v, orders) == v                                   # nothing changed
    assert I.pending_orders(orders, v) == db.lab.for_case(case["case_id"])

    other = ihc_order(db, u, case, names=("S100",), block="B1")       # a second order cannot be done
    db.lab.take(other, u["imu"])
    db.lab.impossible(other, u["imu"], "Nema tkiva u kalupu")
    orders = db.lab.for_case(case["case_id"])
    v = I.synced(v, orders)
    assert [x["antibody"] for x in v["rows"]] == ["CK7", "p63", "S100"]
    st = I.states(orders)
    assert st[other] == {"state": I.NOT_DONE, "reason": "Nema tkiva u kalupu", "staining": set()}
    assert I.row_state(v["rows"][2], st) == I.NOT_DONE and not I.unlocked(I.NOT_DONE)
    assert [a for a, _ in I.blocking(v["rows"], st)] == ["CK7", "p63"]


def test_cancelled_order_rows_vanish(lab):
    db, u = lab
    case = S.new_case(db, u["pat"])
    keep = finished(db, u, case, names=("CK7",))
    gone = ihc_order(db, u, case, names=("CD3", "CD20"), block="B1")
    v = I.synced(None, db.lab.for_case(case["case_id"]))
    assert [x["antibody"] for x in v["rows"]] == ["CK7", "CD3", "CD20"]
    db.lab.cancel(gone, u["pat"])
    v = I.synced(v, db.lab.for_case(case["case_id"]))
    assert [(x["order"], x["antibody"]) for x in v["rows"]] == [(keep, "CK7")]


def test_resident_proposal_gives_rows_only_when_confirmed(lab):
    db, u = lab
    case = S.new_case(db, u["pat"])
    proposal = ihc_order(db, u, case, names=("CD3",), user=u["rez"])
    assert db.lab.get(proposal)["status"] == "proposed"
    assert I.synced(None, db.lab.for_case(case["case_id"])) is None
    assert I.states(db.lab.for_case(case["case_id"])) == {}
    db.lab.confirm(proposal, u["pat"])
    v = I.synced(None, db.lab.for_case(case["case_id"]))
    assert v["rows"] == [r("CD3", order=proposal, n=1)]
    # a rejected proposal gives no rows
    refused = ihc_order(db, u, case, names=("CD20",), user=u["rez"])
    db.lab.reject(refused, u["pat"], "nije potrebno")
    assert [x["antibody"] for x in I.synced(v, db.lab.for_case(case["case_id"]))["rows"]] == ["CD3"]


def test_same_antibody_ordered_twice_gives_two_rows(lab):
    db, u = lab
    case = S.new_case(db, u["pat"])
    first = finished(db, u, case, names=("CD3",), block="A3")
    second = finished(db, u, case, names=("CD3",), block="B1")
    v = I.synced(None, db.lab.for_case(case["case_id"]))
    assert [(x["order"], x["n"], x["block"]) for x in v["rows"]] == [(first, 1, "A3"), (second, 1, "B1")]
    rows = filled(v["rows"], {})
    rows[0].update(result="pozitivan", intensity="jak")
    rows[1].update(result="negativan")
    assert I.report_line(rows) == "Imunofenotip (kalup A3): CD3 pozitivan (jak).\nImunofenotip (kalup B1): CD3 negativan."


def test_values_survive_re_sync(lab):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = finished(db, u, case)
    v = I.synced(None, db.lab.for_case(case["case_id"]))
    typed = filled(v["rows"], {"CK7": {"result": "pozitivan", "intensity": "jak", "note": "membranski"},
                               "p63": {"result": "pozitivan", "percent": 80, "intensity": "umeren"}})
    v = I.value(typed + [r("Ki-67", "fokalno", 15, "slab", block="B2")])      # and a hand row
    assert v["orders"] == [oid]
    later = ihc_order(db, u, case, names=("S100",), block="C1")              # a new order comes
    v2 = I.synced(v, db.lab.for_case(case["case_id"]))
    assert [(x["antibody"], x["result"], x["percent"], x["intensity"], x["note"]) for x in v2["rows"]] == [
        ("CK7", "pozitivan", None, "jak", "membranski"), ("p63", "pozitivan", 80, "umeren", ""),
        ("S100", "", None, "", ""), ("Ki-67", "fokalno", 15, "slab", "")]
    assert v2["orders"] == [oid] and v2["rows"][2]["order"] == later
    assert I.synced(v2, db.lab.for_case(case["case_id"])) == v2             # the same again
    assert I.report_line(v2["rows"]) == ("Imunofenotip (kalup A3): CK7 pozitivan (jak, membranski), p63 pozitivan "
                                         "(umeren, 80%).\nImunofenotip (kalup B2): Ki-67 fokalno pozitivan (15%, "
                                         "slab).")


def test_rows_of_an_order_that_left_stay_only_with_values():
    orders = []                                      # the order is not among the case's orders any more
    v = I.value([r("CK7", "negativan", order=3, n=1), r("p63", order=3, n=2)])
    assert [x["antibody"] for x in I.rows_for(v, orders)] == ["CK7"]


def test_order_reported_in_an_addendum_gives_no_empty_rows():
    orders = [{"id": 4, "kind": "antibodies", "status": "done", "block": "A1",
               "antibodies": [{"n": 1, "name": "CD3"}]}]
    addenda = [{"answers": None}, {"answers": {"_ihc": I.value([r("CD3", "negativan", order=4, n=1)])}}]
    assert I.addenda_orders(addenda) == [4]
    assert I.synced(None, orders, addenda) is None and I.pending_orders(orders, None, addenda) == []
    assert I.addenda_orders([{"answers": {"_ihc": {"rows": [], "orders": [4, 7]}}}]) == [4, 7]   # v0.38


def test_for_addendum():
    v = I.value([r("CD3", "negativan", order=4, n=1)])
    assert CS.for_addendum(v, True) == {CS.IHC_KEY: v}
    assert CS.for_addendum(v, False) == {CS.IHC_KEY: {"v": 2, "rows": [], "orders": [4]}}
    assert CS.for_addendum(I.value([r("CD3", order=4, n=1)]), False) == {}
    assert CS.for_addendum(None, True) == {}


# ================================================================ case_sections
def test_case_sections_print_the_line_or_the_old_table():
    v2 = {CS.IHC_KEY: I.value(example_rows())}
    assert CS.ihc_lines(v2) == [EXAMPLE] and CS.lines(v2) == ["", EXAMPLE]
    assert CS.lines({CS.IHC_KEY: I.value([r("CK7")])}) == []                 # nothing complete yet
    v1 = {CS.IHC_KEY: {"rows": [{"block": "A3", "antibody": "CD3", "clone": "LN10", "result": "pozitivno",
                                 "note": "40%", "order": 7}], "orders": [7]}}
    assert CS.lines(v1) == ["", "IMUNOHISTOHEMIJA", "Kalup  Antitelo  Klon  Rezultat",
                            "A3     CD3       LN10  pozitivno, 40%"]
    assert CS.ihc_rows(v2) == I.rows_of(v2[CS.IHC_KEY]) and CS.ihc_rows(v1)[0]["result"] == "pozitivno"
    ex = CS.export(v2)
    assert ex["immunophenotype"] == EXAMPLE and len(ex["immunohistochemistry"]) == 6
    assert CS.export(v1)["immunophenotype"] == "" and CS.export(v1)["immunohistochemistry"] == [
        {"block": "A3", "antibody": "CD3", "clone": "LN10", "result": "pozitivno", "note": "40%"}]


def test_line_in_the_report_after_the_protocol(protocols):
    p = protocols["breast_invasive_res"]
    answers = {CS.IHC_KEY: I.value(example_rows()), CS.SENDOUT_KEY: "EGFR – Institut X: bez mutacije"}
    lines = p.render_text(answers, {"signature": "dr Petar Petrović"}).split("\n")
    at = lines.index(EXAMPLE)
    assert lines[at - 1] == "" and lines[at + 1] == "" and lines[at + 2] == "REZULTATI SPOLJNIH LABORATORIJA"


def test_line_sits_right_after_the_protocol_before_the_codes(protocols):
    """Bojan, 27 Nov 2026: „IHC panel goes after CAP protocol panel” – the codes the program adds to every
    protocol (Šifre) come after it, in the report text as in the form."""
    p = protocols["breast_invasive_res"]
    answers = {CS.IHC_KEY: I.value(example_rows()), "icd10": "C50.4"}
    lines = p.render_text(answers, {}).split("\n")
    at, codes = lines.index(EXAMPLE), next(i for i, x in enumerate(lines) if x.startswith("ŠIFRE"))
    assert at < codes and "C50.4" in "\n".join(lines[codes:])


# ================================================================ ihc_results and its log
def test_save_writes_results_and_logs_only_changes(lab, clock):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = finished(db, u, case, names=("CK7", "p63", "S100"))
    v = I.synced(None, db.lab.for_case(case["case_id"]))
    rows = filled(v["rows"], {"CK7": {"result": "pozitivan", "intensity": "jak", "note": "membranski"},
                              "p63": {"result": "pozitivan", "percent": 80, "intensity": "umeren"}})
    save(db, u["pat"], case, {CS.IHC_KEY: I.value(rows)})
    got = table_rows(db, case["case_id"])
    assert set(got) == {(oid, 1), (oid, 2)}                                  # S100 has nothing yet
    assert {k: got[(oid, 1)][k] for k in ("case_id", "antibody", "result", "percent", "intensity", "note", "source",
                                          "set_by", "set_name", "set_at")} == {
        "case_id": case["case_id"], "antibody": "CK7", "result": "pozitivan", "percent": None, "intensity": "jak",
        "note": "membranski", "source": "report", "set_by": "pat", "set_name": "dr Petar Petrović", "set_at": NOW}
    assert (got[(oid, 2)]["percent"], got[(oid, 2)]["intensity"]) == (80, "umeren")
    assert len(log_rows(db)) == 2

    clock["now"] = LATER                                                     # saved again, unchanged
    save(db, u["pat"], case, {CS.IHC_KEY: I.value(rows)})
    assert len(log_rows(db)) == 2 and table_rows(db, case["case_id"])[(oid, 1)]["set_at"] == NOW

    rows[1]["percent"] = 90                                                  # one value changed by a colleague
    save(db, u["pat2"], case, {CS.IHC_KEY: I.value(rows)})
    log = log_rows(db)
    assert len(log) == 3 and (log[-1]["order_id"], log[-1]["n"], log[-1]["user"], log[-1]["name"],
                              log[-1]["at"], log[-1]["percent"], log[-1]["source"]) == (
        oid, 2, "pat2", "dr Jelena Jovanović", LATER, 90, "report")
    line = table_rows(db, case["case_id"])[(oid, 2)]
    assert (line["percent"], line["set_by"], line["set_at"]) == (90, "pat2", LATER)
    assert [h["percent"] for h in ihc_store.history(db.conn, oid, 2)] == [80, 90]
    assert table_rows(db, case["case_id"])[(oid, 1)]["set_by"] == "pat"     # untouched line keeps its author

    rows[0].update(result="", intensity="", note="")                         # a result taken back
    save(db, u["pat"], case, {CS.IHC_KEY: I.value(rows)})
    line = table_rows(db, case["case_id"])[(oid, 1)]
    assert (line["result"], line["intensity"], line["note"]) == (None, None, None)
    assert len(log_rows(db)) == 4 and log_rows(db)[-1]["result"] is None


def test_save_never_writes_a_line_of_another_case(lab):
    db, u = lab
    mine = S.new_case(db, u["pat"], number="1/26")
    theirs = S.new_case(db, u["pat"], number="2/26", patient="0055")
    oid = finished(db, u, theirs, names=("CD3",))
    loose = finished(db, u, None, names=("CD20",))                           # an order of no case
    rows = [r("CD3", "negativan", order=oid, n=1), r("CD20", "negativan", order=loose, n=1),
            r("Ki-67", "negativan")]
    save(db, u["pat"], mine, {CS.IHC_KEY: I.value(rows)})
    assert db.conn.execute("SELECT COUNT(*) FROM ihc_results").fetchone()[0] == 0
    assert log_rows(db) == []
    # a v0.38 value or none writes nothing either
    save(db, u["pat"], theirs, {CS.IHC_KEY: {"rows": [{"antibody": "CD3", "result": "negativno", "order": oid}]}})
    assert db.conn.execute("SELECT COUNT(*) FROM ihc_results").fetchone()[0] == 0
    save(db, u["pat"], theirs, {CS.IHC_KEY: I.value(rows[:1])})
    assert set(table_rows(db, theirs["case_id"])) == {(oid, 1)}


def test_addendum_writes_with_source_addendum(lab, clock):
    db, u = lab
    case = S.new_case(db, u["pat"])
    save(db, u["pat"], case, {}, status="final")
    oid = finished(db, u, case, names=("CD3", "CD20"))                       # finished after signing
    orders = db.lab.for_case(case["case_id"])
    assert [o["id"] for o in I.pending_orders(orders, None)] == [oid]
    rows = filled(I.order_lines(db.lab.get(oid)), {"CD3": {"result": "pozitivan", "intensity": "slab"},
                                                   "CD20": {"result": "negativan"}})
    v = I.value(rows)
    clock["now"] = LATER
    db.add_addendum(case["case_id"], I.addendum_text(rows), u["pat"], "dr Petar Petrović",
                    answers=CS.for_addendum(v, True))
    got = table_rows(db, case["case_id"])
    assert {k: (x["result"], x["source"], x["set_by"], x["set_at"]) for k, x in got.items()} == {
        (oid, 1): ("pozitivan", "addendum", "pat", LATER), (oid, 2): ("negativan", "addendum", "pat", LATER)}
    assert {x["source"] for x in log_rows(db)} == {"addendum"}
    addenda = db.addenda(case["case_id"])
    assert addenda[0]["text"] == "Imunofenotip: CD3 pozitivan (slab); CD20 negativan."
    assert I.pending_orders(db.lab.for_case(case["case_id"]), db.get(case["case_id"])["answers"].get("_ihc"),
                            addenda) == []


# ================================================================ migration (schema 11 → 12)
def _v1(rows, orders) -> dict:
    return {"rows": rows, "orders": orders}


def test_migration_from_schema_11(lab, protocols, tmp_path, clock):
    db, u = lab
    draft = S.new_case(db, u["pat"], number="10/26")
    final = S.new_case(db, u["pat"], number="11/26", patient="0077")
    od = finished(db, u, draft, names=("CK7", "CD20"), block="A1")
    of = finished(db, u, final, names=("CK7", "CD20"), block="A2")
    v1_draft = _v1([{"block": "A1", "antibody": "CK7", "clone": "", "result": "pozitivno", "note": "jak",
                     "order": od},
                    {"block": "A1", "antibody": "CD20", "clone": "", "result": "negativno", "note": "",
                     "order": od},
                    {"block": "B2", "antibody": "Ki-67", "clone": "MIB-1", "result": "fokalno pozitivno",
                     "note": "20%"}], [od])
    v1_final = _v1([{"block": "A2", "antibody": "CK7", "clone": "", "result": "pozitivno", "note": "",
                     "order": of},
                    {"block": "A2", "antibody": "CD20", "clone": "", "result": "nije interpretabilno", "note": "",
                     "order": of}], [of])
    save(db, u["pat"], draft, {CS.IHC_KEY: v1_draft})
    save(db, u["pat"], final, {CS.IHC_KEY: v1_final}, status="final", text="STARI POTPISANI TEKST")
    oa = finished(db, u, final, names=("S100",), block="A4")                 # an addendum of v0.38
    db.add_addendum(final["case_id"], "Dodatak: S100 negativno", u["pat"], "dr Petar Petrović",
                    answers={CS.IHC_KEY: _v1([{"block": "A4", "antibody": "S100", "clone": "",
                                               "result": "negativno", "note": "", "order": oa}], [oa])})
    final_before = db.get(final["case_id"])
    # the database as v0.48 left it: no ihc tables, schema 11
    db.conn.executescript("DROP TABLE ihc_results; DROP TABLE ihc_result_log; PRAGMA user_version = 11;")
    db.conn.commit()
    path = db.path
    db.conn.close()

    clock["now"] = LATER
    db = CaseDB(path, protocols)
    try:
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 19
        a = db.get(draft["case_id"])["answers"][CS.IHC_KEY]
        assert a == {"v": 2, "orders": [],                  # CK7 has no intensity yet: the order is not reported
                     "rows": [r("CK7", "pozitivan", block="A1", note="jak", order=od, n=1),
                              r("CD20", "negativan", block="A1", order=od, n=2),
                              r("Ki-67", "fokalno", block="B2", clone="MIB-1", note="20%")]}
        assert CS.lines({CS.IHC_KEY: a}) == ["", "Imunofenotip (kalup A1): CD20 negativan."]   # v0.56: two blocks
        # the signed report is as it was
        after = db.get(final["case_id"])
        assert after["answers"] == final_before["answers"] and after["answers"][CS.IHC_KEY] == v1_final
        assert after["report_text"] == "STARI POTPISANI TEKST" and after["status"] == "final"
        assert CS.lines(after["answers"]) == ["", "IMUNOHISTOHEMIJA", "Kalup  Antitelo  Klon  Rezultat",
                                              "A2     CK7             pozitivno",
                                              "A2     CD20            nije interpretabilno"]
        # the results that map to an antibody line are in ihc_results
        lines = {k: (x["result"], x["note"], x["source"], x["set_by"])
                 for cid in (draft["case_id"], final["case_id"]) for k, x in table_rows(db, cid).items()}
        assert lines == {(od, 1): ("pozitivan", "jak", "migration", "pat"),
                         (od, 2): ("negativan", None, "migration", "pat"),
                         (of, 1): ("pozitivan", None, "migration", "pat"),
                         (of, 2): ("neinterpretabilan", None, "migration", "pat"),
                         (oa, 1): ("negativan", None, "migration", "pat")}
        assert table_rows(db, draft["case_id"])[(od, 1)]["set_at"] == NOW   # when the case was saved, not now
        assert len(log_rows(db)) == 5
        assert db.setting("ihc_migration_v12") == "drafts=1;lines=5"
    finally:
        db.conn.close()
    # opened again: nothing is migrated a second time
    db = CaseDB(path, protocols)
    try:
        assert len(log_rows(db)) == 5
    finally:
        db.conn.close()


# ================================================================ exports and the register
def _reported_case(db, u):
    case = S.new_case(db, u["pat"])
    oid = finished(db, u, case, names=("CK7", "p63", "CD20"))
    v = I.synced(None, db.lab.for_case(case["case_id"]))
    rows = filled(v["rows"], {"CK7": {"result": "pozitivan", "intensity": "jak", "note": "membranski"},
                              "p63": {"result": "fokalno", "percent": 20, "intensity": "slab"},
                              "CD20": {"result": "pozitivan"}})          # no intensity: not complete
    answers = {CS.IHC_KEY: I.value(rows)}
    save(db, u["pat"], case, answers)
    return case, oid, answers


def test_exports_carry_the_results(lab):
    db, u = lab
    case, oid, answers = _reported_case(db, u)
    p = db.protocols["breast_invasive_res"]
    meta = {"case_number": case["case_number"], "patient_id": case["patient_id"], "pathologist": "dr Petar Petrović",
            "status": "final"}
    line = "Imunofenotip: CK7 pozitivan (jak, membranski); p63 fokalno pozitivan (20%, slab)."
    doc = json.loads(export.to_json(p, answers, meta))
    assert doc["immunophenotype"] == line and line in doc["report_text"]
    ihc = doc["immunohistochemistry"]
    assert [x["antibody"] for x in ihc] == ["CK7", "p63", "CD20"]
    assert ihc[0] == {"order": oid, "line": 1, "block": "A3", "antibody": "CK7", "clone": "", "result": "pozitivan",
                      "result_text": "pozitivan", "group": "positive", "percent": None, "intensity": "jak",
                      "intensity_text": "jak", "note": "membranski", "text": "CK7 pozitivan (jak, membranski)"}
    assert (ihc[1]["group"], ihc[1]["percent"], ihc[1]["text"]) == ("partial", 20, "p63 fokalno pozitivan (20%, slab)")

    hl7 = export.to_hl7(p, answers, meta).split("\r")
    obx = [s for s in hl7 if "|IHC^Imunohistohemija^L|" in s]
    assert [s.split("|")[4:6] for s in obx] == [["1", "CK7 pozitivan (jak, membranski)"],
                                                ["2", "p63 fokalno pozitivan (20%, slab)"]]
    assert all(s.endswith("|F") for s in obx)
    numbers = [int(s.split("|")[1]) for s in hl7 if s.startswith("OBX|")]
    assert numbers == list(range(1, len(numbers) + 1))                       # set IDs stay in sequence
    # a v0.38 value gives no IHC observations
    old = {CS.IHC_KEY: {"rows": [{"antibody": "CD3", "result": "pozitivno"}], "orders": []}}
    assert "IHC^Imunohistohemija^L" not in export.to_hl7(p, old, meta)


def test_register_shows_the_results(lab):
    db, u = lab
    case, oid, _ = _reported_case(db, u)
    header, rows = db.lab.registry_antibodies()
    assert header[-4:] == ["Rezultat", "Procenat", "Intenzitet", "Napomena"]
    assert "Stainer" in header and "Bojer" not in header
    mine = {x[header.index("Antitelo")]: x[-4:] for x in rows if x[0] == case["case_number"]}
    assert mine == {"CK7": ["Pozitivan", None, "Jak", "membranski"],
                    "p63": ["Fokalno pozitivan", 20, "Slab", ""],
                    "CD20": ["Pozitivan", None, "", ""]}
    # a line without a result
    ihc_order(db, u, case, names=("S100",), block="B1")
    header, rows = db.lab.registry_antibodies()
    assert [x[-4:] for x in rows if x[header.index("Antitelo")] == "S100"] == [["", None, "", ""]]


def test_v038_row_removed_from_a_partly_kept_order_does_not_come_back():
    """v0.38 let the pathologist remove one row of an order; after the migration that line stays out."""
    order = {"id": 5, "kind": "antibodies", "status": "done", "block": "A1", "ordered_at": "2026-11-26T10:00:00",
             "antibodies": [{"n": 1, "name": "CK7", "clone": ""}, {"n": 2, "name": "CD20", "clone": ""}]}
    old = {"rows": [{"block": "A1", "antibody": "CK7", "result": "negativno", "order": 5}], "orders": [5]}
    new = I.from_v1(old, [order])
    assert I.dropped_lines_of(new) == [[5, 2]]
    rows = I.rows_for(new, [order])
    assert [(r["antibody"], r["result"]) for r in rows] == [("CK7", "negativan")]
    assert I.blocking(rows, I.states([order])) == []
    assert I.synced(new, [order]) == new
