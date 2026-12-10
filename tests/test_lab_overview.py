"""v0.34 laboratory: what the doctor and the administrator see of the laboratory.

LabOverviewDialog („Laboratorija” in the toolbar: who sees which orders, columns, filter, buttons, selection,
opening a case), LabRegistryDialog (the register for a period and its Excel export) and the laboratory parts of
the reporting window MainWindow: the strip „Dodatna obrada materijala”, the „Laboratorija” button and its counter,
lab_case(), deleting a case and correcting its PH number with open orders, and one order from end to end."""
import sqlite3
from datetime import date, timedelta

import pytest

import lab_support as S  # sets QT_QPA_PLATFORM before the first Qt import

import sinoptik.lab as L  # noqa: E402
import sinoptik.ui.lab_orders as LO  # noqa: E402
from sinoptik.db import organ_name  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

HISTO_VIEW = ("histo", S.BLOCK_VIEW)
IMUNO_VIEW = ("imuno", S.BLOCK_VIEW)
FIXED_NOW = "2026-11-26T10:15:00"


# ---------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("lab") / "base.db", protocols)


@pytest.fixture
def lab(base, protocols, tmp_path):
    return S.fresh(base, tmp_path, protocols)


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def ui(qapp, monkeypatch):
    """Every dialog the code could open answers by itself. said: (kind, text) of every message; reply: the
    answers (question, getText, the choice at sending). sent: the questions at sending that were asked."""
    from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
    said, sent = [], []
    reply = {"question": QMessageBox.Yes, "text": ("", False), "send": "electronic"}

    def box(kind, result=None):
        return lambda *a, **k: said.append((kind, a[2])) or result

    monkeypatch.setattr(QMessageBox, "information", box("information"))
    monkeypatch.setattr(QMessageBox, "warning", box("warning", QMessageBox.Ok))
    monkeypatch.setattr(QMessageBox, "critical", box("critical", QMessageBox.Ok))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: said.append(("question", a[2])) or reply["question"])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (said.append(("getText", a[2])), reply["text"])[1])
    monkeypatch.setattr(QInputDialog, "getMultiLineText", lambda *a, **k: ("", False))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: ("", ""))
    monkeypatch.setattr(LO, "ask_send", lambda *a, **k: sent.append(a) or reply["send"])
    # never a real printer
    monkeypatch.setattr(LO, "printer_ready", lambda name: False)
    monkeypatch.setattr(LO, "installed_printers", lambda: [])
    monkeypatch.setattr(LO, "print_order", lambda *a, **k: None)
    monkeypatch.setattr(LO, "print_html", lambda *a, **k: None)
    return said, reply, sent


@pytest.fixture
def made(qapp):
    """Closes the fake windows, dialogs and boards a test made."""
    items = []
    yield items
    for w in reversed(items):
        t = getattr(w, "_timer", None)
        if t is not None:
            t.stop()
        w.close()
    qapp.processEvents()


@pytest.fixture
def windows(qapp, protocols, tmp_path):
    """window(db, user) -> a real MainWindow that never touches the real settings; all are closed at the end."""
    from PySide6.QtCore import QSettings
    from sinoptik.ui.main_window import MainWindow
    built = []

    def window(db, user):
        w = MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"sinoptik_test_{len(built)}.ini"), QSettings.IniFormat)
        built.append(w)
        return w
    yield window
    for w in built:
        if w.lab_panel is not None:
            w.lab_panel._timer.stop()
        S.close_window(w)
    qapp.processEvents()


def overview(db, user, tmp_path, made, case=None):
    from sinoptik.ui.lab_orders import LabOverviewDialog
    w = S.fake_window(db, user, tmp_path, case)
    made.append(w)
    d = LabOverviewDialog(w)
    made.append(d)
    return d


def ids(d) -> list[int]:
    """The orders in the table of the overview, top to bottom."""
    return [o["id"] for o in d._rows]


def cells(d, row: int) -> list[str]:
    return [d.table.item(row, c).text() for c in range(d.table.columnCount())]


def row_of(d, order_id: int) -> int:
    return ids(d).index(order_id)


def select(d, order_id: int) -> None:
    d.table.selectRow(row_of(d, order_id))


def selected_rows(d) -> list[int]:
    return [i.row() for i in d.table.selectionModel().selectedRows()]


def buttons(d) -> dict:
    return {"open": d.b_open.isEnabled(), "confirm": d.b_confirm.isEnabled(), "reject": d.b_reject.isEnabled(),
            "cancel": d.b_cancel.isEnabled()}


NONE_ENABLED = {"open": False, "confirm": False, "reject": False, "cancel": False}


def _people(db, u):
    """Cases and orders of several people (see test_who_sees_what)."""
    c_pat = S.new_case(db, u["pat"], "10/26", "P10", "pat")
    c_pat2 = S.new_case(db, u["pat2"], "20/26", "P20", "pat2")
    c_rez = S.new_case(db, u["rez"], "30/26", "P30", "pat")              # the resident's case, assigned to pat
    o = {
        "own": S.order(db, u["pat"], HISTO_VIEW, c_pat, block="A1"),
        "colleague": S.order(db, u["pat2"], HISTO_VIEW, c_pat2, block="B1"),
        "proposal": S.order(db, u["rez"], HISTO_VIEW, c_rez, block="C1"),     # names pat (case assigned to him)
        "names_him": S.order(db, u["rez"], HISTO_VIEW, block="D1"),           # no case, names pat
        # the administrator ordered on pat's case without naming a pathologist: pat sees it as his case's order
        "his_case": S.order(db, u["admin"], HISTO_VIEW, {**c_pat, "pathologist": "", "pathologist_user": None},
                            block="E1"),
    }
    return o, {"pat": c_pat, "pat2": c_pat2, "rez": c_rez}


# ---------------------------------------------------------------- R4: the overview
def test_title_by_level(lab, tmp_path, ui, made):
    db, u = lab
    assert overview(db, u["pat"], tmp_path, made).windowTitle() == "Laboratorija – moje narudžbenice"
    assert overview(db, u["rez"], tmp_path, made).windowTitle() == "Laboratorija – moje narudžbenice"
    assert overview(db, u["admin"], tmp_path, made).windowTitle() == "Laboratorija – sve narudžbenice"
    assert ui[0] == []


def test_who_sees_what(lab, tmp_path, ui, made):
    db, u = lab
    o, _cases = _people(db, u)
    seen = {name: set(ids(overview(db, u[name], tmp_path, made))) for name in ("pat", "pat2", "rez", "admin")}
    assert seen["pat"] == {o["own"], o["proposal"], o["names_him"], o["his_case"]}
    assert seen["pat2"] == {o["colleague"]}
    assert seen["rez"] == {o["proposal"], o["names_him"]}
    assert seen["admin"] == set(o.values())
    assert ui[0] == []


def test_open_orders_first_and_open_only_at_the_start(lab, tmp_path, ui, made):
    db, u = lab
    c = S.new_case(db, u["pat"], "40/26", "P40", "pat")
    ordered = S.order(db, u["pat"], HISTO_VIEW, c, block="A1")
    working = S.order(db, u["pat"], HISTO_VIEW, c, block="A2")
    done = S.order(db, u["pat"], HISTO_VIEW, c, block="A3")
    cancelled = S.order(db, u["pat"], HISTO_VIEW, c, block="A4")
    proposal = S.order(db, u["rez"], HISTO_VIEW, c, block="A5")
    db.lab.take(working, u["his"])
    db.lab.take(done, u["his"])
    db.lab.finish(done, u["his"])
    db.lab.cancel(cancelled, u["pat"])
    d = overview(db, u["pat"], tmp_path, made)
    assert d.open_only.isChecked()
    assert ids(d) == [proposal, working, ordered]                    # proposals, in work, ordered
    d.open_only.setChecked(False)                                    # the closed ones come after the open ones
    assert ids(d)[:3] == [proposal, working, ordered] and set(ids(d)[3:]) == {done, cancelled}
    d.open_only.setChecked(True)
    assert ids(d) == [proposal, working, ordered]
    assert ui[0] == []


def test_closed_orders_say_how_they_ended(lab, tmp_path, ui, made, monkeypatch):
    db, u = lab
    monkeypatch.setattr(L, "_now", lambda: FIXED_NOW)
    c = S.new_case(db, u["pat"], "41/26", "P41", "pat")
    done = S.order(db, u["pat"], HISTO_VIEW, c, block="A1")
    impossible = S.order(db, u["pat"], HISTO_VIEW, c, block="A2")
    for oid in (done, impossible):
        db.lab.take(oid, u["his"])
    db.lab.finish(done, u["his"])
    db.lab.impossible(impossible, u["his"], "nema tkiva u kalupu")
    d = overview(db, u["pat"], tmp_path, made)
    assert ids(d) == []
    d.open_only.setChecked(False)
    assert cells(d, row_of(d, done))[5] == "završeno i predato 26.11. 10:15 (Hana Histić)"
    assert cells(d, row_of(d, impossible))[5] == "nije moguće: nema tkiva u kalupu (Hana Histić, 26.11. 10:15)"
    assert ui[0] == []


def test_columns_and_state_of_a_card_in_work(lab, tmp_path, ui, made, monkeypatch):
    db, u = lab
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    monkeypatch.setattr(L, "_now", lambda: FIXED_NOW)
    abs_ = S.add_antibodies(db, u["imu"])
    c = S.new_case(db, u["pat"], "1234/26", "0012345", "pat")
    ihc = S.order(db, u["pat"], S.IHC, c, block="A3", antibodies=[abs_["ER"], abs_["PR"]])
    view = S.order(db, u["pat"], HISTO_VIEW, c, block="B1")
    proposal = S.order(db, u["rez"], HISTO_VIEW, c, block="C1")
    db.lab.take(view, u["his"])
    db.lab.set_eta(view, u["his"], day=tomorrow, time="14:30")
    d = overview(db, u["pat"], tmp_path, made)
    assert [d.table.horizontalHeaderItem(i).text() for i in range(d.table.columnCount())] == \
        ["PH broj", "ID pacijenta", "Laboratorija", "Analiza", "Kalup", "Stanje", "Naručio", "Hitno"]
    assert cells(d, row_of(d, ihc)) == ["1234/26", "0012345", "Imunolab", "Imunohistohemija: 1. ER, 2. PR", "A3",
                                        "naručeno 26.11. 10:15", "dr Petar Petrović", ""]
    state = cells(d, row_of(d, view))[5]
    assert state == "u radu (Hana Histić, od 26.11. 10:15) · predviđeno: sutra u 14:30"
    assert cells(d, row_of(d, view))[2] == "Histolab"
    # a proposal: who proposed it, and that it waits for the pathologist
    p = cells(d, row_of(d, proposal))
    assert p[6] == "dr Rade Rezident" and "čeka potvrdu patologa" in p[5]
    assert ui[0] == []


def test_counter_of_orders_and_proposals(lab, tmp_path, ui, made):
    db, u = lab
    c = S.new_case(db, u["pat"], "50/26", "P50", "pat")
    S.order(db, u["pat"], HISTO_VIEW, c, block="A1")
    d = overview(db, u["pat"], tmp_path, made)
    assert d.count.text() == "Narudžbenica: 1"
    S.order(db, u["rez"], HISTO_VIEW, c, block="A2")
    S.order(db, u["rez"], HISTO_VIEW, c, block="A3")
    d.reload(force=True)
    assert d.count.text() == "Narudžbenica: 3 · čeka potvrdu: 2"
    assert ui[0] == []


def test_reload_reads_only_when_the_register_changed(lab, tmp_path, ui, made):
    db, u = lab
    d = overview(db, u["pat"], tmp_path, made)
    assert ids(d) == []
    oid = S.order(db, u["pat"], HISTO_VIEW, S.new_case(db, u["pat"], "51/26", "P51", "pat"), block="A1")
    d.reload()                                                        # what the 20-second timer calls
    assert ids(d) == [oid]
    # nothing changed in the register: the tick does not read the list again
    calls = []
    real = db.lab.overview
    db.lab.overview = lambda *a, **k: calls.append(1) or real(*a, **k)
    try:
        d.reload()
        assert calls == [] and ids(d) == [oid]
        S.order(db, u["pat"], HISTO_VIEW, S.new_case(db, u["pat"], "52/26", "P52", "pat"), block="A1")
        d.reload()
        assert calls == [1] and len(ids(d)) == 2
    finally:
        db.lab.overview = real
    assert ui[0] == []


# ---------------------------------------------------------------- the filter
def test_filter_by_part_of_ph_number_and_whole_patient_id(lab, tmp_path, ui, made):
    db, u = lab
    a = S.order(db, u["pat"], HISTO_VIEW, S.new_case(db, u["pat"], "1234/26", "0012345", "pat"), block="A1")
    b = S.order(db, u["pat"], HISTO_VIEW, S.new_case(db, u["pat"], "1235/26", "0012399", "pat"), block="B1")
    c = S.order(db, u["pat"], HISTO_VIEW, S.new_case(db, u["pat"], "55/26", "777", "pat"), block="C1")
    d = overview(db, u["pat"], tmp_path, made)
    assert set(ids(d)) == {a, b, c}
    d.filter.setText("123")                                           # a part of a PH number
    assert set(ids(d)) == {a, b} and d.count.text() == "Narudžbenica: 2"
    d.filter.setText("1234/26")
    assert ids(d) == [a]
    d.filter.setText("0012345")                                       # a whole patient ID
    assert ids(d) == [a]
    d.filter.setText("00123")                                         # a part of a patient ID is not a hit
    assert ids(d) == [] and d.count.text() == "Narudžbenica: 0" and d.table.rowCount() == 0
    d.filter.setText("nema-takvog")
    assert ids(d) == [] and buttons(d) == NONE_ENABLED
    d.filter.setText("")
    assert set(ids(d)) == {a, b, c}
    assert ui[0] == []


# ---------------------------------------------------------------- buttons
def test_buttons_by_selected_row_state_and_level(lab, tmp_path, ui, made):
    db, u = lab
    o, _cases = _people(db, u)
    c = S.new_case(db, u["pat"], "60/26", "P60", "pat")
    working = S.order(db, u["pat"], HISTO_VIEW, c, block="W1")
    db.lab.take(working, u["his"])
    d = overview(db, u["pat"], tmp_path, made)
    assert buttons(d) == NONE_ENABLED                                 # nothing selected: nothing to act on
    select(d, o["proposal"])
    assert buttons(d) == {"open": True, "confirm": True, "reject": True, "cancel": True}
    select(d, o["names_him"])                                         # a proposal without a case in the database
    assert buttons(d) == {"open": False, "confirm": True, "reject": True, "cancel": True}
    select(d, o["own"])
    assert buttons(d) == {"open": True, "confirm": False, "reject": False, "cancel": True}
    select(d, working)                                                # the laboratory has taken it
    assert buttons(d) == {"open": True, "confirm": False, "reject": False, "cancel": False}
    select(d, o["his_case"])                                          # ordered by the administrator, not naming pat
    assert buttons(d) == {"open": True, "confirm": False, "reject": False, "cancel": False}
    # the resident: his own proposal he may withdraw, never confirm or reject
    r = overview(db, u["rez"], tmp_path, made)
    assert buttons(r) == NONE_ENABLED
    select(r, o["proposal"])
    assert buttons(r) == {"open": True, "confirm": False, "reject": False, "cancel": True}
    assert ui[0] == []


def test_confirm_acts_on_the_selected_proposal_only_and_makes_it_an_order(lab, tmp_path, ui, made):
    db, u = lab
    said, _reply, sent = ui
    c = S.new_case(db, u["rez"], "70/26", "P70", "pat")
    first = S.order(db, u["rez"], HISTO_VIEW, c, block="A1")
    second = S.order(db, u["rez"], HISTO_VIEW, c, block="A2")
    d = overview(db, u["pat"], tmp_path, made)
    select(d, first)
    d.b_confirm.click()
    assert len(sent) == 1 and sent[0][1] == "histo"                   # asked how it goes, to Histolab
    o = db.lab.get(first)
    assert (o["status"], o["ordered_by"], o["ordered_name"]) == ("ordered", "pat", "dr Petar Petrović")
    assert (o["pathologist_user"], o["pathologist"], o["proposed_by"]) == ("pat", "dr Petar Petrović", "rez")
    assert db.lab.get(second)["status"] == "proposed"                 # the other proposal is untouched
    # the list was read again: the row now says „naručeno”, and it is still the selected one
    assert cells(d, row_of(d, first))[5].startswith("naručeno") and d.count.text() == "Narudžbenica: 2 · čeka potvrdu: 1"
    assert d._selected()["id"] == first and buttons(d)["confirm"] is False
    assert said == []


def test_confirming_a_proposal_that_names_nobody_makes_him_its_pathologist(lab, tmp_path, ui, made):
    # R11: any pathologist may decide about a proposal that names nobody; R3: the card shows the pathologist's
    # name on top – after the confirmation it is the pathologist who confirmed it
    db, u = lab
    c = S.new_case(db, u["pat"], "75/26", "P75", None)                # pat's case, assigned to nobody
    oid = S.order(db, u["rez"], HISTO_VIEW, c, block="A1")
    assert (db.lab.get(oid)["pathologist"], db.lab.get(oid)["pathologist_user"]) == ("", None)
    d = overview(db, u["pat"], tmp_path, made)
    select(d, oid)
    d.b_confirm.click()
    o = db.lab.get(oid)
    assert (o["status"], o["ordered_by"], o["proposed_by"]) == ("ordered", "pat", "rez")
    assert (o["pathologist"], o["pathologist_user"]) == ("dr Petar Petrović", "pat")
    assert ui[0] == []


def test_confirm_answered_with_cancel_sends_nothing(lab, tmp_path, ui, made):
    db, u = lab
    _said, reply, sent = ui
    oid = S.order(db, u["rez"], HISTO_VIEW, S.new_case(db, u["rez"], "71/26", "P71", "pat"), block="A1")
    before = db.lab.stamp()
    d = overview(db, u["pat"], tmp_path, made)
    select(d, oid)
    reply["send"] = None                                              # „Odustani” in the question at sending
    d.b_confirm.click()
    assert len(sent) == 1 and db.lab.get(oid)["status"] == "proposed" and db.lab.stamp() == before


def test_reject_and_cancel_act_on_the_selected_order(lab, tmp_path, ui, made):
    from PySide6.QtWidgets import QMessageBox
    db, u = lab
    said, reply, _sent = ui
    c = S.new_case(db, u["rez"], "72/26", "P72", "pat")
    proposal = S.order(db, u["rez"], HISTO_VIEW, c, block="A1")
    other = S.order(db, u["rez"], HISTO_VIEW, c, block="A2")
    order = S.order(db, u["pat"], HISTO_VIEW, c, block="A3")
    d = overview(db, u["pat"], tmp_path, made)
    select(d, proposal)
    reply["text"] = ("nema dovoljno tkiva", True)
    d.b_reject.click()
    o = db.lab.get(proposal)
    assert (o["status"], o["reason"], o["closed_by"]) == ("rejected", "nema dovoljno tkiva", "pat")
    assert db.lab.get(other)["status"] == "proposed" and db.lab.get(order)["status"] == "ordered"
    assert proposal not in ids(d) and d._selected() is None and buttons(d) == NONE_ENABLED   # read again
    select(d, order)
    reply["question"] = QMessageBox.No
    d.b_cancel.click()                                                # „No”: nothing happens
    assert db.lab.get(order)["status"] == "ordered" and order in ids(d)
    reply["question"] = QMessageBox.Yes
    d.b_cancel.click()
    assert db.lab.get(order)["status"] == "cancelled" and db.lab.get(other)["status"] == "proposed"
    assert order not in ids(d) and buttons(d) == NONE_ENABLED
    asked = [t for k, t in said if k == "question"]
    assert len(asked) == 2 and all("72/26" in t and "kalup A3" in t for t in asked)
    assert [k for k, _t in said] == ["getText", "question", "question"]


def test_resident_withdraws_his_proposal(lab, tmp_path, ui, made):
    db, u = lab
    said, _reply, _sent = ui
    oid = S.order(db, u["rez"], HISTO_VIEW, S.new_case(db, u["rez"], "73/26", "P73", "pat"), block="A1")
    d = overview(db, u["rez"], tmp_path, made)
    select(d, oid)
    d.b_cancel.click()
    assert db.lab.get(oid)["status"] == "cancelled" and ids(d) == []
    assert [k for k, _t in said] == ["question"] and "predlog" in said[0][1]


def test_a_refused_action_is_a_message_and_changes_nothing(lab, tmp_path, ui, made):
    db, u = lab
    said, _reply, _sent = ui
    oid = S.order(db, u["pat"], HISTO_VIEW, S.new_case(db, u["pat"], "74/26", "P74", "pat"), block="A1")
    d = overview(db, u["pat"], tmp_path, made)
    select(d, oid)
    db.lab.take(oid, u["his"])                                        # the laboratory took it a moment ago
    before = (db.lab.get(oid), db.lab.stamp())
    d.b_cancel.click()
    assert (db.lab.get(oid), db.lab.stamp()) == before
    assert said[-1][0] == "warning" and "u radu" in said[-1][1]
    assert d._selected()["id"] == oid and buttons(d)["cancel"] is False   # read again: in work, cannot be cancelled


# ---------------------------------------------------------------- selection
def test_selection_follows_the_order_not_the_row(lab, tmp_path, ui, made):
    db, u = lab
    c = S.new_case(db, u["pat"], "80/26", "P80", "pat")
    a = S.order(db, u["pat"], HISTO_VIEW, c, block="A1")
    b = S.order(db, u["pat"], HISTO_VIEW, c, block="B1")
    d = overview(db, u["pat"], tmp_path, made)
    assert ids(d) == [b, a]
    select(d, a)
    assert selected_rows(d) == [1]
    S.order(db, u["rez"], HISTO_VIEW, c, block="P1")                  # a proposal comes on top: the rows move
    S.order(db, u["pat"], HISTO_VIEW, c, block="C1")
    d.reload(force=True)
    assert ids(d).index(a) == 3
    assert selected_rows(d) == [3] and d._selected()["id"] == a
    assert d.b_cancel.isEnabled() and not d.b_confirm.isEnabled()     # the buttons are for a, not for the proposal


def test_nothing_selected_when_the_order_leaves_by_the_filter(lab, tmp_path, ui, made):
    db, u = lab
    said = ui[0]
    a = S.order(db, u["pat"], HISTO_VIEW, S.new_case(db, u["pat"], "81/26", "P81", "pat"), block="A1")
    b = S.order(db, u["pat"], HISTO_VIEW, S.new_case(db, u["pat"], "82/26", "P82", "pat"), block="B1")
    d = overview(db, u["pat"], tmp_path, made)
    select(d, a)
    d.filter.setText("82/26")
    assert ids(d) == [b] and selected_rows(d) == [] and d._selected() is None and buttons(d) == NONE_ENABLED
    d.b_cancel.click()                                                # must never act on b, which was not chosen
    assert db.lab.get(b)["status"] == "ordered" and said == []
    d.filter.setText("")
    assert set(ids(d)) == {a, b} and d._selected() is None and buttons(d) == NONE_ENABLED


def test_nothing_selected_when_the_order_leaves_by_open_only(lab, tmp_path, ui, made):
    db, u = lab
    c = S.new_case(db, u["pat"], "83/26", "P83", "pat")
    closed = S.order(db, u["pat"], HISTO_VIEW, c, block="A1")
    S.order(db, u["pat"], HISTO_VIEW, c, block="B1")
    db.lab.cancel(closed, u["pat"])
    d = overview(db, u["pat"], tmp_path, made)
    assert closed not in ids(d)
    d.open_only.setChecked(False)
    assert closed in ids(d)
    select(d, closed)
    assert buttons(d) == {"open": True, "confirm": False, "reject": False, "cancel": False}
    d.open_only.setChecked(True)
    assert closed not in ids(d) and d._selected() is None and selected_rows(d) == []
    assert buttons(d) == NONE_ENABLED


def test_nothing_selected_when_the_order_leaves_by_its_state(lab, tmp_path, ui, made):
    db, u = lab
    said = ui[0]
    c = S.new_case(db, u["pat"], "84/26", "P84", "pat")
    a = S.order(db, u["pat"], HISTO_VIEW, c, block="A1")
    b = S.order(db, u["pat"], HISTO_VIEW, c, block="B1")
    d = overview(db, u["pat"], tmp_path, made)
    select(d, a)
    assert d.b_cancel.isEnabled()
    db.lab.take(a, u["his"])
    d.reload()
    assert d._selected()["id"] == a and not d.b_cancel.isEnabled()    # still open: still selected
    db.lab.finish(a, u["his"])
    d.reload()
    assert ids(d) == [b] and d._selected() is None and selected_rows(d) == [] and buttons(d) == NONE_ENABLED
    d.b_cancel.click()
    assert db.lab.get(b)["status"] == "ordered" and said == []


# ---------------------------------------------------------------- open_case()
def test_open_own_case_closes_the_dialog_with_its_id(lab, tmp_path, ui, made):
    from PySide6.QtWidgets import QDialog
    db, u = lab
    c = S.new_case(db, u["pat"], "90/26", "P90", "pat")
    oid = S.order(db, u["pat"], HISTO_VIEW, c, block="A1")
    d = overview(db, u["pat"], tmp_path, made)
    d.open_case()                                                     # nothing selected: nothing happens
    assert d.open_case_id is None and d.result() == 0
    select(d, oid)
    d.b_open.click()
    assert d.open_case_id == c["case_id"] and d.result() == QDialog.Accepted
    assert ui[0] == []


def test_open_a_case_that_was_deleted_meanwhile(lab, tmp_path, ui, made):
    db, u = lab
    said = ui[0]
    c = S.new_case(db, u["pat"], "91/26", "P91", "pat")
    oid = S.order(db, u["pat"], HISTO_VIEW, c, block="A1")
    db.lab.take(oid, u["his"])                                        # in work: the order stays open
    d = overview(db, u["pat"], tmp_path, made)
    select(d, oid)
    db.delete(c["case_id"], u["admin"])                               # on another computer
    d.open_case()
    assert d.open_case_id is None and d.result() == 0
    assert said == [("information", "Ovaj slučaj je obrisan.")]


def test_open_a_colleagues_case(lab, tmp_path, ui, made):
    db, u = lab
    said = ui[0]
    c = S.new_case(db, u["pat2"], "92/26", "P92", "pat2")
    oid = S.order(db, u["pat"], HISTO_VIEW, c, block="A1")            # pat ordered it, the case is pat2's
    d = overview(db, u["pat"], tmp_path, made)
    assert oid in ids(d)
    select(d, oid)
    d.open_case()
    assert d.open_case_id is None and d.result() == 0
    assert len(said) == 1 and said[0][0] == "information" and "drugom korisniku" in said[0][1]


def test_open_an_order_without_a_case(lab, tmp_path, ui, made):
    db, u = lab
    oid = S.order(db, u["pat"], HISTO_VIEW, block="A1")               # case_id None
    d = overview(db, u["pat"], tmp_path, made)
    select(d, oid)
    assert not d.b_open.isEnabled()
    d.open_case()
    assert d.open_case_id is None and d.result() == 0 and ui[0] == []


def test_open_case_while_the_database_is_away(lab, tmp_path, ui, made, monkeypatch):
    db, u = lab
    said = ui[0]
    c = S.new_case(db, u["pat"], "93/26", "P93", "pat")
    oid = S.order(db, u["pat"], HISTO_VIEW, c, block="A1")
    d = overview(db, u["pat"], tmp_path, made)
    select(d, oid)

    def away(*_a, **_k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(db, "get", away)
    d.open_case()
    assert d.open_case_id is None and d.result() == 0
    assert len(said) == 1 and said[0][0] == "information" and "nije dostupna" in said[0][1]


def test_enter_in_the_filter_opens_no_case(lab, tmp_path, ui, made, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    db, u = lab
    c = S.new_case(db, u["pat"], "94/26", "P94", "pat")
    oid = S.order(db, u["pat"], HISTO_VIEW, c, block="A1")
    d = overview(db, u["pat"], tmp_path, made)
    d.show()
    qapp.processEvents()
    select(d, oid)
    d.filter.setFocus()
    QTest.keyClick(d.filter, Qt.Key_Return)
    qapp.processEvents()
    assert d.open_case_id is None and d.isVisible() and d.result() == 0
    assert db.lab.get(oid)["status"] == "ordered" and ui[0] == [] and ui[2] == []


# ---------------------------------------------------------------- R6: the register
def _registry(db, made):
    from sinoptik.ui.lab_orders import LabRegistryDialog
    d = LabRegistryDialog(db)
    made.append(d)
    return d


def _two_periods(db, u, monkeypatch):
    """An order today (10:15) and one 40 days ago: (today, old day, today's id, old id)."""
    today = date.today()
    old = today - timedelta(days=40)
    c = S.new_case(db, u["pat"], "0123/26", "0007", "pat")
    monkeypatch.setattr(L, "_now", lambda: f"{old.isoformat()}T09:05:00")
    before = S.order(db, u["pat"], HISTO_VIEW, c, block="X1")
    monkeypatch.setattr(L, "_now", lambda: f"{today.isoformat()}T10:15:00")
    now = S.order(db, u["pat"], HISTO_VIEW, c, block="A1")
    return today, old, now, before


def test_registry_period_starts_with_this_month(lab, ui, made, monkeypatch):
    from PySide6.QtCore import QDate
    db, u = lab
    today, _old, _now, _before = _two_periods(db, u, monkeypatch)
    d = _registry(db, made)
    assert d.d_from.date() == QDate(today.year, today.month, 1) and d.d_to.date() == QDate(today.year, today.month,
                                                                                            today.day)
    header, rows = db.lab.registry(date(today.year, today.month, 1).isoformat(), today.isoformat())
    assert [d.table.horizontalHeaderItem(i).text() for i in range(d.table.columnCount())] == header
    assert header[:5] == ["ID pacijenta", "PH broj", "Patolog", "Organ", "Kalup"]
    assert d.table.rowCount() == len(rows) == 1
    col = {h: i for i, h in enumerate(header)}
    assert d.table.item(0, col["Kalup"]).text() == "A1"
    assert d.table.item(0, col["ID pacijenta"]).text() == "0007"
    assert d.table.item(0, col["Naručeno"]).text() == f"{today:%d.%m.%Y}. 10:15"
    assert d.count.text().strip() == "Narudžbenica u periodu: 1"
    assert d.b_export.isEnabled() and ui[0] == []


def test_registry_reads_again_when_a_date_changes(lab, ui, made, monkeypatch):
    from PySide6.QtCore import QDate
    db, u = lab
    today, old, _now, _before = _two_periods(db, u, monkeypatch)
    d = _registry(db, made)
    col = {h: i for i, h in enumerate(d.header)}
    assert [d.table.item(r, col["Kalup"]).text() for r in range(d.table.rowCount())] == ["A1"]
    d.d_from.setDate(QDate(old.year, old.month, old.day))
    assert [d.table.item(r, col["Kalup"]).text() for r in range(d.table.rowCount())] == ["X1", "A1"]
    assert d.table.item(0, col["Naručeno"]).text() == f"{old:%d.%m.%Y}. 09:05"
    assert d.count.text().strip() == "Narudžbenica u periodu: 2"
    d.d_to.setDate(QDate(old.year, old.month, old.day))               # today's order is outside the period now
    assert [d.table.item(r, col["Kalup"]).text() for r in range(d.table.rowCount())] == ["X1"]
    d.d_from.setDate(QDate(old.year, old.month, old.day).addDays(1))
    d.d_to.setDate(QDate(today.year, today.month, today.day).addDays(-1))
    assert d.table.rowCount() == 0 and d.count.text().strip() == "Narudžbenica u periodu: 0"
    assert not d.b_export.isEnabled()


def test_registry_without_orders_cannot_be_exported(lab, ui, made):
    db, _u = lab
    d = _registry(db, made)
    assert d.table.rowCount() == 0 and not d.b_export.isEnabled()
    assert d.count.text().strip() == "Narudžbenica u periodu: 0"


def test_registry_export_writes_the_excel_file(lab, ui, made, monkeypatch, tmp_path):
    from openpyxl import load_workbook
    db, u = lab
    said = ui[0]
    today, old, _now, _before = _two_periods(db, u, monkeypatch)
    d = _registry(db, made)
    target = tmp_path / "evidencija"
    d.export(str(target))                                             # .xlsx is added
    written = tmp_path / "evidencija.xlsx"
    assert written.exists() and not target.exists()
    wb = load_workbook(written)
    ws = wb.active
    values = [list(r) for r in ws.iter_rows(values_only=True)]
    wb.close()
    assert values[0] == d.header and len(values) == 2
    col = {h: i for i, h in enumerate(d.header)}
    assert values[1][col["Kalup"]] == "A1" and values[1][col["ID pacijenta"]] == "0007"
    assert values[1][col["Kalup(i) na uvid (Histolab)"]] == 1 and values[1][col["Kalup(i) na uvid (Imunolab)"]] is None
    assert values[1][col["Naručeno"]].strftime("%Y-%m-%d %H:%M") == f"{today.isoformat()} 10:15"
    assert len(said) == 1 and said[0][0] == "information"
    assert str(written) in said[0][1] and "Redova: 1" in said[0][1]
    # a name that already ends with .xlsx is kept as it is
    d.export(str(tmp_path / "druga.xlsx"))
    assert (tmp_path / "druga.xlsx").exists() and not (tmp_path / "druga.xlsx.xlsx").exists()
    # Windows file names ignore letter case: „.XLSX” is the extension already, no second one is added
    d.export(str(tmp_path / "TRECA.XLSX"))
    assert sorted(f.name for f in tmp_path.glob("TRECA*")) == ["TRECA.XLSX"]
    assert [k for k, _t in said] == ["information"] * 3


def test_registry_export_that_fails_says_to_close_the_file(lab, ui, made, monkeypatch, tmp_path):
    db, u = lab
    said = ui[0]
    _two_periods(db, u, monkeypatch)
    d = _registry(db, made)

    def refused(*_a, **_k):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(L, "registry_to_xlsx", refused)
    d.export(str(tmp_path / "otvoren.xlsx"))
    assert len(said) == 1 and said[0][0] == "warning"
    assert "zatvorite" in said[0][1] and "Excel" in said[0][1]
    assert not (tmp_path / "otvoren.xlsx").exists()


def test_registry_export_without_a_chosen_file_does_nothing(lab, ui, made, monkeypatch, tmp_path):
    db, u = lab
    _two_periods(db, u, monkeypatch)
    d = _registry(db, made)
    d.export()                                                        # the save dialog was cancelled (fixture)
    assert ui[0] == [] and list(tmp_path.glob("*.xlsx")) == []


# ---------------------------------------------------------------- R8: the window
def _menu_texts(w) -> list[str]:
    m = w.lab_btn.menu()
    return [a.text() for a in m.actions()] if m is not None else []


def _strip_above_the_form(w) -> bool:
    """The strip comes before the part of the window that holds the form (with „Makroskopski opis”)."""
    lay = w.centralWidget().layout()
    panel = lay.indexOf(w.lab_panel)
    form = next(i for i in range(lay.count())
                if lay.itemAt(i).widget() is not None and lay.itemAt(i).widget().isAncestorOf(w.form))
    return 0 <= panel < form


def _recorders(monkeypatch):
    opened = []

    def recorder(name):
        class Rec:
            def __init__(self, *a, **k):
                opened.append(name)

            def exec(self):
                return 0
        return Rec
    monkeypatch.setattr(LO, "LabRegistryDialog", recorder("registry"))
    monkeypatch.setattr(LO, "LabPrintersDialog", recorder("printers"))
    return opened


def test_window_of_the_administrator(lab, windows, ui, monkeypatch):
    db, u = lab
    opened = _recorders(monkeypatch)
    w = windows(db, u["admin"])
    assert w.lab_panel is not None and _strip_above_the_form(w)
    assert w.f_view.findText("Makroskopski opis") >= 0 and w.centralWidget().isAncestorOf(w.form)
    assert w.lab_panel.toggle.text() == "Dodatna obrada materijala"
    assert w.a_lab.isVisible() and w.lab_btn.text().startswith("Laboratorija")
    assert _menu_texts(w) == ["Narudžbenice…", "Tabla laboratorije…", "Evidencija laboratorije (Excel)…",
                              "Biopsije iz Centra za imidžing…",          # the imaging centre's biopsies
                              "RFZO usluge…",                             # RFZO 4a: the code sheet
                              "Verifikacija lotova…",                     # L2: confirms new antibody lots
                              "Neusaglašenosti…",                         # L5: the laboratory's process errors
                              "Arhiva kalupa i pločica…"]                 # where blocks and slides are kept
    w.show_lab_registry()
    w.show_lab_printers()
    assert opened == ["registry", "printers"]
    assert ui[0] == []


def test_window_of_a_pathologist_and_a_resident(lab, windows, ui, monkeypatch):
    db, u = lab
    opened = _recorders(monkeypatch)
    for name, button in (("pat", "Pošalji"), ("rez", "Predloži patologu")):
        w = windows(db, u[name])
        assert w.lab_panel is not None and _strip_above_the_form(w), name
        assert w.a_lab.isVisible() and w.lab_btn.text() == "Laboratorija", name
        assert w.lab_btn.menu() is None, name                         # a plain button: it opens the overview
        idx = next(i for i in range(w.lab_panel.service.count()) if w.lab_panel.service.itemData(i))
        w.lab_panel.service.setCurrentIndex(idx)
        assert w.lab_panel.send_btn.text() == button, name
        w.show_lab_registry()
        w.show_lab_printers()
        assert opened == [], name
        S.close_window(w)
    assert ui[0] == []


def test_plain_button_opens_the_overview(lab, windows, ui, monkeypatch):
    from sinoptik.ui.lab_orders import LabOverviewDialog
    db, u = lab
    shown = []
    monkeypatch.setattr(LabOverviewDialog, "exec", lambda self: shown.append(self.windowTitle()) or 0)
    w = windows(db, u["pat"])
    w.lab_btn.click()
    assert shown == ["Laboratorija – moje narudžbenice"]


# ---------------------------------------------------------------- R19: the counter on the button
def test_counter_of_waiting_proposals_on_the_button(lab, windows, ui):
    db, u = lab
    c = S.new_case(db, u["rez"], "200/26", "P200", "pat")
    oid = S.order(db, u["rez"], HISTO_VIEW, c, block="A1")
    w = windows(db, u["pat"])
    w2 = windows(db, u["pat2"])
    assert w.lab_btn.text() == "Laboratorija (1)"
    assert w2.lab_btn.text() == "Laboratorija"
    db.lab.confirm(oid, u["pat"], u["pat"].display, "pat")
    w.lab_panel.reload()                                              # the strip's tick: orders_changed → the count
    assert w.lab_btn.text() == "Laboratorija"
    w._update_lab_count()
    assert w.lab_btn.text() == "Laboratorija"
    assert ui[0] == []


# ---------------------------------------------------------------- R19: lab_case()
def _pick_protocol(w, protocol_id):
    from PySide6.QtCore import Qt
    i = w.f_protocol.findData(protocol_id, Qt.UserRole)
    w.f_protocol.setCurrentIndex(i)
    w._protocol_changed(i)


def test_lab_case_without_a_ph_number(lab, windows, ui):
    db, u = lab
    said = ui[0]
    w = windows(db, u["pat"])
    assert w.lab_case() is None
    assert len(said) == 1 and said[0][0] == "warning" and "PH broj" in said[0][1]
    assert w.case_id is None and db.quick_search("", user=u["pat"]) == []


def test_lab_case_saves_a_new_case_first(lab, windows, ui, protocols):
    db, u = lab
    w = windows(db, u["pat"])
    w.f_case.setText("210/26")
    w.f_pid.setText("0042")
    _pick_protocol(w, "stomach")
    info = w.lab_case()
    assert info is not None and w.case_id is not None and info["case_id"] == w.case_id
    row = db.get(w.case_id)
    assert row is not None and row["case_number"] == "210/26" and row["patient_id"] == "0042"
    assert info == {"case_id": w.case_id, "case_number": "210/26", "patient_id": "0042",
                    "organ": organ_name(protocols["stomach"]), "pathologist": "dr Petar Petrović",
                    "pathologist_user": "pat"}
    assert [k for k, _t in ui[0]] == []


def test_lab_case_saves_a_changed_case_first(lab, windows, ui):
    db, u = lab
    c = S.new_case(db, u["pat"], "213/26", "0001", "pat")
    w = windows(db, u["pat"])
    w.open_case(c["case_id"])
    w.f_pid.setText("0002")
    assert w.dirty
    info = w.lab_case()
    assert info is not None and info["case_id"] == c["case_id"] and info["patient_id"] == "0002"
    assert db.get(c["case_id"])["patient_id"] == "0002" and not w.dirty
    assert ui[0] == []


def test_lab_case_of_a_residents_case_names_the_assigned_pathologist(lab, windows, ui, protocols):
    db, u = lab
    w = windows(db, u["rez"])
    w.f_case.setText("211/26")
    w.f_assign.setCurrentIndex(w.f_assign.findData("pat"))
    w._assign_picked()
    info = w.lab_case()
    assert info is not None and db.get(info["case_id"])["assigned_to"] == "pat"
    assert (info["pathologist"], info["pathologist_user"]) == ("dr Petar Petrović", "pat")
    assert ui[0] == []


def test_lab_case_of_an_unassigned_case_names_the_pathologist_who_orders(lab, windows, ui):
    db, u = lab
    w = windows(db, u["pat"])
    w.f_case.setText("212/26")
    w.f_assign.setCurrentIndex(0)                                     # „— nije dodeljen —”
    w._assign_picked()
    info = w.lab_case()
    assert info is not None and db.get(info["case_id"])["assigned_to"] is None
    assert (info["pathologist"], info["pathologist_user"]) == ("dr Petar Petrović", "pat")
    assert ui[0] == []


def test_lab_case_names_the_assigned_pathologist_by_his_name(lab, windows, ui, protocols):
    # the case is assigned to pat but its text field „Patolog” is empty (saved that way): the order names pat
    # with his name as the accounts know it, not with the bare account name
    db, u = lab
    cid = db.save(None, {"case_number": "214/26", "patient_id": "0214", "assigned_to": "pat", "pathologist": ""},
                  protocols["breast_invasive_res"], {}, "tekst", "draft", user=u["rez"])
    w = windows(db, u["rez"])
    w.open_case(cid)
    info = w.lab_case()
    assert info is not None and info["case_id"] == cid
    assert (info["pathologist"], info["pathologist_user"]) == ("dr Petar Petrović", "pat")
    assert ui[0] == []


# ---------------------------------------------------------------- R13 / R14 through the window
def test_deleting_a_case_cancels_what_the_laboratory_has_not_taken(lab, windows, ui):
    db, u = lab
    said = ui[0]
    c = S.new_case(db, u["pat"], "220/26", "P220", "pat")
    waiting = S.order(db, u["pat"], HISTO_VIEW, c, block="A1")
    working = S.order(db, u["pat"], HISTO_VIEW, c, block="A2")
    proposal = S.order(db, u["rez"], HISTO_VIEW, c, block="A3")
    db.lab.take(working, u["his"])
    w = windows(db, u["pat"])
    w.open_case(c["case_id"])
    w.delete_case()
    question = [t for k, t in said if k == "question"]
    assert len(question) == 1 and "220/26" in question[0] and "otvorenih narudžbenica za laboratoriju: 3" in question[0]
    assert db.get(c["case_id"]) is None and w.case_id is None
    for oid in (waiting, proposal):
        o = db.lab.get(oid)
        assert (o["status"], o["reason"]) == ("cancelled", "slučaj je obrisan")
    assert db.lab.get(working)["status"] == "working"
    assert [o["id"] for o in db.lab.board("histo")["working"]] == [working]
    assert w.lab_panel.orders == []                                   # the window shows a new case now


def test_deleting_a_case_answered_no_changes_nothing(lab, windows, ui):
    from PySide6.QtWidgets import QMessageBox
    db, u = lab
    _said, reply, _sent = ui
    c = S.new_case(db, u["pat"], "221/26", "P221", "pat")
    oid = S.order(db, u["pat"], HISTO_VIEW, c, block="A1")
    w = windows(db, u["pat"])
    w.open_case(c["case_id"])
    before = db.lab.stamp()
    reply["question"] = QMessageBox.No
    w.delete_case()
    assert db.get(c["case_id"]) is not None and db.lab.get(oid)["status"] == "ordered" and db.lab.stamp() == before


def test_corrected_ph_number_moves_the_orders(lab, windows, ui):
    db, u = lab
    c = S.new_case(db, u["pat"], "230/26", "P230", "pat")
    a = S.order(db, u["pat"], HISTO_VIEW, c, block="A1")
    b = S.order(db, u["pat"], HISTO_VIEW, c, block="A2")
    done = S.order(db, u["pat"], HISTO_VIEW, c, block="A3")         # R14: a closed order follows too
    db.lab.take(done, u["his"])
    db.lab.finish(done, u["his"])
    w = windows(db, u["pat"])
    w.open_case(c["case_id"])
    assert {o["id"] for o in w.lab_panel.orders} == {a, b, done}
    w.f_case.setText("231/26")
    w.f_pid.setText("P231")
    assert w.save("draft")
    assert db.lab.get(done)["status"] == "done"
    for oid in (a, b, done):
        o = db.lab.get(oid)
        assert (o["case_number"], o["patient_id"]) == ("231/26", "P231")
    assert {o["id"] for o in w.lab_panel.orders} == {a, b, done}
    assert {o["case_number"] for o in w.lab_panel.orders} == {"231/26"}
    assert ui[0] == []


def test_opening_another_case_shows_its_orders_and_clears_the_strip(lab, windows, ui):
    db, u = lab
    c1 = S.new_case(db, u["pat"], "240/26", "P240", "pat")
    c2 = S.new_case(db, u["pat"], "241/26", "P241", "pat")
    a = S.order(db, u["pat"], HISTO_VIEW, c1, block="A1")
    b = S.order(db, u["pat"], HISTO_VIEW, c2, block="B1")
    w = windows(db, u["pat"])
    w.open_case(c1["case_id"])
    p = w.lab_panel
    assert [o["id"] for o in p.orders] == [a]
    p.service.setCurrentIndex(next(i for i in range(p.service.count())
                                   if p.service.itemText(i) == "Histolab · Kalup(i) na uvid"))
    p.block.setText("Z9")
    w.open_case(c2["case_id"])
    assert [o["id"] for o in p.orders] == [b]
    assert p.block.text() == "" and p.service.currentData() is None
    assert "1 naručeno" in p.summary.text()


# ---------------------------------------------------------------- end to end
def test_from_the_strip_to_the_board_and_back(lab, windows, ui, monkeypatch, protocols, made):
    from sinoptik.ui.lab_orders import LabOverviewDialog
    from sinoptik.ui.lab_window import LabWindow
    db, u = lab
    said, _reply, sent = ui
    w = windows(db, u["pat"])
    w.new_case(ask=False)
    w.f_case.setText("300/26")
    w.f_pid.setText("0007")
    _pick_protocol(w, "breast_invasive_res")
    p = w.lab_panel
    p.service.setCurrentIndex(next(i for i in range(p.service.count())
                                   if p.service.itemText(i) == "Histolab · Kalup(i) na uvid"))
    p.block.setText("B2")
    p.send_btn.click()
    assert said == [] and len(sent) == 1 and sent[0][1] == "histo"
    cid = w.case_id
    assert cid is not None and db.get(cid)["case_number"] == "300/26"
    orders = db.lab.for_case(cid)
    assert len(orders) == 1
    o = orders[0]
    assert (o["status"], o["lab"], o["service"], o["block"]) == ("ordered", "histo", S.BLOCK_VIEW, "B2")
    assert (o["case_number"], o["patient_id"], o["organ"], o["pathologist"], o["pathologist_user"]) == \
        ("300/26", "0007", organ_name(protocols["breast_invasive_res"]), "dr Petar Petrović", "pat")
    assert [x["id"] for x in p.orders] == [o["id"]] and p.block.text() == ""
    # the Histolab technician sees the yellow card, the Imunolab technician does not
    his = LabWindow(db, u["his"])
    made.append(his)
    his.reload(force=True)
    cards = [c for c in his.columns["ordered"].cards if c.order["id"] == o["id"]]
    assert len(cards) == 1 and cards[0].property("state") == "ordered"
    imu = LabWindow(db, u["imu"])
    made.append(imu)
    imu.reload(force=True)
    assert all(c.order["id"] != o["id"] for col in imu.columns.values() for c in col.cards)
    # the overview opens the chosen case in the window
    w.new_case(ask=False)
    assert w.case_id is None

    def choose(self):
        select(self, o["id"])
        self.open_case()
        return self.result()
    monkeypatch.setattr(LabOverviewDialog, "exec", choose)
    w.show_lab_orders()
    assert w.case_id == cid and w.f_case.text() == "300/26" and [x["id"] for x in p.orders] == [o["id"]]
    assert said == []
