"""v0.34: the doctor's side of the laboratory orders (sinoptik/ui/lab_orders.py).

Covers the antibody menus numbered 1 … 100 (AntibodyGrid), the strip „Dodatna obrada materijala” (LabOrderPanel)
on a light stand-in for the reporting window (lab_support.fake_window): the menu of analyses, the fields of each
kind, sending as a pathologist and proposing as a resident, the checks before sending, the rows of the open case
with their buttons, changing a proposal, the refresh of the lists; LabDesk (confirm, run); the question at
sending (ask_send); the printers (printer_name, printer_ready, print_html, print_order, LabPrintersDialog) and
order_summary(). No real printer is ever reached: printing goes to a PDF file (lab_support.pdf_printer) or the
printing functions are patched."""
import re
import sqlite3

import pytest

import lab_support as S
from sinoptik import lab as L
from sinoptik.db import CaseDB
from sinoptik.engine import load_all

from PySide6.QtCore import QSettings, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QInputDialog, QLabel, QMessageBox, QPushButton  # noqa: E402

import sinoptik.ui.lab_orders as LO  # noqa: E402
from sinoptik.ui.lab_orders import (AntibodyGrid, LabDesk, LabOrderPanel, LabPrintersDialog,  # noqa: E402
                                    order_summary, printer_name, printer_ready)
from sinoptik.ui.lab_window import DB_AWAY  # noqa: E402

NOW = "2026-11-26T10:15:00"
REAL_ASK_SEND = LO.ask_send             # the fixture `said` replaces it; the tests of ask_send itself use this
REAL_PRINT_HTML = LO.print_html
REAL_PRINT_ORDER = LO.print_order
NO_SUCH_PRINTER = "Sinoptik-test-nepostojeci-stampac-7f3a9c41e0"


# ---------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("lab") / "base.db", protocols)


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def lab(base, protocols, tmp_path, monkeypatch):
    monkeypatch.setattr(L, "_now", lambda: NOW)
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    db.conn.close()


class Said:
    """What the message boxes, the input dialog, the question at sending and the printing were asked."""

    def __init__(self):
        self.warnings, self.infos, self.questions, self.critical, self.inputs = [], [], [], [], []
        self.question_reply = QMessageBox.Yes
        self.input_reply = ("", False)
        self.sends = []                 # (lab, printer name, what) of every ask_send
        self.send_reply = "electronic"
        self.printed = []               # (order id, printer name) of every print_order
        self.print_error = None
        self.fallbacks = []             # the problem of every failed print (print_fallback)
        self.fallback_reply = None      # what print_fallback answers: "printed", "pdf" or None

    def messages(self):
        return self.warnings + self.infos + self.questions + self.critical


@pytest.fixture
def said(monkeypatch, qapp):
    """Every dialog the code under test could open answers by itself (nothing can block)."""
    s = Said()
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: s.warnings.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: s.infos.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: s.critical.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: s.questions.append(a[2]) or s.question_reply)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: s.inputs.append(a[2]) or s.input_reply)
    monkeypatch.setattr(QInputDialog, "getMultiLineText", lambda *a, **k: s.inputs.append(a[2]) or s.input_reply)

    def ask(parent, lab_, name, settings=None, what=""):
        s.sends.append((lab_, name, what))
        return s.send_reply

    def print_order(order, name="", printer=None):
        s.printed.append((order["id"], name))
        if s.print_error:
            raise s.print_error
    def fallback(parent, html, problem, title=""):
        s.fallbacks.append(problem)
        return s.fallback_reply
    monkeypatch.setattr(LO, "ask_send", ask)
    monkeypatch.setattr(LO, "print_order", print_order)
    monkeypatch.setattr(LO, "print_fallback", fallback)
    return s


@pytest.fixture
def strips(qapp, tmp_path, said):
    """strip(db, user, case) -> a LabOrderPanel on a fake reporting window; all are closed at the end."""
    made = []

    def make(db, user, case=None):
        w = S.fake_window(db, user, tmp_path, case)
        p = LabOrderPanel(w)
        w.setCentralWidget(p)
        if case is not None:
            p.set_case(case["case_id"])
        made.append((w, p))
        return p
    yield make
    for w, p in made:
        p._timer.stop()
        w.close()
        w.deleteLater()


@pytest.fixture
def grids(qapp):
    made = []

    def make(items=None):
        g = AntibodyGrid()
        if items is not None:
            g.set_antibodies(items)
        made.append(g)
        return g
    yield make
    for g in made:
        g.close()
        g.deleteLater()


# ---------------------------------------------------------------- helpers
ITEMS = [{"id": 1, "name": "ER", "available": 1}, {"id": 2, "name": "PR", "available": 1},
         {"id": 3, "name": "Ki-67", "available": 1}, {"id": 4, "name": "CD56", "available": 1},
         {"id": 5, "name": "CD57", "available": 1}, {"id": 6, "name": "HER2", "available": 0}]


def _combos(grid):
    return [c for _n, c in grid.rows]


def _numbers(grid):
    return [n.text() for n, _c in grid.rows]


def _choose(panel, service):
    """Picks the analysis (laboratory, name) in the strip's menu."""
    lab_, name = service
    i = next(i for i in range(panel.service.count())
             if (panel.service.itemData(i) or {}).get("lab") == lab_ and panel.service.itemData(i)["name"] == name)
    panel.service.setCurrentIndex(i)


def _rows(panel):
    """The row widgets of the orders of the open case (the right part of the strip), in the order shown."""
    out = []
    for i in range(panel.track_lay.count()):
        w = panel.track_lay.itemAt(i).widget()
        if w is not None and not isinstance(w, QLabel):
            out.append(w)
    return out


def _buttons(row):
    return [b.text() for b in row.findChildren(QPushButton)]


def _click(row, text):
    next(b for b in row.findChildren(QPushButton) if b.text() == text).click()


def _row_text(row):
    return " ".join(lbl.text() for lbl in row.findChildren(QLabel))


def _row_of(panel, order_id):
    rows = _rows(panel)
    assert len(rows) == len(panel.orders)
    return next(r for r, o in zip(rows, panel.orders) if o["id"] == order_id)


def _ids(db, case):
    return [o["id"] for o in db.lab.for_case(case["case_id"])]


def _rez2(db):
    return db.users.create("rez2", "Rina Druga", "resident", S.PASSWORD, title="dr", must_change=False)


# ================================================================ AntibodyGrid (R8, R18)
def test_grid_starts_with_one_menu_numbered_1(grids):
    g = grids(ITEMS)
    assert _numbers(g) == ["1"]
    assert _combos(g)[0].currentText() == "" and g.picked() == []
    assert g.plus.isEnabled() and not g.minus.isEnabled()


def test_grid_plus_adds_numbered_menus_and_minus_removes_the_last(grids):
    g = grids(ITEMS)
    g.plus.click()
    g.plus.click()
    assert _numbers(g) == ["1", "2", "3"]
    g.set_picked([1, 2, 3])
    g.minus.click()
    assert _numbers(g) == ["1", "2"] and g.picked() == [1, 2]       # the last one went
    g.minus.click()
    assert _numbers(g) == ["1"] and not g.minus.isEnabled()
    g.remove_last()                                                    # the first one never goes
    assert _numbers(g) == ["1"]


def test_grid_stops_at_100_menus(grids):
    g = grids(ITEMS)
    for _ in range(L.MAX_ANTIBODIES - 1):
        g.plus.click()
    assert len(g.rows) == L.MAX_ANTIBODIES == 100 and _numbers(g)[-1] == "100"
    assert not g.plus.isEnabled()
    assert g.add() is None and len(g.rows) == 100
    g.minus.click()
    assert len(g.rows) == 99 and g.plus.isEnabled()


def test_grid_picked_follows_the_numbers_and_leaves_out_empty_menus(grids):
    g = grids(ITEMS)
    g.add()
    g.add()
    c1, _c2, c3 = _combos(g)
    c1.setCurrentIndex(g._index(2))       # 1. PR
    c3.setCurrentIndex(g._index(1))       # 3. ER, 2. stays empty
    assert g.picked() == [2, 1]


def test_grid_refuses_the_same_antibody_twice(grids):
    g = grids(ITEMS)
    g.set_picked([1, 2, 1])
    with pytest.raises(L.LabError, match="dva puta"):
        g.picked()


def test_grid_unavailable_antibody_is_greyed_noted_and_cannot_be_chosen(grids):
    g = grids(ITEMS)
    row = next(r for r in range(g.model.rowCount()) if g.model.item(r).data(Qt.UserRole) == 6)
    item = g.model.item(row)
    assert item.text() == "HER2 (nije dostupno)"
    assert not (item.flags() & Qt.ItemIsEnabled) and not (item.flags() & Qt.ItemIsSelectable)
    assert item.foreground().color().name() != g.model.item(0).foreground().color().name()     # greyed
    g.set_picked([6])                     # it got into a menu anyway (e.g. it ran out after it was chosen)
    with pytest.raises(L.LabError, match="trenutno nije dostupno"):
        g.picked()
    g.reset()
    _combos(g)[0].setEditText("her2")     # typed
    with pytest.raises(L.LabError, match="trenutno nije dostupno"):
        g.picked()


def test_grid_typed_whole_name_counts_without_regard_to_case(grids):
    g = grids(ITEMS)
    c = _combos(g)[0]
    c.setEditText("ki-67")
    assert g.picked() == [3]
    c.lineEdit().editingFinished.emit()   # leaving the field
    assert c.currentText() == "Ki-67"
    c2 = g.add(focus=False)
    c2.setEditText("  cd56 ")              # stray spaces around a whole name (names are trimmed, R15)
    assert g.picked() == [3, 4]
    c2.lineEdit().editingFinished.emit()
    assert c2.currentText() == "CD56"


def test_grid_part_of_a_name_is_refused_and_the_similar_ones_are_named(grids):
    g = grids(ITEMS)
    _combos(g)[0].setEditText("CD5")      # the list has CD56 and CD57, but no CD5
    with pytest.raises(L.LabError) as e:
        g.picked()
    assert "„CD5” nije na spisku" in str(e.value) and "CD56" in str(e.value) and "CD57" in str(e.value)
    _combos(g)[0].lineEdit().editingFinished.emit()
    assert _combos(g)[0].currentText() == "CD5"                      # never becomes CD56


def test_grid_unknown_text_is_refused(grids):
    g = grids(ITEMS)
    _combos(g)[0].setEditText("Nepostojece")
    with pytest.raises(L.LabError, match="nije na spisku"):
        g.picked()


def test_grid_new_list_keeps_what_is_chosen_and_what_is_typed(grids):
    g = grids(ITEMS)
    g.add()
    c1, c2 = _combos(g)
    c1.setCurrentIndex(g._index(4))       # CD56
    c2.setEditText("CD")                  # being typed
    g.set_antibodies([{"id": 7, "name": "CD3", "available": 1}] + ITEMS)
    assert c1.currentText() == "CD56" and c2.currentText() == "CD"
    c2.setEditText("")
    assert g.picked() == [4]


def test_grid_antibody_removed_by_the_laboratory_stays_by_name(grids):
    g = grids(ITEMS)
    g.set_picked([1, 4])
    g.set_antibodies([a for a in ITEMS if a["id"] != 4])
    assert [c.currentText() for c in _combos(g)] == ["ER", "CD56"]
    with pytest.raises(L.LabError, match="„CD56” nije na spisku"):
        g.picked()


def test_grid_set_picked_with_ids_and_with_the_antibodies_of_an_order(grids):
    g = grids(ITEMS)
    g.set_picked([2, 1, 3])
    assert _numbers(g) == ["1", "2", "3"] and [c.currentText() for c in _combos(g)] == ["PR", "ER", "Ki-67"]
    assert g.picked() == [2, 1, 3]
    g.set_picked([{"n": 1, "antibody_id": 5, "name": "CD57"}, {"n": 2, "antibody_id": 99, "name": "Stari marker"}])
    assert _numbers(g) == ["1", "2"] and [c.currentText() for c in _combos(g)] == ["CD57", "Stari marker"]
    with pytest.raises(L.LabError, match="nije na spisku"):          # an antibody that is gone is not left out
        g.picked()


def test_grid_enter_in_the_last_filled_menu_adds_the_next(grids, qapp):
    g = grids(ITEMS)
    g.show()
    qapp.processEvents()
    c1 = _combos(g)[0]
    QTest.keyClick(c1.lineEdit(), Qt.Key_Return)                       # empty: nothing is added
    assert len(g.rows) == 1
    c1.setCurrentIndex(g._index(1))
    QTest.keyClick(c1.lineEdit(), Qt.Key_Return)
    assert _numbers(g) == ["1", "2"]
    QTest.keyClick(c1.lineEdit(), Qt.Key_Return)                       # not the last menu
    assert len(g.rows) == 2
    _combos(g)[1].setEditText("pr")
    QTest.keyClick(_combos(g)[1].lineEdit(), Qt.Key_Return)
    assert len(g.rows) == 3 and _combos(g)[1].currentText() == "PR"


# ================================================================ the strip: menu and fields (R8, R19)
def test_strip_menu_lists_all_analyses_with_the_laboratory_imunolab_first(lab, strips):
    db, u = lab
    p = strips(db, u["pat"], S.new_case(db, u["pat"]))
    assert p.service.itemText(0) == "— izaberite analizu —" and p.service.currentIndex() == 0
    labels = [p.service.itemText(i) for i in range(p.service.count()) if p.service.itemData(i)]
    seed = [f"{L.LABS[lab_]} · {name}" for lab_, name, _k in L.SEED_SERVICES]
    # the nine analyses of the specification and, since v0.38, „Spoljna laboratorija” last for each laboratory
    assert labels == seed[:3] + ["Imunolab · Spoljna laboratorija"] + seed[3:] + ["Histolab · Spoljna laboratorija"]
    assert labels[0] == "Imunolab · Imunohistohemija"
    assert "Imunolab · Kalup(i) na uvid" in labels and "Histolab · Kalup(i) na uvid" in labels


@pytest.mark.parametrize("who, text", [("pat", "Pošalji"), ("admin", "Pošalji"), ("rez", "Predloži patologu")])
def test_strip_send_button_waits_for_an_analysis_and_names_what_it_does(lab, strips, who, text):
    db, u = lab
    p = strips(db, u[who], S.new_case(db, u["pat"]))
    assert not p.send_btn.isEnabled()
    _choose(p, S.LEVELS)
    assert p.send_btn.isEnabled() and p.send_btn.text() == text
    p.service.setCurrentIndex(0)
    assert not p.send_btn.isEnabled()


@pytest.mark.parametrize("service, shown", [
    (S.IHC, {"block", "grid"}),
    (("imuno", S.BLOCK_VIEW), {"block"}),
    (("histo", "Prekalupljivanje"), {"block"}),
    (S.LEVELS, {"block", "levels"}),
    (S.RESERVE, {"reserve"}),
    (("histo", "Doneti rezervu nnnn/yy i spremiti kasetice"), {"reserve"}),
])
def test_strip_shows_the_fields_the_analysis_needs(lab, strips, service, shown):
    db, u = lab
    p = strips(db, u["pat"], S.new_case(db, u["pat"]))
    _choose(p, service)
    fields = {"block": (p.block_label, p.block), "levels": (p.levels_label, p.levels),
              "reserve": (p.reserve_label, p.reserve), "grid": (p.grid_area,)}
    visible = {k for k, ws in fields.items() if not any(w.isHidden() for w in ws)}
    assert visible == shown


def test_strip_before_an_analysis_shows_no_fields(lab, strips):
    db, u = lab
    p = strips(db, u["pat"], S.new_case(db, u["pat"]))
    assert all(w.isHidden() for w in (p.block, p.levels, p.reserve, p.grid_area))


def test_strip_reserve_proposes_the_number_of_the_open_case(lab, strips):
    db, u = lab
    p = strips(db, u["pat"], S.new_case(db, u["pat"], number="0977/25"))
    _choose(p, S.RESERVE)
    assert p.reserve.text() == "0977/25"


# ================================================================ sending as a pathologist (R5, R19)
def _ihc_form(db, u, p, names=("ER", "PR"), block="A3"):
    ab = S.add_antibodies(db, u["imu"])
    _choose(p, S.IHC)
    p.block.setText(block)
    p.grid.set_picked([ab[n] for n in names])
    return ab


def test_pathologist_sends_electronically(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    _ihc_form(db, u, p)
    p.send()
    assert said.sends == [("imuno", "", "Slučaj 1234/26 · Imunohistohemija: 1. ER, 2. PR · kalup A3")]
    orders = db.lab.for_case(case["case_id"])
    assert len(orders) == 1
    o = orders[0]
    assert (o["status"], o["case_number"], o["patient_id"], o["organ"], o["pathologist"], o["pathologist_user"],
            o["block"], o["ordered_by"], o["lab"]) == ("ordered", "1234/26", "0012345", case["organ"],
                                                       "dr Petar Petrović", "pat", "A3", "pat", "imuno")
    assert [a["name"] for a in o["antibodies"]] == ["ER", "PR"] and o["printed_at"] is None
    assert db.lab.board("imuno")["ordered"][0]["id"] == o["id"]
    # the form is cleared, the order shows on the right with its state
    assert p.service.currentIndex() == 0 and p.block.text() == "" and len(p.grid.rows) == 1
    assert _combos(p.grid)[0].currentText() == ""
    [row] = _rows(p)
    assert "Imunohistohemija" in _row_text(row) and "naručeno 26.11. 10:15" in _row_text(row)
    assert said.messages() == []


def test_pathologist_who_does_not_answer_sends_nothing(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    _ihc_form(db, u, p)
    stamp = db.lab.stamp()
    said.send_reply = None
    p.send()
    assert db.lab.for_case(case["case_id"]) == [] and db.lab.stamp() == stamp
    assert p.service.currentData()["name"] == "Imunohistohemija" and p.block.text() == "A3"
    assert [c.currentText() for c in _combos(p.grid)] == ["ER", "PR"]


def test_pathologist_sends_and_prints(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    p.win.settings.setValue("lab_printer_histo", "Histo-stampac")
    _choose(p, S.LEVELS)
    p.block.setText("B1")
    p.levels.setValue(4)
    said.send_reply = "print"
    p.send()
    [o] = db.lab.for_case(case["case_id"])
    assert said.printed == [(o["id"], "Histo-stampac")]
    assert o["status"] == "ordered" and o["levels"] == 4 and o["printed_at"] == NOW
    assert "odštampano u laboratoriji" in _row_text(_rows(p)[0])
    assert said.warnings == []


def test_print_goes_to_the_printer_of_the_laboratory_of_the_order(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    p.win.settings.setValue("lab_printer_imuno", "Imuno-stampac")
    p.win.settings.setValue("lab_printer_histo", "Histo-stampac")
    _choose(p, ("imuno", S.BLOCK_VIEW))
    p.block.setText("A1")
    said.send_reply = "print"
    p.send()
    [o] = db.lab.for_case(case["case_id"])
    assert said.sends[0][:2] == ("imuno", "Imuno-stampac")
    assert said.printed == [(o["id"], "Imuno-stampac")] and o["printed_at"] == NOW


def test_failed_print_keeps_the_order_with_the_laboratory(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    _choose(p, ("histo", S.BLOCK_VIEW))
    p.block.setText("A1")
    said.send_reply = "print"
    said.print_error = L.LabError("Štampač „X” nije dodat na ovom računaru.")
    p.send()
    [o] = db.lab.for_case(case["case_id"])
    assert o["status"] == "ordered" and o["printed_at"] is None
    assert db.lab.board("histo")["ordered"][0]["id"] == o["id"]
    assert said.fallbacks == ["Štampač „X” nije dodat na ovom računaru."] and said.warnings == []


def test_nothing_happens_without_a_case_to_order_for(lab, strips, said):
    db, u = lab
    p = strips(db, u["pat"], S.new_case(db, u["pat"]))
    p.win.case = None                     # lab_case(): nothing can be ordered now (it told the user why)
    _choose(p, ("histo", S.BLOCK_VIEW))
    p.block.setText("A1")
    stamp = db.lab.stamp()
    p.send()
    assert said.sends == [] and db.lab.stamp() == stamp and said.messages() == []
    assert p.block.text() == "A1"


def test_reserve_order_carries_no_block(lab, strips, said):
    # R10: reserve → the number of the case, no block – even when a block was typed for another analysis first
    db, u = lab
    case = S.new_case(db, u["pat"], number="0977/25")
    p = strips(db, u["pat"], case)
    _choose(p, ("histo", S.BLOCK_VIEW))
    p.block.setText("A1")
    _choose(p, S.RESERVE)
    p.send()
    assert said.sends == [("histo", "", "Slučaj 0977/25 · Doneti rezervu 0977/25 na uvid")]
    [o] = db.lab.for_case(case["case_id"])
    assert o["reserve"] == "0977/25" and not o["block"]


# ================================================================ sending as a resident (R9)
def test_resident_proposes_without_the_printing_question(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["rez"], assigned="pat")
    p = strips(db, u["rez"], case)
    _choose(p, ("histo", "Prekalupljivanje"))
    p.block.setText("A2")
    p.send()
    assert said.sends == []
    [o] = db.lab.for_case(case["case_id"])
    assert (o["status"], o["proposed_by"], o["pathologist_user"], o["pathologist"], o["ordered_by"]) == \
        ("proposed", "rez", "pat", "dr Petar Petrović", None)
    board = db.lab.board("both")
    assert board["ordered"] == [] and board["working"] == []
    assert "čeka potvrdu" in _row_text(_rows(p)[0]) and said.warnings == []


def test_resident_without_a_pathologist_on_the_case_is_told_to_pick_one(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["rez"], assigned=None)
    p = strips(db, u["rez"], case)
    _choose(p, ("histo", "Prekalupljivanje"))
    p.block.setText("A2")
    stamp = db.lab.stamp()
    p.send()
    [w] = said.warnings
    assert "Izaberite patologa" in w
    assert db.lab.for_case(case["case_id"]) == [] and db.lab.stamp() == stamp and p.block.text() == "A2"


# ================================================================ what an order needs, on the strip (R10)
def test_strip_refuses_an_order_without_a_block(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    _choose(p, ("imuno", "Prekalupljivanje"))
    p.send()
    [w] = said.warnings
    assert "kalup" in w
    assert said.sends == [] and db.lab.for_case(case["case_id"]) == []
    assert p.service.currentData()["name"] == "Prekalupljivanje"


def test_strip_refuses_immunohistochemistry_without_an_antibody(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    S.add_antibodies(db, u["imu"])
    _choose(p, S.IHC)
    p.block.setText("A3")
    p.send()
    [w] = said.warnings
    assert "bar jedno antitelo" in w
    assert said.sends == [] and db.lab.for_case(case["case_id"]) == [] and p.block.text() == "A3"


def test_strip_refuses_text_that_is_not_an_antibody(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    S.add_antibodies(db, u["imu"])
    _choose(p, S.IHC)
    p.block.setText("A3")
    _combos(p.grid)[0].setEditText("CD5")
    p.send()
    [w] = said.warnings
    assert "nije na spisku" in w and "CD56" in w
    assert said.sends == [] and db.lab.for_case(case["case_id"]) == []
    assert _combos(p.grid)[0].currentText() == "CD5" and p.block.text() == "A3"


def test_strip_refuses_an_antibody_that_ran_out_after_it_was_chosen(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    ab = _ihc_form(db, u, p, names=("ER", "PR"))
    db.lab.set_available(ab["PR"], False, u["imu"])           # behind the strip's back
    p.send()
    [w] = said.warnings
    assert "„PR” trenutno nije dostupno" in w
    assert said.sends == [] and db.lab.for_case(case["case_id"]) == []
    assert p.block.text() == "A3" and p.service.currentData()["name"] == "Imunohistohemija"
    assert [c.currentText().split(" (")[0] for c in _combos(p.grid)] == ["ER", "PR"]
    # the menu now tells the truth (R8): PR is greyed with the note and can no longer be chosen
    item = next(p.grid.model.item(r) for r in range(p.grid.model.rowCount())
                if p.grid.model.item(r).data(Qt.UserRole) == ab["PR"])
    assert item.text() == "PR (nije dostupno)" and not (item.flags() & Qt.ItemIsEnabled)


# ================================================================ rows of the open case (R19)
@pytest.fixture
def every_state(lab):
    """A case of `pat` with an order in every state: {status: order id}."""
    db, u = lab
    pat, imu, his = u["pat"], u["imu"], u["his"]
    case = S.new_case(db, pat)
    ids = {"proposed": S.order(db, u["rez"], ("histo", "Prekalupljivanje"), case, block="A1"),
           "ordered": S.order(db, pat, ("histo", S.BLOCK_VIEW), case, block="A2")}
    ids["working"] = S.order(db, pat, ("imuno", S.BLOCK_VIEW), case, block="A3")
    db.lab.take(ids["working"], imu)
    ids["done"] = S.order(db, pat, ("histo", "Dodatno sečenje – nastaviti niz"), case, block="A4")
    db.lab.take(ids["done"], his)
    db.lab.finish(ids["done"], his)
    ids["impossible"] = S.order(db, pat, ("imuno", "Prekalupljivanje"), case, block="A5")
    db.lab.take(ids["impossible"], imu)
    db.lab.impossible(ids["impossible"], imu, "nema tkiva")
    ids["rejected"] = S.order(db, u["rez"], ("histo", S.BLOCK_VIEW), case, block="A6")
    db.lab.reject(ids["rejected"], pat, "nije potrebno")
    ids["cancelled"] = S.order(db, pat, ("histo", "Prekalupljivanje"), case, block="A7")
    db.lab.cancel(ids["cancelled"], pat)
    return db, u, case, ids


CLOSED = {"working": [], "done": [], "impossible": [], "rejected": [], "cancelled": []}


@pytest.mark.parametrize("who, expected", [
    ("pat", {"proposed": ["Potvrdi i pošalji", "Izmeni", "Odbij"], "ordered": ["Otkaži"], **CLOSED}),
    ("admin", {"proposed": ["Potvrdi i pošalji", "Izmeni", "Odbij"], "ordered": ["Otkaži"], **CLOSED}),
    ("rez", {"proposed": ["Izmeni", "Povuci"], "ordered": [], **CLOSED}),
])
def test_rows_have_the_buttons_of_the_level_and_state(every_state, strips, who, expected):
    db, u, case, ids = every_state
    p = strips(db, u[who], case)
    assert {s: _buttons(_row_of(p, oid)) for s, oid in ids.items()} == expected


def test_rows_another_resident_and_a_colleague_get_no_buttons(every_state, strips):
    db, u, case, ids = every_state
    p = strips(db, _rez2(db), case)                                # not the resident who proposed it
    assert {s: _buttons(_row_of(p, oid)) for s, oid in ids.items()} == {s: [] for s in ids}
    p2 = strips(db, u["pat2"], case)                               # did not order it, not the order's pathologist
    assert _buttons(_row_of(p2, ids["ordered"])) == []


def test_rows_show_the_state_of_each_order(every_state, strips):
    db, u, case, ids = every_state
    p = strips(db, u["pat"], case)
    text = {s: _row_text(_row_of(p, oid)) for s, oid in ids.items()}
    assert "čeka potvrdu patologa" in text["proposed"] and "naručeno 26.11. 10:15" in text["ordered"]
    assert "u radu (Mara Marković" in text["working"] and "završeno i predato" in text["done"]
    assert "nije moguće: nema tkiva" in text["impossible"] and "predlog odbijen: nije potrebno" in text["rejected"]
    assert "otkazano" in text["cancelled"]
    assert "Histolab" in text["ordered"] and "kalup A2" in text["ordered"]


def test_row_confirm_asks_how_to_send_and_prints(every_state, strips, said):
    db, u, case, ids = every_state
    p = strips(db, u["pat"], case)
    p.win.settings.setValue("lab_printer_histo", "Histo-stampac")
    said.send_reply = "print"
    _click(_row_of(p, ids["proposed"]), "Potvrdi i pošalji")
    assert said.sends == [("histo", "Histo-stampac", "Slučaj 1234/26 · Prekalupljivanje · kalup A1")]
    o = db.lab.get(ids["proposed"])
    assert o["status"] == "ordered" and o["ordered_by"] == "pat" and o["printed_at"] == NOW
    assert said.printed == [(ids["proposed"], "Histo-stampac")]
    assert _buttons(_row_of(p, ids["proposed"])) == ["Otkaži"]       # the row follows
    assert said.warnings == []


def test_row_confirm_not_answered_leaves_the_proposal(every_state, strips, said):
    db, u, case, ids = every_state
    p = strips(db, u["pat"], case)
    before = db.lab.get(ids["proposed"])
    said.send_reply = None
    _click(_row_of(p, ids["proposed"]), "Potvrdi i pošalji")
    assert db.lab.get(ids["proposed"]) == before and said.printed == []


def test_row_reject_asks_for_a_reason(every_state, strips, said):
    db, u, case, ids = every_state
    p = strips(db, u["pat"], case)
    before, stamp = db.lab.get(ids["proposed"]), db.lab.stamp()
    said.input_reply = ("x", False)                                   # the reason dialog was cancelled
    _click(_row_of(p, ids["proposed"]), "Odbij")
    assert len(said.inputs) == 1 and db.lab.get(ids["proposed"]) == before and db.lab.stamp() == stamp
    said.input_reply = ("dovoljno je HE", True)
    _click(_row_of(p, ids["proposed"]), "Odbij")
    o = db.lab.get(ids["proposed"])
    assert o["status"] == "rejected" and o["reason"] == "dovoljno je HE" and o["closed_by"] == "pat"
    assert _buttons(_row_of(p, ids["proposed"])) == []


def test_row_withdraw_by_the_resident_asks_first(every_state, strips, said):
    db, u, case, ids = every_state
    p = strips(db, u["rez"], case)
    before = db.lab.get(ids["proposed"])
    said.question_reply = QMessageBox.No
    _click(_row_of(p, ids["proposed"]), "Povuci")
    assert len(said.questions) == 1 and "Otkazati predlog" in said.questions[0]
    assert db.lab.get(ids["proposed"]) == before
    said.question_reply = QMessageBox.Yes
    _click(_row_of(p, ids["proposed"]), "Povuci")
    o = db.lab.get(ids["proposed"])
    assert o["status"] == "cancelled" and o["closed_by"] == "rez"


def test_row_cancel_of_an_order_not_taken_asks_first(every_state, strips, said):
    db, u, case, ids = every_state
    p = strips(db, u["pat"], case)
    before = db.lab.get(ids["ordered"])
    said.question_reply = QMessageBox.No
    _click(_row_of(p, ids["ordered"]), "Otkaži")
    assert "Otkazati narudžbenicu" in said.questions[0] and db.lab.get(ids["ordered"]) == before
    said.question_reply = QMessageBox.Yes
    _click(_row_of(p, ids["ordered"]), "Otkaži")
    assert db.lab.get(ids["ordered"])["status"] == "cancelled"
    assert db.lab.board("histo")["ordered"] == []


# ================================================================ changing a proposal (R19, R12)
@pytest.fixture
def proposal(lab):
    """A resident's proposal of immunohistochemistry (1. ER, 2. PR, block A1) on a case of `pat`."""
    db, u = lab
    ab = S.add_antibodies(db, u["imu"])
    case = S.new_case(db, u["pat"])
    oid = S.order(db, u["rez"], S.IHC, case, block="A1", antibodies=[ab["ER"], ab["PR"]])
    return db, u, case, ab, oid


def test_edit_fills_the_form_and_locks_the_analysis(proposal, strips):
    db, u, case, ab, oid = proposal
    p = strips(db, u["pat"], case)
    _click(_row_of(p, oid), "Izmeni")
    assert p.service.currentData()["name"] == "Imunohistohemija" and not p.service.isEnabled()
    assert p.block.text() == "A1"
    assert _numbers(p.grid) == ["1", "2"] and [c.currentText() for c in _combos(p.grid)] == ["ER", "PR"]
    assert p.send_btn.text() == "Sačuvaj izmenu predloga" and not p.back_btn.isHidden()
    row = _row_of(p, oid)                 # its row waits without buttons: the old version cannot be confirmed
    assert _buttons(row) == [] and "u izmeni" in _row_text(row)


def test_edit_of_levels_and_reserve_proposals(lab, strips):
    db, u = lab
    case = S.new_case(db, u["pat"])
    lv = S.order(db, u["rez"], S.LEVELS, case, block="B2", levels=7)
    rs = S.order(db, u["rez"], S.RESERVE, case, reserve="0977/25")
    p = strips(db, u["rez"], case)
    _click(_row_of(p, lv), "Izmeni")
    assert p.levels.value() == 7 and p.block.text() == "B2" and not p.levels.isHidden()
    p.back_btn.click()
    _click(_row_of(p, rs), "Izmeni")
    assert p.reserve.text() == "0977/25" and not p.reserve.isHidden()          # not the number of the open case
    assert p.block.isHidden()


def test_edit_saved_changes_the_proposal_and_its_row(proposal, strips, said):
    db, u, case, ab, oid = proposal
    p = strips(db, u["pat"], case)
    rev = db.lab.get(oid)["rev"]
    _click(_row_of(p, oid), "Izmeni")
    p.block.setText("B2")
    p.grid.set_picked([ab["CD3"], ab["ER"], ab["Ki-67"]])
    p.send()
    o = db.lab.get(oid)
    assert o["status"] == "proposed" and o["block"] == "B2" and o["rev"] == rev + 1
    assert [a["name"] for a in o["antibodies"]] == ["CD3", "ER", "Ki-67"]
    assert said.sends == [] and said.warnings == []
    assert p.service.isEnabled() and p.back_btn.isHidden() and p.send_btn.text() == "Pošalji"
    row = _row_of(p, oid)
    assert "kalup B2" in _row_text(row) and "CD3, ER, Ki-67" in _row_text(row)
    assert _buttons(row) == ["Potvrdi i pošalji", "Izmeni", "Odbij"]
    assert len(db.lab.for_case(case["case_id"])) == 1                  # changed, not a second order


def test_edit_cancelled_leaves_the_proposal(proposal, strips):
    db, u, case, ab, oid = proposal
    p = strips(db, u["rez"], case)
    before, stamp = db.lab.get(oid), db.lab.stamp()
    _click(_row_of(p, oid), "Izmeni")
    p.block.setText("Z9")
    p.back_btn.click()
    assert db.lab.get(oid) == before and db.lab.stamp() == stamp
    assert p.service.isEnabled() and p.service.currentIndex() == 0 and p.block.text() == ""
    assert _buttons(_row_of(p, oid)) == ["Izmeni", "Povuci"]


def test_edit_does_not_overwrite_a_change_made_on_another_computer(proposal, strips, said, protocols):
    db, u, case, ab, oid = proposal
    p = strips(db, u["pat"], case)
    _click(_row_of(p, oid), "Izmeni")
    other = CaseDB(db.path, protocols)                               # the resident's computer
    try:
        other.lab.update_proposal(oid, other.users.get("rez"), block="C3", antibodies=[ab["SOX10"]])
    finally:
        other.conn.close()
    p.block.setText("B2")
    p.send()
    [w] = said.warnings
    assert "u međuvremenu izmenjen" in w
    o = db.lab.get(oid)
    assert o["block"] == "C3" and [a["name"] for a in o["antibodies"]] == ["SOX10"]


def test_edit_of_a_proposal_whose_antibody_left_the_list(proposal, strips, said):
    db, u, case, ab, oid = proposal
    db.lab.set_antibody_active(ab["PR"], False, u["imu"])           # removed meanwhile
    p = strips(db, u["pat"], case)
    before = db.lab.get(oid)
    _click(_row_of(p, oid), "Izmeni")
    assert [c.currentText() for c in _combos(p.grid)] == ["ER", "PR"]                  # by name
    p.send()
    [w] = said.warnings
    assert "„PR” nije na spisku" in w
    assert db.lab.get(oid) == before


# ================================================================ the strip follows the register (R17, R18)
def test_reload_reads_again_only_when_the_register_changed(lab, strips, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    reads = []
    real = db.lab.for_case
    monkeypatch.setattr(db.lab, "for_case", lambda cid: reads.append(cid) or real(cid))
    p.reload()
    assert reads == []
    S.order(db, u["pat"], ("histo", S.BLOCK_VIEW), case, block="A1")
    p.reload()
    assert reads == [case["case_id"]] and len(_rows(p)) == 1
    p.reload()
    assert reads == [case["case_id"]]


def test_refresh_reads_only_while_the_strip_is_visible(lab, strips, qapp):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    S.order(db, u["pat"], ("histo", S.BLOCK_VIEW), case, block="A1")
    p.refresh()
    assert _rows(p) == []
    p.win.show()
    qapp.processEvents()
    p.refresh()
    assert len(_rows(p)) == 1


def test_new_analysis_appears_and_the_chosen_one_stays_chosen(lab, strips):
    db, u = lab
    p = strips(db, u["pat"], S.new_case(db, u["pat"]))
    _choose(p, S.LEVELS)
    p.block.setText("A1")
    db.lab.add_service("Dodatno bojenje PAS", "plain", "histo", user=u["his"])
    p.reload()
    labels = [p.service.itemText(i) for i in range(p.service.count())]
    assert "Histolab · Dodatno bojenje PAS" in labels
    assert p.service.currentData()["name"] == S.LEVELS[1] and p.block.text() == "A1"


def test_chosen_analysis_that_leaves_the_offer_falls_back_to_the_first_item(lab, strips):
    db, u = lab
    p = strips(db, u["pat"], S.new_case(db, u["pat"]))
    _choose(p, S.LEVELS)
    db.lab.set_service_active(S.services(db)[S.LEVELS], False, u["his"])
    p.reload()
    assert p.service.currentIndex() == 0 and not p.send_btn.isEnabled()
    assert "više nije u ponudi" in p.win.statusBar().currentMessage()
    labels = [p.service.itemText(i) for i in range(p.service.count())]
    assert "Histolab · " + S.LEVELS[1] not in labels


def test_change_of_the_antibody_list_keeps_typed_text(lab, strips):
    db, u = lab
    S.add_antibodies(db, u["imu"])
    p = strips(db, u["pat"], S.new_case(db, u["pat"]))
    _choose(p, S.IHC)
    p.grid.add(focus=False)
    c1, c2 = _combos(p.grid)
    c1.setCurrentIndex(p.grid._index(S.antibodies(db)["ER"]))
    c2.setEditText("CD9")
    db.lab.add_antibody("CD99", u["imu"])
    p.reload()
    assert c1.currentText() == "ER" and c2.currentText() == "CD9"
    assert "CD99" in [p.grid.model.item(r).text() for r in range(p.grid.model.rowCount())]


def test_summary_counts_the_orders_of_the_case_by_state(lab, strips):
    db, u = lab
    case = S.new_case(db, u["pat"])
    S.order(db, u["rez"], ("histo", S.BLOCK_VIEW), case, block="A1")
    S.order(db, u["pat"], ("histo", S.BLOCK_VIEW), case, block="A2")
    S.order(db, u["pat"], ("imuno", S.BLOCK_VIEW), case, block="A3")
    w = S.order(db, u["pat"], ("histo", "Prekalupljivanje"), case, block="A4")
    db.lab.take(w, u["his"])
    d = S.order(db, u["pat"], ("imuno", "Prekalupljivanje"), case, block="A5")
    db.lab.take(d, u["imu"])
    db.lab.finish(d, u["imu"])
    p = strips(db, u["pat"], case)
    assert p.summary.text() == ("Narudžbenice ovog slučaja: 1 čeka potvrdu patologa · 2 naručeno · 1 u radu"
                                " · 1 završeno")


# ================================================================ LabDesk (R11, R12)
def test_desk_confirm_of_a_proposal_changed_since_it_was_shown(lab, said, qapp, tmp_path):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = S.order(db, u["rez"], ("histo", S.BLOCK_VIEW), case, block="A1")
    shown = db.lab.get(oid)
    db.lab.update_proposal(oid, u["rez"], block="B7")                # changed on another computer
    w = S.fake_window(db, u["pat"], tmp_path, case)
    try:
        assert LabDesk(w).confirm(shown) is False
    finally:
        w.close()
    [msg] = said.warnings
    assert "sada je" in msg and "kalup B7" in msg
    o = db.lab.get(oid)
    assert o["status"] == "proposed" and o["ordered_by"] is None and said.printed == []


def test_desk_reject_of_a_proposal_changed_since_it_was_shown(lab, said, tmp_path):
    # R12 (a): a rejection carries the revision the pathologist saw, like a confirmation
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = S.order(db, u["rez"], ("histo", S.BLOCK_VIEW), case, block="A1")
    shown = db.lab.get(oid)
    db.lab.update_proposal(oid, u["rez"], block="B7")                # changed on another computer
    said.input_reply = ("ne treba", True)
    w = S.fake_window(db, u["pat"], tmp_path, case)
    try:
        assert LabDesk(w).reject(shown) is False
    finally:
        w.close()
    [msg] = said.warnings
    assert "sada je" in msg and "kalup B7" in msg
    o = db.lab.get(oid)
    assert o["status"] == "proposed" and o["reason"] is None and o["closed_by"] is None


def test_desk_confirm_checks_the_proposal_again(lab, said, tmp_path):
    db, u = lab
    ab = S.add_antibodies(db, u["imu"])
    case = S.new_case(db, u["pat"])
    oid = S.order(db, u["rez"], S.IHC, case, block="A1", antibodies=[ab["ER"], ab["PR"]])
    db.lab.set_available(ab["PR"], False, u["imu"])                 # ran out after it was proposed
    before = db.lab.get(oid)
    w = S.fake_window(db, u["pat"], tmp_path, case)
    try:
        assert LabDesk(w).confirm(before) is False
    finally:
        w.close()
    [msg] = said.warnings
    assert "„PR” trenutno nije dostupno" in msg
    assert db.lab.get(oid) == before and db.lab.board("imuno")["ordered"] == []


def test_desk_confirm_by_a_pathologist_makes_him_the_pathologist_of_the_order(lab, said, tmp_path):
    db, u = lab
    case = S.new_case(db, u["rez"], number="55/26", assigned=None)   # a proposal that names nobody
    oid = S.order(db, u["rez"], ("histo", S.BLOCK_VIEW), case, block="A1")
    assert db.lab.get(oid)["pathologist_user"] is None
    w = S.fake_window(db, u["pat2"], tmp_path, case)
    try:
        assert LabDesk(w).confirm(db.lab.get(oid)) is True
    finally:
        w.close()
    o = db.lab.get(oid)
    assert (o["status"], o["ordered_by"], o["pathologist_user"], o["pathologist"], o["proposed_by"]) == \
        ("ordered", "pat2", "pat2", "dr Jelena Jovanović", "rez")
    assert said.warnings == []


def test_desk_confirm_by_the_owner_of_the_case_takes_the_order_over(lab, said, tmp_path):
    db, u = lab
    case = S.new_case(db, u["pat2"], number="56/26", assigned="pat")   # created by pat2, names pat
    oid = S.order(db, u["rez"], ("histo", S.BLOCK_VIEW), case, block="A1")
    w = S.fake_window(db, u["pat2"], tmp_path, case)
    try:
        assert LabDesk(w).confirm(db.lab.get(oid)) is True
    finally:
        w.close()
    o = db.lab.get(oid)
    assert o["ordered_by"] == "pat2" and o["pathologist_user"] == "pat2" and o["proposed_by"] == "rez"


def test_desk_confirm_by_the_administrator_keeps_the_named_pathologist(lab, said, tmp_path):
    db, u = lab
    case = S.new_case(db, u["rez"], assigned="pat")
    oid = S.order(db, u["rez"], ("histo", S.BLOCK_VIEW), case, block="A1")
    w = S.fake_window(db, u["admin"], tmp_path, case)
    try:
        assert LabDesk(w).confirm(db.lab.get(oid)) is True
    finally:
        w.close()
    o = db.lab.get(oid)
    assert (o["status"], o["ordered_by"], o["pathologist_user"], o["pathologist"]) == \
        ("ordered", "admin", "pat", "dr Petar Petrović")


def test_desk_run_turns_refusals_and_an_absent_database_into_one_warning(lab, said, tmp_path):
    db, u = lab
    w = S.fake_window(db, u["pat"], tmp_path)
    desk = LabDesk(w)

    def refused():
        raise L.LabError("Ovo nije dozvoljeno.")

    def away():
        raise sqlite3.OperationalError("database is locked")
    try:
        assert desk.run(lambda a, b=0: a + b, 2, b=3) == (True, 5)
        assert said.warnings == []
        assert desk.run(refused) == (False, None)
        assert said.warnings == ["Ovo nije dozvoljeno."]
        assert desk.run(away) == (False, None)
        assert said.warnings == ["Ovo nije dozvoljeno.", DB_AWAY]
    finally:
        w.close()


# ================================================================ ask_send itself (R5)
@pytest.fixture
def boxes(monkeypatch, qapp):
    """Patches QMessageBox.exec: seen[] gets what each box showed, press['text'] is the button clicked."""
    seen, press = [], {"text": "Samo elektronski"}

    def exec_(box):
        buttons = {b.text(): b for b in box.buttons()}
        seen.append({"text": box.text(), "info": box.informativeText(),
                     "enabled": {t: b.isEnabled() for t, b in buttons.items()},
                     "default": box.defaultButton().text() if box.defaultButton() else None})
        buttons[press["text"]].click()
        return 0
    monkeypatch.setattr(QMessageBox, "exec", exec_)
    return seen, press


PAPER = "Elektronski i odštampaj u Imunolabu"


def test_ask_send_without_a_printer_offers_only_electronic(boxes, monkeypatch, tmp_path):
    seen, press = boxes
    monkeypatch.setattr(LO, "printer_ready", lambda name: False)
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    assert REAL_ASK_SEND(None, "imuno", "", settings, "Slučaj 1/26 · Prekalupljivanje · kalup A1") == "electronic"
    [b] = seen
    assert b["enabled"] == {"Samo elektronski": True, PAPER: False, "Odustani": True}
    assert "još nije podešen" in b["info"] and "administrator" in b["info"] and "Štampači laboratorija" in b["info"]
    assert b["default"] == "Samo elektronski"
    assert not settings.contains("lab_send_print")       # no real choice was made


def test_ask_send_names_a_printer_that_is_not_installed_here(boxes, monkeypatch):
    seen, press = boxes
    monkeypatch.setattr(LO, "printer_ready", lambda name: False)
    assert REAL_ASK_SEND(None, "histo", "HP-Histo-2") == "electronic"
    assert "„HP-Histo-2” nije dodat na ovom računaru" in seen[0]["info"]
    assert seen[0]["enabled"]["Elektronski i odštampaj u Histolabu"] is False


def test_ask_send_with_a_ready_printer_remembers_the_last_choice(boxes, monkeypatch, tmp_path):
    seen, press = boxes
    monkeypatch.setattr(LO, "printer_ready", lambda name: name == "Imuno-stampac")
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    press["text"] = PAPER
    assert REAL_ASK_SEND(None, "imuno", "Imuno-stampac", settings) == "print"
    assert seen[0]["enabled"] == {"Samo elektronski": True, PAPER: True, "Odustani": True}
    assert seen[0]["default"] == "Samo elektronski" and seen[0]["info"] == ""
    assert settings.value("lab_send_print") == "1"
    press["text"] = "Samo elektronski"
    assert REAL_ASK_SEND(None, "imuno", "Imuno-stampac", settings) == "electronic"
    assert seen[1]["default"] == PAPER                       # follows the last choice
    assert settings.value("lab_send_print") == "0"
    press["text"] = "Odustani"
    assert REAL_ASK_SEND(None, "imuno", "Imuno-stampac", settings) is None
    assert seen[2]["default"] == "Samo elektronski" and settings.value("lab_send_print") == "0"


def test_ask_send_shows_the_order_line(boxes, monkeypatch):
    seen, press = boxes
    monkeypatch.setattr(LO, "printer_ready", lambda name: False)
    what = "Slučaj 1234/26 · Imunohistohemija: 1. ER, 2. PR · kalup A3"
    REAL_ASK_SEND(None, "imuno", "", None, what)
    assert seen[0]["text"].startswith(what) and "Imunolab" in seen[0]["text"]


# ================================================================ printers (R5)
def test_printer_name_own_name_wins_over_the_common_one(lab, tmp_path):
    db, _u = lab
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    assert printer_name(db, settings, "imuno") == "" and printer_name(db, None, "histo") == ""
    db.set_setting("lab_printer_imuno", "Zajednicki-imuno")
    assert printer_name(db, settings, "imuno") == "Zajednicki-imuno" and printer_name(db, None, "imuno") == \
        "Zajednicki-imuno"
    settings.setValue("lab_printer_imuno", "Moj-imuno")
    assert printer_name(db, settings, "imuno") == "Moj-imuno"
    assert printer_name(db, settings, "histo") == ""


def test_printer_ready_without_a_name_is_false():
    assert printer_ready("") is False


def test_print_html_and_print_order_write_a_pdf(lab, qapp, tmp_path):
    db, u = lab
    REAL_PRINT_HTML("<p>Probna strana – čćšđž</p>", printer=S.pdf_printer(tmp_path / "a.pdf"))
    assert (tmp_path / "a.pdf").read_bytes().startswith(b"%PDF")
    ab = S.add_antibodies(db, u["imu"])
    oid = S.order(db, u["pat"], S.IHC, block="A1", antibodies=[ab["ER"], ab["PR"]])
    REAL_PRINT_ORDER(db.lab.get(oid), printer=S.pdf_printer(tmp_path / "o.pdf"))
    assert (tmp_path / "o.pdf").read_bytes().startswith(b"%PDF")


def test_print_html_on_a_printer_that_does_not_exist_is_refused(qapp):
    with pytest.raises(L.LabError) as e:
        REAL_PRINT_HTML("<p>x</p>", NO_SUCH_PRINTER)
    assert "nije dodat" in str(e.value) or "Štampa nije dostupna" in str(e.value)


@pytest.fixture
def printers_dialog(lab, said, monkeypatch, tmp_path):
    db, _u = lab
    monkeypatch.setattr(LO, "installed_printers", lambda: ["Stampac A", "Stampac B"])
    settings = QSettings(str(tmp_path / "printers.ini"), QSettings.IniFormat)
    made = []

    def make():
        d = LabPrintersDialog(db, settings)
        made.append(d)
        return d
    yield db, settings, make
    for d in made:
        d.close()
        d.deleteLater()


def test_printers_dialog_shows_the_stored_names(printers_dialog):
    db, settings, make = printers_dialog
    db.set_setting("lab_printer_imuno", "Imuno-mreza")
    settings.setValue("lab_printer_histo", "Stampac B")
    d = make()
    assert d.shared["imuno"].currentText() == "Imuno-mreza" and d.local["imuno"].currentText() == ""
    assert d.shared["histo"].currentText() == "" and d.local["histo"].currentText() == "Stampac B"
    assert [d.shared["imuno"].itemText(i) for i in range(d.shared["imuno"].count())][:2] == ["Stampac A",
                                                                                               "Stampac B"]


def test_printers_dialog_saves_common_names_in_the_database_and_own_ones_here(printers_dialog):
    db, settings, make = printers_dialog
    d = make()
    d.shared["imuno"].setEditText("Stampac A")
    d.shared["histo"].setEditText("  Histo-mreza  ")
    d.local["histo"].setEditText("Stampac B")
    next(b for b in d.findChildren(QPushButton) if b.text() == "Sačuvaj").click()
    assert db.setting("lab_printer_imuno") == "Stampac A" and db.setting("lab_printer_histo") == "Histo-mreza"
    assert not settings.contains("lab_printer_imuno") and settings.value("lab_printer_histo") == "Stampac B"
    assert printer_name(db, settings, "histo") == "Stampac B"


def test_printers_dialog_emptied_names_are_removed(printers_dialog):
    db, settings, make = printers_dialog
    db.set_setting("lab_printer_imuno", "Imuno-mreza")
    settings.setValue("lab_printer_imuno", "Moj-imuno")
    d = make()
    d.shared["imuno"].setEditText("")
    d.local["imuno"].setEditText("  ")
    d.save()
    assert db.setting("lab_printer_imuno") is None and not settings.contains("lab_printer_imuno")
    assert printer_name(db, settings, "imuno") == ""


def test_printers_dialog_name_follows_the_same_precedence(printers_dialog):
    db, settings, make = printers_dialog
    d = make()
    assert d.name("imuno") == ""
    d.shared["imuno"].setEditText("Zajednicki")
    assert d.name("imuno") == "Zajednicki"
    d.local["imuno"].setEditText("Moj")
    assert d.name("imuno") == "Moj" and d.name("histo") == ""


def _test_button(d, lab_):
    from PySide6.QtWidgets import QGroupBox
    box = next(b for b in d.findChildren(QGroupBox) if b.title() == L.LABS[lab_])
    return next(b for b in box.findChildren(QPushButton) if b.text() == "Probna strana")


def test_printers_dialog_test_page(printers_dialog, said, monkeypatch):
    db, settings, make = printers_dialog
    d = make()
    pages = []
    monkeypatch.setattr(LO, "print_html", lambda html, name="", printer=None: pages.append((name, html)))
    _test_button(d, "histo").click()                         # no name yet
    assert pages == [] and len(said.infos) == 1 and "Prvo upišite" in said.infos[0]
    d.shared["histo"].setEditText("Histo-mreza")
    _test_button(d, "histo").click()
    assert [n for n, _h in pages] == ["Histo-mreza"] and "Histolab" in pages[0][1]
    assert "poslata na „Histo-mreza”" in said.infos[-1] and said.warnings == []


def test_printers_dialog_failed_test_page_warns(printers_dialog, said, monkeypatch):
    db, settings, make = printers_dialog
    d = make()

    def fail(html, name="", printer=None):
        raise L.LabError(f"Štampač „{name}” nije dodat na ovom računaru.")
    monkeypatch.setattr(LO, "print_html", fail)
    d.local["imuno"].setEditText("Moj-imuno")
    _test_button(d, "imuno").click()
    [w] = said.warnings
    assert "nije poslata" in w and "Moj-imuno" in w
    assert said.infos == []


# ================================================================ order_summary()
def test_order_summary_of_a_short_order():
    assert order_summary("1234/26", "Kalup(i) na uvid", "A3") == "Slučaj 1234/26 · Kalup(i) na uvid · kalup A3"
    assert order_summary("1234/26", "Doneti rezervu 0977/25 na uvid") == "Slučaj 1234/26 · Doneti rezervu 0977/25 na uvid"


def test_order_summary_cuts_100_antibodies_to_a_readable_length():
    analysis = "Imunohistohemija: " + ", ".join(f"{i}. Marker{i}" for i in range(1, 101))
    line = order_summary("1234/26", analysis)
    assert line.startswith("Slučaj 1234/26 · Imunohistohemija: 1. Marker1, 2. Marker2")
    assert line.endswith("…") and len(line) < 400
    m = re.search(r"(\d+)\. Marker(\d+) …$", line)          # cut between two antibodies, not inside a name
    assert m and m.group(1) == m.group(2)
    with_block = order_summary("1234/26", analysis, "A1")
    assert with_block.endswith(" … · kalup A1") and len(with_block) < 400
    # wherever the limit falls, the line is cut between two antibodies: what is shown is the start of the
    # analysis up to (not including) one of its commas
    for pad in range(8):
        analysis = "Imunohistohemija: " + ", ".join(f"{i}. {'X' * pad}Ab{i}" for i in range(1, 101))
        line = order_summary("1/26", analysis)
        shown = line.removeprefix("Slučaj 1/26 · ").removesuffix(" …")
        assert line.endswith(" …") and analysis.startswith(shown) and analysis[len(shown)] == ",", pad
