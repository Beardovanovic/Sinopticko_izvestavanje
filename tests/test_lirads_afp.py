"""v0.146.0 – LI-RADS US surveillance v2024 and a positive AFP (a colleague's report passed on by Bojan, 11 Dec 2026;
finding /mnt/project-files/rads/provera-pet-afp.md). The v2024 Core sends a positive AFP without US-3 to diagnostic MRI
or CT (p.1-2, 4); whether AFP is positive is the referrer's judgement (p.13, template p.30). The program does not judge
the number (Bojan: "AFP only, no interpretation"); the doctor ticks the referrer's judgement, and only the tick changes
the advice. The category is never changed by AFP."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import lirads as LR  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402

from tests.test_lirads import _uo, _us, _users  # noqa: E402

AFP_HIGH = {"id": "afp", "name": "AFP", "value": "350", "unit": "µg/L", "low": "", "high": "20", "date": "2026-12-01"}


def _exam(afp=None, obs=(), **answers):
    r = _us(**answers)
    r["observations"] = list(obs)
    r["no_obs"] = not obs
    r["afp"] = afp
    return r


def test_the_colleagues_example_us1_positive_afp_goes_to_ct_or_mri():
    before = _exam(AFP_HIGH)
    ev = LR.evaluate(before)
    assert ev["final"] == "US-1" and "6 meseci" in ev["advice"]               # not judged by the program
    assert LR.US_AFP_NOTE in ev["advice"]                                     # but the referrer's note is added
    after = _exam(AFP_HIGH, afp_pos="pos")
    ev = LR.evaluate(after)
    assert ev["final"] == "US-1"                                              # the category stays
    assert ev["advice"] == LR.US_ADVICE_AFP
    assert "MR ili CT" in ev["advice"] and "6 meseci" not in ev["advice"]
    assert "CEUS" not in ev["advice"] and "kontrastni ultrazvuk" not in ev["advice"].lower()


@pytest.mark.parametrize("answers, obs", [
    ({}, [_uo(1, size_mm="8")]),                                             # US-2
    ({"vis": "C", "vis_reason": ["habitus"]}, []),                           # US-1, VIS-C
    ({"vis": "C", "vis_reason": ["habitus"], "visc_risk": ["bmi"]}, []),     # VIS-C with a risk factor
    ({"vis": "B", "vis_reason": ["attenuation"]}, []),                       # VIS-B
])
def test_every_exam_that_is_not_us3_follows_a_positive_afp(answers, obs):
    ev = LR.evaluate(_exam(None, obs, afp_pos="pos", **answers))
    assert ev["final"] in ("US-1", "US-2") and ev["advice"] == LR.US_ADVICE_AFP


def test_us3_keeps_its_own_line():
    ev = LR.evaluate(_exam(AFP_HIGH, [_uo(1, size_mm="14")], afp_pos="pos"))
    assert ev["final"] == "US-3" and ev["advice"] == LR.US_ADVICE["US-3"]
    assert LR.US_AFP_NOTE not in LR.evaluate(_exam(AFP_HIGH, [_uo(1, size_mm="14")]))["advice"]


def test_negative_or_unknown_judgement_and_no_afp():
    assert LR.evaluate(_exam(AFP_HIGH, afp_pos="neg"))["advice"] == LR.US_ADVICE["US-1"]
    unknown = LR.evaluate(_exam(AFP_HIGH, afp_pos="unknown"))["advice"]
    assert unknown == LR.US_ADVICE["US-1"] + " " + LR.US_AFP_NOTE
    assert LR.evaluate(_exam(None))["advice"] == LR.US_ADVICE["US-1"]       # nothing entered: nothing added
    with_not_rec = LR.evaluate(_exam(None, afp_pos="pos", not_rec=["life"]))["advice"]
    assert with_not_rec == LR.US_ADVICE_AFP + " " + LR.US_ADVICE_NOT_REC


def test_the_number_itself_never_changes_the_advice():
    low = dict(AFP_HIGH, value="3")
    assert LR.evaluate(_exam(low))["advice"] == LR.evaluate(_exam(AFP_HIGH))["advice"]


def test_the_judgement_is_printed_and_carries_no_percentage():
    t = LR.report_text(_exam(AFP_HIGH, afp_pos="pos"))
    assert "AFP: 350" in t and "AFP po proceni lekara koji je uputio pacijenta: pozitivan." in t
    assert LR.US_ADVICE_AFP in t and "%" not in t
    assert "AFP po proceni" not in LR.report_text(_exam(AFP_HIGH))
    for line in (LR.US_ADVICE_AFP, LR.US_AFP_NOTE, LR.US_AFP_POS.hint):
        assert "%" not in line and "MKB" not in line


def test_ctmr_reports_are_not_touched():
    assert LR.US_AFP_POS not in LR.EXAM_FIELDS and LR.US_AFP_POS in LR.US_ALL_EXAM
    assert LR.US_EXAM_BY_KEY["afp_pos"] is LR.US_AFP_POS


def test_a_signed_report_keeps_its_text(tmp_path):
    d = CaseDB(tmp_path / "lr.db", {})
    try:
        u = _users(d)
        s = LR.LiradsStore(d.conn)
        signed = s.finalize(_exam(AFP_HIGH, afp_pos="pos"), u["rad"], {"rad": "dr Ivana Ivić"})
        again = s.get(signed["id"])
        assert again["answers"]["afp_pos"] == "pos" and LR.US_ADVICE_AFP in again["report_text"]
    finally:
        d.conn.close()


def test_the_window_has_the_judgement_under_the_afp(tmp_path):
    from PySide6.QtWidgets import QApplication
    from sinoptik.ui.lirads_window import LiradsWindow
    _app = QApplication.instance() or QApplication([])
    d = CaseDB(tmp_path / "lrw.db", {})
    try:
        u = _users(d)
        w = LiradsWindow(d, u["rad"])
        w.new_exam(ask=False, kind=LR.KIND_US)
        rows = w.form.rows
        assert "afp_pos" in rows
        rows["age_years"].set_value("58")
        rows["risk"].set_value(["cirrhosis"])
        rows["vis"].set_value("A")
        w.form.no_obs.setChecked(True)
        w._changed()
        assert w.form.summary.advice.text() == LR.US_ADVICE["US-1"]
        rows["afp_pos"].set_value("pos")
        w._changed()
        assert w.form.summary.badge.text() == "US-1" and w.form.summary.advice.text() == LR.US_ADVICE_AFP
        assert w.collect()["answers"]["afp_pos"] == "pos"
        w.new_exam(ask=False, kind=LR.KIND_CTMR)
        assert "afp_pos" not in w.form.rows
        w.dirty = False
        w.close()
    finally:
        d.conn.close()
