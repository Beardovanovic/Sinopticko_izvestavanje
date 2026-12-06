"""P6: fixation times of breast specimens – cold ischaemia (at most 1 h) and fixation in formalin (6–72 h) against the
ASCO/CAP limits the Administrator may change; the times are taken from the linked imaging order until written; a
missing or out-of-range time is a reminder that never blocks; the sentence is part of the signed report text only
when all three times are written, and its caveat only when a time is out of range."""
import os
from datetime import datetime, timedelta

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import fixation as F  # noqa: E402
from sinoptik import imaging as I  # noqa: E402
from sinoptik import imaging_orders as O  # noqa: E402
from sinoptik import order_links as L  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from tests.test_imaging import _complete, _users  # noqa: E402
from tests.test_reminders import base, env, protocols, qapp, window  # noqa: E402,F401

BX = "breast_invasive_bx"
LIM = dict(F.DEFAULTS)
T0 = (datetime.now() - timedelta(days=4)).replace(hour=9, minute=0, second=0, microsecond=0)


def iso(minutes: float) -> str:
    return (T0 + timedelta(minutes=minutes)).isoformat(timespec="minutes")


def times(ci=30, fx_h=24, out=True) -> dict:
    t = {"removed_at": iso(0), "formalin_in": iso(ci), "formalin_out": iso(ci + fx_h * 60) if out else None}
    return t


# ---------------------------------------------------------------- the measures (no Qt, no base)
def test_measures_sentence_and_reminder():
    a = F.assess(times(), LIM)
    assert (a["ci"], a["fx"], a["missing"], a["bad"], a["out"]) == (30, 24.0, [], "", [])
    assert F.report_line(times(), LIM) == "Hladna ishemija: 30 min; trajanje fiksacije u formalinu: 24 h."
    assert F.reminder(times(), LIM) == ""
    # out of range: the caveat names what is out and ER, PR and HER2
    line = F.report_line(times(ci=95, fx_h=80.5), LIM)
    assert line.startswith("Hladna ishemija: 95 min; trajanje fiksacije u formalinu: 80,5 h. Van preporučenog opsega")
    assert "hladna ishemija 95 min (do 60 min)" in line and "fiksacija 80,5 h (najviše 72 h)" in line
    assert line.endswith("što može uticati na rezultate ER, PR i HER2.")
    assert "fiksacija 4 h (najmanje 6 h)" in F.report_line(times(fx_h=4), LIM)
    assert F.reminder(times(fx_h=4), LIM) == "Fiksacija: van opsega: fiksacija 4 h (najmanje 6 h)."
    # missing: nothing in the report, a reminder on the screen
    assert F.report_line(times(out=False), LIM) == ""
    assert F.reminder(times(out=False), LIM) == "Fiksacija: nedostaje vreme vađenja iz formalina."
    assert F.reminder({}, LIM).startswith("Fiksacija: nedostaje vreme uzimanja tkiva, vreme stavljanja u formalin")
    # wrong order: no sentence, the reminder says why
    wrong = {**times(), "formalin_in": iso(-5)}
    assert F.report_line(wrong, LIM) == "" and "pre vremena uzimanja tkiva" in F.reminder(wrong, LIM)
    # switched off: nothing at all
    off = {**LIM, "on": False}
    assert F.report_line(times(ci=95), off) == "" and F.reminder({}, off) == ""
    assert F.hours(24.04) == "24" and F.hours(6.5) == "6,5"
    assert F.applies(BX) and F.applies("breast_invasive_res") and not F.applies("colorectal_res")


def test_breast_protocols_exist(protocols):
    for pid in F.PROTOCOLS:
        assert pid in protocols, pid


# ---------------------------------------------------------------- the table, the limits, the order
@pytest.fixture
def db(tmp_path, protocols):
    d = CaseDB(tmp_path / "fix.db", protocols)
    yield d
    d.conn.close()


def test_limits_and_times(db, protocols):
    assert F.limits(db.conn) == {"on": True, "ci_max": 60, "fix_min": 6, "fix_max": 72}
    F.set_limits(db.conn, False, 45, 8, 48)
    assert F.limits(db.conn) == {"on": False, "ci_max": 45, "fix_min": 8, "fix_max": 48}
    for bad in ((True, 0, 6, 72), (True, 60, 72, 6)):
        with pytest.raises(ValueError):
            F.set_limits(db.conn, *bad)
    cid = db.save(None, {"case_number": "900/26", "patient_id": "P-9"}, protocols[BX], {}, "t", "draft")
    F.save_times(db.conn, cid, {"removed_at": iso(0), "formalin_in": iso(20)})
    with pytest.raises(ValueError, match="pre vremena stavljanja"):
        F.save_times(db.conn, cid, {"formalin_out": iso(10)})
    with pytest.raises(ValueError, match="budućnosti"):
        F.save_times(db.conn, cid, {"formalin_out": (datetime.now() + timedelta(hours=2)).isoformat(timespec="minutes")})
    F.save_times(db.conn, cid, {"formalin_out": iso(20 + 600)})
    row = F.saved(db.conn, cid)
    assert (row["removed_at"], row["formalin_in"], row["formalin_out"]) == (iso(0), iso(20), iso(620))
    F.keep_signed_line(db.conn, cid, "X.")
    assert F.saved(db.conn, cid)["signed_line"] == "X."
    F.keep_signed_line(db.conn, 12345, "")                         # nothing written for a case without times
    assert F.saved(db.conn, 12345) == {}


def test_times_from_the_imaging_order(db, protocols):
    u = _users(db)
    r = I.ImagingStore(db.conn).finalize(_complete(), u["rad"], {"rad": "dr Ivana Ivić"})
    s = O.OrderStore(db.conn)
    core = s.new_for(r["id"], 1)
    core["answers"].update({"o_needle": "14 G", "o_cores": 4})
    core["taken_at"], core["formalin_at"] = iso(0), iso(25)
    core = s.save(core, u["rad"])
    L.link(db.conn, L.IMG, core["id"], "901/26", u["pat"])
    cid = db.save(None, {"case_number": "901/26", "patient_id": "104242"}, protocols[BX], {}, "t", "draft",
                  user=u["pat"])
    L.resolve(db.conn, cid, "901/26")
    eff = F.effective(db.conn, cid, "901/26")
    assert (eff["removed_at"], eff["formalin_in"], eff["formalin_out"]) == (iso(0), iso(25), None)
    assert eff["source"] == {"removed_at": "order", "formalin_in": "order"}
    F.save_times(db.conn, cid, {"formalin_in": iso(30), "formalin_out": iso(30 + 1440)})   # written here: these win
    eff = F.effective(db.conn, cid, "901/26")
    assert (eff["formalin_in"], eff["source"]["formalin_in"], eff["source"]["removed_at"]) == (iso(30), "case", "order")
    assert F.report_line(eff, F.limits(db.conn)) == "Hladna ishemija: 30 min; trajanje fiksacije u formalinu: 24 h."


# ---------------------------------------------------------------- the window
def _open(w, db, protocols, number, pid="P-20", proto=BX):
    cid = db.save(None, {"case_number": number, "patient_id": pid, "pathologist": ""}, protocols[proto], {}, "t",
                  "draft", user=w.user)
    w.open_case(cid)
    w.update_preview()
    return cid


def test_window_box_reminder_and_signed_sentence(window, env, protocols):
    db, u = env
    from PySide6.QtWidgets import QMessageBox
    w = window(db, u["pat"])
    cid = _open(w, db, protocols, "910/26")
    box = w.fixation_box
    assert not box.isHidden() and w.reminder_strip.note.isVisibleTo(w.reminder_strip)
    assert "nedostaje vreme uzimanja tkiva" in w.reminder_strip.note.text()
    assert "Hladna ishemija" not in w.report_text()                     # missing: nothing in the report
    # missing times: one warning before the signature, never a block
    w.reply["warning"] = QMessageBox.No
    w.finalize()
    assert db.get(cid)["status"] == "draft" and any("Fiksacija: nedostaje" in a for a in w.asked), w.asked
    # the technician or the doctor writes the times in the box
    for key, value in times(ci=90, fx_h=30).items():
        f = box.fields[key]
        f.set_value(value)
    box._commit()
    assert F.saved(db.conn, cid)["formalin_out"] == iso(90 + 1800)
    assert "Van opsega: hladna ishemija 90 min (do 60 min)." in box.result.text()
    assert "van opsega" in w.reminder_strip.note.text()
    text = w.report_text()
    assert "Hladna ishemija: 90 min; trajanje fiksacije u formalinu: 30 h. Van preporučenog opsega" in text
    w.reply["warning"] = QMessageBox.Yes
    w.finalize()
    stored = db.get(cid)
    assert stored["status"] == "final" and "što može uticati na rezultate ER, PR i HER2." in stored["report_text"]
    assert F.saved(db.conn, cid)["signed_line"].startswith("Hladna ishemija: 90 min")
    # signed: the Administrator's new limits do not change the signed sentence, the box is read only
    F.set_limits(db.conn, True, 120, 6, 72)
    w.open_case(cid)
    w.update_preview()
    assert "Van preporučenog opsega" in w.report_text() and not box.fields["removed_at"].now_btn.isEnabled()
    assert w.reminder_strip.isHidden()


def test_window_new_case_in_range_and_other_protocols(window, env, protocols):
    db, u = env
    w = window(db, u["pat"])
    _open(w, db, protocols, "920/26", proto="colorectal_res")
    assert w.fixation_box.isHidden() and "Hladna ishemija" not in w.report_text()
    # times in range written before the first save wait for it; the sentence has no caveat
    w.new_case(ask=False)
    from PySide6.QtCore import Qt
    w.f_protocol.setCurrentIndex(w.f_protocol.findData(BX, Qt.UserRole))
    w._protocol_changed(0)
    w.f_case.setText("921/26")
    w.f_pid.setText("P-21")
    w.update_preview()
    for key, value in times(ci=20, fx_h=12).items():
        w.fixation_box.fields[key].set_value(value)
    w.fixation_box._commit()
    assert "Hladna ishemija: 20 min; trajanje fiksacije u formalinu: 12 h." in w.report_text()
    assert w.save("draft")
    assert F.saved(db.conn, w.case_id)["formalin_out"] == iso(20 + 720)
    assert "Van preporučenog" not in w.report_text() and not w.reminder_strip.note.isVisibleTo(w.reminder_strip)
    # switched off by the Administrator: no box, no sentence
    F.set_limits(db.conn, False, 60, 6, 72)
    w._fix["key"] = None
    w.update_preview()
    assert w.fixation_box.isHidden() and "Hladna ishemija" not in w.report_text()


def test_administrator_limits(window, env):
    db, u = env
    from sinoptik.ui import reminders as UI
    w = window(db, u["admin"])
    d = UI.RemindersDialog(db, w)
    assert d.f_on.isChecked() and d.f_ci.value() == 60
    d.f_ci.setValue(45)
    d.f_max.setValue(48)
    d.save_fixation()
    assert F.limits(db.conn)["ci_max"] == 45 and F.limits(db.conn)["fix_max"] == 48 and d.f_note.text() == "Sačuvano."
    d.f_min.setValue(60)
    d.save_fixation()                                                # 60 h > 48 h: refused, nothing changes
    assert F.limits(db.conn)["fix_min"] == 6
