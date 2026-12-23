"""Fix group 2, third A of the code review of v0.152.1 (signed report text): C60, C38 with CY1, C63, C65, SO1, SC1,
OW5, L3, L4, L5, the C62 guard of „Sačuvaj” and „Finalizuj”, and the quiet save from the lock screen.

The coordinator's decisions: (1) a final report is always shown, copied and exported from the stored signed text;
(2) the cytology switches sit in the Administrator's menu, off by default, and change only reports signed after;
(3) a refused „Finalizuj” leaves no signature line, a draft copied out carries „NACRT”; (4) no live reload under
the sign-out questions or the password, fixation times read again just before signing; (5) the records of a
signature are written in its transaction; (6) an advisory check never blocks; (7) a signed LI-RADS / O-RADS form
shows the signed category, a note when today's differs; (8) the ex tempore stage is no change of the content.
Made-up data only."""
import os
import re
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import cyto, live  # noqa: E402
from sinoptik.db import CaseDB, ConflictError  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402
from tests.test_engine import BREAST  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PROTO = "breast_invasive_res"
SIGNED = re.compile(r"^Elektronski potpisao: ", re.M)


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def _users(db):
    mk = lambda n, full, role: db.users.create(n, full, role, "lozinka-1234", title="dr", must_change=False)
    return {"admin": mk("admin", "Ana Admin", "admin"), "pat": mk("pat", "Petar Patolog", "pathologist"),
            "teh": mk("teh", "Tea Druga", "pathologist")}


@pytest.fixture()
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "s.db", protocols)
    return db, _users(db)


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def window(qapp, protocols, monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMessageBox
    import sinoptik.ui.main_window as MW
    from sinoptik.ui import communications as comm_ui
    asked = []
    answers = {}                                   # title -> the button a question gets (default Yes)

    def question(parent, title, text, *a, **k):
        asked.append(title)
        return answers.get(title, QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "question", question)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a[1]) or QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: asked.append(a[1]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: asked.append(a[1]))
    monkeypatch.setattr(MW, "confirm_password", lambda *a, **k: True)
    made = []

    def make(db, user):
        w = MW.MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"w{len(made)}.ini"), QSettings.IniFormat)
        w.asked, w.answers_for = asked, answers
        made.append(w)
        return w
    yield make
    for w in made:
        comm_ui.close_offer(w)
        w.dirty = False
        w._locked = True                           # closes without questions
        w.close()
        for f in w.findChildren(MW._ActivityFilter):
            QApplication.instance().removeEventFilter(f)


def _new(w, number, pid="P-1", proto=PROTO):
    from PySide6.QtCore import Qt
    w.new_case(ask=False)
    w.f_protocol.setCurrentIndex(w.f_protocol.findData(proto, Qt.UserRole))
    w._protocol_changed(0)
    w.f_case.setText(number)
    w.f_pid.setText(pid)


# ---------------------------------------------------------------- C60 and decision 3
def test_a_refused_finalize_leaves_no_signature_line(window, env, protocols):
    """The review's c60_demo: a slip to the number of another case, „Sačuvati ipak?” – Ne."""
    db, u = env
    db.save(None, {"case_number": "500/26", "patient_id": "P-1"}, protocols[PROTO], {}, "Tekst.", "draft", user=u["pat"])
    w = window(db, u["pat"])
    _new(w, "500/26", "P-2")
    w.answers_for["Broj slučaja već postoji"] = 2           # anything but Yes
    w.finalize()
    assert w.case_id is None and w.status == "draft" and "signature" not in w.case_row
    assert not SIGNED.search(w.report_text())
    w.f_case.setText("501/26")
    assert w.save("draft")
    row = db.get(w.case_id)
    assert row["status"] == "draft" and not SIGNED.search(row["report_text"] or "")
    assert not w.report_text().startswith("NACRT")                            # the preview stays as it was
    w.copy_report(silent=True)                                                # copied out: marked as a draft
    from PySide6.QtGui import QGuiApplication
    assert QGuiApplication.clipboard().text().startswith("NACRT – izveštaj nije potpisan")


def test_engine_prints_the_signature_only_for_a_final_case(protocols):
    p = protocols[PROTO]
    meta = {"case_number": "1/26", "signature": "Elektronski potpisao: dr X, 01.12.2026. 10:00"}
    assert not SIGNED.search(p.render_text(BREAST, {**meta, "status": "draft"}))
    assert not SIGNED.search(p.render_text(BREAST, meta))
    assert SIGNED.search(p.render_text(BREAST, {**meta, "status": "final"}))


def test_signed_case_has_its_signature_and_no_draft_mark(window, env):
    db, u = env
    w = window(db, u["pat"])
    _new(w, "502/26")
    w.answers.update(BREAST)
    w.finalize()
    row = db.get(w.case_id)
    assert row["status"] == "final" and SIGNED.search(row["report_text"])
    assert not w.report_text(draft_mark=True).startswith("NACRT") and SIGNED.search(w.report_text())


# ---------------------------------------------------------------- C38, CY1 and decisions 1 and 2
def test_signed_report_is_shown_and_exported_as_signed(window, env, protocols, tmp_path, monkeypatch):
    db, u = env
    cid = db.save(None, {"case_number": "510/26", "patient_id": "P-5"}, protocols[PROTO], dict(BREAST),
                  "TEKST KAKO JE POTPISAN\nElektronski potpisao: dr Petar Patolog\n", "final", user=u["pat"])
    w = window(db, u["pat"])
    w.open_case(cid)
    assert w.report_text().startswith("TEKST KAKO JE POTPISAN")              # never a new rendering
    assert w.preview.toPlainText().startswith("TEKST KAKO JE POTPISAN")
    import json
    from PySide6.QtWidgets import QFileDialog
    out = tmp_path / "x.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    w.export_json()
    assert json.loads(out.read_text(encoding="utf-8"))["report_text"].startswith("TEKST KAKO JE POTPISAN")


def test_cytology_switch_changes_no_signed_report(window, env, protocols):
    """The review's cyto_switch: the same answers render differently with the switches on and off; a signed
    cytology report keeps the text it was signed with whatever the Administrator sets later."""
    db, u = env
    p = protocols["cy_thyroid"]
    w = window(db, u["pat"])
    try:
        _new(w, "520/26", proto="cy_thyroid")
        w.answers[cyto.CATEGORY_ITEM] = "vi" if any(o.id == "vi" for it in p.items() if it.id == cyto.CATEGORY_ITEM
                                                    for o in it.options) else w.answers.get(cyto.CATEGORY_ITEM)
        w.finalize()
        cid = w.case_id
        signed = db.get(cid)["report_text"]
        assert db.get(cid)["status"] == "final"
        for key in cyto.ENABLED:
            cyto.ENABLED[key] = True
        cyto.apply(p)
        w.new_case(ask=False)
        w.open_case(cid)
        assert w.report_text().split("\n\n")[0] == signed.split("\n\n")[0]
        assert w.report_text().rstrip().endswith(signed.rstrip()) or signed.rstrip() in w.report_text()
    finally:
        for key in cyto.ENABLED:
            cyto.ENABLED[key] = False
        cyto.apply(p)


def test_cytology_switches_are_in_the_administrators_menu(window, env):
    from sinoptik.ui import cyto_settings
    db, u = env
    w = window(db, u["admin"])
    texts = [a.text() for a in w.settings_menu.actions()]
    assert cyto_settings.MENU_TEXT in texts
    assert db.setting(cyto.ROM_KEY) is None and db.setting(cyto.ICD10_KEY) is None    # off by default


# ---------------------------------------------------------------- SO1 and decision 5
def test_records_of_the_signature_are_in_its_transaction(env, protocols):
    db, u = env
    p = protocols[PROTO]
    cid = db.save(None, {"case_number": "530/26"}, p, dict(BREAST), "nacrt", "draft", user=u["pat"])
    rev = db.rev(cid)

    def writes(conn, case_id):
        with conn:                                    # the records' own „with conn” must not commit
            conn.execute("UPDATE cases SET amend_reason='upisano' WHERE id=?", (case_id,))

    def fails(conn, case_id):
        raise ValueError("odbijeno")
    with pytest.raises(ValueError):
        db.save(cid, {"case_number": "530/26"}, p, dict(BREAST), "potpisan", "final", user=u["pat"],
                expected_rev=rev, signing=[writes, fails])
    row = db.get(cid)
    assert row["status"] == "draft" and row["amend_reason"] is None and db.rev(cid) == rev    # all rolled back
    db.save(cid, {"case_number": "530/26"}, p, dict(BREAST), "potpisan", "final", user=u["pat"], expected_rev=rev,
            signing=[writes])
    row = db.get(cid)
    assert row["status"] == "final" and row["amend_reason"] == "upisano"


def test_a_refused_record_leaves_the_case_unsigned_in_the_window(window, env, monkeypatch):
    from sinoptik.ui import et_agreement as et_ui
    db, u = env
    w = window(db, u["pat"])
    _new(w, "531/26")
    w.answers.update(BREAST)

    def bad(win):
        return lambda conn, case_id: (_ for _ in ()).throw(ValueError("ocena nije ispravna"))
    monkeypatch.setattr(et_ui, "signing_record", bad)
    w.finalize()
    assert w.status == "draft" and "signature" not in w.case_row
    assert "Potpis nije sačuvan" in w.asked
    assert w.case_id is None or db.get(w.case_id)["status"] == "draft"


def test_second_look_marks_are_not_written_when_signing_is_cancelled(window, env, monkeypatch, protocols):
    import sinoptik.ui.main_window as MW
    from sinoptik import second_look as SL
    db, u = env
    cid = db.save(None, {"case_number": "532/26"}, protocols[PROTO], dict(BREAST), "nacrt", "draft", user=u["pat"])
    calls = []
    monkeypatch.setattr(SL, "mark_signed", lambda *a, **k: calls.append(a))
    w = window(db, u["pat"])
    w.open_case(cid)
    monkeypatch.setattr(MW, "confirm_password", lambda *a, **k: False)     # the password dialog: Odustani
    w.finalize()
    assert calls == [] and db.get(cid)["status"] == "draft"
    monkeypatch.setattr(MW, "confirm_password", lambda *a, **k: True)
    w.finalize()
    assert len(calls) == 1 and db.get(cid)["status"] == "final"


# ---------------------------------------------------------------- SC1 and decision 6
def test_an_advisory_check_that_fails_never_blocks(window, env, monkeypatch):
    from sinoptik.ui import reminders as rem_ui
    db, u = env
    w = window(db, u["pat"])
    _new(w, "540/26")
    w.answers.update(BREAST)
    monkeypatch.setattr(rem_ui, "sign_warning", lambda win: 1 / 0)
    w.finalize()
    assert db.get(w.case_id)["status"] == "final"


def test_a_required_check_that_fails_stops_the_signature(window, env, monkeypatch):
    from sinoptik.ui import amendments as amend_ui
    db, u = env
    w = window(db, u["pat"])
    _new(w, "541/26")
    w.answers.update(BREAST)
    monkeypatch.setattr(amend_ui, "sign_check", lambda win: 1 / 0)
    w.finalize()
    assert w.case_id is None and w.status == "draft"
    assert "Finalizacija" in w.asked


def test_an_error_after_the_signature_does_not_skip_the_next_steps(window, env, monkeypatch):
    from sinoptik.ui import cyto_histo as ch_ui
    from sinoptik.ui import et_agreement as et_ui
    db, u = env
    w = window(db, u["pat"])
    _new(w, "542/26")
    w.answers.update(BREAST)
    ran = []
    monkeypatch.setattr(et_ui, "after_signed", lambda win: 1 / 0)
    monkeypatch.setattr(ch_ui, "after_signed", lambda win: ran.append("ch"))
    w.finalize()
    assert db.get(w.case_id)["status"] == "final" and ran == ["ch"]


# ---------------------------------------------------------------- C63, L3 and decision 4
def _changed_elsewhere(db, cid, user):
    c = db.get(cid)
    db.save(cid, {"case_number": c["case_number"], "patient_id": c["patient_id"]}, db.protocols[c["protocol_id"]],
            {**c["answers"], "pt": "pT2"}, "drugi", "draft", user=user, expected_rev=c["rev"])


def test_no_reload_under_the_signout_and_after_unlock(window, env, protocols):
    from sinoptik.ui import live as live_ui
    db, u = env
    cid = db.save(None, {"case_number": "550/26"}, protocols[PROTO], dict(BREAST), "nacrt", "draft", user=u["pat"])
    w = window(db, u["pat"])
    w.show()
    w.open_case(cid)
    w._drop_lock()
    before = w.case_row["rev"]
    _changed_elsewhere(db, cid, u["admin"])
    w._signing = True                              # the sign-out questions or the password are on screen
    live_ui.on_changed(w, {live.CASES})
    assert w.case_row["rev"] == before and live.CASES in w._live_pending
    w._signing = False
    live_ui.replay(w)
    assert w.case_row["rev"] == db.rev(cid) and not w._live_pending
    # L3: during a lock the change waits and is shown after the unlock
    w._drop_lock()
    _changed_elsewhere(db, cid, u["admin"])
    w._locked = True
    live_ui.on_changed(w, {live.CASES})
    assert w.case_row["rev"] != db.rev(cid)
    w._locked = False
    live_ui.replay(w)
    assert w.case_row["rev"] == db.rev(cid)
    w.hide()


# ---------------------------------------------------------------- L4 and decision 8
def test_the_ex_tempore_stage_is_no_change_of_the_content(env, protocols):
    db, u = env
    cid = db.save(None, {"case_number": "560/26"}, protocols[PROTO], dict(BREAST), "nacrt", "draft", user=u["pat"])
    rev = db.rev(cid)
    db.set_et_stage(cid, "finding", u["teh"])
    assert db.rev(cid) == rev and db.get(cid)["et_stage"] == "finding"
    db.save(cid, {"case_number": "560/26"}, protocols[PROTO], dict(BREAST), "nacrt 2", "draft", user=u["pat"],
            expected_rev=rev)                     # the pathologist's own save goes through


def test_a_changed_gross_section_alone_is_taken_over(window, env, protocols):
    db, u = env
    p = protocols[PROTO]
    from sinoptik import gross
    gid = next(it.id for sec in p.sections if sec.id == gross.SECTION_ID for it in sec.items if it.type == "text")
    cid = db.save(None, {"case_number": "561/26", "patient_id": "P-6"}, p, dict(BREAST), "nacrt", "draft",
                  user=u["pat"])
    w = window(db, u["pat"])
    w.open_case(cid)
    w._drop_lock()
    c = db.get(cid)
    db.save(cid, {"case_number": "561/26", "patient_id": "P-6"}, p, {**c["answers"], gid: "NOV OPIS"}, "x", "draft",
            user=u["admin"], expected_rev=c["rev"])          # only the gross text changed elsewhere
    w.answers["pt"] = "pT2"                                   # the pathologist typed elsewhere in the form
    assert w.save("draft")
    row = db.get(cid)
    assert row["answers"][gid] == "NOV OPIS" and row["answers"]["pt"] == "pT2"
    # when the user changed the gross text too, the conflict stays
    c = db.get(cid)
    db.save(cid, {"case_number": "561/26", "patient_id": "P-6"}, p, {**c["answers"], gid: "TREĆI"}, "x", "draft",
            user=u["admin"], expected_rev=c["rev"])
    w.answers[gid] = "MOJ OPIS"
    w._save_conflict = lambda *a: w.asked.append("sukob")
    assert not w.save("draft") and "sukob" in w.asked


# ---------------------------------------------------------------- the quiet save from the lock screen
def test_the_quiet_save_asks_nothing(window, env, protocols):
    db, u = env
    db.save(None, {"case_number": "570/26", "patient_id": "P-1"}, protocols[PROTO], {}, "Tekst.", "draft",
            user=u["pat"])
    w = window(db, u["pat"])
    _new(w, "570/26", "P-7")                     # the same number: a normal save would ask
    w.dirty = True
    del w.asked[:]
    assert not w.save("draft", quiet=True)
    assert w.asked == [] and w.case_id is None and w.dirty      # the draft stays on the screen, unsaved
    w.f_case.setText("571/26")
    assert w.save("draft", quiet=True) and w.asked == []


# ---------------------------------------------------------------- C62
def test_no_save_or_signature_while_a_dictation_runs(window, env, monkeypatch):
    db, u = env
    w = window(db, u["pat"])
    _new(w, "580/26")
    w.answers.update(BREAST)
    monkeypatch.setattr(w.form, "busy", lambda: True)
    assert not w.save("draft") and "Diktat" in w.asked
    w.finalize()
    assert w.case_id is None
    monkeypatch.setattr(w.form, "busy", lambda: False)
    w.finalize()
    assert db.get(w.case_id)["status"] == "final"


def test_quiet_save_stops_a_running_dictation_and_saves(window, env, monkeypatch):
    db, u = env
    w = window(db, u["pat"])
    _new(w, "581/26")

    class Bar:                                   # Third C's DictationBar: busy() and abort()
        running = True

        def busy(self):
            return self.running

        def abort(self, message=""):
            self.running = False

    bar = Bar()
    monkeypatch.setattr(w.form, "dictation_bars", lambda: [bar])
    monkeypatch.setattr(w.form, "busy", lambda: bar.busy())
    asked = len(w.asked)
    assert w.save("draft", quiet=True)           # lock screen: the dictation stops, the draft is saved, no question
    assert not bar.running and len(w.asked) == asked and db.get(w.case_id)["status"] == "draft"


# ---------------------------------------------------------------- C65
def test_fixation_times_are_read_again_before_signing(window, env, protocols):
    from sinoptik import fixation as F
    db, u = env
    cid = db.save(None, {"case_number": "590/26"}, protocols[PROTO], dict(BREAST), "nacrt", "draft", user=u["pat"])
    w = window(db, u["pat"])
    w.open_case(cid)
    w.update_preview()
    times = {"removed_at": "2026-12-01T09:00", "formalin_in": "2026-12-01T09:20", "formalin_out": "2026-12-02T09:20"}
    F.save_times(db.conn, cid, times, u["teh"])          # at the grossing PC, meanwhile
    w.finalize()
    signed = db.get(cid)["report_text"]
    line = F.saved(db.conn, cid).get("signed_line") or ""
    assert F.limits(db.conn)["on"]                         # the check is on by default
    assert line and line in signed                    # the sentence from the times read just before signing


# ---------------------------------------------------------------- L5
def test_loading_the_saved_version_asks_and_keeps_the_text(window, env, protocols):
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui import live as live_ui
    db, u = env
    cid = db.save(None, {"case_number": "600/26"}, protocols[PROTO], dict(BREAST), "nacrt", "draft", user=u["pat"])
    w = window(db, u["pat"])
    w.open_case(cid)
    w.answers["pt"] = "pT3"
    w.dirty = True
    w.answers_for["Učitaj sačuvanu verziju"] = QMessageBox.No
    live_ui.reload_case(w)
    assert w.dirty and w.answers["pt"] == "pT3"                 # one click no longer discards it
    w.answers_for["Učitaj sačuvanu verziju"] = QMessageBox.Yes
    live_ui.reload_case(w)
    assert not w.dirty and "NACRT" in QGuiApplication.clipboard().text()


def test_a_case_deleted_elsewhere_becomes_read_only(window, env, protocols):
    from sinoptik.ui import live as live_ui
    db, u = env
    cid = db.save(None, {"case_number": "601/26"}, protocols[PROTO], dict(BREAST), "nacrt", "draft", user=u["pat"])
    w = window(db, u["pat"])
    w.open_case(cid)
    w._drop_lock()
    db.conn.execute("DELETE FROM cases WHERE id=?", (cid,))
    db.conn.commit()
    live_ui._open_case(w, {live.CASES})
    assert not w._editable() and not w.a_save.isEnabled() and not w.a_final.isEnabled()
    assert "obrisan" in w.banner.text()
    w.new_case(ask=False)
    assert w._editable()


def test_a_replaced_live_refresh_is_stopped(qapp, env, tmp_path, protocols):
    from sinoptik.ui import live as live_ui
    db, _ = env
    first = live_ui.shared(db)
    other = CaseDB(tmp_path / "o.db", protocols)
    second = live_ui.shared(other)
    assert second is not first and first.stopped and not first.timer.isActive()
    second.stop()


# ---------------------------------------------------------------- OW5 and decision 7
def test_signed_lirads_card_shows_the_signed_category():
    from sinoptik import lirads as LR
    from sinoptik.ui.lirads_window import as_signed
    report = {"status": "final", "kind": LR.KIND_CTMR,
              "observations": [{"n": 1, "cat_calc": "LR-4", "no_cat": None, "values": {}}]}
    ev = {"na": None, 1: {"cat": "LR-5", "final": "LR-5", "no_cat": None, "why": ["x"], "advice": "A", "notes": []}}
    out = as_signed(report, ev)
    assert out[1]["cat"] == "LR-4" and out[1]["final"] == "LR-4" and "LR-5" in out[1]["notes"][-1]
    assert as_signed(dict(report, status="draft"), ev) is ev               # a draft: today's calculation
    same = {"na": None, 1: dict(ev[1], cat="LR-4", final="LR-4")}
    assert as_signed(report, same) == same                                  # nothing differs: no note


def test_signed_orads_note():
    from sinoptik.ui.orads_window import signed_note
    assert "O-RADS 4" in signed_note("O-RADS 4") and "ne menja" in signed_note("x")
