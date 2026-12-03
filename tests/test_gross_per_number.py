"""A range of protocol numbers gets one Makroskopski opis per number (Bojan, 2 Dec 2026).

11123-11128/26 holds six containers. The case shows one box of the Makroskopski opis for every number, each
headed with its number, and the report prints them one after another under their numbers. The first number's box
is the section's own answers, so a range case saved before keeps its single text there and a single number does not
change at all. Fiksacija and „Makroskopski opis uradio/la” stay once for the range."""
import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import gross  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
P = gross.PARTS_KEY


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture(scope="module")
def colon(protocols):
    return next(p for k, p in protocols.items() if k.startswith("colorectal_res") and gross.applies(p))


def _gross_block(text: str) -> str:
    """The section MAKROSKOPSKI OPIS of a report text, up to the next section."""
    start = text.index("MAKROSKOPSKI OPIS")
    rest = text[start:].split("\n\n")
    out = [rest[0]]
    for chunk in rest[1:]:
        head = chunk.split("\n", 1)[0]
        if head.isupper() and "/" not in head:
            break
        out.append(chunk)
    return "\n\n".join(out).strip()


# ---------------------------------------------------------------- what repeats (no Qt)
def test_every_number_has_the_whole_box_but_fixation_and_who_grossed(colon):
    ids = [it.id for it in gross.part_items(colon)]
    assert "gross_description" in ids and "gross_cassettes" in ids and "gross_label" in ids
    assert "gross_dimensions" in ids and "gross_weight" in ids and "gross_ink" in ids
    assert "gross_fixative" not in ids and "gross_by" not in ids
    assert all(i.startswith("gross_") for i in ids)          # the protocol's own grossing elements stay once


def test_range_numbers(colon, protocols):
    assert gross.range_numbers(colon, "11123-11125/26") == ["11123/26", "11124/26", "11125/26"]
    assert gross.range_numbers(colon, "11123/26") == []
    assert gross.range_numbers(colon, "nije broj") == []
    no_gross = next(p for p in protocols.values() if not any(s.id == gross.SECTION_ID for s in p.sections))
    assert gross.range_numbers(no_gross, "11123-11125/26") == []


# ---------------------------------------------------------------- the report
def test_report_prints_the_boxes_one_after_another_under_their_numbers(colon):
    a = {"gross_fixative": "formalin", "gross_description": "Prvi uzorak.", "gross_cassettes": "A1",
         "gross_by": "Tina Tehničar",
         P: [{"num": "11124/26", "gross_label": "Posuda 2", "gross_description": "Drugi uzorak."},
             {"num": "11125/26"},
             {"num": "11126/26", "gross_description": "Četvrti."}]}
    text = colon.render_text(a, {"case_number": "11123-11126/26"})
    block = _gross_block(text)
    assert block.split("\n") == [
        "MAKROSKOPSKI OPIS", "Fiksacija: 10% puferisani formalin", "",
        "11123/26", "Opis (presek, tumor, okolno tkivo): Prvi uzorak.", "Ključ kaseta: A1", "",
        "11124/26", "Oznaka na posudi / uputu: Posuda 2", "Opis (presek, tumor, okolno tkivo): Drugi uzorak.", "",
        "11126/26", "Opis (presek, tumor, okolno tkivo): Četvrti.", "",       # 11125/26 is empty: left out
        "Makroskopski opis uradio/la: Tina Tehničar"]
    assert text.count("MAKROSKOPSKI OPIS") == 1


def test_a_single_number_prints_exactly_as_before(colon):
    a = {"gross_description": "Segment kolona.", "gross_cassettes": "A1-A4"}
    one = colon.render_text(a, {"case_number": "500/26"})
    assert "500/26\nOpis" not in one
    # what the report was before the change: the section as the protocol renders it
    assert "MAKROSKOPSKI OPIS\nOpis (presek, tumor, okolno tkivo): Segment kolona.\nKljuč kaseta: A1-A4" in one


def test_an_old_range_case_keeps_its_text_in_the_first_numbers_box(colon):
    """Bojan's answer 3: no migration – the single gross text of a range saved before is the first box."""
    a = {"gross_description": "Tri komadića sluznice."}
    text = colon.render_text(a, {"case_number": "110-112/26"})
    assert "MAKROSKOPSKI OPIS\n110/26\nOpis (presek, tumor, okolno tkivo): Tri komadića sluznice." in text
    assert "111/26" not in text and "112/26" not in _gross_block(text)


def test_an_item_switched_off_in_the_report_is_off_in_every_box(colon):
    a = {"gross_label": "A", "gross_description": "x", "_excluded": ["gross_label"],
         P: [{"num": "11/26", "gross_label": "B", "gross_description": "y"}]}
    text = colon.render_text(a, {"case_number": "10-11/26"})
    assert "Oznaka na posudi" not in text and "Opis (presek, tumor, okolno tkivo): y" in text
    sheet = gross.gross_lines(colon, a, "10-11/26")           # the sheet goes with the material: everything
    assert "Oznaka na posudi / uputu: A" in sheet and "Oznaka na posudi / uputu: B" in sheet


def test_gross_sheet_has_every_number(colon):
    a = {"gross_description": "prvi", "tumor_site": None, P: [{"num": "11/26", "gross_description": "drugi"}]}
    lines = gross.gross_lines(colon, a, "10-11/26")
    assert lines[:6] == ["MAKROSKOPSKI OPIS", "10/26", "Opis (presek, tumor, okolno tkivo): prvi", "", "11/26",
                         "Opis (presek, tumor, okolno tkivo): drugi"]
    assert gross.gross_lines(colon, {"gross_description": "prvi"}, "10/26") == \
        gross.gross_lines(colon, {"gross_description": "prvi"})       # one number: as before


def test_ex_tempore_report_is_unchanged(colon):
    a = {"gross_description": "Smrznut isečak.", "_ex_tempore": {"active": True, "text": "Benigno."}}
    assert "\n500/26\n" not in colon.render_text(a, {"case_number": "500/26"})


# ---------------------------------------------------------------- keeping the boxes
def test_sync_parts_grows_and_renumbers_by_place():
    a = {}
    assert gross.sync_parts(a, ["1/26"]) == [] and P not in a
    shown = gross.sync_parts(a, ["1/26", "2/26", "3/26"])
    assert shown == [{"num": "2/26"}, {"num": "3/26"}] and a[P] is not None
    a[P][0]["gross_description"] = "drugi"
    shown = gross.sync_parts(a, ["7/26", "8/26", "9/26"])     # a corrected range keeps the texts by place
    assert shown[0] == {"num": "8/26", "gross_description": "drugi"} and shown[1]["num"] == "9/26"
    shown = gross.sync_parts(a, ["7/26", "8/26"])             # shorter: the box past the end is kept until saving
    assert len(shown) == 1 and len(a[P]) == 2


def test_shrinking_a_range_refuses_while_a_dropped_box_has_text():
    a = {P: [{"num": "11/26", "gross_description": "drugi"}, {"num": "12/26"}]}
    assert gross.parts_error(a, ["10/26", "11/26", "12/26"], "10-12/26") == ""
    assert gross.parts_error(a, ["10/26", "11/26"], "10-11/26") == ""         # 12/26 has nothing
    why = gross.parts_error(a, ["10/26"], "10/26")
    assert "11/26" in why and "10/26" in why and "12/26" not in why
    gross.trim_parts(a, ["10/26", "11/26"])
    assert a[P] == [{"num": "11/26", "gross_description": "drugi"}]
    a[P][0].pop("gross_description")
    gross.trim_parts(a, ["10/26"])
    assert P not in a


def test_protocol_change_keeps_every_box(protocols, colon):
    biopsy = next(p for p in protocols.values() if p.kind == "Biopsija" and gross.applies(p))
    a = {"gross_description": "prvi", "gross_weight": 250,
         P: [{"num": "11/26", "gross_description": "drugi", "gross_weight": 120, "tumor_site": "x"}]}
    kept = gross.kept(a, biopsy)
    assert kept["gross_description"] == "prvi" and kept[P] == [{"num": "11/26", "gross_description": "drugi"}]
    assert P not in gross.kept({P: [{"num": "11/26"}]}, colon)               # empty boxes are not carried


# ---------------------------------------------------------------- the database
def test_saved_range_case_keeps_its_boxes_and_finds_every_number(protocols, colon, tmp_path):
    db = CaseDB(tmp_path / "t.db", protocols)
    a = {"gross_description": "prvi", P: [{"num": "11/26", "gross_description": "drugi deo kolona"}]}
    meta = {"case_number": "10-11/26", "patient_id": "P-1", "pathologist": ""}
    cid = db.save(None, meta, colon, a, colon.render_text(a, meta))
    got = db.get(cid)
    assert got["answers"][P] == a[P]
    assert [r["id"] for r in db.numbered_cases("11/26")] == [cid]
    assert cid in {r["id"] for r in db.search("drugi deo kolona")}     # the full text knows every box


def test_ex_tempore_shares_only_the_first_box(protocols, colon, tmp_path):
    from sinoptik import frozen
    db = CaseDB(tmp_path / "t.db", protocols)
    et_a = {"gross_description": "ET materijal", "_ex_tempore": {"active": True, "text": "Benigno."}}
    meta = {"case_number": "500/26", "patient_id": "P-1", "pathologist": "", "et_stage": frozen.STAGE_FINDING}
    et = db.save(None, meta, colon, et_a, colon.render_text(et_a, meta), "final")
    reg = db.create_linked_case(et, "501-502/26", colon)
    r = db.get(reg)
    a = {**r["answers"], P: [{"num": "502/26", "gross_description": "drugi kontejner"}]}
    a["gross_description"] = "ET materijal, dopunjeno"
    rmeta = {"case_number": "501-502/26", "patient_id": "P-1", "pathologist": ""}
    db.save(reg, rmeta, colon, a, colon.render_text(a, rmeta), expected_rev=r["rev"])
    et_now = db.get(et)["answers"]
    assert et_now["gross_description"] == "ET materijal, dopunjeno" and P not in et_now
    assert db.get(reg)["answers"][P][0]["gross_description"] == "drugi kontejner"
    assert frozen.gross_answers(colon, et_now)                       # still the ET's own section


# ---------------------------------------------------------------- the form (Qt)
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _heads(form):
    from PySide6.QtWidgets import QLabel
    return [lab.text() for lab in form.findChildren(QLabel, "subHeader") if not lab.isHidden() and lab.text()
            and "/" in lab.text()]


def test_form_shows_one_box_per_number_headed_with_its_number(qapp, colon):
    from sinoptik.ui.form import ProtocolForm
    a = {"gross_description": "prvi"}
    form = ProtocolForm(colon, a)
    form.set_numbers(["11123/26"])
    assert form.part_blocks == [] and _heads(form) == []
    form.set_numbers(["11123/26", "11124/26", "11125/26"])
    assert len(form.part_blocks) == 2 and _heads(form) == ["11123/26", "11124/26", "11125/26"]
    # the further boxes write into their own dict; dictation and „Predlog…” there too (v0.80), no „u izveštaju”
    w = next(x for x in form.part_blocks[0]._items if x.item.id == "gross_description")
    assert w.dictation is not None and w.wording_btn is not None and w.key == "gross_description#2"
    assert w.in_report.isHidden()
    seen = []
    form.changed.connect(lambda: seen.append(1))
    w.edit.setPlainText("drugi kontejner")
    assert a[P][0] == {"num": "11124/26", "gross_description": "drugi kontejner"} and seen
    assert a["gross_description"] == "prvi"
    assert {x.item.id for x in form.part_blocks[0]._items} == gross.part_ids(colon)
    # Fiksacija and who grossed: once, the further boxes sit before „uradio/la”
    lay = form._gross_layout
    assert lay.indexOf(form.widgets["gross_fixative"]) < lay.indexOf(form._first_head) \
        < lay.indexOf(form.widgets["gross_description"]) < lay.indexOf(form.part_blocks[0]) \
        < lay.indexOf(form.part_blocks[1]) < lay.indexOf(form.widgets["gross_by"])
    # a shorter range drops the box from the form, the text stays until saving decides
    form.set_numbers(["11123/26", "11124/26"])
    assert len(form.part_blocks) == 1 and len(a[P]) == 2
    form.set_read_only(True)
    assert not form.part_widgets[0].isEnabled()
    form.set_numbers(["11123/26", "11124/26", "11125/26"])
    assert all(not x.isEnabled() for x in form.part_widgets)
    form.set_filter(gross.gross_ids(colon))                  # the Makroskopski opis view keeps the boxes
    assert not form.part_blocks[0].isHidden()
    form.set_filter({"tumor_site"})
    assert form.part_blocks[0].isHidden()


@pytest.fixture
def window(qapp, protocols, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui.main_window import MainWindow, _ActivityFilter
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: asked.append(a[2]))
    made = []
    monkeypatch.setattr(MainWindow, "_save_conflict", lambda self, reason, text: asked.append("SUKOB " + reason))

    def make(db, user=None):
        w = MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"t{len(made)}.ini"), QSettings.IniFormat)
        w.asked = asked
        made.append(w)
        return w
    yield make
    for w in made:
        w.dirty = False
        w.close()
        for f in w.findChildren(_ActivityFilter):
            qapp.removeEventFilter(f)


def test_window_boxes_follow_the_number_and_saving_guards_a_dropped_box(window, protocols, colon, tmp_path):
    from PySide6.QtCore import Qt
    db = CaseDB(tmp_path / "w.db", protocols)
    pat = db.users.create("pat", "Petar Patolog", "pathologist", "lozinka-1234", title="dr", must_change=False)
    w = window(db, pat)
    w.f_protocol.setCurrentIndex(w.f_protocol.findData(colon.id, Qt.UserRole))
    w._protocol_changed(0)
    w.f_case.setText("11123-11125/26")
    w.f_pid.setText("P-9")
    assert len(w.form.part_blocks) == 2
    box = next(x for x in w.form.part_blocks[1]._items if x.item.id == "gross_description")
    box.edit.setPlainText("treći kontejner")
    w.answers["gross_description"] = "prvi kontejner"
    assert w.save("draft")
    cid = w.case_id
    saved = db.get(cid)
    assert saved["answers"][P][1]["gross_description"] == "treći kontejner"
    assert "11125/26\nOpis (presek, tumor, okolno tkivo): treći kontejner" in saved["report_text"]
    # opening it again rebuilds the boxes from the stored answers
    w.new_case(ask=False)
    assert w.form.part_blocks == []
    w.open_case(cid)
    assert len(w.form.part_blocks) == 2 and _heads(w.form) == ["11123/26", "11124/26", "11125/26"]
    box = next(x for x in w.form.part_blocks[1]._items if x.item.id == "gross_description")
    assert box.edit.toPlainText() == "treći kontejner"
    # 11125/26 has text: the range may not lose it
    w.f_case.setText("11123-11124/26")
    w.asked.clear()
    assert not w.save("draft")
    assert any("11125/26" in m for m in w.asked)
    assert json.loads(db.conn.execute("SELECT answers FROM cases WHERE id=?", (cid,)).fetchone()[0])[P][1]
    # without the text it may
    w.f_case.setText("11123-11125/26")
    box = next(x for x in w.form.part_blocks[1]._items if x.item.id == "gross_description")
    box.edit.setPlainText("")
    w.f_case.setText("11123-11124/26")
    w.asked.clear()
    assert w.save("draft"), w.asked
    assert len(db.get(cid)["answers"][P]) == 1


def test_technician_writes_the_box_of_every_number(protocols, colon, tmp_path):
    """The laboratory technician writes only the Makroskopski opis – the boxes of further numbers are part of it."""
    from sinoptik.auth import AuthError
    db = CaseDB(tmp_path / "t.db", protocols)
    teh = db.users.create("teh", "Tina Tehničar", "technician", "lozinka-1234", must_change=False, lab="histo")
    meta = {"case_number": "20-21/26", "patient_id": "P-1", "pathologist": ""}
    a = {"gross_description": "prvi", P: [{"num": "21/26", "gross_description": "drugi"}]}
    cid = db.save(None, meta, colon, a, "", user=teh)
    got = db.get(cid)
    a2 = {**got["answers"], P: [{"num": "21/26", "gross_description": "drugi, dopunjeno"}]}
    db.save(cid, {**meta, "assigned_to": got["assigned_to"]}, colon, a2, "", user=teh, expected_rev=got["rev"])
    assert db.get(cid)["answers"][P][0]["gross_description"] == "drugi, dopunjeno"
    other = next(it.id for it in colon.items() if it.id not in gross.gross_ids(colon))
    got = db.get(cid)
    with pytest.raises(AuthError):              # anything else of the report stays the pathologist's
        db.save(cid, {**meta, "assigned_to": got["assigned_to"]}, colon, {**got["answers"], other: "x"}, "",
                user=teh, expected_rev=got["rev"])
