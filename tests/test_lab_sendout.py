"""v0.38: material sent to a laboratory outside the hospital – the register's part, without Qt.

Covers sinoptik/lab.py: what schema 8 adds for send-outs and the upgrade of a v0.34 database; the two lists a
laboratory keeps (destinations, requested analyses); what a send-out order needs; „Poslato”, „Rezultat stigao”
and the correction of a result, with who may do them and which days are accepted; „Vrati u naručene” and „Nije
moguće” for a send-out; the texts of the card, the strip, the paper order and the report line; the board's order
of cards; the register's columns and their Excel cells.

And the section of the report that carries the results: sinoptik/case_sections.py, its place in
Protocol.render_text() for every protocol, and the JSON and HL7 exports."""
import json
import re
from datetime import date, datetime, time, timedelta

import pytest

import lab_support as S
from sinoptik import calculators, export
from sinoptik.db import SCHEMA_VERSION  # noqa: E402
from sinoptik import case_sections as CS
from sinoptik import lab as L
from sinoptik.db import CaseDB
from sinoptik.engine import load_all

SEND = ("imuno", L.SENDOUT)
HSEND = ("histo", L.SENDOUT)
H_VIEW = ("histo", S.BLOCK_VIEW)
SEEDED = ["EGFR", "HER2 FISH", "Konsultacija", "KRAS"]            # as the lists show them: natural order
SIX = {"dest", "material", "request", "sent_on", "result_on", "result"}
CORRECTED = {"corrected_name", "corrected_at", "result_before"}       # a corrected result: who, when, what it read
NOT_ALLOWED = "Ovo nije dozvoljeno za vaš nivo naloga."
OTHER_LAB = "Ova kartica je upućena drugoj laboratoriji."
NOT_A_SENDOUT = "Ova kartica nije slanje u spoljnu laboratoriju."
WHO_RECORDS = "Rezultat upisuje laboratorija koja je materijal poslala, patolog slučaja ili administrator."
def today() -> str:
    """Today at the moment of the call, never at import: a run that crosses midnight must not compare
    yesterday's date with the one the program stores."""
    return date.today().isoformat()


def ago(days: int) -> str:
    return (date.today() - timedelta(days=days)).isoformat()


def dmy(iso: str) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}."


# ---------------------------------------------------------------- fixtures and helpers
@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("lab") / "base.db", protocols)


@pytest.fixture
def lab(base, protocols, tmp_path):
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    db.conn.close()


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """Every stamp of the register one second after the previous one, starting today at 08:00."""
    t = {"now": datetime.combine(date.today(), time(8, 0))}

    def now():
        t["now"] += timedelta(seconds=1)
        return t["now"].isoformat(timespec="seconds")
    monkeypatch.setattr(L, "_now", now)
    return t


def send(db, user, case=None, service=SEND, **fields) -> int:
    """An order for a send-out: block A3, the block itself is sent, EGFR is asked for – unless said otherwise."""
    return S.order(db, user, service, case, **{"block": "A3", "material": "blocks", "request": "EGFR", **fields})


def sent(db, u, case=None, day: str = "", dest: str = "Institut X", **fields) -> int:
    """A send-out the Imunolab has sent."""
    oid = send(db, u["pat"], case, **fields)
    db.lab.send_out(oid, u["imu"], day=day, dest=dest)
    return oid


def answered(db, u, case=None, result: str = "nije detektovana mutacija", **fields) -> int:
    """A send-out whose result the Imunolab has written down."""
    oid = sent(db, u, case, **fields)
    db.lab.result_arrived(oid, u["imu"], result=result)
    return oid


def columns(db, table: str) -> set:
    return {r[1] for r in db.conn.execute(f"PRAGMA table_info({table})")}


def list_log(db) -> list[tuple]:
    """(action, who, detail) of the changes of the lists, oldest first."""
    return [tuple(r) for r in db.conn.execute(
        "SELECT action, name, detail FROM lab_log WHERE order_id IS NULL ORDER BY id")]


def names(db, lab_: str, kind: str) -> list[str]:
    return [i["name"] for i in db.lab.sendout_items(lab_, kind)]


def refused(fn, *args, **kw) -> str:
    """The message with which the register refuses the call."""
    with pytest.raises(L.LabError) as e:
        fn(*args, **kw)
    return str(e.value)


def conflict(fn, *args, **kw) -> str:
    with pytest.raises(L.LabConflict) as e:
        fn(*args, **kw)
    return str(e.value)


# ================================================================ schema 8 and the upgrade
def test_new_database_has_what_send_outs_need(lab):
    db, _u = lab
    assert SIX | CORRECTED <= columns(db, "lab_orders")
    assert columns(db, "lab_sendout_lists") == {"id", "lab", "kind", "name"}
    offer = [(s["lab"], s["name"], s["kind"]) for s in db.lab.services()]
    assert offer.count(("imuno", "Spoljna laboratorija", "sendout")) == 1
    assert offer[-1] == ("histo", "Spoljna laboratorija", "sendout")       # last in each laboratory's part
    assert [s for s in offer if s[0] == "imuno"][-1] == ("imuno", "Spoljna laboratorija", "sendout")
    for lab_ in ("imuno", "histo"):
        assert names(db, lab_, "request") == SEEDED                        # what is usually asked for
        assert names(db, lab_, "dest") == []                               # where it goes: the laboratory's own list
    assert L.KINDS["sendout"] == "kalup, šta se šalje, odredište i traženu analizu"


def test_database_from_v034_gets_send_outs_at_its_upgrade(base, protocols, tmp_path):
    db, u = S.fresh(base, tmp_path, protocols, name="old.db")
    case = S.new_case(db, u["pat"])
    old = S.order(db, u["pat"], H_VIEW, case, block="A1")
    S.as_v034_orders(db)
    stamp = db.lab.stamp()
    db.conn.execute("PRAGMA user_version = 7")
    db.conn.commit()
    assert not (SIX | CORRECTED) & columns(db, "lab_orders") and "lab_sendout_lists" not in {
        r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    db.conn.close()
    db = CaseDB(tmp_path / "old.db", protocols)
    try:
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert len(list(tmp_path.glob(f"old_pre-v{SCHEMA_VERSION}_*.db"))) == 1   # a copy of the old file stands beside it
        assert SIX | CORRECTED <= columns(db, "lab_orders")
        offer = [(s["lab"], s["name"], s["kind"]) for s in db.lab.services()]
        assert len(offer) == 11 and offer[3] == ("imuno", L.SENDOUT, "sendout") and offer[-1] == ("histo", L.SENDOUT,
                                                                                                    "sendout")
        assert names(db, "imuno", "request") == SEEDED and names(db, "histo", "request") == SEEDED
        assert db.lab.sendout_items(kind="dest") == []
        o = db.lab.get(old)                                                # the old order is as it was
        assert o["status"] == "ordered" and o["block"] == "A1" and all(o[k] is None for k in SIX | CORRECTED)
        assert db.lab.stamp() == stamp                                     # the upgrade is no change of the register
        users = {n: db.users.get(n) for n in ("pat", "imu")}
        new = send(db, users["pat"], case)                                 # … and a send-out can be ordered at once
        db.lab.send_out(new, users["imu"], dest="Institut X")
        assert db.lab.get(new)["status"] == "working"
    finally:
        db.conn.close()


def test_upgrade_takes_over_an_analysis_the_laboratory_named_so_itself(base, protocols, tmp_path):
    db, u = S.fresh(base, tmp_path, protocols, name="old.db")
    db.conn.execute("DELETE FROM lab_services WHERE kind = 'sendout'")     # v0.34 had no such analysis …
    own = db.lab.add_service("spoljna laboratorija", "plain", "histo", u["his"])    # … so a laboratory made its own
    old = S.order(db, u["pat"], ("histo", "spoljna laboratorija"), block="B2")
    S.as_v034_orders(db)
    db.conn.execute("PRAGMA user_version = 7")
    db.conn.commit()
    db.conn.close()
    db = CaseDB(tmp_path / "old.db", protocols)
    try:
        histo = [(s["id"], s["name"], s["kind"]) for s in db.lab.services("histo")]
        assert histo[-1] == (own, "spoljna laboratorija", "sendout")       # the same item, not a second one
        assert len(db.lab.services()) == 11
        assert names(db, "histo", "request") == SEEDED
        o = db.lab.get(old)                                                # ordered as a plain analysis: stays one
        assert o["kind"] == "plain"
        his = db.users.get("his")
        db.lab.take(old, his)
        db.lab.finish(old, his)
        assert db.lab.get(old)["status"] == "done"
    finally:
        db.conn.close()


def test_seeding_again_brings_nothing_back(lab):
    db, u = lab
    kras = next(i["id"] for i in db.lab.sendout_items("imuno", "request") if i["name"] == "KRAS")
    db.lab.remove_sendout_item(kras, u["imu"])
    db.lab.set_service_active(S.services(db)[HSEND], False, u["his"])
    stamp = db.lab.stamp()
    db.lab.create_tables(seed=True)
    assert names(db, "imuno", "request") == ["EGFR", "HER2 FISH", "Konsultacija"]
    assert names(db, "histo", "request") == SEEDED
    assert len(db.lab.services(active_only=False)) == 11 and HSEND not in S.services(db)
    assert db.lab.stamp() == stamp


# ================================================================ the two lists of a laboratory
def test_lists_are_kept_per_laboratory_and_kind_in_natural_order(lab):
    db, u = lab
    for name in ("Klinika 10", "Institut X", "klinika 2"):
        db.lab.add_sendout_item("imuno", "dest", name, u["imu"])
    db.lab.add_sendout_item("histo", "dest", "Zavod Y", u["his"])
    db.lab.add_sendout_item("histo", "request", "ALK FISH", u["his"])
    assert names(db, "imuno", "dest") == ["Institut X", "klinika 2", "Klinika 10"]
    assert names(db, "histo", "dest") == ["Zavod Y"]
    assert names(db, "histo", "request") == ["ALK FISH", *SEEDED] and names(db, "imuno", "request") == SEEDED
    everything = [(i["lab"], i["kind"]) for i in db.lab.sendout_items()]
    assert everything == [("imuno", "dest")] * 3 + [("imuno", "request")] * 4 + [("histo", "dest")] + [
        ("histo", "request")] * 5
    assert [i["name"] for i in db.lab.sendout_items(kind="dest")] == ["Institut X", "klinika 2", "Klinika 10",
                                                                       "Zavod Y"]


@pytest.mark.parametrize("kind, action", [("dest", "odredište dodato"), ("request", "tražena analiza dodata")])
def test_adding_to_a_list_tidies_the_text_and_is_logged(lab, kind, action):
    db, u = lab
    stamp = db.lab.stamp()
    item = db.lab.add_sendout_item("imuno", kind, "  Institut   za  onkologiju ", u["imu"])
    row = next(i for i in db.lab.sendout_items("imuno", kind) if i["id"] == item)
    assert row == {"id": item, "lab": "imuno", "kind": kind, "name": "Institut za onkologiju"}
    assert list_log(db)[-1] == (action, "Mara Marković", "Imunolab: Institut za onkologiju")
    assert db.lab.stamp() > stamp                                          # the doctors' menus read the list again


@pytest.mark.parametrize("who, lab_", [("imu", "imuno"), ("his", "histo"), ("oba", "imuno"), ("oba", "histo"),
                                       ("admin", "imuno"), ("admin", "histo")])
def test_a_list_is_changed_by_its_laboratory_or_the_administrator(lab, who, lab_):
    db, u = lab
    item = db.lab.add_sendout_item(lab_, "dest", "Institut X", u[who])
    assert names(db, lab_, "dest") == ["Institut X"]
    db.lab.remove_sendout_item(item, u[who])
    assert names(db, lab_, "dest") == []


@pytest.mark.parametrize("who, lab_, kind, name, message", [
    ("imu", "histo", "dest", "Institut X", "Ovaj spisak vodi druga laboratorija."),
    ("his", "imuno", "request", "ALK", "Ovaj spisak vodi druga laboratorija."),
    ("pat", "imuno", "dest", "Institut X", NOT_ALLOWED),
    ("rez", "imuno", "request", "ALK", NOT_ALLOWED),
    ("imu", "both", "dest", "Institut X", "Nepoznat spisak."),
    ("imu", "imuno", "result", "Institut X", "Nepoznat spisak."),
    ("imu", "imuno", "dest", "   ", "Upišite odredište."),
    ("imu", "imuno", "request", "", "Upišite traženu analizu."),
    ("imu", "imuno", "request", "egfr", "„EGFR” je već na spisku."),
    ("imu", "imuno", "dest", "x" * 121, "Odredište može da ima najviše 120 znakova."),
    ("imu", "imuno", "request", "x" * 121, "Tražena analiza može da ima najviše 120 znakova."),
])
def test_adding_to_a_list_is_refused(lab, who, lab_, kind, name, message):
    db, u = lab
    before, stamp = db.lab.sendout_items(), db.lab.stamp()
    assert refused(db.lab.add_sendout_item, lab_, kind, name, u[who]) == message
    assert db.lab.sendout_items() == before and db.lab.stamp() == stamp


def test_the_same_name_is_refused_without_regard_to_case_also_with_our_letters(lab):
    db, u = lab
    db.lab.add_sendout_item("imuno", "dest", "Šabac – Opšta bolnica", u["imu"])
    assert refused(db.lab.add_sendout_item, "imuno", "dest", "šabac – opšta bolnica", u["imu"]) == \
        "„Šabac – Opšta bolnica” je već na spisku."
    db.lab.add_sendout_item("imuno", "request", "Šabac – Opšta bolnica", u["imu"])    # another list of the same lab
    db.lab.add_sendout_item("histo", "dest", "Šabac – Opšta bolnica", u["his"])       # … and the other lab's list
    assert len(db.lab.sendout_items(kind="dest")) == 2
    longest = "x" * 120
    db.lab.add_sendout_item("imuno", "dest", longest, u["imu"])
    assert longest in names(db, "imuno", "dest")


@pytest.mark.parametrize("kind, action", [("dest", "odredište uklonjeno"), ("request", "tražena analiza uklonjena")])
def test_removing_from_a_list_is_logged_and_orders_keep_their_text(lab, kind, action):
    db, u = lab
    item = db.lab.add_sendout_item("imuno", kind, "Institut X", u["imu"])
    oid = send(db, u["pat"], dest="Institut X", request="Institut X")
    db.lab.remove_sendout_item(item, u["imu"])
    assert "Institut X" not in names(db, "imuno", kind)
    assert list_log(db)[-1] == (action, "Mara Marković", "Imunolab: Institut X")
    assert (db.lab.get(oid)["dest"], db.lab.get(oid)["request"]) == ("Institut X", "Institut X")
    stamp = db.lab.stamp()
    db.lab.remove_sendout_item(item, u["imu"])                             # a colleague was faster: nothing happens
    assert db.lab.stamp() == stamp


@pytest.mark.parametrize("who, message", [("his", "Ovaj spisak vodi druga laboratorija."), ("pat", NOT_ALLOWED)])
def test_removing_from_a_list_is_refused(lab, who, message):
    db, u = lab
    item = db.lab.add_sendout_item("imuno", "dest", "Institut X", u["imu"])
    assert refused(db.lab.remove_sendout_item, item, u[who]) == message
    assert names(db, "imuno", "dest") == ["Institut X"]


# ================================================================ what a send-out order needs
@pytest.mark.parametrize("fields, message", [
    ({"block": ""}, "Upišite broj kalupa."),
    ({"block": "   "}, "Upišite broj kalupa."),
    ({"material": ""}, "Označite šta se šalje: kalup(i), pločice ili oboje."),
    ({"material": "kalup"}, "Označite šta se šalje: kalup(i), pločice ili oboje."),
    ({"request": ""}, "Upišite koja se analiza traži od spoljne laboratorije."),
    ({"request": "  "}, "Upišite koja se analiza traži od spoljne laboratorije."),
    ({"request": "x" * 121}, "Tražena analiza može da ima najviše 120 znakova."),
    ({"dest": "x" * 121}, "Odredište može da ima najviše 120 znakova."),
])
def test_send_out_that_cannot_be_ordered(lab, fields, message):
    db, u = lab
    whole = {"block": "A3", "material": "blocks", "request": "EGFR", "dest": "", **fields}
    assert refused(db.lab.check, S.services(db)[SEND], **whole) == message     # asked before the question at sending
    assert refused(send, db, u["pat"], **fields) == message
    assert db.conn.execute("SELECT COUNT(*) FROM lab_orders").fetchone()[0] == 0


@pytest.mark.parametrize("material", ["blocks", "slides", "both"])
def test_send_out_is_stored_as_entered_with_the_text_tidied(lab, material):
    db, u = lab
    case = S.new_case(db, u["pat"])
    db.lab.check(S.services(db)[SEND], block="A3", material=material, request="EGFR")
    oid = send(db, u["pat"], case, block=" A3,  A4 ", material=material, request="  HER2   FISH ",
               dest=" Institut  X ")
    o = db.lab.get(oid)
    assert (o["kind"], o["service"], o["lab"], o["status"]) == ("sendout", "Spoljna laboratorija", "imuno", "ordered")
    assert (o["block"], o["material"], o["request"], o["dest"]) == ("A3, A4", material, "HER2 FISH", "Institut X")
    assert (o["sent_on"], o["result_on"], o["result"], o["levels"], o["reserve"]) == (None,) * 5
    assert o["antibodies"] == [] and o["case_id"] == case["case_id"] and o["patient_id"] == "0012345"
    assert [h["action"] for h in db.lab.history(oid)] == ["naručeno"]


def test_destination_may_be_left_to_the_laboratory(lab):
    db, u = lab
    for dest in ("", "   "):
        assert db.lab.get(send(db, u["pat"], dest=dest))["dest"] is None


def test_send_out_goes_through_the_laboratory_the_doctor_picks(lab):
    db, u = lab
    imuno, histo = send(db, u["pat"]), send(db, u["pat"], service=HSEND)
    assert (db.lab.get(imuno)["lab"], db.lab.get(histo)["lab"]) == ("imuno", "histo")
    assert [o["id"] for o in db.lab.board("imuno")["ordered"]] == [imuno]
    assert [o["id"] for o in db.lab.board("histo")["ordered"]] == [histo]


def test_other_analyses_keep_nothing_of_a_send_out(lab):
    db, u = lab
    oid = S.order(db, u["pat"], H_VIEW, block="A1", dest="Institut X", material="both", request="EGFR")
    assert all(db.lab.get(oid)[k] is None for k in SIX)
    db.lab.check(S.services(db)[H_VIEW], block="A1", material="nothing", request="")     # asks for none of it


def test_resident_proposes_a_send_out_and_the_pathologist_confirms_it(lab):
    db, u = lab
    case = S.new_case(db, u["rez"])
    oid = send(db, u["rez"], case, dest="Institut X")
    o = db.lab.get(oid)
    assert (o["status"], o["proposed_by"], o["material"], o["request"], o["dest"]) == (
        "proposed", "rez", "blocks", "EGFR", "Institut X")
    assert db.lab.board("imuno")["ordered"] == []                          # the laboratory does not see a proposal
    db.lab.update_proposal(oid, u["rez"], block="B1", material="both", request=" KRAS ", dest="", expected_rev=o["rev"])
    o = db.lab.get(oid)
    assert (o["block"], o["material"], o["request"], o["dest"], o["status"]) == ("B1", "both", "KRAS", None, "proposed")
    assert refused(db.lab.update_proposal, oid, u["rez"], block="B1", material="", request="KRAS") == \
        "Označite šta se šalje: kalup(i), pločice ili oboje."
    assert refused(db.lab.update_proposal, oid, u["rez"], block="B1", material="both", request="") == \
        "Upišite koja se analiza traži od spoljne laboratorije."
    db.lab.confirm(oid, u["pat"], expected_rev=o["rev"])
    o = db.lab.get(oid)
    assert (o["status"], o["ordered_by"], o["material"], o["request"]) == ("ordered", "pat", "both", "KRAS")
    assert [c["id"] for c in db.lab.board("imuno")["ordered"]] == [oid]


def test_send_out_is_cancelled_only_before_it_is_sent(lab):
    db, u = lab
    first, second = send(db, u["pat"]), send(db, u["pat"])
    db.lab.cancel(first, u["pat"])
    assert db.lab.get(first)["status"] == "cancelled"
    db.lab.send_out(second, u["imu"], dest="Institut X")
    assert not L.may_cancel(u["pat"], db.lab.get(second))
    assert conflict(db.lab.cancel, second, u["pat"]).startswith(
        "Narudžbenica je u međuvremenu promenjena – sada je: poslato ")
    assert db.lab.get(second)["status"] == "working"


# ================================================================ „Poslato”
def test_poslato_moves_the_card_to_work_with_the_day_the_destination_and_the_sender(lab, clock):
    db, u = lab
    oid = send(db, u["pat"], dest="Institut X")
    rev, before = db.lab.get(oid)["rev"], clock["now"].isoformat()
    db.lab.send_out(oid, u["imu"])
    o = db.lab.get(oid)
    assert (o["status"], o["sent_on"], o["dest"]) == ("working", today(), "Institut X")
    assert (o["taken_by"], o["taken_name"]) == ("imu", "Mara Marković")
    assert before < o["taken_at"] <= clock["now"].isoformat()              # stamped now, whatever day was sent
    assert o["rev"] == rev + 1 and o["eta_kind"] is None and o["result"] is None
    last = db.lab.history(oid)[-1]
    assert (last["action"], last["name"], last["detail"]) == ("poslato", "Mara Marković", f"Institut X, {dmy(today())}")


# Dates in parameters are made when the test runs (lambdas), not when the file is collected (midnight, v0.71.1)
@pytest.mark.parametrize("typed, stored", [
    (lambda: "", today), (lambda: "   ", today), (lambda: ago(0), today), (lambda: ago(3), lambda: ago(3)),
    (lambda: dmy(ago(40)), lambda: ago(40)), (lambda: ago(1) + "T10:00:00", lambda: ago(1))])
def test_poslato_takes_today_or_an_earlier_day(lab, typed, stored):
    typed, stored = typed(), stored()
    db, u = lab
    oid = send(db, u["pat"])
    db.lab.send_out(oid, u["imu"], day=typed, dest="Institut X")
    assert db.lab.get(oid)["sent_on"] == stored


@pytest.mark.parametrize("typed, message", [
    (lambda: ago(-1), "Datum slanja ne može da bude u budućnosti."),
    (lambda: ago(-400), "Datum slanja ne može da bude u budućnosti."),
    (lambda: "juče", "Datum „juče” nije prepoznat. Upišite ga kao dan.mesec.godina, npr. 31.03.2027."),
])
def test_poslato_refuses_a_later_day_and_what_is_no_day(lab, typed, message):
    typed = typed()
    db, u = lab
    oid = send(db, u["pat"])
    assert refused(db.lab.send_out, oid, u["imu"], day=typed, dest="Institut X") == message
    o = db.lab.get(oid)
    assert (o["status"], o["sent_on"], o["dest"]) == ("ordered", None, None)


def test_poslato_needs_a_destination_the_doctors_or_the_laboratorys(lab):
    db, u = lab
    blank, named = send(db, u["pat"]), send(db, u["pat"], dest="Institut X")
    for dest in ("", "  "):
        assert refused(db.lab.send_out, blank, u["imu"], dest=dest) == "Upišite kome se materijal šalje."
    assert refused(db.lab.send_out, blank, u["imu"], dest="x" * 121) == "Odredište može da ima najviše 120 znakova."
    assert db.lab.get(blank)["status"] == "ordered"
    db.lab.send_out(blank, u["imu"], dest="  Zavod   Y ")
    assert db.lab.get(blank)["dest"] == "Zavod Y"
    db.lab.send_out(named, u["imu"], dest="KCS – Molekularna patologija")     # not where the doctor wrote
    assert db.lab.get(named)["dest"] == "KCS – Molekularna patologija"
    assert db.lab.history(named)[-1]["detail"] == f"KCS – Molekularna patologija, {dmy(today())}"


@pytest.mark.parametrize("who, message", [("his", OTHER_LAB), ("pat", NOT_ALLOWED), ("rez", NOT_ALLOWED)])
def test_poslato_is_written_by_the_laboratory_the_order_went_to(lab, who, message):
    db, u = lab
    oid = send(db, u["pat"])
    assert refused(db.lab.send_out, oid, u[who], dest="Institut X") == message
    assert db.lab.get(oid)["status"] == "ordered"


@pytest.mark.parametrize("who", ["imu", "oba", "admin"])
def test_poslato_by_the_technician_of_that_laboratory_or_the_administrator(lab, who):
    db, u = lab
    oid = send(db, u["pat"])
    db.lab.send_out(oid, u[who], dest="Institut X")
    assert db.lab.get(oid)["taken_by"] == who


def test_poslato_twice_and_on_what_is_no_send_out(lab):
    db, u = lab
    oid = sent(db, u)
    assert conflict(db.lab.send_out, oid, u["oba"], dest="Zavod Y").startswith(
        "Narudžbenica je u međuvremenu promenjena – sada je: poslato ")
    assert (db.lab.get(oid)["dest"], db.lab.get(oid)["taken_by"]) == ("Institut X", "imu")
    plain = S.order(db, u["pat"], H_VIEW, block="A1")
    assert refused(db.lab.send_out, plain, u["his"], dest="Institut X") == NOT_A_SENDOUT
    assert conflict(db.lab.send_out, 9999, u["imu"], dest="Institut X") == "Narudžbenica više ne postoji."


def test_a_send_out_has_no_preuzmi_no_predicted_time_and_no_zavrseno(lab):
    db, u = lab
    oid = send(db, u["pat"])
    assert refused(db.lab.take, oid, u["imu"]) == "Za slanje u spoljnu laboratoriju upišite „Poslato”."
    db.lab.send_out(oid, u["imu"], dest="Institut X")
    assert refused(db.lab.set_eta, oid, u["imu"], day=today(), time="14:30") == \
        "Za slanje u spoljnu laboratoriju se ne upisuje predviđeno vreme."
    assert refused(db.lab.finish, oid, u["imu"]) == "Za slanje u spoljnu laboratoriju upišite „Rezultat stigao”."
    o = db.lab.get(oid)
    assert (o["status"], o["eta_kind"], o["done_at"]) == ("working", None, None)


# ================================================================ „Rezultat stigao”
def test_rezultat_stigao_closes_the_card_with_the_day_the_text_and_who_wrote_it(lab, clock):
    db, u = lab
    oid = sent(db, u)
    rev, before = db.lab.get(oid)["rev"], clock["now"].isoformat()
    db.lab.result_arrived(oid, u["oba"], result="EGFR: nije detektovana mutacija")
    o = db.lab.get(oid)
    assert (o["status"], o["result_on"], o["result"]) == ("done", today(), "EGFR: nije detektovana mutacija")
    assert (o["done_by"], o["done_name"]) == ("oba", "Olga Obe")
    assert before < o["done_at"] <= clock["now"].isoformat()
    assert (o["taken_by"], o["sent_on"], o["rev"]) == ("imu", today(), rev + 1)      # who sent it stays written
    last = db.lab.history(oid)[-1]
    assert (last["action"], last["name"], last["detail"]) == (
        "rezultat stigao", "Olga Obe", f"{dmy(today())}: EGFR: nije detektovana mutacija")


@pytest.mark.parametrize("who", ["imu", "oba", "admin", "pat"])
def test_rezultat_is_written_by_the_laboratory_the_pathologist_of_the_case_or_the_administrator(lab, who):
    db, u = lab
    oid = sent(db, u, S.new_case(db, u["pat"]))
    assert db.lab.records_result(u[who], db.lab.get(oid))
    db.lab.result_arrived(oid, u[who], result="bez mutacije")
    assert db.lab.get(oid)["done_by"] == who


@pytest.mark.parametrize("who", ["his", "pat2", "rez"])
def test_rezultat_is_not_written_by_anyone_else(lab, who):
    db, u = lab
    oid = sent(db, u, S.new_case(db, u["pat"]))
    assert not db.lab.records_result(u[who], db.lab.get(oid))
    assert refused(db.lab.result_arrived, oid, u[who], result="bez mutacije") == WHO_RECORDS
    assert db.lab.get(oid)["status"] == "working"


def test_pathologist_who_owns_the_case_writes_the_result_of_a_colleagues_order(lab):
    db, u = lab
    case = S.new_case(db, u["pat2"], assigned="pat")                       # made by pat2, given to pat
    oid = sent(db, u, case)                                                # ordered by pat, who is named on it
    assert db.lab.get(oid)["pathologist_user"] == "pat"
    assert db.lab.records_result(u["pat2"], db.lab.get(oid))               # pat2 still sees the case
    no_case = sent(db, u)                                                  # an order of no case in the database
    assert not db.lab.records_result(u["pat2"], db.lab.get(no_case))
    assert db.lab.records_result(None, db.lab.get(no_case))                # no accounts: as everywhere, allowed


def test_rezultat_waits_for_poslato(lab):
    db, u = lab
    oid = send(db, u["pat"])
    for who in ("imu", "pat"):
        assert refused(db.lab.result_arrived, oid, u[who], result="bez mutacije") == \
            "Laboratorija još nije upisala da je materijal poslat."
    assert db.lab.get(oid)["status"] == "ordered"


@pytest.mark.parametrize("sent_ago, typed, stored", [(5, "", 0), (5, None, 0), (5, 5, 5), (5, 2, 2), (0, 0, 0)])
def test_rezultat_takes_a_day_from_the_sending_to_today(lab, sent_ago, typed, stored):
    db, u = lab
    oid = sent(db, u, day=ago(sent_ago))
    db.lab.result_arrived(oid, u["imu"], day=ago(typed) if isinstance(typed, int) else typed, result="bez mutacije")
    assert db.lab.get(oid)["result_on"] == ago(stored)


def test_rezultat_refuses_a_day_before_the_sending_and_a_later_day(lab):
    db, u = lab
    oid = sent(db, u, day=ago(5))
    assert refused(db.lab.result_arrived, oid, u["imu"], day=ago(6), result="bez mutacije") == \
        f"Datum rezultata ne može da bude pre dana kada je materijal poslat ({dmy(ago(5))})."
    assert refused(db.lab.result_arrived, oid, u["imu"], day=ago(-1), result="bez mutacije") == \
        "Datum rezultata ne može da bude u budućnosti."
    assert refused(db.lab.result_arrived, oid, u["imu"], day="32.13.2026.", result="bez mutacije").startswith(
        "Datum „32.13.2026.” nije prepoznat.")
    o = db.lab.get(oid)
    assert (o["status"], o["result_on"], o["result"]) == ("working", None, None)


@pytest.mark.parametrize("typed, message", [
    ("", "Upišite rezultat koji je stigao."),
    (" \n  \n", "Upišite rezultat koji je stigao."),
    ("x" * 1001, "Rezultat može da ima najviše 1000 znakova (upisano je 1001). Upišite ga ukratko."),
])
def test_rezultat_needs_a_text_of_at_most_1000_characters(lab, typed, message):
    db, u = lab
    oid = sent(db, u)
    assert refused(db.lab.result_arrived, oid, u["imu"], result=typed) == message
    assert db.lab.get(oid)["status"] == "working"


def test_rezultat_keeps_line_breaks_and_tidies_the_rest(lab):
    db, u = lab
    first, second = sent(db, u), sent(db, u)
    db.lab.result_arrived(first, u["imu"], result="  EGFR:   bez mutacije \r\n\r\n\n\n  Metoda:\tPCR  \n")
    assert db.lab.get(first)["result"] == "EGFR: bez mutacije\n\nMetoda: PCR"
    db.lab.result_arrived(second, u["imu"], result="x" * 1000)
    assert len(db.lab.get(second)["result"]) == 1000


def test_rezultat_from_a_card_that_is_out_of_date(lab):
    db, u = lab
    oid = sent(db, u)
    seen = db.lab.get(oid)
    db.lab.give_back(oid, u["imu"])                                        # sent by mistake …
    db.lab.send_out(oid, u["oba"], dest="Zavod Y")                         # … and sent again, elsewhere
    assert conflict(db.lab.result_arrived, oid, u["pat"], result="bez mutacije", seen=seen).startswith(
        "Narudžbenica je u međuvremenu promenjena – sada je: poslato ")
    assert db.lab.get(oid)["status"] == "working"
    db.lab.result_arrived(oid, u["pat"], result="bez mutacije", seen=db.lab.get(oid))
    assert db.lab.get(oid)["status"] == "done"
    assert conflict(db.lab.result_arrived, oid, u["imu"], result="drugo").startswith(
        "Narudžbenica je u međuvremenu promenjena – sada je: rezultat stigao ")
    assert db.lab.get(oid)["result"] == "bez mutacije"


def test_rezultat_on_what_is_no_send_out_or_is_gone(lab):
    db, u = lab
    plain = S.order(db, u["pat"], H_VIEW, block="A1")
    db.lab.take(plain, u["his"])
    assert refused(db.lab.result_arrived, plain, u["his"], result="x") == NOT_A_SENDOUT
    assert refused(db.lab.correct_result, plain, u["his"], result="x") == NOT_A_SENDOUT
    assert conflict(db.lab.result_arrived, 9999, u["imu"], result="x") == "Narudžbenica više ne postoji."
    assert conflict(db.lab.correct_result, 9999, u["imu"], result="x") == "Narudžbenica više ne postoji."


# ================================================================ a mistyped result is corrected
def test_correction_changes_text_and_day_and_the_log_keeps_the_old_ones(lab):
    db, u = lab
    oid = answered(db, u, S.new_case(db, u["pat"]), day=ago(9), result="detektovana mutacija")
    o = db.lab.get(oid)
    assert db.lab.correct_result(oid, u["pat"], day=ago(2), result="nije detektovana mutacija",
                                 expected_rev=o["rev"]) is True
    new = db.lab.get(oid)
    assert (new["status"], new["result_on"], new["result"], new["rev"]) == (
        "done", ago(2), "nije detektovana mutacija", o["rev"] + 1)
    assert (new["done_by"], new["done_at"]) == (o["done_by"], o["done_at"])       # who first wrote it, and when
    last = db.lab.history(oid)[-1]
    assert (last["action"], last["name"]) == ("rezultat ispravljen", "dr Petar Petrović")
    assert last["detail"] == f"{dmy(today())}: detektovana mutacija → {dmy(ago(2))}: nije detektovana mutacija"


def test_correction_without_a_day_keeps_the_day_and_without_a_change_changes_nothing(lab):
    db, u = lab
    oid = sent(db, u, day=ago(9))
    db.lab.result_arrived(oid, u["imu"], day=ago(4), result="stari tekst")
    assert db.lab.correct_result(oid, u["imu"], result="novi tekst") is True
    assert (db.lab.get(oid)["result_on"], db.lab.get(oid)["result"]) == (ago(4), "novi tekst")
    rev, stamp = db.lab.get(oid)["rev"], db.lab.stamp()
    assert db.lab.correct_result(oid, u["imu"], day=ago(4), result=" novi   tekst ") is False
    assert db.lab.correct_result(oid, u["imu"], result="novi tekst", expected_rev=rev) is False
    assert (db.lab.get(oid)["rev"], db.lab.stamp()) == (rev, stamp)


@pytest.mark.parametrize("fields, message", [
    (lambda: {"result": ""}, lambda: "Upišite rezultat koji je stigao."),
    (lambda: {"result": "x" * 1001},
     lambda: "Rezultat može da ima najviše 1000 znakova (upisano je 1001). Upišite ga ukratko."),
    (lambda: {"result": "novo", "day": ago(-1)}, lambda: "Datum rezultata ne može da bude u budućnosti."),
    (lambda: {"result": "novo", "day": ago(10)},
     lambda: f"Datum rezultata ne može da bude pre dana kada je materijal poslat ({dmy(ago(9))})."),
])
def test_correction_is_checked_as_the_result_itself(lab, fields, message):
    fields, message = fields(), message()
    db, u = lab
    oid = answered(db, u, day=ago(9), result="staro")
    stamp = db.lab.stamp()
    assert refused(db.lab.correct_result, oid, u["imu"], **fields) == message
    assert (db.lab.get(oid)["result"], db.lab.get(oid)["result_on"], db.lab.stamp()) == ("staro", today(), stamp)


@pytest.mark.parametrize("who", ["his", "pat2", "rez"])
def test_correction_is_made_by_those_who_write_the_result(lab, who):
    db, u = lab
    oid = answered(db, u, S.new_case(db, u["pat"]), result="staro")
    assert refused(db.lab.correct_result, oid, u[who], result="novo") == WHO_RECORDS
    assert db.lab.get(oid)["result"] == "staro"


def test_correction_only_of_a_result_that_is_written_and_as_it_was_seen(lab):
    db, u = lab
    waiting = sent(db, u)
    assert conflict(db.lab.correct_result, waiting, u["imu"], result="novo").startswith(
        "Narudžbenica je u međuvremenu promenjena – sada je: poslato ")
    assert db.lab.get(waiting)["result"] is None
    oid = answered(db, u, result="staro")
    seen = db.lab.get(oid)["rev"]
    db.lab.correct_result(oid, u["imu"], result="novo", expected_rev=seen)
    assert conflict(db.lab.correct_result, oid, u["oba"], result="treće", expected_rev=seen).startswith(
        "Narudžbenica je u međuvremenu promenjena – sada je: rezultat stigao ")
    assert conflict(db.lab.correct_result, oid, u["oba"], result="novo", expected_rev=seen)     # even the same text
    assert db.lab.get(oid)["result"] == "novo"


def test_correction_is_remembered_on_the_order(lab, clock):
    db, u = lab
    oid = answered(db, u, S.new_case(db, u["pat"]), day=ago(9), result="detektovana mutacija")
    o = db.lab.get(oid)
    assert (o["corrected_name"], o["corrected_at"], o["result_before"]) == (None, None, None)
    assert L.corrected_text(o) == "" and L.earlier_results(o) == [] and L.earlier_report_lines(o) == []
    db.lab.correct_result(oid, u["oba"], day=ago(2), result="nije detektovana mutacija")
    o = db.lab.get(oid)
    assert o["corrected_name"] == "Olga Obe" and o["done_name"] == "Mara Marković"
    assert o["corrected_at"][:10] == today() and o["done_at"] < o["corrected_at"] <= clock["now"].isoformat()
    assert L.earlier_results(o) == [(today(), "detektovana mutacija")]
    assert L.corrected_text(o) == f"ispravljeno {dmy(today())} (Olga Obe)"
    assert L.corrected_text(o, " · ") == f" · ispravljeno {dmy(today())} (Olga Obe)"
    assert L.state_text(o) == f"rezultat stigao {dmy(ago(2))} (Mara Marković) · ispravljeno {dmy(today())} (Olga Obe)"
    assert L.status_text(o) == "rezultat stigao"
    head = "EGFR – Institut X (kalup A3), rezultat od "
    assert L.sendout_report_line(o) == f"{head}{dmy(ago(2))}: nije detektovana mutacija"
    assert L.earlier_report_lines(o) == [f"{head}{dmy(today())}: detektovana mutacija"]
    # corrected once more, by the pathologist: both earlier texts are kept, the oldest first
    db.lab.correct_result(oid, u["pat"], result="nije detektovana mutacija (ex 18–21)")
    o = db.lab.get(oid)
    assert o["corrected_name"] == "dr Petar Petrović"
    assert L.earlier_results(o) == [(today(), "detektovana mutacija"), (ago(2), "nije detektovana mutacija")]
    assert L.earlier_report_lines(o) == [f"{head}{dmy(today())}: detektovana mutacija",
                                         f"{head}{dmy(ago(2))}: nije detektovana mutacija"]


def test_correction_that_changes_nothing_is_not_remembered(lab):
    db, u = lab
    oid = answered(db, u, result="tekst")
    assert db.lab.correct_result(oid, u["imu"], result=" tekst ") is False
    o = db.lab.get(oid)
    assert (o["corrected_name"], o["corrected_at"], o["result_before"]) == (None, None, None)
    assert L.state_text(o) == f"rezultat stigao {dmy(today())} (Mara Marković)"
    assert refused(db.lab.correct_result, oid, u["imu"], result="") == "Upišite rezultat koji je stigao."
    assert db.lab.get(oid)["corrected_at"] is None                         # a refused correction neither


def test_earlier_lines_leave_out_the_line_that_is_offered_now(lab):
    db, u = lab
    oid = answered(db, u, result="prvi")
    for text in ("drugi", "prvi", "drugi", "prvi"):                        # corrected, and corrected back
        db.lab.correct_result(oid, u["imu"], result=text)
    o = db.lab.get(oid)
    assert [t for _day, t in L.earlier_results(o)] == ["prvi", "drugi", "prvi", "drugi"]
    head = f"EGFR – Institut X (kalup A3), rezultat od {dmy(today())}: "
    assert L.sendout_report_line(o) == head + "prvi" and L.earlier_report_lines(o) == [head + "drugi"]


@pytest.mark.parametrize("stored", [None, "", "nije json", "{}", "[1, 2]", '[["2026-11-25"]]', "null", '"tekst"'])
def test_earlier_results_of_an_order_that_keeps_none(stored):
    assert L.earlier_results({"result_before": stored}) == []
    assert L.earlier_report_lines({"result_before": stored, "result": "x", "result_on": "2026-11-25"}) == []
    assert L.earlier_results({}) == [] and L.corrected_text({}) == "" and L.corrected_text({"corrected_at": ""}) == ""


def test_earlier_results_are_read_as_days_and_texts():
    o = {"result_before": '[["2026-11-25", "tekst"], [null, null], ["2026-11-26", "drugi\\nred"]]'}
    assert L.earlier_results(o) == [("2026-11-25", "tekst"), ("", ""), ("2026-11-26", "drugi\nred")]
    assert L.corrected_text({"corrected_at": "2026-11-26T10:15:00"}) == "ispravljeno 26.11.2026. (?)"


# ================================================================ „Vrati u naručene”, „Nije moguće”
def test_vrati_u_narucene_after_poslato_clears_the_day_and_the_sender(lab):
    db, u = lab
    oid = sent(db, u, day=ago(2), dest="Institut X")
    db.lab.give_back(oid, u["imu"], seen=db.lab.get(oid))
    o = db.lab.get(oid)
    assert (o["status"], o["sent_on"], o["taken_by"], o["taken_name"], o["taken_at"]) == ("ordered", None, None, None,
                                                                                          None)
    assert o["dest"] == "Institut X"                                       # as the laboratory wrote it; asked again
    assert db.lab.history(oid)[-1]["action"] == "vraćeno u naručene"
    assert [c["id"] for c in db.lab.board("imuno")["ordered"]] == [oid]
    db.lab.send_out(oid, u["imu"])                                         # the destination is known by now
    assert (db.lab.get(oid)["sent_on"], db.lab.get(oid)["dest"]) == (today(), "Institut X")


def test_nije_moguce_before_and_after_poslato(lab):
    db, u = lab
    before, after = send(db, u["pat"]), sent(db, u)
    db.lab.impossible(before, u["imu"], "u kalupu više nema tkiva", seen=db.lab.get(before))
    db.lab.impossible(after, u["imu"], "pošiljka je vraćena", seen=db.lab.get(after))
    for oid, reason in ((before, "u kalupu više nema tkiva"), (after, "pošiljka je vraćena")):
        o = db.lab.get(oid)
        assert (o["status"], o["reason"], o["closed_by"]) == ("impossible", reason, "imu")
        assert L.status_text(o) == "nije moguće"
        assert L.state_text(o).startswith(f"nije moguće: {reason} (Mara Marković")
    assert refused(db.lab.impossible, send(db, u["pat"]), u["imu"], "  ") == "Upišite razlog."
    plain = S.order(db, u["pat"], H_VIEW, block="A1")                      # any other card has to be taken first
    assert conflict(db.lab.impossible, plain, u["his"], "nema tkiva")
    assert db.lab.get(plain)["status"] == "ordered"


def test_a_send_out_with_its_result_is_closed_for_the_exceptions(lab):
    db, u = lab
    oid = answered(db, u)
    assert conflict(db.lab.give_back, oid, u["imu"])
    assert conflict(db.lab.impossible, oid, u["imu"], "razlog")
    assert db.lab.get(oid)["status"] == "done"


# ================================================================ texts
def test_texts_of_a_send_out_in_each_state(lab):
    db, u = lab
    oid = send(db, u["pat"], block="A3", material="both", request="EGFR")
    o = db.lab.get(oid)
    assert L.analysis_text(o) == L.analysis_text(o, antibodies=False) == "Spoljna laboratorija: EGFR"
    assert L.status_text(o) == "naručeno" and L.state_text(o).startswith("naručeno ")
    assert L.sendout_text(o) == "šalje se: kalup(i) i pločice"
    db.lab.send_out(oid, u["imu"], day=ago(3), dest="Institut X")
    o = db.lab.get(oid)
    assert L.status_text(o) == "poslato – čeka se rezultat"
    assert L.state_text(o) == f"poslato {dmy(ago(3))} – Institut X (Mara Marković) · čeka se rezultat"
    assert L.sendout_text(o) == "šalje se: kalup(i) i pločice · odredište: Institut X"
    db.lab.result_arrived(oid, u["pat"], day=ago(1), result="bez mutacije")
    o = db.lab.get(oid)
    assert L.status_text(o) == "rezultat stigao"
    assert L.state_text(o) == f"rezultat stigao {dmy(ago(1))} (dr Petar Petrović)"
    plain = db.lab.get(S.order(db, u["pat"], H_VIEW, block="A1"))
    assert L.sendout_text(plain) == "" and L.status_text(plain) == "naručeno"
    db.lab.take(plain["id"], u["his"])
    assert L.status_text(db.lab.get(plain["id"])) == "u radu"              # only a send-out is „poslato”


@pytest.mark.parametrize("material, words", [("blocks", "kalup(i)"), ("slides", "pločice"),
                                             ("both", "kalup(i) i pločice")])
def test_material_in_words(material, words):
    assert L.MATERIAL[material] == words
    assert L.sendout_text({"material": material}) == f"šalje se: {words}"
    assert L.sendout_text({"material": material, "dest": "Zavod Y"}) == f"šalje se: {words} · odredište: Zavod Y"


@pytest.mark.parametrize("order, line", [
    ({"request": "EGFR", "dest": "Institut X", "block": "A3", "material": "blocks", "result": "bez mutacije"},
     "EGFR – Institut X (kalup A3), rezultat od 25.11.2026.: bez mutacije"),
    ({"request": "Konsultacija", "dest": "Institut X", "block": "A1, A2", "material": "slides", "result": "GIST"},
     "Konsultacija – Institut X (pločice kalupa A1, A2), rezultat od 25.11.2026.: GIST"),
    ({"request": "KRAS", "dest": None, "block": "B1", "material": "both", "result": "divlji tip"},
     "KRAS (kalup i pločice B1), rezultat od 25.11.2026.: divlji tip"),
    ({"request": None, "dest": "", "block": None, "material": None, "result": "nalaz"},
     "Spoljna laboratorija (kalup ?), rezultat od 25.11.2026.: nalaz"),
    ({"request": "EGFR", "dest": "Institut X", "block": "A3", "material": "blocks", "result": "prvi red\n\ndrugi red"},
     "EGFR – Institut X (kalup A3), rezultat od 25.11.2026.:\n    prvi red\n\n    drugi red"),
    ({"request": "EGFR", "dest": "Institut X", "block": "A3", "material": "blocks", "result": None},
     "EGFR – Institut X (kalup A3), rezultat od 25.11.2026.:"),
])
def test_line_offered_for_the_report(order, line):
    assert L.sendout_report_line({**order, "result_on": "2026-11-25"}) == line
    assert CS.clean_text(line) == line                                     # the section keeps it as it is offered


def test_paper_order_of_a_send_out(lab):
    db, u = lab
    blank = L.order_html(db.lab.get(send(db, u["pat"], material="both", request="EGFR <ex 19>")))
    assert "<b>Spoljna laboratorija: EGFR &lt;ex 19&gt;</b>" in blank
    assert "<td width='24%' valign='top'>Šalje se:</td><td valign='top'><b>kalup(i) i pločice</b></td>" in blank
    assert "<td width='24%' valign='top'>Odredište:</td><td valign='top'>upisuje laboratorija pri slanju</td>" in blank
    for word in ("Poslao: _", "Datum: _", "Rezultat stigao: _", "Upisao: _"):
        assert word in blank
    assert "Preuzeo:" not in blank and "Završio i predao:" not in blank
    named = L.order_html(db.lab.get(send(db, u["pat"], dest="Institut <X>")))
    assert "<b>Institut &lt;X&gt;</b>" in named and "upisuje laboratorija" not in named
    plain = L.order_html(db.lab.get(S.order(db, u["pat"], H_VIEW, block="A1")))
    assert "Preuzeo: _" in plain and "Šalje se" not in plain and "Odredište" not in plain and "Poslao" not in plain


# ================================================================ the board
def test_board_keeps_the_send_outs_that_wait_after_the_cards_in_work(lab):
    db, u = lab
    first = sent(db, u)                                                    # sent before anything was taken
    plain1 = S.order(db, u["pat"], ("imuno", S.BLOCK_VIEW), block="A1")
    db.lab.take(plain1, u["imu"])
    second = sent(db, u)
    plain2 = S.order(db, u["pat"], ("imuno", S.BLOCK_VIEW), block="A2")
    db.lab.take(plain2, u["imu"])
    waiting = send(db, u["pat"])
    b = db.lab.board("imuno")
    assert [o["id"] for o in b["working"]] == [plain1, plain2, first, second]
    assert [o["id"] for o in b["ordered"]] == [waiting]
    assert b["total"] == {"ordered": 1, "working": 4, "done": 0}
    db.lab.result_arrived(first, u["imu"], day=today(), result="bez mutacije")
    b = db.lab.board("imuno", done_day=today())
    assert [o["id"] for o in b["working"]] == [plain1, plain2, second] and [o["id"] for o in b["done"]] == [first]
    assert db.lab.board("histo", done_day=today()) == {"ordered": [], "working": [], "done": [],
                                                    "total": {"ordered": 0, "working": 0, "done": 0}}


def test_board_shows_the_result_on_the_day_it_was_written_down(lab, clock):
    db, u = lab
    oid = sent(db, u, day=ago(20))
    db.lab.result_arrived(oid, u["imu"], day=ago(3), result="bez mutacije")     # arrived three days ago, typed today
    assert [o["id"] for o in db.lab.board("imuno", done_day=today())["done"]] == [oid]
    assert db.lab.board("imuno", done_day=ago(3))["done"] == []
    assert [o["id"] for o in db.lab.board("imuno", done_number="77/26")["done"]] == [oid]


def test_orders_of_a_case_and_the_doctors_overview_carry_the_send_out(lab):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = answered(db, u, case, result="bez mutacije")
    waiting = sent(db, u, case)
    mine = db.lab.for_case(case["case_id"])
    assert [o["id"] for o in mine] == [waiting, oid]                       # what is open comes first
    assert mine[1]["result"] == "bez mutacije" and mine[0]["sent_on"] == today()
    open_only = db.lab.overview(u["pat"], db._own(u["pat"], "c."), open_only=True)
    assert [o["id"] for o in open_only] == [waiting]                       # waiting for the answer is still open
    assert {o["id"] for o in db.lab.overview(u["pat"], db._own(u["pat"], "c."))} == {waiting, oid}


# ================================================================ the register
def test_register_has_the_columns_of_a_send_out_before_the_antibodies(lab):
    db, u = lab
    S.add_antibodies(db, u["imu"], ("ER", "PR"))
    header, rows = db.lab.registry()
    assert L.SENDOUT_COLUMNS == ("Odredište", "Šalje se", "Tražena analiza", "Poslato", "Rezultat stigao",
                                 "Rezultat")
    at = header.index("Zatvoreno")
    assert header[at + 1:] == [*L.SENDOUT_COLUMNS, "ER", "PR"] and rows == []
    assert header[5:16] == ["Imunohistohemija", "Kalup(i) na uvid (Imunolab)", "Prekalupljivanje (Imunolab)",
                            "Spoljna laboratorija (Imunolab)", "Kalup(i) na uvid (Histolab)",
                            "Prekalupljivanje (Histolab)", "Dodatno sečenje – nastaviti niz",
                            "Dodatno sečenje – n nivoa (dubine na po 50 µm)", "Doneti rezervu nnnn/yy na uvid",
                            "Doneti rezervu nnnn/yy i spremiti kasetice", "Spoljna laboratorija (Histolab)"]


def test_register_row_of_a_send_out_in_each_state(lab):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = send(db, u["pat"], case, block="A3", material="both", request="EGFR")
    plain = S.order(db, u["pat"], H_VIEW, case, block="A1")

    def row(order_id):
        header, rows = db.lab.registry()
        r = rows[[o["id"] for o in db.lab._rows("SELECT * FROM lab_orders ORDER BY ordered_at, id")].index(order_id)]
        return dict(zip(header, r))
    r = row(oid)
    assert (r["Spoljna laboratorija (Imunolab)"], r["Spoljna laboratorija (Histolab)"], r["Imunohistohemija"]) == (
        1, None, None)
    assert [r[c] for c in L.SENDOUT_COLUMNS] == ["", "kalup(i) i pločice", "EGFR", None, None, ""]
    assert (r["Stanje"], r["Laboratorija"], r["Kalup"], r["Preuzeo"], r["Predviđeno"]) == (
        "naručeno", "Imunolab", "A3", "", "")
    db.lab.send_out(oid, u["imu"], day=ago(6), dest="Institut X")
    r = row(oid)
    assert (r["Stanje"], r["Odredište"], r["Poslato"], r["Preuzeo"]) == (
        "poslato – čeka se rezultat", "Institut X", date.fromisoformat(ago(6)), "Mara Marković")
    assert isinstance(r["Preuzeto"], datetime) and r["Završio"] == "" and r["Završeno i predato"] is None
    db.lab.result_arrived(oid, u["pat"], day=ago(1), result="EGFR: bez mutacije\nMetoda: PCR")
    r = row(oid)
    assert (r["Stanje"], r["Rezultat stigao"], r["Rezultat"], r["Završio"]) == (
        "rezultat stigao", date.fromisoformat(ago(1)), "EGFR: bez mutacije\nMetoda: PCR", "dr Petar Petrović")
    assert isinstance(r["Završeno i predato"], datetime) and not isinstance(r["Poslato"], datetime)
    p = row(plain)                                                         # any other order: these columns are empty
    assert [p[c] for c in L.SENDOUT_COLUMNS] == ["", "", "", None, None, ""]
    assert p["Kalup(i) na uvid (Histolab)"] == 1 and p["Stanje"] == "naručeno"


def test_register_in_excel_keeps_the_days_as_dates(lab, tmp_path):
    from openpyxl import load_workbook
    db, u = lab
    oid = sent(db, u, S.new_case(db, u["pat"]), day=ago(6), material="slides")
    db.lab.result_arrived(oid, u["imu"], day=ago(1), result="=bez mutacije")
    header, rows = db.lab.registry()
    path = tmp_path / "evidencija.xlsx"
    L.registry_to_xlsx(path, header, rows)
    ws = load_workbook(path)["Evidencija laboratorije"]
    cells = {h.value: c for h, c in zip(ws[1], ws[2])}
    for name, days in (("Poslato", 6), ("Rezultat stigao", 1)):
        c = cells[name]
        assert c.value.date() == date.fromisoformat(ago(days)) and c.number_format == "DD.MM.YYYY"
    assert cells["Naručeno"].number_format == "DD.MM.YYYY HH:MM"            # a time stays a time
    assert (cells["Šalje se"].value, cells["Odredište"].value, cells["Tražena analiza"].value) == (
        "pločice", "Institut X", "EGFR")
    assert cells["Rezultat"].value == "=bez mutacije" and cells["Rezultat"].data_type == "s"     # text, not a formula
    assert L.cell_text(date(2026, 11, 5)) == "05.11.2026." and L.cell_text(datetime(2026, 11, 5, 9, 7)) == \
        "05.11.2026. 09:07"


# ================================================================ the section of the report (case_sections)
@pytest.mark.parametrize("typed, kept", [
    ("", ""), (None, ""), ("  \n \n", ""),
    ("jedan red", "jedan red"),
    ("  uvučen red  \r\nsledeći\t\r\n", "  uvučen red\nsledeći"),
    ("\n\nprvi\n\n\n\n\ndrugi\n\n", "prvi\n\ndrugi"),
    ("prvi:\n    nastavak   \n", "prvi:\n    nastavak"),
    ("mac\rred", "mac\nred"),
])
def test_section_text_as_it_is_kept(typed, kept):
    assert CS.clean_text(typed) == kept
    assert CS.clean_text(kept) == kept                                     # cleaning twice changes nothing


def test_section_gets_a_result_once(lab):
    line = "EGFR – Institut X (kalup A3), rezultat od 25.11.2026.: bez mutacije"
    other = "KRAS (kalup B1), rezultat od 26.11.2026.:\n    divlji tip\n    metoda PCR"
    assert CS.with_line("", line) == line
    assert CS.with_line(line, line) == line                                # asked for twice: still once
    both = CS.with_line(line, other)
    assert both == f"{line}\n{other}"
    assert CS.with_line(both, other) == both and CS.with_line(both, line) == both
    assert CS.with_line(both + "\n\n", "") == both
    assert CS.with_line("  ručno dopisano  ", line) == f"  ručno dopisano\n{line}"


def test_section_holds_whole_lines_only():
    line = "EGFR – Institut X (kalup A3), rezultat od 25.11.2026.: bez mutacije"
    longer = line + " ex 19"
    many = "KRAS (kalup B1), rezultat od 26.11.2026.:\n    divlji tip\n\n    metoda PCR"
    text = f"Uvod\n{longer}\n{many}\nKraj"
    assert CS.holds(text, longer) and CS.holds(text, many) and CS.holds(text, "Uvod") and CS.holds(text, "Kraj")
    assert not CS.holds(text, line)                                        # only the beginning of another line
    assert not CS.holds(text, "ex 19") and not CS.holds(text, "    divlji tip\n    metoda PCR")
    assert CS.holds(text, "    divlji tip\n\n    metoda PCR") and CS.holds(text + "  \n\n", "Kraj  ")
    assert not CS.holds(text, "") and not CS.holds("", line) and not CS.holds(None, None)
    assert CS.holds(line, line)
    # … so a result that was shortened is added, and one that is there is not
    assert CS.with_line(longer, line) == f"{longer}\n{line}"
    assert CS.with_line(f"{longer}\n{line}", line) == f"{longer}\n{line}"


def test_section_gives_the_place_of_an_earlier_line_to_the_corrected_one():
    old = "EGFR – Institut X (kalup A3), rezultat od 25.11.2026.: detektovana mutacija"
    older = "EGFR – Institut X (kalup A3), rezultat od 24.11.2026.: detektovana"
    new = "EGFR – Institut X (kalup A3), rezultat od 26.11.2026.: nije detektovana mutacija"
    text = f"Molekularne analize:\n{old}\nKRAS: divlji tip"
    assert CS.with_line(text, new, [old]) == f"Molekularne analize:\n{new}\nKRAS: divlji tip"
    assert CS.with_line(text, new, [older, old]) == f"Molekularne analize:\n{new}\nKRAS: divlji tip"
    assert CS.with_line(text, new, [older]) == f"{text}\n{new}"            # none of the earlier lines is there
    assert CS.with_line(text, new, []) == f"{text}\n{new}" == CS.with_line(text, new)
    # the old line stands twice, or the new one is there already: the new one stays once
    assert CS.with_line(f"{old}\n{text}", new, [old]) == f"{new}\nMolekularne analize:\nKRAS: divlji tip"
    assert CS.with_line(f"{text}\n{new}", new, [old]) == f"Molekularne analize:\nKRAS: divlji tip\n{new}"
    assert CS.with_line(f"{older}\n{old}", new, [older, old]) == new
    assert CS.with_line(old, new, [old]) == new and CS.with_line(old, "", [old]) == old
    assert CS.with_line(old, old, [old]) == old                             # corrected back to what it read
    # an earlier text of several lines gives its place, and takes one
    many = "EGFR (kalup A3), rezultat od 25.11.2026.:\n    prvi red\n\n    drugi red"
    assert CS.with_line(f"Uvod\n{many}\nKraj", new, [many]) == f"Uvod\n{new}\nKraj"
    assert CS.with_line(f"Uvod\n{new}\nKraj", many, [new]) == f"Uvod\n{many}\nKraj"
    # a line that only begins like the earlier one is left alone
    assert CS.with_line(old + " (ponovljeno)", new, [old]) == f"{old} (ponovljeno)\n{new}"


def test_section_of_a_case_is_read_from_its_answers():
    assert CS.SENDOUT_KEY == "_sendouts" and CS.SENDOUT_KEY in CS.CASE_KEYS
    assert CS.SENDOUT_TITLE == "Rezultati spoljnih laboratorija"
    assert CS.sendout_text({CS.SENDOUT_KEY: " tekst \n"}) == " tekst"
    for nothing in (None, {}, {CS.SENDOUT_KEY: ""}, {CS.SENDOUT_KEY: None}, {CS.SENDOUT_KEY: ["a"]},
                    {CS.SENDOUT_KEY: {"text": "a"}}, {"_excluded": ["x"]}):
        assert CS.sendout_text(nothing) == "" and CS.lines(nothing) == []
    assert CS.lines({CS.SENDOUT_KEY: "prvi\n    nastavak\n\ndrugi"}) == [
        "", "REZULTATI SPOLJNIH LABORATORIJA", "prvi", "    nastavak", "", "drugi"]
    assert CS.kept({"a": 1, "_excluded": ["a"], CS.SENDOUT_KEY: "tekst"}) == {CS.SENDOUT_KEY: "tekst"}
    assert CS.kept({"a": 1, CS.SENDOUT_KEY: ""}) == {} and CS.kept(None) == {}
    assert CS.export({CS.SENDOUT_KEY: "tekst\n"}) == {"immunohistochemistry": [], "immunophenotype": "",
                                                         "outside_laboratories": "tekst"}
    assert CS.export({}) == {"immunohistochemistry": [], "immunophenotype": "", "outside_laboratories": ""}


def test_section_stands_after_the_protocol_before_the_summary_and_the_signature(protocols, monkeypatch):
    monkeypatch.setitem(calculators.SUMMARIES, "tnm", lambda p, a: "ZBIRNI RED PROTOKOLA")
    meta = {"case_number": "1234/26", "prepared": "Pripremio: dr Rade Rezident",
            "signature": "Elektronski potpisao: dr Petar Petrović", "status": "final"}
    text = "EGFR – Institut X (kalup A3), rezultat od 25.11.2026.:\n    bez mutacije"
    section = "\n\nREZULTATI SPOLJNIH LABORATORIJA\n" + text + "\n"
    checked = {"summary": 0, "plain": 0}
    for p in protocols.values():
        item = next((it for it in p.items() if it.type == "text" and p.is_visible(it, {})), None)
        answers = {item.id: "ODGOVOR PROTOKOLA"} if item is not None else {}
        without = p.render_text(answers, meta)
        with_section = p.render_text({**answers, CS.SENDOUT_KEY: text}, meta)
        assert with_section.count("REZULTATI SPOLJNIH LABORATORIJA") == 1 and section in with_section
        assert with_section.replace(section, "\n", 1) == without, p.id       # nothing else in the report moves
        tail = with_section.split(section, 1)[1]
        signed = "\nPripremio: dr Rade Rezident\nElektronski potpisao: dr Petar Petrović\n"
        assert tail == ("\nZBIRNI RED PROTOKOLA\n" + signed if p.summary else signed), p.id
        checked["summary" if p.summary else "plain"] += 1
        if item is not None:
            assert with_section.index("ODGOVOR PROTOKOLA") < with_section.index(section)
        assert "REZULTATI SPOLJNIH" not in without
        assert p.render_text({**answers, CS.SENDOUT_KEY: "  \n"}, meta) == without
    assert checked["summary"] > 20 and checked["plain"] > 20


def test_section_without_summary_or_signature_ends_the_report(protocols):
    p = protocols["breast_invasive_res"]
    text = p.render_text({CS.SENDOUT_KEY: "KRAS (kalup B1), rezultat od 26.11.2026.: divlji tip"}, {})
    assert text.endswith("\n\nREZULTATI SPOLJNIH LABORATORIJA\nKRAS (kalup B1), rezultat od 26.11.2026.: divlji tip\n")
    assert p.missing_required({CS.SENDOUT_KEY: "x"}) == p.missing_required({})     # no question of the protocol


def test_exports_carry_the_section(protocols):
    p = protocols["breast_invasive_res"]
    answers = {CS.SENDOUT_KEY: "EGFR – Institut X (kalup A3), rezultat od 25.11.2026.: bez mutacije"}
    doc = json.loads(export.to_json(p, answers, {"case_number": "1234/26"}))
    assert doc["outside_laboratories"] == answers[CS.SENDOUT_KEY]
    assert doc["answers"] == answers and "REZULTATI SPOLJNIH LABORATORIJA\nEGFR – Institut X" in doc["report_text"]
    assert all(e["item_id"] != CS.SENDOUT_KEY for e in doc["elements"])
    empty = json.loads(export.to_json(p, {}, {"case_number": "1234/26"}))
    assert empty["outside_laboratories"] == "" and "REZULTATI SPOLJNIH" not in empty["report_text"]
    hl7 = export.to_hl7(p, answers, {"case_number": "1234/26"})
    report = next(s for s in hl7.split("\r") if "|REPORT^" in s)
    assert "REZULTATI SPOLJNIH LABORATORIJA\\.br\\EGFR – Institut X (kalup A3), rezultat od 25.11.2026.:" in report
    assert not re.search(r"\|_sendouts\^", hl7)                            # not an observation of its own


def test_section_is_saved_with_the_case_and_found_by_the_text_search(lab, protocols):
    db, u = lab
    p = protocols["breast_invasive_res"]
    answers = {CS.SENDOUT_KEY: "EGFR – Institut X (kalup A3), rezultat od 25.11.2026.: delecija egzona devetnaest"}
    meta = {"case_number": "1234/26", "patient_id": "0012345", "assigned_to": "pat"}
    cid = db.save(None, meta, p, answers, p.render_text(answers, meta), "draft", user=u["pat"])
    c = db.get(cid)
    assert c["answers"] == answers and "REZULTATI SPOLJNIH LABORATORIJA" in c["report_text"]
    hits = db.conn.execute("SELECT rowid FROM report_fts WHERE report_fts MATCH ?", ("devetnaest",)).fetchall()
    assert [h[0] for h in hits] == [cid]
    assert db.conn.execute("SELECT COUNT(*) FROM case_values WHERE case_id=? AND item_id=?",
                           (cid, CS.SENDOUT_KEY)).fetchone()[0] == 0      # not a variable of the protocol


def test_result_that_has_not_arrived_cannot_be_corrected(lab):
    db, u = lab
    oid = sent(db, u)
    before = db.lab.get(oid)
    for text in ("", "nije detektovana mutacija"):                          # the card changed, whatever was typed
        with pytest.raises(L.LabConflict):
            db.lab.correct_result(oid, u["imu"], result=text)
    assert db.lab.get(oid) == before


def test_section_keeps_the_offered_line_in_its_place_when_it_is_also_called_earlier():
    text = "EGFR: prvi\nKRAS: bez mutacije\nALK: negativno"
    assert CS.with_line(text, "KRAS: bez mutacije", earlier=["KRAS: bez mutacije"]) == text
    assert CS.with_line(text, "KRAS: bez mutacije", earlier=["EGFR: prvi", "KRAS: bez mutacije"]) == (
        "KRAS: bez mutacije\nALK: negativno")
