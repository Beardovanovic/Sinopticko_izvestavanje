"""v0.48: ex tempore – marked when the case is created; macroscopy („Makroskopija završena”), then the EX TEMPORE
NALAZ and the signature; once signed, the material may get a second number nnnn+1 for the regular processing.
The linked regular case carries both numbers, the ex tempore case only its own."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import case_sections as CS  # noqa: E402
from sinoptik import frozen as F  # noqa: E402
from sinoptik.auth import AuthError, gross_change_error  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PROTO = "breast_invasive_res"
ET = {CS.FROZEN_KEY: {"active": True, "text": ""}}


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def _users(db):
    mk = lambda n, full, role: db.users.create(n, full, role, "lozinka-1234", title="dr", must_change=False)
    return {"admin": mk("admin", "Ana Admin", "admin"), "pat": mk("pat", "Petar Patolog", "pathologist"),
            "pat2": mk("pat2", "Vera Druga", "pathologist"), "rez": mk("rez", "Rade Rezident", "resident"),
            "teh": db.users.create("teh", "Tina Tehničar", "technician", "lozinka-1234", must_change=False,
                                   lab="histo")}


@pytest.fixture()
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "f.db", protocols)
    return db, _users(db)


def _meta(number, **kw):
    return {"case_number": number, "patient_id": "P-77", "pathologist": "", **kw}


def _et_case(db, protocols, number="812/26", status="final", user=None, **answers):
    p = protocols[PROTO]
    a = {CS.FROZEN_KEY: {"active": True, "text": "Benigno."}, "gross_description": "Isečak dojke 3 cm.", **answers}
    return db.save(None, _meta(number, et_stage=F.STAGE_FINDING), p, a, "tekst", status, user=user)


# ---------------------------------------------------------------- the core (no Qt)
def test_helpers():
    assert F.norm_case("0812/2026") == "812/26" and F.norm_case("abc") == ""
    assert F.report_line("812/26") == "Deo materijala je upućen na ex tempore analizu pod brojem 812/26."
    assert F.report_line("") == "" and F.with_line("", "x") == "x"
    assert F.both_numbers("815/26", "812/26") == "815/26 (ex tempore 812/26)" and F.both_numbers("815/26", "") == "815/26"
    assert F.stage_text({"et_stage": "gross", "status": "draft"}) == "makroskopija"
    assert F.stage_text({"et_stage": "finding", "status": "final"}) == ""


def test_stage_is_saved_with_the_case(env, protocols):
    db, u = env
    p = protocols[PROTO]
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 22
    cid = db.save(None, _meta("700/26", et_stage=F.STAGE_GROSS), p, dict(ET), "", user=u["pat"])
    assert db.get(cid)["et_stage"] == "gross"
    db.save(cid, _meta("700/26"), p, dict(ET), "", user=u["pat"])             # no key: the stage stays
    assert db.get(cid)["et_stage"] == "gross"
    db.set_et_stage(cid, F.STAGE_FINDING, u["pat"])
    assert db.get(cid)["et_stage"] == "finding"
    db.save(cid, _meta("700/26", et_stage=None), p, {}, "", user=u["pat"])    # unmarked
    assert db.get(cid)["et_stage"] is None
    assert db.get(db.save(None, _meta("701/26"), p, {}, ""))["et_stage"] is None


def test_linked_case_copies_the_gross_description(env, protocols):
    db, u = env
    p = protocols[PROTO]
    draft = _et_case(db, protocols, "812/26", status="draft")
    with pytest.raises(ValueError, match="potpisan"):                           # not signed yet
        db.create_linked_case(draft, "813/26", p, u["pat"])
    db.save(draft, _meta("812/26"), p, db.get(draft)["answers"], "tekst", "final", user=u["pat"])
    assert F.second_number("812/26") == "813/26" and F.second_number("0812/2026") == "813/26"
    assert F.second_number("110-114/26") == "" and F.second_number("15000/26") == ""
    for bad, why in (("abc", ""), ("812/26", "nosi broj 813/26"), ("815/26", "nosi broj 813/26"),
                     ("812-813/26", "nosi broj"), ("813/25", "nosi broj")):
        with pytest.raises(ValueError, match=why or None):
            db.create_linked_case(draft, bad, p, u["pat"])
    normal = db.save(None, _meta("900/26"), p, {}, "", "final")
    with pytest.raises(ValueError, match="nije ex tempore"):
        db.create_linked_case(normal, "901/26", p, u["pat"])
    assert db.et_link(draft) == (None, None)

    rest = db.create_linked_case(draft, "0813/2026", p, u["pat"])
    r = db.get(rest)
    assert r["case_number"] == "813/26" and r["status"] == "draft" and r["patient_id"] == "P-77"
    assert r["answers"]["gross_description"] == "Isečak dojke 3 cm." and CS.FROZEN_KEY not in r["answers"]
    assert r["et_stage"] is None and r["et_case"] == draft and r["created_by"] == "pat"
    assert r["report_text"].startswith("Deo materijala je upućen na ex tempore analizu pod brojem 812/26.")
    role, other = db.et_link(rest)
    assert role == "main" and other["id"] == draft and other["case_number"] == "812/26"
    role, other = db.et_link(draft)
    assert role == "frozen" and other["id"] == rest and other["case_number"] == "813/26"
    with pytest.raises(ValueError, match="već ima"):                            # one regular case per ex tempore
        db.create_linked_case(draft, "820/26", p, u["pat"])
    # after the copy the gross description is one shared text: saved on the regular case, it is on both
    signed_text = db.get(draft)["report_text"]
    db.save(rest, _meta("813/26"), p, {**r["answers"], "gross_description": "Dopunjeno."}, "", user=u["pat"])
    et_now = db.get(draft)
    assert et_now["answers"]["gross_description"] == "Dopunjeno." and et_now["status"] == "final"
    assert CS.frozen_text(et_now["answers"]) == CS.frozen_text(db.get(draft)["answers"])   # the finding stays
    assert et_now["report_text"] == signed_text                                 # the signed text is not rewritten
    acts = [a[0] for a in db.conn.execute("SELECT action FROM audit WHERE case_id=? ORDER BY id", (draft,))]
    assert acts[-1] == "gross_shared"
    assert db.search_values([], text="Dopunjeno") is not None
    # while the regular case is signed, the shared text is not changed from the ex tempore case
    db.save(rest, _meta("813/26"), p, db.get(rest)["answers"], "t", "final", user=u["pat"])
    db.reopen(draft, u["pat"], "ispravka")
    with pytest.raises(AuthError, match="zajednički"):
        db.save(draft, _meta("812/26"), p, {**db.get(draft)["answers"], "gross_description": "Drugo."}, "",
                user=u["pat"])
    assert db.get(rest)["answers"]["gross_description"] == "Dopunjeno."
    db.reopen(rest, u["pat"], "ispravka")                                       # an amended regular case: both
    db.save(rest, _meta("813/26"), p, {**db.get(rest)["answers"], "gross_description": "Treće."}, "", user=u["pat"])
    assert db.get(draft)["answers"]["gross_description"] == "Treće."
    db.delete(rest)                                                             # the link goes with it
    assert db.et_link(draft) == (None, None)


def test_technician_rules_for_the_stage(env, protocols):
    db, u = env
    p, teh = protocols[PROTO], u["teh"]
    # a new case may carry the mark and the stage; the „Završeno” moves it on
    cid = db.save(None, _meta("710/26", et_stage=F.STAGE_GROSS), p, {**ET, "gross_description": "Opis."}, "",
                  user=teh)
    assert db.get(cid)["et_stage"] == "gross"
    db.save(cid, _meta("710/26", assigned_to=db.get(cid)["assigned_to"], et_stage=F.STAGE_FINDING), p,
            db.get(cid)["answers"], "", user=teh)
    assert db.get(cid)["et_stage"] == "finding"
    old = db.get(cid)
    meta = _meta("710/26", assigned_to=old["assigned_to"])
    assert gross_change_error(teh, p, old, {**meta, "et_stage": "gross"}, old["answers"], "draft")   # not back
    assert gross_change_error(teh, p, old, {**meta, "et_stage": None}, old["answers"], "draft")
    with pytest.raises(AuthError):                                              # nor the mark of a saved case
        db.save(cid, meta, p, {k: v for k, v in old["answers"].items() if k != CS.FROZEN_KEY}, "", user=teh)
    normal = db.save(None, _meta("711/26"), p, {"gross_description": "Opis."}, "", user=teh)
    old = db.get(normal)
    assert gross_change_error(teh, p, old, {**_meta("711/26", assigned_to=old["assigned_to"]), "et_stage": "finding"},
                              old["answers"], "draft")


def _old_db(path, protocols, pairs):
    """A database of v0.47: pairs in frozen_pairs, no stage, no link."""
    db = CaseDB(path, protocols)
    p = protocols[PROTO]
    ids = {}
    for number, answers in (("812/26", ET), ("813/26", {}), ("900/26", ET), ("901/26", {}), ("0901/2026", {})):
        ids.setdefault(F.norm_case(number), []).append(db.save(None, _meta(number), p, dict(answers), "t",
                                                               same_number_ok=ids.get(F.norm_case(number), [])))
    db.conn.executescript("CREATE TABLE IF NOT EXISTS frozen_pairs (frozen_case TEXT PRIMARY KEY, main_case TEXT "
                          "NOT NULL UNIQUE, created_at TEXT NOT NULL, created_by TEXT);")
    for f, m in pairs:
        db.conn.execute("INSERT INTO frozen_pairs VALUES (?,?,?,?)", (f, m, "2026-01-01T00:00:00", None))
    db.conn.execute("UPDATE cases SET et_stage=NULL, et_case=NULL")
    db.conn.execute("PRAGMA user_version = 10")
    db.conn.commit()
    db.conn.close()
    return ids


def test_migration_of_the_old_pairs(protocols, tmp_path):
    path = tmp_path / "old.db"
    ids = _old_db(path, protocols, [("812/26", "813/26"), ("900/26", "901/26")])
    db = CaseDB(path, protocols)
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    et, rest = ids["812/26"][0], ids["813/26"][0]
    assert db.get(et)["et_stage"] == "finding" and db.get(rest)["et_case"] == et
    assert db.et_link(rest)[0] == "main" and db.et_link(et)[1]["id"] == rest
    # 901/26 is held by two cases: which one is the rest cannot be told – the pair stays as it was
    assert db.get(ids["900/26"][0])["et_stage"] == "finding"                   # still an ex tempore (its answers)
    assert all(db.get(c)["et_case"] is None for c in ids["901/26"])
    assert db.et_link(ids["900/26"][0]) == (None, None)
    assert db.setting(F.MIGRATION_KEY) == "linked=1;left=1"


# ---------------------------------------------------------------- the window (Qt)
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def window(qapp, protocols, monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox
    import sinoptik.ui.main_window as MW
    asked, typed, reply = [], [], {"warning": QMessageBox.Yes}
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a[2]) or reply["warning"])
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: asked.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (typed.pop(0), True) if typed else ("", False))
    monkeypatch.setattr(MW, "confirm_password", lambda *a, **k: True)
    made = []

    def make(db, user):
        w = MW.MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"w{len(made)}.ini"), QSettings.IniFormat)
        w.asked, w.typed, w.reply = asked, typed, reply
        made.append(w)
        return w
    yield make
    for w in made:
        w.dirty = False
        w.close()
        for f in w.findChildren(MW._ActivityFilter):
            QApplication.instance().removeEventFilter(f)


def _pick(w, pid=PROTO):
    from PySide6.QtCore import Qt
    w.f_protocol.setCurrentIndex(w.f_protocol.findData(pid, Qt.UserRole))
    w._protocol_changed(0)


def test_mark_at_creation_and_unmark_in_the_macroscopy(window, env):
    db, u = env
    w = window(db, u["pat"])
    _pick(w)
    assert not w.f_frozen.isHidden() and w.f_frozen.isEnabled() and w.et_done_btn.isHidden()
    w.f_case.setText("0812/26")
    w.f_frozen.setChecked(True)
    assert CS.frozen_active(w.answers) and w.f_pair.isHidden()                 # no second number any more
    assert not w.et_done_btn.isHidden() and w.et_second_btn.isHidden()
    w.update_preview()
    assert "Ostatak materijala" not in w.preview.toPlainText() and "pod brojem" not in w.preview.toPlainText()
    assert w.save("draft")
    cid = w.case_id
    row = db.get(cid)
    assert row["et_stage"] == "gross" and db.numbered_cases("813/26") == [] and db.et_link(cid) == (None, None)
    assert w.f_frozen.isEnabled()                                               # still in the macroscopy
    w.f_frozen.setChecked(False)
    assert w.save("draft") and db.get(cid)["et_stage"] is None and not CS.frozen_active(db.get(cid)["answers"])
    w.open_case(cid)                                                            # a saved normal case: no box
    assert w.f_frozen.isHidden() and w.et_done_btn.isHidden()


def test_macroscopy_finished_then_finding_and_second_number(window, env):
    db, u = env
    w = window(db, u["pat"])
    _pick(w)
    w.f_case.setText("812/26")
    w.f_pid.setText("P-77")
    w.f_frozen.setChecked(True)
    w.answers["gross_description"] = "Isečak dojke 3 cm."
    w.form.reload()
    w.et_gross_done()                                                           # saves and moves it on
    et = w.case_id
    assert et is not None and db.get(et)["et_stage"] == "finding" and db.get(et)["status"] == "draft"
    assert w.et_done_btn.isHidden() and not w.f_frozen.isEnabled() and w.f_frozen.isChecked()
    assert not w.frozen_box.isHidden() and not w.f_frozen_text.isReadOnly()
    assert w.a_save.isEnabled() and w.form.widgets["gross_description"].isEnabled()   # the gross stays editable
    w.answers["gross_description"] = "Isečak dojke 3 cm, ispravljeno."
    w.f_frozen_text.setPlainText("Benigna lezija.")
    w.finalize()
    c = db.get(et)
    assert c["status"] == "final" and c["et_stage"] == "finding"
    assert "EX TEMPORE NALAZ\nBenigna lezija." in c["report_text"] and "Elektronski potpisao" in c["report_text"]
    assert "pod brojem" not in c["report_text"] and "Ostatak materijala" not in c["report_text"]
    assert not w.et_second_btn.isHidden() and w.et_second_btn.text() == F.SECOND_NUMBER_TITLE

    w.typed.append("812/26")                                                    # its own number: refused
    w.assign_second_number()
    assert w.case_id == et and any("nosi broj 813/26" in a for a in w.asked)
    w.typed.append("813/26")
    w.assign_second_number()
    rest = w.case_id
    assert rest != et and db.get(rest)["et_case"] == et
    assert w.answers["gross_description"] == "Isečak dojke 3 cm, ispravljeno." and not CS.frozen_active(w.answers)
    assert w.f_frozen.isHidden() and w.frozen_box.isHidden() and not w.f_protocol.isHidden()
    assert w.f_pair.text() == "Ex tempore: 812/26 →" and not w.f_pair.isHidden()
    assert "813/26 (ex tempore 812/26)" in w.windowTitle()
    assert w.preview.toPlainText().startswith(F.report_line("812/26"))
    assert w.save("draft") and db.get(rest)["report_text"].startswith(F.report_line("812/26"))

    w.open_pair()                                                               # back to the ex tempore
    assert w.case_id == et and w.f_pair.text() == "Redovna obrada: 813/26 →" and w.et_second_btn.isHidden()
    assert "ex tempore" not in w.windowTitle() and "pod brojem" not in w.preview.toPlainText()
    assert w.f_frozen_text.isReadOnly() and not w.f_frozen.isEnabled()
    w.open_pair()
    assert w.case_id == rest


def test_finalize_straight_from_the_macroscopy(window, env):
    db, u = env
    w = window(db, u["pat"])
    _pick(w)
    w.f_case.setText("720/26")
    w.f_frozen.setChecked(True)
    w.f_frozen_text.setPlainText("Maligno.")
    assert not w.frozen_box.isHidden()                                          # the finding is not locked in 'gross'
    w.finalize()
    c = db.get(w.case_id)
    assert c["status"] == "final" and c["et_stage"] == "finding"


def test_old_ex_tempore_without_stage_counts_as_finding(window, env, protocols):
    db, u = env
    cid = db.save(None, _meta("730/26", assigned_to="pat"), protocols[PROTO], dict(ET), "", user=u["pat"])
    db.conn.execute("UPDATE cases SET et_stage=NULL WHERE id=?", (cid,))
    db.conn.commit()
    w = window(db, u["pat"])
    w.open_case(cid)
    assert w._et_stage() == "finding" and w.f_frozen.isChecked() and not w.f_frozen.isEnabled()
    assert w.et_done_btn.isHidden() and not w.frozen_box.isHidden()


def test_frozen_case_view_and_report(window, env):
    """v0.39 layout: an ex tempore case shows only Makroskopski opis and EX TEMPORE NALAZ."""
    import json
    from sinoptik import export
    db, u = env
    w = window(db, u["pat"])
    w.show()
    _pick(w)
    w.f_case.setText("740/26")
    assert w.frozen_box.isHidden() and not w.f_protocol.isHidden()
    w.f_frozen.setChecked(True)
    assert not w.frozen_box.isHidden() and w.f_protocol.isHidden() and w.f_view.isHidden()
    assert w.form.filter == w.protocol.frozen_ids() and w.form.filter
    if w.lab_panel is not None:
        assert w.lab_panel.isHidden()
    w.f_frozen_text.setPlainText("Metastaza karcinoma u limfnom čvoru.")
    text = w.preview.toPlainText()
    assert "EX TEMPORE ANALIZA (FROZEN SECTION)" in text
    assert "EX TEMPORE NALAZ\nMetastaza karcinoma u limfnom čvoru." in text and "Prema:" not in text
    doc = json.loads(export.to_json(w.protocol, w.answers, w.meta()))
    assert doc["ex_tempore"] == {"active": True, "finding": "Metastaza karcinoma u limfnom čvoru."}
    assert w.save("draft")
    cid = w.case_id
    w.f_frozen.setChecked(False)                         # normal view back, the finding is kept
    assert w.frozen_box.isHidden() and not w.f_protocol.isHidden() and w.form.filter is None
    assert CS.frozen_text(w.answers) == "Metastaza karcinoma u limfnom čvoru."
    w.f_frozen.setChecked(True)
    assert w.f_frozen_text.toPlainText() == "Metastaza karcinoma u limfnom čvoru."
    from PySide6.QtWidgets import QMessageBox
    w.reply["warning"] = QMessageBox.No
    w.f_frozen_text.setPlainText("")                     # empty finding: asked, default No
    w.finalize()
    assert any("EX TEMPORE NALAZ je prazan" in a for a in w.asked) and db.get(cid)["status"] == "draft"


def test_technician_marks_and_finishes_the_macroscopy(window, env, protocols):
    db, u = env
    w = window(db, u["teh"])
    assert w.grossing and not w.f_frozen.isHidden()
    _pick(w)
    w.f_case.setText("750/26")
    w.f_pid.setText("P-9")
    w.f_frozen.setChecked(True)
    assert w.frozen_box.isHidden() and not w.et_done_btn.isHidden()            # the finding is the pathologist's
    assert w.answers[CS.FROZEN_KEY] == {"active": True, "text": ""}
    w.answers["gross_description"] = "Limfni čvor 1 cm."
    w.et_gross_done()
    cid = w.case_id
    row = db.get(cid)
    assert cid is not None and row["et_stage"] == "finding" and CS.frozen_active(row["answers"])
    assert row["created_by"] == "teh" and w.frozen_box.isHidden() and w.et_done_btn.isHidden()
    assert not w.f_frozen.isEnabled()
    # the technician may also mark a case and save it in the macroscopy, and press „Završeno” later
    w.new_case(ask=False)
    _pick(w)
    w.f_case.setText("760/26")
    w.f_frozen.setChecked(True)
    assert w.save("draft") and db.get(w.case_id)["et_stage"] == "gross"
    assert not w.f_frozen.isEnabled() and not w.et_done_btn.isHidden()         # he does not unmark a saved case
    w.et_gross_done()
    assert db.get(w.case_id)["et_stage"] == "finding", w.asked

    # the pathologist signs; the technician gives the second number in the Makroskopija window
    p = protocols[PROTO]
    db.save(cid, _meta("750/26", assigned_to="pat"), p, {**row["answers"], CS.FROZEN_KEY: {"active": True,
            "text": "Bez metastaze."}}, "t", "final", user=u["pat"])
    w.open_case(cid)
    assert w.frozen_box.isHidden() and not w.et_second_btn.isHidden()
    w.typed.append("751/26")
    w.assign_second_number()
    rest = w.case_id
    assert rest != cid and db.get(rest)["et_case"] == cid and db.get(rest)["created_by"] == "teh"
    assert db.get(rest)["answers"]["gross_description"] == "Limfni čvor 1 cm."
