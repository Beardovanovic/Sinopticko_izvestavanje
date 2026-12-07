"""The Nuklearna medicina window (NM-2): EU-TIRADS and ACR TI-RADS forms with pictograms, the thyroid and neck
recommendations to tick, a resident's draft signed by a specialist (NM-2b); the cervical lymph nodes, the diagrams,
print and PDF, the paediatric form parts and the nodules of the previous examination (NM-2c).
Bojan, 2 Dec 2026, and the coordinator's decisions of the same night."""
import os
from datetime import date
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
    f.nodes_clear.setChecked(True)          # v0.123.0: an EU-TIRADS 4 nodule needs the neck examined (EU17 R6)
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


# ---------------------------------------------------------------- NM-2c: lymph nodes, print, diagrams, children, previous exam
def test_print_and_pdf_only_for_a_specialist(db, made, monkeypatch, tmp_path):
    import sinoptik.ui.thyroid_window as TW
    u = _users(db)
    rez = made(u["rez"])
    assert not rez.a_print.isVisible()                                   # residents print nothing
    _fill(rez)
    asked = []
    monkeypatch.setattr(TW.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: asked.append(1) or ("", "")))
    rez.save_pdf()
    assert not asked
    w = made(u["nm"])
    assert w.a_print.isVisible()
    _fill(w)
    html = w._html()
    assert "ULTRAZVUK ŠTITASTE ŽLEZDE – EU-TIRADS" in html and "104242" in html and "NACRT" in html
    out = tmp_path / "nalaz.pdf"
    monkeypatch.setattr(TW.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(out), "PDF")))
    w.save_pdf()
    assert out.read_bytes().startswith(b"%PDF")


def test_the_diagrams_place_nodules_and_lymph_nodes(db, made):
    u = _users(db)
    w = made(u["nm"])
    _fill(w)
    assert w.map.points and w.map.points[0]["lobe"] == "right"
    assert w.transverse.ratio_text() == "Čvor 1: AP/T = 0,8"
    w.place_btn.setChecked(True)
    assert w.map.placing and not w.neck.placing
    w.selected = None
    w._map_placed("left", "lower")                                       # a click places a new nodule
    assert len(w.form.cards) == 2 and w.form.cards[1].nodule["values"]["lobe"] == ["left"]
    assert w.form.cards[1].nodule["values"]["third"] == ["lower"]
    w._map_placed("isthmus", "")                                         # the selected nodule moves to the isthmus
    assert w.form.cards[1].nodule["values"]["lobe"] == ["isthmus"] and not w.form.cards[1].nodule["values"].get("third")
    w.map_tabs.setCurrentIndex(1)
    assert w.neck.placing and not w.map.placing
    w.selected_node = None
    w._neck_placed("III", "right")
    assert len(w.form.node_cards) == 1 and w.form.node_cards[0].node["values"] == {"level": "III", "side": "right"}
    assert w.neck.points[0]["level"] == "III"
    w.select_nodule(1)
    assert w.tabs.currentWidget() is w.map_panel and w.map_tabs.currentIndex() == 0
    assert w.selected == 1


def test_a_child_gets_the_paediatric_note_and_lines(db, made):
    u = _users(db)
    w = made(u["nm"])
    card = _fill(w, age="12")
    assert not w.form.paed.isHidden() and T.CHILD_TAG in card.eu_line.text()
    offered = [b.property("line") for b in card.rec_boxes]
    assert offered == list(T.PAED_LINES.values())
    assert not any(b.isChecked() for b in card.rec_boxes)                # nothing pre-ticked for a child
    card.rec_boxes[0].setChecked(True)
    w._changed()
    assert T.PAED_LINES["P1"] in w.text.toPlainText() and T.PAED_NOTE in w.text.toPlainText()
    keys = list(T.PAED_LINES)                                            # Betezda III/IV: ETA and ATA, one or both
    eta, ata = card.rec_boxes[keys.index("P8a")], card.rec_boxes[keys.index("P8b")]
    assert not eta.isChecked() and not ata.isChecked()
    ata.setChecked(True)
    w._changed()
    shown = w.text.toPlainText()
    assert T.PAED_LINES["P8b"] in shown and T.PAED_P8_ETA not in shown
    eta = card.rec_boxes[keys.index("P8a")]                               # the list is rebuilt after a tick
    assert not eta.isChecked() and card.rec_boxes[keys.index("P8b")].isChecked()
    eta.setChecked(True)
    w._changed()
    shown = w.text.toPlainText()
    assert "– " + T.PAED_P8_ETA in shown and "– " + T.PAED_P8_ATA in shown
    assert shown.index(T.PAED_P8_ETA) < shown.index(T.PAED_P8_ATA)
    # the long paediatric sentences wrap: a recommendation line never makes the form wider
    assert all(b.parentWidget().minimumSizeHint().width() < 120 for b in card.rec_boxes)
    w.form.rows["age_years"].set_value("0")                               # an infant: 0 is a valid age
    w._changed()
    assert not w.form.paed.isHidden()
    w.form.rows["age_years"].set_value("18")                              # 18: adult rules
    w._changed()
    assert w.form.paed.isHidden() and T.CHILD_TAG not in card.eu_line.text()


def test_nodules_of_the_previous_examination(db, made, monkeypatch, quiet):
    import sinoptik.ui.thyroid_window as TW
    u = _users(db)
    w = made(u["nm"])
    _fill(w)
    w.form.previous.emit()                                               # no earlier signed report yet
    assert quiet[-1][0] == "info" and len(w.form.cards) == 1
    monkeypatch.setattr(TW, "confirm_password", lambda *a, **k: True)
    w.finalize()
    w.new_exam()
    w.f_patient.setText("104242")
    w._changed()
    w.form.previous.emit()
    assert len(w.form.cards) == 1
    v = w.form.cards[0].nodule["values"]
    assert v["lobe"] == ["right"] and v["prev_size_mm"] == ["12", "10", "14"] and "composition" not in v
    assert v["prev_date"] == T.date_label(date.today().isoformat())


def test_the_shape_row_suggests_taller_than_long_for_eu_only(db, made):
    """Bojan, 7 Dec 2026: AP/L > 1 is suggested as „Viši nego duži” (EU-TIRADS only); the doctor confirms."""
    u = _users(db)
    w = made(u["nm"])
    card = _fill(w)
    extra = card.rows["shape"].extra
    assert extra.isHidden()                                              # 12 × 10 × 14: AP/T 0,8, AP/L 0,7
    card.set_values(size_mm=["14", "12", "10"])
    w._changed()
    assert not extra.isHidden() and extra.text().startswith("Prema merama: viši nego duži (AP/L = 1,2)")
    assert card.nodule["values"]["shape"] == "oval"                      # nothing is set by itself
    assert w.transverse.ratio_text() == "Čvor 1: AP/T = 0,9 · AP/L = 1,2 – viši nego duži (EU-TIRADS)"
    card.set_values(shape="taller_long")
    w._changed()
    assert extra.isHidden()
    assert card.eu_badge.text() == "EU 5" and card.acr_badge.text() == "TR 4"    # ACR: 2 + 2 + 0 + 0 + 0
    assert "oblik: viši nego duži" in w.text.toPlainText()


def test_v0123_rules_on_the_form(db, made, monkeypatch):
    """Coordinator's decisions of 7 Dec 2026 (P1, P4, P5, P7): the ETE field, the old margin option shown only when a
    report has it, the EU-TIRADS 4 modifiers and the Betezda advice on screen, the neck tick."""
    import sinoptik.ui.thyroid_window as TW
    u = _users(db)
    w = made(u["nm"])
    card = _fill(w)
    old_ete = card.rows["margin"].choices.buttons["ete"]
    assert old_ete.isHidden() and "ete" in card.rows                     # the new field; the old option hidden
    card.set_values(ete="obvious", halo="thick", vascularity="type2")
    w._changed()
    assert card.acr_line.text().startswith("ACR TI-RADS: 2 + 2 + 0 + 3 + 0 = 7")
    card.set_values(ete="suspected")                                    # v0.125.0 (RD1): only obvious ETE scores 3
    w._changed()
    assert card.acr_line.text().startswith("ACR TI-RADS: 2 + 2 + 0 + 0 + 0 = 4")
    assert not card.eu4_line.isHidden() and "veći rizik – debeo halo" in card.eu4_line.text()
    assert "manji rizik – periferna vaskularizacija (tip II)" in card.eu4_line.text()
    assert "Uz EU-TIRADS 4" not in w.text.toPlainText()                  # on screen only
    card.rows["margin"].set_value("ete")                                 # a report saved before v0.123.0
    assert not old_ete.isHidden()
    # Betezda advice under the badge (adult, EU-TIRADS 5 + benign)
    card.set_values(margin="irregular")
    w._changed()
    card.set_results([{"category": "ii", "roman": "II", "label": "Benigno"}])
    assert not card.bt_note.isHidden() and "u roku od 3 meseca" in card.bt_note.text()
    card.set_results([])
    assert card.bt_note.isHidden()
    # the neck tick: printed; unticked when a lymph node is added; missing without it for EU-TIRADS 4/5
    assert w.form.nodes_clear.isChecked() and T.NODES_CLEAR_TEXT in w.text.toPlainText()
    w.form.nodes_clear.setChecked(False)
    w._changed()
    assert "nodes" in [k for k, _t in T.missing(w.collect())]
    w.form.nodes_clear.setChecked(True)
    w.form.add_node()
    assert not w.form.nodes_clear.isChecked()
    monkeypatch.setattr(TW.QMessageBox, "information", staticmethod(lambda *a, **k: None))
    w.form.nodes_clear.setChecked(True)                                  # refused while a node card exists
    assert not w.form.nodes_clear.isChecked()


def test_the_lymph_node_part(db, made):
    from PySide6.QtWidgets import QGroupBox
    u = _users(db)
    w = made(u["nm"])
    titles = [g.title() for g in w.form.findChildren(QGroupBox)]
    assert "6. Limfni čvorovi vrata" in titles and "7. Zaključak" in titles
    card = w.form.add_node()
    card.rows["level"].set_value("II")
    card.rows["size_mm"].set_value(["12", "9", "8"])
    card.rows["node_features"].set_value(["no_hilum"])
    card.collect()
    w._changed()
    assert card.badge.text() == "Neodređen" and "ETA 2013" in card.calc.text()
    assert "Limfni čvor 1 – Nivo II" in w.text.toPlainText()
    w.form.remove_node(card)
    assert not w.form.node_cards


def test_a_suspicious_lymph_node_gives_one_recommendation_in_the_node_part(db, made):
    u = _users(db)
    w = made(u["nm"])
    card = _fill(w)
    w.form.add_nodule().set_values(lobe="left", third="lower", size_mm=["30", "20", "20"],
                                   composition="spongiform_entire", echogenicity="isoechoic", shape="oval",
                                   margin="smooth", foci=["none"])
    node = w.form.add_node()
    for k, v in (("level", "III"), ("side", "right"), ("node_features", ["no_hilum", "micro"])):
        node.rows[k].set_value(v)
    node.collect()
    w._changed()
    line = ("Suspektan limfni čvor: punkcija limfnog čvora (citologija i tireoglobulin iz ispirka igle) "
            "i najsuspektnijeg čvora (čvor 1, EU-TIRADS 4).")
    assert [b.property("line") for b in w.form.node_rec_boxes] == [line]
    assert w.form.node_rec_boxes[0].isChecked() and not w.form.node_rec_title.isHidden()
    assert not any("limfnog" in b.property("line") for c in w.form.cards for b in c.rec_boxes)
    text = w.text.toPlainText()
    assert text.count("punkcija limfnog čvora") == 1 and "Preporuka: " + line in text
    w.form.node_rec_boxes[0].setChecked(False)                              # the doctor unticks it
    w._changed()
    assert "punkcija limfnog čvora" not in w.text.toPlainText()
    assert w.save() and w.report["node_rec_auto"] is False and w.report["node_rec"] == []
    assert not w.form.node_rec_boxes[0].isChecked()                        # kept after saving
    assert card.nodule["n"] == 1
