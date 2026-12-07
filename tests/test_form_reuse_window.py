"""Optimisation review, finding 5 (v0.122.7) in the main window: the next case of the same protocol opens in the form
the window already has, and the result is the same as in a window that builds the form new; focus and scroll start
fresh; a failed reuse builds a new form and is logged; a form with a running dictation is never reused; only a few
forms are kept; a form is reused only for the same protocol, user, workplace and editable state."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import gross  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402
from form_support import answers, snapshot  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "f.db", protocols)
    pat = db.users.create("pat", "Petar Patolog", "pathologist", "lozinka-1234", title="dr", must_change=False)
    return db, pat


@pytest.fixture
def window(qapp, protocols, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui import appfilter
    from sinoptik.ui.main_window import MainWindow, _ActivityFilter
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: QMessageBox.Ok))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Discard))
    made = []

    def make(db, user):
        w = MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"w{len(made)}.ini"), QSettings.IniFormat)
        w.show()
        made.append(w)
        return w
    yield make
    for w in made:
        w.dirty = False
        w.close()
        for f in w.findChildren(_ActivityFilter):
            appfilter.uninstall(f)


def _save(db, user, p, a, number, status="draft"):
    return db.save(None, {"case_number": number, "patient_id": f"H-{number}", "pathologist": "",
                          "assigned_to": user.username}, p, a, "tekst", status, user=user)


def _gross_protocol(protocols):
    return next(p for k, p in protocols.items() if k.startswith("colorectal_res") and gross.applies(p))


def _items(form):
    return snapshot(form)["items"]


@pytest.mark.parametrize("pid", ["breast_bmk", "autopsy_adult", "ovary_ft_perit", "colorectal"])
def test_next_case_of_a_protocol_opens_in_the_same_form_as_in_a_new_window(pid, env, window, protocols, qapp):
    db, pat = env
    p = protocols[pid] if pid != "colorectal" else _gross_protocol(protocols)
    num_a, num_b = ("11123-11125/26", "200-201/26") if gross.part_ids(p) else ("101/26", "102/26")
    ca, cb = _save(db, pat, p, answers(p, "A"), num_a), _save(db, pat, p, answers(p, "B"), num_b)
    w1 = window(db, pat)
    w1.open_case(ca)
    form = w1.form
    first = [w for w in form._all() if hasattr(w, "edit")]
    if first:
        first[0].edit.setFocus()
        getattr(first[0].edit, "insertPlainText", getattr(first[0].edit, "insert", None))(" rukom")
    w1.dirty = False
    w1.open_case(cb)
    assert w1.form is form                              # loaded into the form it had
    w2 = window(db, pat)
    w2.open_case(cb)                                    # a window that builds the form for case B
    assert w2.form is not form
    assert w1.answers == w2.answers
    got, want = snapshot(w1.form), snapshot(w2.form)
    assert got == want
    w1.update_preview()
    w2.update_preview()
    assert w1.preview.toPlainText() == w2.preview.toPlainText()     # the report text of case B, nothing of A
    assert not w1.dirty


def test_focus_and_scroll_start_fresh(env, window, protocols, qapp, monkeypatch):
    from PySide6.QtWidgets import QApplication
    db, pat = env
    p = protocols["autopsy_adult"]
    ca, cb = _save(db, pat, p, answers(p, "A"), "301/26"), _save(db, pat, p, answers(p, "B"), "302/26")
    w = window(db, pat)
    w.resize(1200, 700)
    w.open_case(ca)
    qapp.processEvents()
    form = w.form
    bar = form.verticalScrollBar()
    bar.setValue(bar.maximum())
    assert bar.value() > 0
    long = next(x for x in form._all() if type(getattr(x, "edit", None)).__name__ == "QPlainTextEdit")
    long.edit.setPlainText("\n".join(f"red {i}" for i in range(80)))
    long.edit.verticalScrollBar().setValue(long.edit.verticalScrollBar().maximum())
    cleared = []
    # the offscreen test platform gives no window the keyboard: the field the user clicked into stands for it
    monkeypatch.setattr(QApplication, "focusWidget", staticmethod(lambda: long.edit))
    monkeypatch.setattr(type(long.edit), "clearFocus", lambda self: cleared.append(self))
    w.dirty = False
    w.open_case(cb)
    assert w.form is form and bar.value() == 0
    assert long.edit.verticalScrollBar().value() == 0
    assert cleared == [long.edit]                        # the field of case A gives up the keyboard


def test_a_failed_reuse_builds_a_new_form_and_is_logged(env, window, protocols, monkeypatch):
    from sinoptik import opening
    from sinoptik.ui.form import ProtocolForm
    db, pat = env
    p = protocols["breast_bmk"]
    ca, cb = _save(db, pat, p, answers(p, "A"), "401/26"), _save(db, pat, p, answers(p, "B"), "402/26")
    w = window(db, pat)
    w.open_case(ca)
    old = w.form
    lines = []
    monkeypatch.setattr(opening, "log", lines.append)

    def broken(self, a):
        raise ValueError("pokvareno")
    monkeypatch.setattr(ProtocolForm, "reuse", broken)
    w.open_case(cb)
    assert w.form is not old and w.form.answers is w.answers
    assert w.f_case.text() == "402/26"
    assert len(lines) == 1 and "GREŠKA" in lines[0] and "pokvareno" in lines[0]
    assert old not in w._spare_forms and w.form_holder.indexOf(old) < 0


def test_a_form_with_a_running_dictation_is_never_reused(env, window, protocols):
    db, pat = env
    p = _gross_protocol(protocols)
    ca, cb = _save(db, pat, p, {}, "501/26"), _save(db, pat, p, {}, "502/26")
    w = window(db, pat)
    w.open_case(ca)
    old = w.form
    bar = old.dictation_bars()[0]
    bar.state = "recording"
    try:
        assert old.busy() and not old.reusable()
        w.open_case(cb)
        assert w.form is not old and old not in w._spare_forms   # it goes away as before
    finally:
        bar.state = "idle"


def test_a_few_forms_are_kept_and_found_again(env, window, protocols, qapp):
    import shiboken6
    from PySide6.QtCore import QCoreApplication, QEvent
    db, pat = env
    ps = [protocols[k] for k in ("breast_bmk", "stomach", "gist", "bone")]
    cases = [[_save(db, pat, p, {}, f"{600 + 10 * i + j}/26") for j in range(2)] for i, p in enumerate(ps)]
    w = window(db, pat)
    forms = []
    for i in range(3):
        w.open_case(cases[i][0])
        forms.append(w.form)
    assert w._spare_forms == forms[:2] and w.FORM_CACHE == 3
    w.open_case(cases[0][1])                             # back to the first protocol: its form, kept
    assert w.form is forms[0] and w._spare_forms == [forms[1], forms[2]]
    qapp.processEvents()                                 # shown as a new form is: once the window gets to it
    assert forms[0].answers is w.answers and not forms[0].isHidden()
    assert all(f.parent() is None and f.isHidden() for f in w._spare_forms)    # outside the window, hidden
    w.open_case(cases[3][0])                             # a fourth protocol: the oldest kept form goes
    assert w._spare_forms == [forms[2], forms[0]]
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert not shiboken6.isValid(forms[1])


def test_a_form_is_reused_only_for_the_same_shape(env, window, protocols, monkeypatch):
    from sinoptik.ui import form as form_ui
    db, pat = env
    p = protocols["breast_bmk"]
    draft1, draft2 = _save(db, pat, p, {}, "701/26"), _save(db, pat, p, {}, "702/26")
    signed = _save(db, pat, p, {}, "703/26", status="final")
    w = window(db, pat)
    w.open_case(draft1)
    f1, g1 = w.form, w.form.generation
    w.open_case(signed)                                  # not editable: another shape, another form
    assert w.form is not f1 and w.form.shape[-1] is False and f1.shape[-1] is True
    w.open_case(draft2)                                  # editable again: the kept form of the drafts
    assert w.form is f1 and w.form.generation != g1      # (one load number per case: fixation.py)
    monkeypatch.setitem(form_ui.NO_REUSE, p.id, "test")
    w.open_case(draft1)
    assert w.form is not f1                              # a protocol on the list is always built anew
