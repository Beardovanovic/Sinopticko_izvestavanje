"""v0.38: the results of immunohistochemistry in the report – the table „Imunohistohemija”.

Without Qt: the rows a finished order gives, what the case keeps (rows and the orders taken), the table in the
report (after the protocol sections, before the send-outs), the question at finalizing, the export and what an
addendum keeps.

The doctor's strip on a stand-in for the reporting window: rows that come by themselves (and do not come back
once removed), the table dialog, a signed report (the addendum), a resident and a case a colleague holds.

The real reporting window: the preview, saving, the question at finalizing, the addendum after signing,
„Izmeni izveštaj” and the JSON export."""
import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import case_sections as CS  # noqa: E402
from sinoptik import export  # noqa: E402

from PySide6.QtWidgets import QComboBox, QLineEdit, QMessageBox  # noqa: E402

import sinoptik.ui.lab_orders as LO  # noqa: E402
import sinoptik.ui.lab_results as LR  # noqa: E402
from sinoptik.ui.addenda import AddendumDialog  # noqa: E402
import test_lab_sendout_ui as U  # noqa: E402

# the fixtures and helpers of the send-out tests serve here too
protocols, base, qapp, clock, lab, said, made, strips, windows = (
    U.protocols, U.base, U.qapp, U.clock, U.lab, U.said, U.made, U.strips, U.windows)
script, _shown = U.script, U._shown

HEAD = "Kalup  Antitelo  Klon  Rezultat"
SAVED = "Odeljak „Imunohistohemija” je u nalazu. Sačuvajte slučaj (Ctrl+S)."
REMOVED = "Tabela imunohistohemije je uklonjena iz nalaza. Sačuvajte slučaj (Ctrl+S)."


def finished(db, u, case=None, names=("CD3", "CD20"), block="A3", clones=None) -> int:
    """An immunohistochemistry order of the case that the Imunolab finished („Završeno i predato”)."""
    ids = S.add_antibodies(db, u["imu"], names)
    for name, clone in (clones or {}).items():
        db.lab.set_antibody_details(ids[name], u["imu"], clone=clone)
    oid = S.order(db, u["pat"], S.IHC, case, block=block, antibodies=[ids[n] for n in names])
    db.lab.take(oid, u["imu"])
    db.lab.finish(oid, u["imu"])
    return oid


def row(antibody, block="A3", clone="", result="", note="", order=None) -> dict:
    r = {"block": block, "antibody": antibody, "clone": clone, "result": result, "note": note}
    return {**r, "order": order} if order is not None else r


def table(rows, orders=()) -> dict:
    return {CS.IHC_KEY: CS.ihc_value(rows, orders)}


# ================================================================ without Qt
def test_rows_of_a_finished_order_carry_the_clone_it_was_stained_with(lab):
    db, u = lab
    oid = finished(db, u, clones={"CD3": "LN10"})
    o = db.lab.get(oid)
    assert CS.order_rows(o) == [row("CD3", clone="LN10", order=oid), row("CD20", order=oid)]
    assert CS.pending_orders([o], {}) == [o]
    value = CS.with_orders({}, [o])
    assert value == {"rows": CS.order_rows(o), "orders": [oid]}
    assert CS.with_orders({CS.IHC_KEY: value}, [o]) is None                # taken once only


def test_only_finished_immunohistochemistry_gives_rows(lab):
    db, u = lab
    ids = S.add_antibodies(db, u["imu"], ("CD3",))
    waiting = S.order(db, u["pat"], S.IHC, block="A3", antibodies=[ids["CD3"]])
    view = S.order(db, u["pat"], ("histo", S.BLOCK_VIEW), block="A1")
    orders = [db.lab.get(waiting), db.lab.get(view)]
    assert CS.pending_orders(orders, {}) == [] and CS.with_orders({}, orders) is None


def test_removed_row_does_not_come_back(lab):
    db, u = lab
    o = db.lab.get(finished(db, u))
    value = CS.with_orders({}, [o])
    kept = CS.ihc_value([r for r in value["rows"] if r["antibody"] != "CD3"], value["orders"])
    assert [r["antibody"] for r in kept["rows"]] == ["CD20"] and kept["orders"] == [o["id"]]
    assert CS.with_orders({CS.IHC_KEY: kept}, [o]) is None
    empty = CS.ihc_value([], value["orders"])                              # every row removed: the order stays taken
    assert empty == {"rows": [], "orders": [o["id"]]} and CS.with_orders({CS.IHC_KEY: empty}, [o]) is None
    assert CS.ihc_table(empty["rows"]) == [] and CS.lines({CS.IHC_KEY: empty}) == []


def test_order_reported_in_an_addendum_is_not_taken_again(lab):
    db, u = lab
    o = db.lab.get(finished(db, u))
    addenda = [{"answers": None}, {"answers": {CS.IHC_KEY: {"rows": [], "orders": [o["id"]]}}}]
    assert CS.reported_orders(addenda) == [o["id"]]
    assert CS.pending_orders([o], {}, addenda) == [] and CS.with_orders({}, [o], addenda) is None


def test_table_in_the_report_after_the_protocol_and_before_the_send_outs(protocols):
    p = protocols["breast_invasive_res"]
    answers = {**table([row("CD3", clone="LN10", result="pozitivno", note="40%", order=7),
                        row("CD20", clone="L26", order=7), row("Ki-67", block="B12", clone="MIB-1",
                                                                note="20%")], [7]),
               CS.SENDOUT_KEY: "EGFR – Institut X (kalup A3), rezultat od 26.11.2026.: bez mutacije"}
    text = p.render_text(answers, {"signature": "dr Petar Petrović"})
    lines = text.split("\n")
    at = lines.index("IMUNOHISTOHEMIJA")
    assert lines[at - 1] == "" and lines[at + 1:at + 5] == [
        "Kalup  Antitelo  Klon   Rezultat",
        "A3     CD3       LN10   pozitivno, 40%",
        "A3     CD20      L26",
        "B12    Ki-67     MIB-1  20%"]
    assert lines[at + 5] == "" and lines[at + 6] == "REZULTATI SPOLJNIH LABORATORIJA"
    assert text.index("IMUNOHISTOHEMIJA") > text.index(p.render_text({}, {}).strip().split("\n")[0])
    assert text.rstrip().endswith("dr Petar Petrović")


def test_table_is_left_out_while_it_has_no_rows():
    assert CS.lines({}) == [] and CS.ihc_rows({CS.IHC_KEY: "tekst"}) == [] and CS.ihc_orders({CS.IHC_KEY: 3}) == []
    assert CS.lines(table([row("CD3")])) == ["", "IMUNOHISTOHEMIJA", "Kalup  Antitelo  Klon  Rezultat", "A3     CD3"]


@pytest.mark.parametrize("given, kept", [
    (row("  CD3 ", block=" A3 ", result="pozitivno", note=" 40%,   jak "), row("CD3", result="pozitivno",
                                                                               note="40%, jak")),
    (row("CD3", result="možda"), row("CD3")),                              # only one of the four results
    (row("CD3", note="x" * 90), row("CD3", note="x" * CS.MAX_NOTE)),
    (row("CD3", order=True), row("CD3")),                                  # an order is a number
    (row(""), None), ("CD3", None)])
def test_row_is_kept_clean(given, kept):
    assert CS.clean_row(given) == kept


def test_value_names_the_orders_of_its_rows():
    assert CS.ihc_value([row("CD3", order=4)], [2, 2, "x"]) == {"rows": [row("CD3", order=4)], "orders": [2, 4]}
    assert CS.ihc_value([], []) is None and CS.ihc_value([row("")]) is None


def test_rows_without_a_result_are_named():
    answers = table([row("CD3", result="negativno"), row("CD20", note="fokalno"), row("Ki-67")])
    assert CS.missing_results(answers) == ["CD20", "Ki-67"]
    assert LR.missing_question(["CD20", "Ki-67"]) == (
        "Imunohistohemija: 2 reda nemaju upisan rezultat (CD20, Ki-67). Finalizovati ipak?")
    names = [f"A{n}" for n in range(1, 8)]
    assert LR.missing_question(names) == (
        "Imunohistohemija: 7 redova nema upisan rezultat (A1, A2, A3, A4, A5, A6 …). Finalizovati ipak?")


@pytest.mark.parametrize("n, text", [(1, "1 red nema"), (2, "2 reda nemaju"), (4, "4 reda nemaju"),
                                     (5, "5 redova nema"), (11, "11 redova nema"), (12, "12 redova nema"),
                                     (21, "21 red nema"), (22, "22 reda nemaju")])
def test_number_of_rows_in_words(n, text):
    assert LR.rows_text(n) == f"{text} upisan rezultat"


def test_export_names_the_table(protocols):
    answers = table([row("CD3", clone="LN10", result="pozitivno", note="40%", order=7)], [7])
    assert CS.export(answers)["immunohistochemistry"] == [
        {"block": "A3", "antibody": "CD3", "clone": "LN10", "result": "pozitivno", "note": "40%"}]
    doc = json.loads(export.to_json(protocols["breast_invasive_res"], answers, {}))
    assert doc["immunohistochemistry"] == CS.export(answers)["immunohistochemistry"]
    assert "IMUNOHISTOHEMIJA" in doc["report_text"]


def test_addendum_keeps_the_rows_only_when_its_text_was_signed_as_offered():
    value = CS.ihc_value([row("CD3", result="pozitivno", order=4)], [4])
    assert CS.for_addendum(value, True) == {CS.IHC_KEY: value}
    assert CS.for_addendum(value, False) == {CS.IHC_KEY: {"rows": [], "orders": [4]}}
    assert CS.for_addendum(None, True) == {}
    assert CS.addendum_text(value["rows"]) == "IMUNOHISTOHEMIJA\nKalup  Antitelo  Klon  Rezultat\nA3     CD3" \
                                              "             pozitivno"
    assert CS.addendum_text([]) == ""


def test_table_stays_when_the_protocol_is_changed():
    answers = {"x": 1, **table([], [3])}
    assert CS.kept(answers) == {CS.IHC_KEY: {"rows": [], "orders": [3]}}


# ================================================================ the table dialog
def test_dialog_shows_rows_of_an_order_fixed_and_the_rest_editable(qapp, made):
    d = LR.IhcTableDialog([row("CD3", clone="LN10", order=4), row("Ki-67", block="B1", result="pozitivno",
                                                                  note="20%")],
                          [{"name": "CD20", "clone": "L26"}, {"name": "Ki-67", "clone": "MIB-1"}])
    made.append(d)
    t = d.table
    assert [t.horizontalHeaderItem(c).text() for c in range(6)] == [
        "Kalup", "Antitelo", "Klon", "Rezultat", "Procenat / intenzitet", ""]
    assert d.windowTitle() == "Imunohistohemija u nalazu" and d.ok.text() == "Sačuvaj u nalaz"
    assert all(t.cellWidget(0, c).isReadOnly() for c in (LR.BLOCK, LR.ANTIBODY, LR.CLONE))
    assert isinstance(t.cellWidget(1, LR.ANTIBODY), QComboBox) and not t.cellWidget(1, LR.BLOCK).isReadOnly()
    result = t.cellWidget(0, LR.RESULT)
    assert [result.itemText(i) for i in range(result.count())] == ["", *CS.RESULTS] and result.currentText() == ""
    assert t.cellWidget(0, LR.NOTE).maxLength() == 80
    result.setCurrentText("fokalno pozitivno")
    t.cellWidget(0, LR.NOTE).setText("5%")
    assert d.rows() == [row("CD3", clone="LN10", result="fokalno pozitivno", note="5%", order=4),
                        row("Ki-67", block="B1", result="pozitivno", note="20%")]


def test_dialog_adds_a_row_with_the_clone_from_the_list_and_removes_one(qapp, made):
    d = LR.IhcTableDialog([row("CD3", order=4)], [{"name": "CD20", "clone": "L26"}])
    made.append(d)
    d.add_btn.click()
    t = d.table
    assert t.rowCount() == 2
    t.cellWidget(1, LR.ANTIBODY).setEditText("cd20")
    assert t.cellWidget(1, LR.CLONE).text() == "L26"
    t.cellWidget(1, LR.BLOCK).setText("B2")
    d.add_btn.click()
    t.cellWidget(2, LR.ANTIBODY).setEditText("p16")                        # not on the list: typed
    t.cellWidget(2, LR.CLONE).setText("E6H4")
    d.add_btn.click()                                                      # an empty row is left out
    assert d.rows() == [row("CD3", order=4), row("CD20", block="B2", clone="L26"),
                        row("p16", block="", clone="E6H4")]
    t.cellWidget(0, LR.REMOVE).click()
    assert [r["antibody"] for r in d.rows()] == ["CD20", "p16"]


def test_dialog_of_a_signed_report(qapp, made):
    d = LR.IhcTableDialog([row("CD3", order=4)], signed=True)
    made.append(d)
    assert d.ok.text() == "Potpiši kao dodatak…"


# ================================================================ the strip
def test_rows_come_by_themselves_and_do_not_ask_for_a_save(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    assert not _shown(p.ihc_btn)
    ids = S.add_antibodies(db, u["imu"], ("CD3",))
    oid = S.order(db, u["pat"], S.IHC, case, block="A3", antibodies=[ids["CD3"]])
    p.reload()
    assert CS.IHC_KEY not in p.win.answers and _shown(p.ihc_btn)              # ordered: a table can be written
    db.lab.take(oid, u["imu"])
    db.lab.finish(oid, u["imu"])
    p.reload()
    assert CS.ihc_rows(p.win.answers) == [row("CD3", order=oid)] and not p.win.dirty
    assert "IMUNOHISTOHEMIJA" in p.win.report_text() and said.messages() == []
    p.reload(force=True)
    assert CS.ihc_rows(p.win.answers) == [row("CD3", order=oid)]           # once only


def test_table_from_the_strip(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = finished(db, u, case)
    p = strips(db, u["pat"], case)

    def step(d):
        d.table.cellWidget(0, LR.RESULT).setCurrentText("pozitivno")
        d.table.cellWidget(0, LR.NOTE).setText("40%")
        d.table.cellWidget(1, LR.REMOVE).click()
        d.ok.click()
    opened = script(monkeypatch, LR.IhcTableDialog, step, lambda d: d.ok.click(), lambda d: d.reject())
    p.ihc_btn.click()
    assert len(opened) == 1 and p.win.answers[CS.IHC_KEY] == {
        "rows": [row("CD3", result="pozitivno", note="40%", order=oid)], "orders": [oid]}
    assert p.win.dirty and p.win.statusBar().currentMessage() == SAVED
    p.reload(force=True)
    assert [r["antibody"] for r in CS.ihc_rows(p.win.answers)] == ["CD3"]  # the removed CD20 stays out
    p.win.dirty = False
    p.win.statusBar().clearMessage()
    p.ihc_btn.click()                                                      # saved without a change
    assert not p.win.dirty and p.win.statusBar().currentMessage() == ""
    p.ihc_btn.click()                                                      # given up
    assert len(opened) == 3 and not p.win.dirty and said.messages() == []


def test_table_emptied_from_the_strip(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = finished(db, u, case, names=("CD3",))
    p = strips(db, u["pat"], case)

    def step(d):
        d.table.cellWidget(0, LR.REMOVE).click()
        d.ok.click()
    script(monkeypatch, LR.IhcTableDialog, step)
    p.ihc_btn.click()
    assert p.win.answers[CS.IHC_KEY] == {"rows": [], "orders": [oid]}
    assert p.win.statusBar().currentMessage() == REMOVED and "IMUNOHISTOHEMIJA" not in p.win.report_text()


def test_no_rows_come_while_the_table_is_open(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    first = finished(db, u, case, names=("CD3",))
    p = strips(db, u["pat"], case)
    late = []

    def step(d):
        late.append(finished(db, u, case, names=("CD20",), block="B1"))
        p.reload(force=True)                                                # the tick of the strip
        assert [r["antibody"] for r in CS.ihc_rows(p.win.answers)] == ["CD3"]
        d.table.cellWidget(0, LR.RESULT).setCurrentText("negativno")
        d.ok.click()
    script(monkeypatch, LR.IhcTableDialog, step)
    p.ihc_btn.click()
    assert CS.ihc_rows(p.win.answers) == [row("CD3", result="negativno", order=first),
                                          row("CD20", block="B1", order=late[0])]


def test_case_a_colleague_holds_takes_no_rows(lab, said, tmp_path):
    db, u = lab
    case = S.new_case(db, u["pat"])
    finished(db, u, case)
    w = S.fake_window(db, u["pat"], tmp_path, case)
    w.read_only = True
    p = LO.LabOrderPanel(w)
    try:
        p.set_case(case["case_id"])
        assert CS.IHC_KEY not in w.answers and not _shown(p.ihc_btn)
        p.edit_ihc()
        assert said.warnings == [LO.READ_ONLY]
    finally:
        p._timer.stop()
        w.close()


def test_resident_fills_the_table_of_a_draft(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["rez"])
    oid = finished(db, u, case, names=("CD3",))
    p = strips(db, u["rez"], case)
    assert CS.ihc_rows(p.win.answers) == [row("CD3", order=oid)]

    def step(d):
        d.table.cellWidget(0, LR.RESULT).setCurrentText("pozitivno")
        d.ok.click()
    script(monkeypatch, LR.IhcTableDialog, step)
    p.ihc_btn.click()
    assert CS.ihc_rows(p.win.answers)[0]["result"] == "pozitivno"


def test_signed_report_offers_the_orders_that_finished_after_signing(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    p.win.status = "final"
    oid = finished(db, u, case)
    p.reload()
    assert CS.IHC_KEY not in p.win.answers and _shown(p.ihc_btn)

    def step(d):
        assert d.ok.text() == "Potpiši kao dodatak…" and [r["antibody"] for r in d.rows()] == ["CD3", "CD20"]
        d.table.cellWidget(0, LR.RESULT).setCurrentText("pozitivno")
        d.ok.click()
    script(monkeypatch, LR.IhcTableDialog, step)
    p.ihc_btn.click()
    value = {"rows": [row("CD3", result="pozitivno", order=oid), row("CD20", order=oid)], "orders": [oid]}
    assert p.win.addenda == [CS.addendum_text(value["rows"])]
    assert p.win.addendum_answers == [{CS.IHC_KEY: value}]
    assert not _shown(p.ihc_btn) and CS.IHC_KEY not in p.win.answers        # the signed text stays as it was
    p.ihc_btn.click()
    assert said.warnings == [LO.IHC_NONE_NEW]


def test_signed_report_with_every_row_removed_gets_no_addendum(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    p.win.status = "final"
    finished(db, u, case, names=("CD3",))
    p.reload()

    def step(d):
        d.table.cellWidget(0, LR.REMOVE).click()
        d.ok.click()
    script(monkeypatch, LR.IhcTableDialog, step, lambda d: d.reject())
    p.ihc_btn.click()
    assert said.warnings == [LO.IHC_EMPTY] and p.win.addenda == [] and _shown(p.ihc_btn)
    p.ihc_btn.click()                                                      # given up: offered again later
    assert p.win.addenda == [] and _shown(p.ihc_btn)


def test_resident_leaves_the_addendum_to_the_pathologist(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["rez"])
    p = strips(db, u["rez"], case)
    p.win.status = "final"
    finished(db, u, case)
    p.reload()
    opened = script(monkeypatch, LR.IhcTableDialog)
    p.ihc_btn.click()
    assert said.warnings == [LO.TO_PATHOLOGIST] and opened == [] and p.win.addenda == []


def test_strip_while_the_addenda_cannot_be_read(lab, strips, said, monkeypatch):
    db, u = lab
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    p.win.status = "final"
    finished(db, u, case)
    p.reload()

    def away():
        raise OSError("share away")
    monkeypatch.setattr(p.win, "case_addenda", away)
    p.ihc_btn.click()
    assert said.warnings == [LO.DB_AWAY] and p.win.addenda == []
    p.win.status = "draft"
    assert p.take_ihc() is False and CS.IHC_KEY not in p.win.answers


# ================================================================ the real reporting window
def _open_case(w, number):
    w.f_case.setText(number)
    assert w.save("draft")
    return w.case_id


def test_table_in_the_preview_and_in_the_saved_case(lab, windows, said, monkeypatch):
    db, u = lab
    w = windows(db, u["pat"])
    cid = _open_case(w, "501/26")
    oid = finished(db, u, w.lab_case(), names=("CD3",), clones={"CD3": "LN10"})
    w.lab_panel.reload()
    assert not w.dirty and "A3     CD3       LN10" in w.preview.toPlainText()
    w.new_case(ask=False)
    w.open_case(cid)                                                       # not saved: it comes again
    assert CS.ihc_rows(w.answers) == [row("CD3", clone="LN10", order=oid)] and not w.dirty

    def step(d):
        d.table.cellWidget(0, LR.RESULT).setCurrentText("pozitivno")
        d.table.cellWidget(0, LR.NOTE).setText("90%, jak")
        d.ok.click()
    script(monkeypatch, LR.IhcTableDialog, step)
    w.lab_panel.ihc_btn.click()
    assert w.dirty and w.save("draft")
    saved = db.get(cid)
    assert saved["answers"][CS.IHC_KEY]["rows"] == [row("CD3", clone="LN10", result="pozitivno", note="90%, jak",
                                                        order=oid)]
    assert "A3     CD3       LN10  pozitivno, 90%, jak" in saved["report_text"]
    assert said.messages() == []


def test_finalizing_names_the_rows_without_a_result(lab, windows, said, monkeypatch):
    db, u = lab
    w = windows(db, u["pat"])
    cid = _open_case(w, "502/26")
    finished(db, u, w.lab_case())                                          # the strip has not ticked yet
    said.warning_reply = QMessageBox.No
    w.finalize()
    assert said.warnings[0] == "Imunohistohemija: 2 reda nemaju upisan rezultat (CD3, CD20). Finalizovati ipak?"
    assert db.get(cid)["status"] == "draft" and len(said.warnings) == 1
    said.warning_reply = QMessageBox.Yes                                   # and „Nepotpun izveštaj” too
    w.finalize()
    assert db.get(cid)["status"] == "final" and "IMUNOHISTOHEMIJA" in db.get(cid)["report_text"]


def test_addendum_after_signing_and_the_report_changed_later(lab, windows, said, monkeypatch):
    db, u = lab
    said.warning_reply = QMessageBox.Yes
    w = windows(db, u["pat"])
    cid = _open_case(w, "503/26")
    w.finalize()
    assert db.get(cid)["status"] == "final"
    oid = finished(db, u, w.lab_case())
    p = w.lab_panel
    p.reload()
    assert _shown(p.ihc_btn) and CS.IHC_KEY not in w.answers

    def fill(d):
        d.table.cellWidget(0, LR.RESULT).setCurrentText("pozitivno")
        d.table.cellWidget(1, LR.RESULT).setCurrentText("negativno")
        d.ok.click()
    script(monkeypatch, LR.IhcTableDialog, fill)
    opened = script(monkeypatch, AddendumDialog, lambda d: d._ok())
    p.ihc_btn.click()
    text = "IMUNOHISTOHEMIJA\nKalup  Antitelo  Klon  Rezultat\nA3     CD3             pozitivno\n" \
           "A3     CD20            negativno"
    assert opened[0].edit.toPlainText() == text
    [a] = db.addenda(cid)
    assert a["text"] == text and a["answers"] == {CS.IHC_KEY: {
        "rows": [row("CD3", result="pozitivno", order=oid), row("CD20", result="negativno", order=oid)],
        "orders": [oid]}}
    assert not _shown(p.ihc_btn) and text in w.report_text()
    doc = json.loads(export.to_json(w.protocol, w.answers, w.meta()))
    assert doc["addenda"][0]["answers"][CS.IHC_KEY]["rows"][0]["result"] == "pozitivno"
    # „Izmeni izveštaj”: the table is open again, but what the addendum reported is not taken twice
    late = finished(db, u, w.lab_case(), names=("Ki-67",), block="B1")
    said.input_reply = ("dopuna", True)
    w.reopen()
    assert w.status == "draft"
    p.reload(force=True)
    assert CS.ihc_rows(w.answers) == [row("Ki-67", block="B1", order=late)]


def test_addendum_text_changed_keeps_only_the_orders(lab, windows, said, monkeypatch):
    db, u = lab
    said.warning_reply = QMessageBox.Yes
    w = windows(db, u["pat"])
    cid = _open_case(w, "504/26")
    w.finalize()
    oid = finished(db, u, w.lab_case(), names=("CD3",))
    w.lab_panel.reload()
    script(monkeypatch, LR.IhcTableDialog, lambda d: d.ok.click())

    def change(d):
        d.edit.setPlainText(d.edit.toPlainText() + "\nCD3 pozitivan u 40% ćelija.")
        d._ok()
    script(monkeypatch, AddendumDialog, change)
    w.lab_panel.ihc_btn.click()
    [a] = db.addenda(cid)
    assert a["answers"] == {CS.IHC_KEY: {"rows": [], "orders": [oid]}} and a["text"].endswith("40% ćelija.")
    assert not _shown(w.lab_panel.ihc_btn)


def test_addendum_given_up_offers_the_orders_again(lab, windows, said, monkeypatch):
    db, u = lab
    said.warning_reply = QMessageBox.Yes
    w = windows(db, u["pat"])
    cid = _open_case(w, "505/26")
    w.finalize()
    finished(db, u, w.lab_case(), names=("CD3",))
    w.lab_panel.reload()
    script(monkeypatch, LR.IhcTableDialog, lambda d: d.ok.click())
    script(monkeypatch, AddendumDialog, lambda d: d.reject())
    w.lab_panel.ihc_btn.click()
    assert db.addenda(cid) == [] and _shown(w.lab_panel.ihc_btn)


def test_note_field_is_labelled_for_percent_and_intensity(qapp, made):
    d = LR.IhcTableDialog([row("CD3")])
    made.append(d)
    note = d.table.cellWidget(0, LR.NOTE)
    assert isinstance(note, QLineEdit) and d.table.horizontalHeaderItem(LR.NOTE).text() == "Procenat / intenzitet"
    assert note.toolTip() == "Procenat / intenzitet: najviše 80 znakova"
