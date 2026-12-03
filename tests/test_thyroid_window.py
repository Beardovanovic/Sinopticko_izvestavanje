"""The Nuklearna medicina window (NM-2): EU-TIRADS and ACR TI-RADS forms with pictograms, the thyroid and neck
recommendations to tick, a resident's draft signed by a specialist (NM-2b; the diagrams, print and the paediatric
form parts come in NM-2c).
Bojan, 2 Dec 2026, and the coordinator's decisions of the same night."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import auth  # noqa: E402
from sinoptik import thyroid as T  # noqa: E402
from sinoptik import workplace as W  # noqa: E402
from sinoptik.auth import ui_visible  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PW = "lozinka12345"


@pytest.fixture
def db(tmp_path):
    d = CaseDB(tmp_path / "nm.db", {})
    yield d
    d.conn.close()


def _users(db):
    u = db.users
    return {"admin": u.create("admin", "Ana Admin", "admin", PW, must_change=False),
            "nm": u.create("nm", "Nina Nuklearna", "nuclear", PW, title="dr", must_change=False),
            "nm2": u.create("nm2", "Nikola Nikolić", "nuclear", PW, title="dr", must_change=False),
            "rez": u.create("rez", "Rade Rezident", "resident", PW, title="dr", must_change=False),
            "pat": u.create("pat", "Petar Patolog", "pathologist", PW, title="dr", must_change=False)}


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def quiet(monkeypatch):
    """No modal box may block a test: answers Yes, and records warnings and notes."""
    from PySide6.QtWidgets import QMessageBox
    said = []
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: said.append(("warning", a[2]))))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: said.append(("info", a[2]))))
    return said


def _win(db, user, qapp):
    from sinoptik.ui.thyroid_window import ThyroidWindow
    return ThyroidWindow(db, user, standalone=False)


@pytest.fixture
def made(db, qapp, quiet):
    """Windows made in a test, closed after it."""
    out = []

    def make(user):
        w = _win(db, user, qapp)
        out.append(w)
        return w
    yield make
    for w in out:
        w.dirty = False
        w.close()
        w.deleteLater()


def _fill(w, patient="104242", age="45"):
    w.f_patient.setText(patient)
    f = w.form
    f.rows["age_years"].set_value(age)
    f.rows["indication"].set_value("palpable")
    f.rows["cmp"].set_value("none")
    f.rows["gland_echo"].set_value("normal")
    f.rows["gland_echo"].set_comment("bez difuznih promena")
    card = f.add_nodule()
    card.set_values(lobe="right", third="upper", size_mm=["12", "10", "14"], composition="solid",
                    echogenicity="mild_hypo", shape="oval", margin="smooth", foci=["none"])
    w._changed()
    return card


def _left_click():
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    return QMouseEvent(QMouseEvent.MouseButtonPress, QPointF(2, 2), QPointF(2, 2), Qt.LeftButton, Qt.LeftButton,
                       Qt.NoModifier)


# ---------------------------------------------------------------- who works here
def test_roles_permissions_and_workplace():
    assert auth.ROLES["nuclear"] == "Lekar nuklearne medicine"
    for perm, roles in (("nm_report", {"admin", "nuclear", "resident"}), ("nm_sign", {"admin", "nuclear"}),
                        ("nm_print", {"admin", "nuclear"}), ("nm_reopen", {"admin"})):
        assert auth.PERMISSIONS[perm] == roles, perm
    assert W.NUCLEAR in W.ROLES and "nm_print" in W.ROLE_OPTIONS[W.NUCLEAR]
    main = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "workplace.opens_nuclear(user)" in main and "ThyroidWindow(db, user, standalone=True" in main
    assert main.index("opens_nuclear") < main.index('user.role == "radiologist"')
    src = (ROOT / "sinoptik" / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert '"nuclear_admin": [self.a_nuclear]' in src and "ThyroidWindow(self.db, self.user, standalone=False" in src


def test_who_opens_the_nuclear_window(db):
    u = _users(db)
    try:
        W.set_current(None)
        assert W.opens_nuclear(u["nm"]) and not W.opens_nuclear(u["rez"]) and not W.opens_nuclear(u["admin"])
        assert W.refusal(u["nm"]) is None
        W.set_current(W.NUCLEAR)
        assert W.opens_nuclear(u["rez"]) and W.opens_nuclear(u["nm"]) and not W.opens_nuclear(u["pat"])
        assert W.refusal(u["nm"]) is None and W.refusal(u["rez"]) is None
        assert W.refusal(u["pat"])                                    # a pathologist does not sign in here
        W.set_current(W.PATHOLOGIST)
        assert not W.opens_nuclear(u["rez"])                          # a resident on a pathology PC: pathology
        why = W.refusal(u["nm"])
        assert why and "Nuklearna medicina" in why
        assert ui_visible(u["admin"], "nuclear_admin") and not ui_visible(u["pat"], "nuclear_admin")
    finally:
        W.set_current(None)


# ---------------------------------------------------------------- the window
def test_window_writes_saves_and_signs(db, made, monkeypatch):
    import sinoptik.ui.thyroid_window as TW
    u = _users(db)
    w = made(u["nm"])
    assert w.f_doctor.currentData() == "nm" and w.a_final.isVisible()
    assert "Nedostaje (" in w.tabs.tabText(w.tabs.indexOf(w.missing_list))
    card = _fill(w)
    assert w.tabs.tabText(w.tabs.indexOf(w.missing_list)) == "Nedostaje" and w.dirty
    assert card.eu_badge.text() == "EU 4" and card.acr_badge.text() == "TR 4"
    assert card.eu_badge.property("cat") == T.group(4)
    assert "4 boda" in card.acr_line.text() or "4 bod" in card.acr_line.text()
    text = w.text.toPlainText()
    assert "ULTRAZVUK ŠTITASTE ŽLEZDE – EU-TIRADS" in text and "ACR TI-RADS 4" not in text
    assert "ehogenost parenhima: normalna (bez difuznih promena)" in text.lower()
    # the printed system's lines are pre-ticked; the other system's line is offered, not ticked
    boxes = {b.property("line"): b for b in card.rec_boxes}
    assert boxes["EU-TIRADS: Kontrolni ultrazvuk za godinu dana."].isChecked()
    acr_line = next(k for k in boxes if k.startswith("ACR TI-RADS: "))
    assert not boxes[acr_line].isChecked()
    assert w.save() and w.report["id"] and not w.dirty
    assert w.list.count() == 1 and "104242" in w.list.item(0).text() and "EU 4" in w.list.item(0).text()
    monkeypatch.setattr(TW, "confirm_password", lambda *a, **k: True)
    w.finalize()
    assert w.report["status"] == "final" and w.report["finalized_by"] == "nm"
    assert not w.a_save.isEnabled() and not w.a_final.isEnabled() and w.a_reopen.isVisible()
    assert not w.form.rows["indication"].edits[0].isEnabled() and w.state_banner.text().startswith("Potpisan nalaz")
    assert w.text.toPlainText() == w.report["report_text"]


def test_a_ticked_acr_line_prints_without_its_prefix_on_an_eu_report(db, made):
    u = _users(db)
    w = made(u["nm"])
    card = _fill(w)
    boxes = {b.property("line"): b for b in card.rec_boxes}
    acr_line = next(k for k in boxes if k.startswith("ACR TI-RADS: "))
    boxes[acr_line].setChecked(True)
    w._changed()
    assert card.nodule["rec_auto"] is False and acr_line in card.nodule["rec"]
    text = w.text.toPlainText()
    assert acr_line.removeprefix("ACR TI-RADS: ") in text and "ACR TI-RADS:" not in text
    # with both systems printed the prefix stays
    w.f_systems.setCurrentIndex(w.f_systems.findData("both"))
    assert acr_line in w.text.toPlainText()
    # the doctor's own line
    card.rec_other.setText("Kontrola kod endokrinologa.")
    card._rec_changed()
    w._refresh()
    assert "Kontrola kod endokrinologa." in w.text.toPlainText()


def test_a_resident_writes_a_draft_but_does_not_sign(db, made, monkeypatch):
    import sinoptik.ui.thyroid_window as TW
    u = _users(db)
    w = made(u["rez"])
    assert not w.a_final.isVisible()
    assert "Specijalizant piše nacrt" in w.state_banner.text()
    _fill(w)
    assert w.save() and w.report["status"] == "draft"
    monkeypatch.setattr(TW, "confirm_password", lambda *a, **k: pytest.fail("a resident does not sign"))
    w.finalize()
    assert w.report["status"] == "draft"
    # the specialist opens the resident's draft and signs it
    s = made(u["nm"])
    s.open_report(w.report["id"])
    monkeypatch.setattr(TW, "confirm_password", lambda *a, **k: True)
    s.finalize()
    assert s.report["status"] == "final" and s.report["finalized_by"] == "nm"


def test_an_incomplete_report_is_not_signed(db, made, monkeypatch, quiet):
    import sinoptik.ui.thyroid_window as TW
    u = _users(db)
    w = made(u["nm"])
    w.f_patient.setText("104242")
    w.form.add_nodule()
    w._changed()
    monkeypatch.setattr(TW, "confirm_password", lambda *a, **k: pytest.fail("no signature when incomplete"))
    w.finalize()
    assert w.report.get("status") == "draft" and quiet and quiet[-1][0] == "warning"
    assert w.tabs.currentWidget() is w.missing_list
    # the missing field of the nodule is marked on its card
    card = w.form.cards[0]
    assert card.rows["composition"].property("missing")
    assert w.missing_list.count() > 1


def test_recommendation_lines_wrap_and_a_click_on_the_text_ticks(db, made):
    u = _users(db)
    w = made(u["nm"])
    card = _fill(w)
    assert all(b.parentWidget().minimumSizeHint().width() < 120 for b in card.rec_boxes)
    acr = next(b for b in card.rec_boxes if not b.isChecked())
    acr.label.mousePressEvent(_left_click())
    assert acr.isChecked() and acr.property("line") in card.nodule["rec"]


def test_category_override_needs_a_reason(db, made):
    u = _users(db)
    w = made(u["nm"])
    card = _fill(w)
    card.eu_pick.setCurrentIndex(card.eu_pick.findData(5))
    w._changed()
    assert card.eu_badge.text() == "EU 5"
    assert any(k == "n1.eu_reason" for k, _t in T.missing(w.collect()))
    card.eu_reason.setText("klinički suspektno")
    card._pick_changed()
    w._changed()
    assert not any(k == "n1.eu_reason" for k, _t in T.missing(w.collect()))
    # removing renumbers
    w.form.add_nodule()
    w.form.remove_nodule(w.form.cards[0])
    assert [c.nodule["n"] for c in w.form.cards] == [1]


def test_reopen_by_the_signer_with_a_reason(db, made, monkeypatch):
    import sinoptik.ui.thyroid_window as TW
    u = _users(db)
    w = made(u["nm"])
    _fill(w)
    monkeypatch.setattr(TW, "confirm_password", lambda *a, **k: True)
    w.finalize()
    first = w.report["id"]
    w.new_exam()
    assert w.report["id"] is None and not w.form.cards
    w.open_report(first)
    monkeypatch.setattr(TW.QInputDialog, "getText", staticmethod(lambda *a, **k: ("ispravka veličine", True)))
    assert w.a_reopen.isEnabled()
    w.reopen()
    assert w.report["status"] == "draft" and w.a_save.isEnabled()
    other = made(u["nm2"])
    other.open_report(first)
    assert not other.a_reopen.isVisible()                                # a draft again


def test_a_conflict_overwrites_nothing(db, made, monkeypatch):
    u = _users(db)
    w = made(u["nm"])
    _fill(w)
    assert w.save()
    # a second window saves first: the first one is told, nothing is overwritten
    b = made(u["nm2"])
    b.open_report(w.report["id"])
    b.form.rows["clinical"].set_value("drugi tekst")
    b._changed()
    assert b.save()
    shown = []
    monkeypatch.setattr(w, "_conflict", lambda reason: shown.append(reason))
    w.form.rows["clinical"].set_value("moj tekst")
    w._changed()
    assert not w.save() and shown
    assert T.NmStore(db.conn).get(w.report["id"])["answers"]["clinical"] == "drugi tekst"


def test_no_half_shown_lymph_node_part(db, made):
    """NM-2b: the window has the nodules; the cervical lymph nodes come whole in NM-2c."""
    from PySide6.QtWidgets import QGroupBox
    u = _users(db)
    w = made(u["nm"])
    titles = [g.title() for g in w.form.findChildren(QGroupBox)]
    assert "5. Čvorovi" in titles and "6. Zaključak" in titles
    assert not any("Limfni" in t for t in titles)

