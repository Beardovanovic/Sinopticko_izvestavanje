"""Range cases, part 2 (v0.80): every number's Makroskopski opis box has its own dictation and „Predlog…”, the
signed text of every box is learned, every number gets its own grossing sheet with its own code, and the
exports carry every box.

The box of a further number is addressed as "gross_description#3" (the item in the box of the range's 3rd
number); the first number's box is the normal answer, so single-number cases do not change."""
import json
import os
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import dictation_learn as L  # noqa: E402
from sinoptik import export, gross, naaccr, wording  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
P = gross.PARTS_KEY
RANGE = "11123-11125/26"
FIRST = "Isečak debelog creva dužine 25 cm. Kalupisano u 5 kaseta."
SECOND = "Limfni čvor 2 cm, sivobeo. Kalupisano u 2 kasete."
THIRD = "Masno tkivo 4 cm. Kalupisano u 1 kasetu."


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture(scope="module")
def colon(protocols):
    return next(p for k, p in protocols.items() if k.startswith("colorectal_res") and gross.applies(p))


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "local_dir", lambda: tmp_path / "lokalno")


def _answers():
    return {"gross_fixative": "formalin", "gross_description": FIRST, "gross_by": "Tina",
            P: [{"num": "11124/26", "gross_description": SECOND, "gross_pieces": 1},
                {"num": "11125/26", "gross_description": THIRD}]}


def _users(db):
    def mk(name, role, **kw):
        return db.users.create(name, name.title(), role, "lozinka-1234", must_change=False, **kw)
    return {"pat": mk("pat", "pathologist"), "teh": mk("teh", "technician", lab="histo")}


def _meta(number=RANGE):
    return {"case_number": number, "patient_id": "P1", "pathologist": ""}


# ---------------------------------------------------------------- box keys (no Qt)
def test_box_keys_address_the_box_of_each_number():
    a = _answers()
    assert gross.box_key("gross_description", 1) == "gross_description"
    assert gross.box_key("gross_description", 3) == "gross_description#3"
    assert gross.split_box_key("gross_description#3") == ("gross_description", 3)
    assert gross.split_box_key("gross_description") == ("gross_description", 1)
    assert gross.split_box_key("gross_description#x") == ("gross_description", 1)
    assert gross.box_value(a, "gross_description") == FIRST
    assert gross.box_value(a, "gross_description#2") == SECOND
    assert gross.box_value(a, "gross_description#3") == THIRD
    assert gross.box_value(a, "gross_description#4") is None
    assert [(pos, num) for pos, num, _ in gross.boxes(a)] == [(1, ""), (2, "11124/26"), (3, "11125/26")]
    view = gross.box_view(a, 2)                       # the case seen from the 2nd box: its own values first
    assert view["gross_description"] == SECOND and view["gross_pieces"] == 1 and view["gross_fixative"] == "formalin"
    assert P not in view and "num" not in view
    assert gross.box_view(a, 1) is a


# ---------------------------------------------------------------- learning
def test_signing_labels_each_box_clip_with_its_own_text(tmp_path, colon, protocols):
    db = CaseDB(tmp_path / "srv" / "sinoptik.db", protocols)
    u = _users(db)
    cid = db.save(None, _meta(), colon, _answers(), "x", "draft", user=u["pat"])
    audio = (0.2 * np.sin(np.linspace(0, 8, 8 * L.SAMPLE_RATE, dtype="float32") * 1382)).astype("float32")
    first = L.save_clip(db, "pat", "gross_description", audio, FIRST, FIRST, [], "m", cid)
    third = L.save_clip(db, "pat", "gross_description#3", audio, THIRD, THIRD, [], "m", cid)
    L.on_signed(db.conn, cid, _answers())
    assert L.clip(db.conn, first).signed_text == FIRST
    assert L.clip(db.conn, third).signed_text == THIRD


def test_every_box_is_learned_and_proposed(tmp_path, colon, protocols):
    db = CaseDB(tmp_path / "w.db", protocols)
    u = _users(db)
    cid = db.save(None, _meta(), colon, {}, "x", "draft", user=u["pat"])
    wording.log_draft(db.conn, cid, "gross#2", colon.id, "pat", "pat", 12, "stats", "Limfni čvor 1 cm.")
    db.save(cid, _meta(), colon, _answers(), "x", "final", user=u["pat"], expected_rev=db.get(cid)["rev"])
    rows = db.conn.execute("SELECT field, masked FROM wording_docs WHERE case_id=? ORDER BY field", (cid,)).fetchall()
    assert [r["field"] for r in rows] == ["gross", "gross#2", "gross#3"]
    assert rows[1]["masked"] == wording.mask(SECOND)
    # the draft inserted into the 2nd box gets the 2nd box's signed text
    log = wording.training_rows(db.conn)
    assert len(log) == 1 and log[0]["field"] == "gross#2" and log[0]["final"] == wording.mask(SECOND)
    # all three are proposals for the gross text of a new case, and their sentences are counted
    drafts = wording.drafts(db.conn, "gross", colon, {}, signer="pat")
    assert len(drafts) == 3
    texts = {p.text for p in wording.phrases(db.conn, "gross", colon.id, signer="pat")}
    assert any("Limfni čvor" in t for t in texts) and any("Masno tkivo" in t for t in texts)
    # signing again replaces all of them; a single number leaves only its own
    db.save(cid, _meta("11123/26"), colon, {"gross_description": FIRST}, "x", "final", user=u["pat"],
            expected_rev=db.get(cid)["rev"])
    assert [r[0] for r in db.conn.execute("SELECT field FROM wording_docs WHERE case_id=?", (cid,))] == ["gross"]


def test_a_left_proposal_mark_in_a_box_names_its_number():
    a = _answers()
    a[P][1]["gross_description"] = "Masno tkivo [___ mm]."
    assert wording.unfilled_fields(None, a) == ["Makroskopski opis (11125/26)"]
    assert wording.unfilled_fields(None, {"gross_description": "Tkivo [___ mm]."}) == ["Makroskopski opis"]


# ---------------------------------------------------------------- grossing sheets
def test_one_grossing_sheet_per_number(colon):
    sheets = gross.gross_sheets(colon, _answers(), RANGE)
    assert [num for num, _ in sheets] == ["11123/26", "11124/26", "11125/26"]
    for (num, lines), text, others in zip(sheets, (FIRST, SECOND, THIRD),
                                          ((SECOND, THIRD), (FIRST, THIRD), (FIRST, SECOND))):
        body = "\n".join(lines)
        assert num in body and text in body and not any(o in body for o in others)
        assert "formalin" in body.lower() and "Tina" in body           # written once: on every sheet
    single = gross.gross_sheets(colon, {"gross_description": FIRST}, "11123/26")
    assert single == [("11123/26", gross.gross_lines(colon, {"gross_description": FIRST}, "11123/26"))]


def test_each_sheet_carries_its_own_code(qapp, tmp_path, monkeypatch):
    from PySide6.QtGui import QPageSize, QPdfWriter
    from sinoptik.ui import casecode as U
    painted = []
    real = U.paint_at_cell
    monkeypatch.setattr(U, "paint_at_cell", lambda p, d, cell, number, *a, **k: painted.append(number)
                        or real(p, d, cell, number, *a, **k))
    wr = QPdfWriter(str(tmp_path / "r.pdf"))
    wr.setPageSize(QPageSize(QPageSize.A4))
    wr.setResolution(150)
    sheets = [("11123/26", "Prvi"), ("11124/26", "Drugi\n" * 200), ("11125/26", "Treći")]
    pages = U.print_gross_sheets(wr, sheets, [("Broj slučaja", RANGE)], whole=RANGE)
    from sinoptik import casecode
    assert pages >= 4 and painted[0] == casecode.content("11123/26") and painted[-1] == casecode.content("11125/26")
    assert painted.count(casecode.content("11124/26")) == pages - 2
    assert (tmp_path / "r.pdf").read_bytes().startswith(b"%PDF")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


# ---------------------------------------------------------------- exports
def test_exports_carry_every_box(colon):
    a = _answers()
    doc = json.loads(export.to_json(colon, a, _meta()))
    rows = [e for e in doc["elements"] if e["item_id"] == "gross_description"]
    assert [(r["number"], r["value"]) for r in rows] == [("11123/26", FIRST), ("11124/26", SECOND),
                                                         ("11125/26", THIRD)]
    ids = [e["item_id"] for e in doc["elements"]]
    assert ids.index("gross_fixative") < ids.index("gross_description") and ids[-1] != "gross_description"
    assert ids.index("gross_by") > max(i for i, x in enumerate(ids) if x == "gross_description")
    hl7 = export.to_hl7(colon, a, _meta())
    assert f"|{THIRD}|" in hl7 and "Makroskopski opis 11125/26" in hl7
    single = json.loads(export.to_json(colon, {"gross_description": FIRST}, _meta("11123/26")))
    assert all("number" not in e for e in single["elements"])
    for lang in ("sr", "en"):
        out = naaccr._rows(colon, a, lang, RANGE)
        boxes = [(s, v) for s, _q, v in out if v in (FIRST, SECOND, THIRD)]
        assert [v for _s, v in boxes] == [FIRST, SECOND, THIRD], lang
        assert boxes[2][0].endswith("11125/26"), lang
        assert [v for _s, _q, v in out].index(THIRD) < [q for _s, q, _v in out].index(
            next(q for _s, q, v in out if v == "Tina")), lang
    assert not any(s.endswith("/26") for s, _q, _v in naaccr._rows(colon, a, "sr", "11123/26"))


# ---------------------------------------------------------------- the form and the window
def test_box_tools_report_their_box_key(qapp, colon):
    from sinoptik.ui.form import ProtocolForm
    a = _answers()
    form = ProtocolForm(colon, a)
    form.set_dictation_visible(False)
    form.set_wording_visible(True)
    form.set_numbers(["11123/26", "11124/26", "11125/26"])
    got = []
    form.wordingRequested.connect(got.append)
    form.dictationCaptured.connect(lambda key, d: got.append((key, d)))
    w3 = form.widget_for("gross_description#3")
    assert w3 is not None and w3.answers is a[P][1] and w3.edit.toPlainText() == THIRD
    assert form.widget_for("gross_description") is form.widgets["gross_description"]
    assert w3.dictation.button.isHidden() and not w3.wording_btn.isHidden()    # as set before the boxes were built
    w3.wording_btn.click()
    w3.dictation.captured.emit({"raw": "x"})
    assert got == ["gross_description#3", ("gross_description#3", {"raw": "x"})]
    assert len(form.dictation_bars()) == 3
    form.set_dictation_visible(True)
    assert not w3.dictation.button.isHidden()


def test_predlog_fills_the_box_it_was_asked_from(qapp, colon, protocols, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtWidgets import QDialog, QMessageBox
    from sinoptik.ui import wording as wui
    from sinoptik.ui.main_window import MainWindow, _ActivityFilter
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    db = CaseDB(tmp_path / "p.db", protocols)
    u = _users(db)
    seen = {}

    def fake_exec(self):
        seen["answers"], seen["fld"] = self.answers, self.fld
        self.result_text, self.mode, self.source = "Masno tkivo [___ mm].", "replace", "stats"
        return QDialog.Accepted
    monkeypatch.setattr(wui.SuggestDialog, "exec", fake_exec)
    w = MainWindow(protocols, db, u["pat"])
    w.settings = QSettings(str(tmp_path / "t.ini"), QSettings.IniFormat)
    try:
        w.f_protocol.setCurrentIndex(w.f_protocol.findData(colon.id, Qt.UserRole))
        w._protocol_changed(0)
        w.f_case.setText(RANGE)
        w.f_pid.setText("P-1")
        box = w.form.widget_for("gross_description#2")
        box.edit.setPlainText("Limfni čvor.")
        w.answers[P][0]["gross_pieces"] = 4
        wui.open_for(w, "gross_description#2")
        assert seen["fld"] == "gross" and seen["answers"]["gross_pieces"] == 4
        assert w.answers[P][0]["gross_description"] == "Masno tkivo [___ mm]."
        assert w.answers.get("gross_description") in (None, "")
        assert w.save("draft")
        log = db.conn.execute("SELECT field FROM wording_log WHERE case_id=?", (w.case_id,)).fetchall()
        assert [r[0] for r in log] == ["gross#2"]
        assert wui.signing_blocked(w) and "11124/26" in warned[-1]
    finally:
        w.dirty = False
        w.close()
        for f in w.findChildren(_ActivityFilter):
            qapp.removeEventFilter(f)


def test_live_refresh_keeps_the_place_in_a_box(qapp, colon, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from sinoptik.ui import live
    from sinoptik.ui.form import ProtocolForm
    win = QWidget()
    win.form = ProtocolForm(colon, _answers(), win)
    win.form.set_numbers(["11123/26", "11124/26", "11125/26"])
    box = win.form.widget_for("gross_description#3")
    monkeypatch.setattr(live.QApplication, "focusWidget", staticmethod(lambda: box.edit))
    monkeypatch.setattr(win, "isActiveWindow", lambda: True)
    place = live._remember_place(win)
    assert place["item"] == "gross_description#3"
    win.form = ProtocolForm(colon, _answers(), win)                  # the form is built anew by the refresh
    win.form.set_numbers(["11123/26", "11124/26", "11125/26"])
    focused = []
    new_box = win.form.widget_for("gross_description#3")
    monkeypatch.setattr(new_box.edit, "setFocus", lambda *a: focused.append(1))
    live._restore_place(win, place)
    assert focused
