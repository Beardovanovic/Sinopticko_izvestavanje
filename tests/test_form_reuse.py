"""Optimisation review, finding 5 (v0.122.7): the next case of the same protocol is loaded into the form the main
window already has, instead of building a new one.

A value of the previous patient's case left in a medical report is unacceptable, so the reused form must be exactly
a new form. For EVERY protocol of the program (except the ones in form.NO_REUSE, with their reason): case A is opened
and used (range boxes, a section of the case, a view filter, read-only, tools hidden, typing with undo history,
suggestions taken, dictation message, cytology taken), then case B is loaded into the same form and compared with
case B in a newly built form: the answers, the answers the widgets give back, and every widget (value, visible,
enabled, read-only, undo history, marks). Then an empty case is loaded and compared with a new empty form, so nothing
of A or B survives."""
import copy
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik.engine import load_all  # noqa: E402
from form_support import answers, collected, numbers, snapshot, use  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PROTOCOLS = load_all(ROOT / "protocols")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


# ---------------------------------------------------------------- the test over every protocol
REUSED = sorted(pid for pid in PROTOCOLS)


@pytest.mark.parametrize("pid", REUSED)
def test_reused_form_is_a_new_form(pid, qapp):
    from sinoptik.ui.form import NO_REUSE, ProtocolForm
    p = PROTOCOLS[pid]
    if pid in NO_REUSE:                                # always built anew: nothing to compare
        assert NO_REUSE[pid].strip()
        return
    empty = {}
    form = ProtocolForm(p, empty)                       # the main window's first form: a new, empty case
    form.set_numbers(numbers(p, "E"))
    fresh_empty, fresh_empty_answers = snapshot(form), copy.deepcopy(empty)

    a = answers(p, "A")
    form.reuse(a)
    form.set_numbers(numbers(p, "A"))
    use(form, p, qapp)
    a_before = copy.deepcopy(a)

    b, b_new = answers(p, "B"), answers(p, "B")
    form.reuse(b)
    form.set_numbers(numbers(p, "B"))
    assert a == a_before                               # nothing more is written into the previous case
    new = ProtocolForm(p, b_new)
    new.set_numbers(numbers(p, "B"))
    assert b == b_new                                  # loading changed the answers exactly as in a new form
    got, want = snapshot(form), snapshot(new)
    for key in want:
        if key != "items":
            assert got[key] == want[key], (pid, key)
    assert len(got["items"]) == len(want["items"]), pid
    for g, w in zip(got["items"], want["items"]):
        assert g == w, (pid, g[0])
    assert collected(form) == collected(new), pid      # and the widgets give back the same answers

    b2, b2_new = answers(p, "B"), answers(p, "B")      # the same case opened again (saved, or a colleague's change)
    form.reuse(b2)
    form.set_numbers(numbers(p, "B"))
    new2 = ProtocolForm(p, b2_new)
    new2.set_numbers(numbers(p, "B"))
    assert b2 == b2_new and snapshot(form) == snapshot(new2), pid
    new.deleteLater()
    new2.deleteLater()

    e = {}
    form.reuse(e)                                      # the reverse: an empty case after A and B
    form.set_numbers(numbers(p, "E"))
    assert e == fresh_empty_answers
    got = snapshot(form)
    for key in fresh_empty:
        if key != "items":
            assert got[key] == fresh_empty[key], (pid, key)
    for g, w in zip(got["items"], fresh_empty["items"]):
        assert g == w, (pid, g[0])
    assert collected(form) == {}, pid                  # not one value of A or B comes back
    form.deleteLater()


def test_no_reuse_list_names_real_protocols_with_a_reason():
    from sinoptik.ui.form import NO_REUSE
    for pid, why in NO_REUSE.items():
        assert pid in PROTOCOLS and why.strip()
