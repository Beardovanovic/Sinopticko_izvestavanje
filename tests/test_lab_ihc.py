"""v0.49: immunohistochemistry in the report form – Bojan's rework of 27 Nov 2026.

The real reporting window: an order that is sent gives grey rows by itself (a resident's proposal does not); while
the Imunolab stains (card in „U radu”) the rows say „U procesu IHC bojenja” in red; „Vrati u naručene” takes
that back; „Završeno i predato” unlocks them for the pathologist (and a resident) – result, percent of cells,
intensity and note, as the result asks for them; „Nije moguće” leaves them grey as not done. The preview and the
saved report say it in one line „Imunofenotip: …”. Signing is stopped by an unlocked row without a complete result
and asks about rows still being stained. A signed report offers the orders that finished after signing as an
addendum (IhcAddendumDialog). A draft that still has a v0.38 table takes it over into rows.

The model without Qt, the database table and the migration are in test_ihc_results.py."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import case_sections as CS  # noqa: E402
from sinoptik import ihc as IHC  # noqa: E402
from sinoptik import ihc_store  # noqa: E402

from PySide6.QtWidgets import QMessageBox  # noqa: E402

import sinoptik.ui.lab_orders as LO  # noqa: E402
import sinoptik.ui.lab_results as LR  # noqa: E402
from sinoptik.ui.addenda import AddendumDialog  # noqa: E402
import test_lab_sendout_ui as U  # noqa: E402

# the fixtures and helpers of the send-out tests serve here too
protocols, base, qapp, clock, lab, said, made, strips, windows = (
    U.protocols, U.base, U.qapp, U.clock, U.lab, U.said, U.made, U.strips, U.windows)
script, _shown = U.script, U._shown


def ordered(db, u, case, names=("CD3", "CD20"), block="A3", user="pat") -> int:
    """An immunohistochemistry order of the case, sent to the Imunolab (a proposal when `user` is a resident)."""
    ids = S.add_antibodies(db, u["imu"], names)
    return S.order(db, u[user], S.IHC, case, block=block, antibodies=[ids[n] for n in names])


def finished(db, u, case, names=("CD3", "CD20"), block="A3") -> int:
    oid = ordered(db, u, case, names, block)
    db.lab.take(oid, u["imu"])
    db.lab.finish(oid, u["imu"])
    return oid


def _open_case(w, number):
    w.f_case.setText(number)
    assert w.save("draft")
    return w.case_id


def _rows(w) -> list[LR.IhcRow]:
    return w.ihc_section.list.widgets


def _notices(w) -> list[str]:
    return [r.notice.text() if r.notice.isVisibleTo(w) else "" for r in _rows(w)]


def _pick(combo, code):
    combo.setCurrentIndex(combo.findData(code))


def _fill(row, result, percent=0, intensity="", note=""):
    _pick(row.result, result)
    if percent:
        row.percent.setValue(percent)
    if intensity:
        _pick(row.intensity, intensity)
    if note:
        row.note.setText(note)
        row.note.textEdited.emit(note)


# ================================================================ the rows follow the order
def test_order_gives_grey_rows_that_do_not_ask_for_a_save(lab, windows, said):
    db, u = lab
    w = windows(db, u["pat"])
    _open_case(w, "601/26")
    assert not _shown(w.ihc_section)
    oid = ordered(db, u, w.lab_case())
    w.lab_panel.reload()
    assert _shown(w.ihc_section) and not w.dirty
    assert [(r.base["antibody"], r.base["n"]) for r in _rows(w)] == [("CD3", 1), ("CD20", 2)]
    assert all(r.state == IHC.ORDERED and not r.result.isEnabled() and not r.note.isEnabled() for r in _rows(w))
    assert _notices(w) == [IHC.ORDERED_NOTICE] * 2
    assert w.answers[CS.IHC_KEY]["rows"][0]["order"] == oid
    assert "Imunofenotip" not in w.preview.toPlainText() and said.messages() == []
    # Bojan, 27 Nov: right after the protocol's own sections, before the codes the program adds (Šifre)
    f = w.form
    order = [f.inner_lay.itemAt(i).widget() for i in range(f.inner_lay.count())]
    boxes = {sec.id: box for sec, box in f.boxes}
    codes = [boxes[k] for k in CS.CODE_SECTION_IDS if k in boxes]
    at = order.index(w.ihc_section)
    assert codes and all(order.index(b) == at + 1 for b in codes[:1])
    assert all(order.index(b) < at for k, b in boxes.items() if k not in CS.CODE_SECTION_IDS)


def test_staining_shows_the_red_notice_and_back_to_ordered_takes_it_away(lab, windows, said):
    db, u = lab
    w = windows(db, u["pat"])
    _open_case(w, "602/26")
    oid = ordered(db, u, w.lab_case())
    db.lab.take(oid, u["imu"])                                             # „Preuzmi”: the card is in „U radu”
    w.lab_panel.reload()
    assert [r.state for r in _rows(w)] == [IHC.TAKEN] * 2                   # taken, nothing ticked: grey
    assert all(IHC.TAKEN_NOTICE in t for t in _notices(w))
    assert _rows(w)[0].notice.property("tone") != LR.STAINING_TONE
    db.lab.set_staining(oid, u["imu"], {1: True})                          # first antibody „na bojenju”
    w.lab_panel.reload(force=True)
    assert [r.state for r in _rows(w)] == [IHC.STAINING, IHC.TAKEN]
    assert IHC.STAINING_NOTICE in _notices(w)[0] and IHC.TAKEN_NOTICE in _notices(w)[1]
    assert _rows(w)[0].notice.property("tone") == LR.STAINING_TONE
    assert not any(r.result.isEnabled() for r in _rows(w))
    db.lab.give_back(oid, u["imu"])                                        # „Vrati u naručene”
    w.lab_panel.reload()
    assert _notices(w) == [IHC.ORDERED_NOTICE] * 2


def test_resident_proposal_gives_no_rows_until_the_pathologist_confirms(lab, windows, said):
    db, u = lab
    w = windows(db, u["rez"])
    _open_case(w, "603/26")
    oid = ordered(db, u, w.lab_case(), names=("Ki-67",), user="rez")
    w.lab_panel.reload()
    assert not _shown(w.ihc_section) and CS.IHC_KEY not in w.answers
    db.lab.confirm(oid, u["pat"])
    w.lab_panel.reload(force=True)
    assert [r.base["antibody"] for r in _rows(w)] == ["Ki-67"] and _rows(w)[0].state == IHC.ORDERED


def test_finished_order_unlocks_and_the_fields_follow_the_result(lab, windows, said):
    db, u = lab
    w = windows(db, u["pat"])
    cid = _open_case(w, "604/26")
    oid = finished(db, u, w.lab_case(), names=("CD30", "CK20", "ER"))
    w.lab_panel.reload()
    cd30, ck20, er = _rows(w)
    assert all(r.state == IHC.DONE and r.result.isEnabled() for r in _rows(w)) and _notices(w) == ["", "", ""]
    _pick(cd30.result, "fokalno")                                          # partial: percent and intensity
    assert cd30.percent.isEnabled() and cd30.intensity.isEnabled() and "procenat" in cd30.notice.text()
    _pick(ck20.result, "negativan")                                        # negative: neither is asked
    assert not ck20.percent.isVisibleTo(w) and not ck20.intensity.isVisibleTo(w)
    _pick(er.result, "pozitivan")                                          # positive: percent optional
    assert er.percent.isEnabled() and IHC.missing(er.value()) == ["intenzitet"]
    cd30.percent.setValue(20)
    _pick(cd30.intensity, "slab")
    _pick(er.intensity, "jak")
    _fill(er, "pozitivan", note="nuklearno")
    assert w.dirty and cd30.notice.text() == ""
    line = "Imunofenotip: ER pozitivan (jak, nuklearno); CD30 fokalno pozitivan (20%, slab); CK20 negativan."
    assert line in w.preview.toPlainText()
    assert w.save("draft")
    saved = db.get(cid)
    assert line in saved["report_text"] and saved["answers"][CS.IHC_KEY]["orders"] == [oid]
    stored = ihc_store.results(db.conn, cid)
    assert stored[(oid, 1)]["result"] == "fokalno" and stored[(oid, 1)]["percent"] == 20
    assert stored[(oid, 1)]["set_by"] == "pat" and stored[(oid, 1)]["source"] == "report"
    assert stored[(oid, 3)]["note"] == "nuklearno" and said.messages() == []


def test_order_the_laboratory_could_not_do_stays_grey(lab, windows, said):
    db, u = lab
    w = windows(db, u["pat"])
    _open_case(w, "605/26")
    oid = ordered(db, u, w.lab_case(), names=("CD3",))
    db.lab.take(oid, u["imu"])
    db.lab.impossible(oid, u["imu"], "nema tkiva u kalupu")
    w.lab_panel.reload()
    [r] = _rows(w)
    assert r.state == IHC.NOT_DONE and not r.result.isEnabled()
    assert r.notice.text() == f"{IHC.NOT_DONE_NOTICE}: nema tkiva u kalupu"


def test_cancelled_order_takes_its_rows_away(lab, windows, said):
    db, u = lab
    w = windows(db, u["pat"])
    _open_case(w, "606/26")
    oid = ordered(db, u, w.lab_case(), names=("CD3",))
    w.lab_panel.reload()
    assert len(_rows(w)) == 1
    db.lab.cancel(oid, u["pat"])
    w.lab_panel.reload()
    assert _rows(w) == [] and not _shown(w.ihc_section) and CS.IHC_KEY not in w.answers


def test_same_antibody_ordered_twice_gives_two_rows(lab, windows, said):
    db, u = lab
    w = windows(db, u["pat"])
    _open_case(w, "607/26")
    first = finished(db, u, w.lab_case(), names=("CD20",), block="A1")
    second = finished(db, u, w.lab_case(), names=("CD20",), block="B2")
    w.lab_panel.reload()
    a, b = _rows(w)
    assert (a.base["order"], b.base["order"]) == (first, second)
    _fill(a, "pozitivan", intensity="jak")
    _fill(b, "negativan")
    assert ("Imunofenotip (kalup A1): CD20 pozitivan (jak).\nImunofenotip (kalup B2): CD20 negativan."
            in w.preview.toPlainText())


def test_resident_fills_the_rows_of_a_draft(lab, windows, said):
    db, u = lab
    w = windows(db, u["rez"])
    _open_case(w, "608/26")
    oid = ordered(db, u, w.lab_case(), names=("CD3",), user="rez")
    db.lab.confirm(oid, u["pat"])
    db.lab.take(oid, u["imu"])
    db.lab.finish(oid, u["imu"])
    w.lab_panel.reload(force=True)
    [r] = _rows(w)
    assert r.result.isEnabled()
    _fill(r, "neinterpretabilan")
    assert w.save("draft") and "Imunofenotip: CD3 neinterpretabilan." in db.get(w.case_id)["report_text"]


def test_case_a_colleague_holds_shows_the_rows_locked(lab, windows, said):
    db, u = lab
    w = windows(db, u["pat"])
    _open_case(w, "609/26")
    finished(db, u, w.lab_case(), names=("CD3",))
    w.lab_panel.reload()
    w.lock_holder = {"username": "pat2", "display": "dr Jelena Jovanović", "host": "PC2", "since": ""}
    w._apply_status()
    assert not _rows(w)[0].result.isEnabled()


def test_stand_in_window_gets_rows_too(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["pat"])
    oid = finished(db, u, case, names=("CD3",))
    p = strips(db, u["pat"], case)
    rows = IHC.rows_of(p.win.answers[CS.IHC_KEY])
    assert [(r["antibody"], r["order"], r["n"]) for r in rows] == [("CD3", oid, 1)] and not p.win.dirty
    assert not _shown(p.ihc_btn)                                           # a draft: the rows are in the form


# ================================================================ signing
def test_signing_is_stopped_by_an_unlocked_row_without_a_result(lab, windows, said):
    db, u = lab
    w = windows(db, u["pat"])
    cid = _open_case(w, "610/26")
    finished(db, u, w.lab_case(), names=("CD3", "CD20"))                    # the strip has not ticked yet
    w.finalize()
    assert said.warnings[0].startswith("Imunohistohemija: izveštaj se ne može finalizovati")
    assert "• CD3: nedostaje rezultat" in said.warnings[0] and "Neinterpretabilan" in said.warnings[0]
    assert db.get(cid)["status"] == "draft"
    a, b = _rows(w)
    _fill(a, "mrljasto", intensity="umeren")                               # the percent is still missing
    said.warnings.clear()
    w.finalize()
    assert "CD3: nedostaje procenat ćelija" in said.warnings[0] and db.get(cid)["status"] == "draft"
    a.percent.setValue(30)
    _fill(b, "negativan")
    said.warnings.clear()
    said.warning_reply = QMessageBox.Yes                                   # „Nepotpun izveštaj”
    w.finalize()
    assert db.get(cid)["status"] == "final"
    assert "Imunofenotip: CD3 mrljasto pozitivan (30%, umeren); CD20 negativan." in db.get(cid)["report_text"]


def test_signing_while_staining_asks_and_leaves_those_antibodies_out(lab, windows, said):
    db, u = lab
    w = windows(db, u["pat"])
    cid = _open_case(w, "611/26")
    done = finished(db, u, w.lab_case(), names=("CK7",))
    late = ordered(db, u, w.lab_case(), names=("p63",), block="B1")
    db.lab.take(late, u["imu"])
    w.lab_panel.reload()
    _fill(_rows(w)[0], "pozitivan", intensity="jak")
    said.question_reply = QMessageBox.No
    said.warning_reply = QMessageBox.Yes
    w.finalize()
    assert any("još nije završena za: p63" in q for q in said.questions) and db.get(cid)["status"] == "draft"
    said.question_reply = QMessageBox.Yes
    w.finalize()
    text = db.get(cid)["report_text"]
    assert db.get(cid)["status"] == "final" and "Imunofenotip (kalup A3): CK7 pozitivan (jak)." in text \
        and "p63" not in text
    assert db.get(cid)["answers"][CS.IHC_KEY]["orders"] == [done]


# ================================================================ a signed report: the addendum
def test_order_finished_after_signing_goes_as_an_addendum(lab, windows, said, monkeypatch):
    db, u = lab
    said.warning_reply = QMessageBox.Yes
    w = windows(db, u["pat"])
    cid = _open_case(w, "612/26")
    w.finalize()
    assert db.get(cid)["status"] == "final"
    oid = finished(db, u, w.lab_case(), names=("CD3", "CD20"))
    p = w.lab_panel
    p.reload()
    assert _shown(p.ihc_btn) and p.ihc_btn.text() == "Imunohistohemija – dodatak…"

    def fill(d):
        a, b = d.list.widgets
        _fill(a, "pozitivan", intensity="jak", percent=90)
        d._ok()                                                            # CD20 has no result yet: stays open
        assert d.result() == 0 and "CD20 – rezultat" in d.problem.text()
        _fill(b, "negativan")
        d._ok()
    script(monkeypatch, LR.IhcAddendumDialog, fill)
    opened = script(monkeypatch, AddendumDialog, lambda d: d._ok())
    p.ihc_btn.click()
    line = "Imunofenotip: CD3 pozitivan (jak, 90%); CD20 negativan."
    assert opened[0].edit.toPlainText() == line
    [a] = db.addenda(cid)
    assert a["text"] == line and a["answers"][CS.IHC_KEY]["orders"] == [oid]
    stored = ihc_store.results(db.conn, cid)
    assert stored[(oid, 1)]["source"] == "addendum" and stored[(oid, 1)]["percent"] == 90
    assert not _shown(p.ihc_btn) and line in w.report_text()


def test_addendum_given_up_offers_the_orders_again(lab, windows, said, monkeypatch):
    db, u = lab
    said.warning_reply = QMessageBox.Yes
    w = windows(db, u["pat"])
    cid = _open_case(w, "613/26")
    w.finalize()
    finished(db, u, w.lab_case(), names=("CD3",))
    w.lab_panel.reload()

    def fill(d):
        _fill(d.list.widgets[0], "negativan")
        d._ok()
    script(monkeypatch, LR.IhcAddendumDialog, fill)
    script(monkeypatch, AddendumDialog, lambda d: d.reject())
    w.lab_panel.ihc_btn.click()
    assert db.addenda(cid) == [] and _shown(w.lab_panel.ihc_btn)


def test_resident_leaves_the_addendum_to_the_pathologist(lab, strips, said):
    db, u = lab
    case = S.new_case(db, u["rez"])
    finished(db, u, case, names=("CD3",))
    p = strips(db, u["rez"], case)
    p.win.status = "final"
    p.edit_ihc()
    assert said.warnings == [LO.TO_PATHOLOGIST]


# ================================================================ a draft of v0.38
def test_draft_with_a_v038_table_takes_it_over(lab, windows, said):
    db, u = lab
    w = windows(db, u["pat"])
    cid = _open_case(w, "614/26")
    oid = finished(db, u, w.lab_case(), names=("CD3", "CD20"))
    old = {"rows": [{"block": "A3", "antibody": "CD3", "clone": "", "result": "pozitivno", "note": "40%",
                     "order": oid},
                    {"block": "A3", "antibody": "CD20", "clone": "", "result": "negativno", "note": "", "order": oid}],
           "orders": [oid]}
    w.answers[CS.IHC_KEY] = old                                            # as an amended v0.38 report has it
    w.lab_panel.reload(force=True)
    value = w.answers[CS.IHC_KEY]
    assert IHC.is_v2(value)
    assert [(r["antibody"], r["n"], r["result"], r["note"]) for r in IHC.rows_of(value)] == [
        ("CD3", 1, "pozitivan", "40%"), ("CD20", 2, "negativan", "")]
    assert _rows(w)[0].value()["result"] == "pozitivan" and IHC.missing(_rows(w)[0].value()) == ["intenzitet"]
    assert db.get(cid)["status"] == "draft"


def test_section_is_not_in_the_gross_view(lab, windows, said):
    db, u = lab
    w = windows(db, u["pat"])
    _open_case(w, "615/26")
    ordered(db, u, w.lab_case(), names=("CD3",))
    w.lab_panel.reload()
    assert _shown(w.ihc_section)
    w.form.set_filter({"gross_description"})
    w.refresh_ihc()
    assert not _shown(w.ihc_section)
