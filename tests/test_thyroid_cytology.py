"""NM-4 (ulazi.md 4.2, steps 4-6): the Betezda thyroid cytology case of an FNA order of Nuklearna medicina. The case
opened from the order starts with five fields filled in; Nuklearna medicina sees the Betezda category and the whole
signed report of the case linked to its own order, never a draft (Bojan, 2 Dec 2026: "Nuklearna medicina sees our
whole report when we Finalizuj report"); the pathologist reads the signed thyroid reports in the tab „Nuklearna
medicina”. No risk of malignancy and no MKB code (Bojan, 2 Dec 20:41)."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import order_links as L  # noqa: E402
from sinoptik import thyroid as T  # noqa: E402
from sinoptik import thyroid_cytology as C  # noqa: E402
from sinoptik import thyroid_orders as N  # noqa: E402
from sinoptik.auth import PERMISSIONS, UI_OPTIONS, ui_visible  # noqa: E402
from tests.test_thyroid_orders import PW, _order, _report, _users, db, protocols, qapp, quiet  # noqa: E402,F401


def _sign(db, protocols, number, answers, user, case_id=None, text="POTPISAN CITOLOSKI NALAZ"):
    return db.save(case_id, {"case_number": number, "patient_id": "104242"}, protocols["cy_thyroid"], answers, text,
                   "final", user=user)


def _sign_report(db, u, r):
    store = T.NmStore(db.conn)
    rep = store.get(r["id"])
    for f in rep["nodules"]:
        f["rec"] = f.get("rec") or T.default_rec(rep, f["n"])
    return store.finalize(rep, u["nm"])


def _received(db, u, number="777/26", **answers):
    s, r, o = _order(db, u, **answers)
    a = s.save(o, u["nm"])
    s.receive(a["id"], db.users, "teh", PW, 4, case_number=number)
    return s, r, s.get(a["id"])


# ---------------------------------------------------------------- the case opened from the order
def test_prefill_writes_only_the_five_fields_and_no_rom_or_code(db, protocols):
    u = _users(db)
    _s, r, o = _order(db, u)
    got = C.prefill(o, r)
    assert set(got) <= set(C.PREFILLED)
    assert got["procedure"] == "fna_us" and got["specimen_site"] == "right_lobe" and got["nodule_size"] == "18"
    assert got["imaging_finding"].startswith("EU-TIRADS 5, ACR TI-RADS TR4") and "čvor 1, desni režanj" in \
        got["imaging_finding"] and "18 × 12 × 10 mm" in got["imaging_finding"]
    assert got["clinical_data"] == o["answers"]["o_clinical"]
    assert "rom_note" not in got and "icd10" not in got
    assert set(got) <= {it.id for it in protocols["cy_thyroid"].items()}       # ids of the template itself
    assert protocols["cy_thyroid"].item("specimen_site") and protocols["cy_thyroid"].item("procedure")
    o["answers"]["o_guidance"] = "Palpacija"
    assert C.prefill(o, r)["procedure"] == "fna_palp"
    left = C.prefill(dict(o, nodule_n=2), r)
    assert left["specimen_site"] == "left_lobe" and left["nodule_size"] == "9"
    assert set(C.prefill(o)) == {"procedure", "clinical_data"}          # without the report: what the order has


def test_order_start_gives_the_template_and_the_number_given_at_the_reception(db, protocols):
    u = _users(db)
    s, _r, o = _order(db, u)
    a = s.save(o, u["nm"])
    start = C.order_start(db.conn, a)
    assert start["protocol"] == "cy_thyroid" and start["case_number"] == "" and start["answers"]["procedure"]
    s.receive(a["id"], db.users, "teh", PW, 4, case_number="777/26")
    assert C.order_start(db.conn, s.get(a["id"]))["case_number"] == "777/26"
    _sign(db, protocols, "777/26", {"category": "ii"}, u["pat"])
    assert C.order_start(db.conn, s.get(a["id"]))["case_number"] == ""         # the case exists now


# ---------------------------------------------------------------- the result back at Nuklearna medicina
def test_cytology_line_and_betezda_only_after_signing(db, protocols):
    u = _users(db)
    _s, r, a = _received(db, u)
    info = C.cytology(db.conn, a["id"])
    assert info["state"] == "waiting" and info["cyto_line"] == "Citologija: čeka slučaj PH 777/26"
    cid = db.save(None, {"case_number": "777/26", "patient_id": "104242"}, protocols["cy_thyroid"],
                  {"category": "iv"}, "NACRT", "draft", user=u["pat"])
    info = C.cytology(db.conn, a["id"])
    assert info["state"] == "work" and info["bethesda"] is None and info["text"] == ""
    assert info["cyto_line"] == "Citologija u radu (PH 777/26)"
    _sign(db, protocols, "777/26", {"category": "iv", "sub_iv": "x"}, u["pat"], case_id=cid)
    info = C.cytology(db.conn, a["id"])
    assert info["state"] == "final" and info["text"].startswith("POTPISAN CITOLOSKI NALAZ")
    assert info["bethesda"] == {"category": "iv", "roman": "IV", "label": "Folikularna neoplazma"}
    assert info["cyto_line"].startswith("Betezda IV – Folikularna neoplazma · potpisano ")
    assert info["cyto_line"].endswith(" · PH 777/26")
    assert C.bethesda_group(info["bethesda"]) == "suspicious"
    assert C.results_of_reports(db.conn, [r["id"], 999]) == {r["id"]: [info["bethesda"]]}


@pytest.mark.parametrize("cat, group", [("i", "unsure"), ("ii", "benign"), ("iii", "unsure"), ("iv", "suspicious"),
                                        ("v", "suspicious"), ("vi", "malignant"), (None, "none")])
def test_betezda_groups(cat, group):
    res = {"category": cat, "roman": "X", "label": "y"} if cat else None
    assert C.bethesda_group(res) == group
    assert C.bethesda_text(res) == ("Betezda X – y" if cat else "")


def test_cancelled_orders_and_drafts_give_no_result(db, protocols):
    u = _users(db)
    _s, r, a = _received(db, u)
    db.save(None, {"case_number": "777/26", "patient_id": "104242"}, protocols["cy_thyroid"], {"category": "vi"},
            "NACRT", "draft", user=u["pat"])
    assert C.results_of_reports(db.conn, [r["id"]]) == {}
    assert C.results_of_reports(db.conn, []) == {}


def test_permissions_and_workplaces():
    from sinoptik import workplace as W
    assert PERMISSIONS[C.PERM_CYTOLOGY] == {"admin", "nuclear"}
    assert PERMISSIONS[C.PERM_NM_VIEW] == {"admin", "pathologist", "resident"}
    assert UI_OPTIONS["nm_cytology"] == (C.PERM_CYTOLOGY,) and UI_OPTIONS["nuclear_tab"] == (C.PERM_NM_VIEW,)
    assert "nm_cytology" in W.ROLE_OPTIONS[W.NUCLEAR]
    for role in (W.PATHOLOGIST, W.GROSSING):
        assert "nuclear_tab" in W.ROLE_OPTIONS[role] and "nm_cytology" not in W.ROLE_OPTIONS[role]


def test_the_pathologists_tab_lists_only_signed_reports_and_orders(db, protocols):
    u = _users(db)
    s, r, o = _order(db, u)
    assert C.signed_of_patient(db.conn, "104242") == []                 # the report is still a draft
    _sign_report(db, u, r)
    signed = C.signed_of_patient(db.conn, "104242")
    assert [x["id"] for x in signed] == [r["id"]]
    a = s.save(o, u["nm"])
    rows = C.orders_for_case(db.conn, r["id"])
    assert [x["id"] for x in rows] == [a["id"]] and rows[0]["free"] and rows[0]["unlinked"]
    assert rows[0]["link"] == "nije povezano sa slučajem"
    s.receive(a["id"], db.users, "teh", PW, 4, case_number="777/26")
    row = C.orders_for_case(db.conn, r["id"])[0]
    assert row["free"] and not row["unlinked"] and row["link"] == "čeka slučaj 777/26"
    _sign(db, protocols, "777/26", {"category": "ii"}, u["pat"])
    row = C.orders_for_case(db.conn, r["id"])[0]
    assert not row["free"] and row["link"] == "povezano sa slučajem 777/26"


# ---------------------------------------------------------------- the windows
def test_nm_window_shows_the_badge_and_the_signed_report(db, protocols, qapp, quiet):
    from sinoptik.ui.thyroid_window import ThyroidWindow
    u = _users(db)
    _s, r, a = _received(db, u)
    rez = ThyroidWindow(db, u["res"], standalone=False)
    try:
        assert not rez.tabs.isTabVisible(rez.tabs.indexOf(rez.cyto_tab))     # a resident does not read it
    finally:
        rez.deleteLater()
    w = ThyroidWindow(db, u["nm"], standalone=False)
    try:
        assert w.tabs.isTabVisible(w.tabs.indexOf(w.cyto_tab))
        w.open_report(r["id"])
        card = w.form.cards[0]
        assert "Citologija: čeka slučaj PH 777/26" in card.orders_line.text() and card.bt_box.isHidden()
        assert w.cyto_pick.count() == 1 and w.cyto_panel.text.isHidden()
        _sign(db, protocols, "777/26", {"category": "vi"}, u["pat"], text="MALIGNO – PAPILARNI KARCINOM")
        w._tick()
        assert not card.bt_box.isHidden()
        badges = [card.bt_row.itemAt(i).widget() for i in range(card.bt_row.count() - 1)]
        assert [b.text() for b in badges] == ["Betezda VI – Maligno"] and badges[0].property("cat") == "malignant"
        assert "Betezda VI – Maligno · potpisano" in card.orders_line.text()
        assert not w.cyto_panel.text.isHidden() and "PAPILARNI KARCINOM" in w.cyto_panel.text.toPlainText()
        assert w.cyto_panel.title().startswith("Citologija")
        assert "Betezda VI" in w.list.item(0).text()
    finally:
        w.dirty = False
        w.deleteLater()


def test_reporting_window_tab_starts_a_prefilled_case_from_the_order(db, protocols, qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings, Qt

    from sinoptik.ui import main_window as MW
    from sinoptik.ui.main_window import MainWindow
    warned = []
    monkeypatch.setattr(MW.QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    monkeypatch.setattr(MW.QMessageBox, "information", lambda *a, **k: warned.append(a[2]))
    monkeypatch.setattr(MW.QMessageBox, "question", lambda *a, **k: MW.QMessageBox.Discard)
    u = _users(db)
    s, r, a = _received(db, u, number="11300/26")
    _sign_report(db, u, r)
    w = MainWindow(db.protocols, db, u["pat"])
    w.settings = QSettings(str(tmp_path / "t.ini"), QSettings.IniFormat)
    try:
        assert ui_visible(u["pat"], "nuclear_tab")
        w.f_pid.setText("104242")
        w.refresh_patient_cases()
        p = w.nuclear
        idx = w.right_tabs.indexOf(p)
        assert w.right_tabs.isTabVisible(idx) and w.right_tabs.tabText(idx) == "Nuklearna medicina (1)"
        assert p.pick.count() == 1 and "Ultrazvuk štitaste žlezde" in p.pick.itemText(0)
        assert "čeka slučaj 11300/26" in p.orders.text() and p.link_btn.isHidden()   # linked at the reception
        assert len(p.map.points) == 2 and p.map.selected == 1
        acts = p.new_menu.actions()
        assert not p.new_btn.isHidden() and len(acts) == 1 and acts[0].text().startswith(f"Uputnica {a['number']}")
        acts[0].trigger()
        assert w.from_order["id"] == a["id"] and w.f_protocol.currentData(Qt.UserRole) == "cy_thyroid"
        assert w.f_case.text() == "11300/26" and w.f_pid.text() == "104242"
        assert w.answers["procedure"] == "fna_us" and w.answers["specimen_site"] == "right_lobe"
        assert w.answers["nodule_size"] == "18" and w.answers["imaging_finding"].startswith("EU-TIRADS 5")
        assert "rom_note" not in w.answers and "icd10" not in w.answers
        model = w.f_protocol.model()
        assert not model.item(w.f_protocol.findData("stomach", Qt.UserRole)).isEnabled()
        assert "Nuklearna medicina" in w.l_links.text() and "samo Betezda citologija" in w.l_links.text()
        assert w.save()
        assert L.case_of(db.conn, L.NM, a["id"])["case_id"] == w.case_id and w.from_order is None and not warned
        assert "povezano sa slučajem 11300/26" in p.orders.text() and p.new_btn.isHidden()
    finally:
        w.dirty = False
        w.close()
        w.deleteLater()


def test_reporting_window_links_an_order_to_the_open_cytology_case(db, protocols, qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings

    from sinoptik.ui import main_window as MW
    from sinoptik.ui.main_window import MainWindow
    warned = []
    monkeypatch.setattr(MW.QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    u = _users(db)
    s, r, o = _order(db, u)
    a = s.save(o, u["nm"])
    _sign_report(db, u, r)
    stomach = db.save(None, {"case_number": "500/26", "patient_id": "104242"}, protocols["stomach"], {}, "t",
                      "draft", user=u["pat"])
    cid = db.save(None, {"case_number": "501/26", "patient_id": "104242"}, protocols["cy_thyroid"], {}, "t",
                  "draft", user=u["pat"])
    w = MainWindow(db.protocols, db, u["pat"])
    w.settings = QSettings(str(tmp_path / "t.ini"), QSettings.IniFormat)
    try:
        w.open_case(stomach)
        p = w.nuclear
        assert not p.link_btn.isHidden()
        assert not p.link_order(a) and "Betezda citologija štitaste žlezde" in warned[-1]
        w.open_case(cid)
        assert p.case_ref == (cid, "501/26") and p.link_order(a)
        assert L.case_of(db.conn, L.NM, a["id"])["case_id"] == cid and "povezano sa slučajem 501/26" in p.orders.text()
    finally:
        w.dirty = False
        w.close()
        w.deleteLater()
