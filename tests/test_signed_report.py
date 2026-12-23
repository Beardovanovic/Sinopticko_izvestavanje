"""B2 (Bojan, 2 Dec 2026: "Nuklearna medicina sees our whole report when we Finalizuj report" – and the same for the
Centar za imidžing dijagnostiku): the centre sees the SIGNED pathology report of the case linked to its own order,
with every signed addendum, read only; never a draft; the last signed version while the case is amended or completed;
„Novi slučaj po uputnici” starts a case from an order and links it at the first save."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import imaging as I  # noqa: E402
from sinoptik import imaging_orders as O  # noqa: E402
from sinoptik import order_links as L  # noqa: E402
from sinoptik import workplace as W  # noqa: E402
from sinoptik.auth import ui_visible  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402
from tests.test_imaging import PW, _complete, _users  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DRAFT = "NACRT KOJI CENTAR NE SME DA VIDI"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture
def db(tmp_path, protocols):
    d = CaseDB(tmp_path / "b2.db", protocols)
    yield d
    d.conn.close()


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _order(db, u, procedure=None, protocol=None):
    r = I.ImagingStore(db.conn).finalize(_complete(), u["rad"], {"rad": "dr Ivana Ivić"})
    s = O.OrderStore(db.conn)
    o = s.new_for(r["id"], 1)
    o["answers"].update({"o_needle": "14 G", "o_cores": 4})
    if procedure:
        o["answers"]["o_procedure"] = procedure
    if protocol:
        o["answers"]["o_protocol"] = protocol
    return r, s, s.save(o, u["rad"])


def _save(db, protocols, number, text, status="draft", cid=None, user=None, protocol="breast_invasive_bx"):
    return db.save(cid, {"case_number": number, "patient_id": "104242"}, protocols[protocol], {}, text, status,
                   user=user)


# ---------------------------------------------------------------- what the centre sees
def test_the_centre_sees_only_signed_text_through_the_whole_life_of_a_case(db, protocols):
    u = _users(db)
    _r, s, o = _order(db, u)
    info = L.signed_report(db.conn, L.IMG, o["id"])
    assert info["state"] == "none" and info["text"] == "" and "nije povezana" in info["line"]
    s.receive(o["id"], db.users, "teh", PW, 4, case_number="10800/26")
    info = L.signed_report(db.conn, L.IMG, o["id"])
    assert info["state"] == "waiting" and info["line"] == "Patologija: čeka slučaj PH 10800/26"
    cid = _save(db, protocols, "10800/26", DRAFT, user=u["pat"])
    info = L.signed_report(db.conn, L.IMG, o["id"])
    assert info["state"] == "work" and info["text"] == "" and "u radu" in info["line"]
    assert DRAFT not in repr(info)
    _save(db, protocols, "10800/26", "POTPISAN IZVESTAJ v1", "final", cid, u["pat"])
    db.add_addendum(cid, "HER2 negativan (0).", u["pat"], "potpis dodatka")
    info = L.signed_report(db.conn, L.IMG, o["id"])
    assert info["state"] == "final" and info["signed_by"] == "pat" and info["version"] == 1
    assert info["text"].startswith("POTPISAN IZVESTAJ v1") and "DODATAK 1" in info["text"]
    assert "HER2 negativan (0)." in info["text"] and info["text"] == db.full_report(cid)
    assert info["line"].startswith("Patologija: potpisano ") and info["line"].endswith("PH 10800/26")
    # an amendment: the last signed version (with the addendum signed before it) stays visible
    db.amend(cid, u["pat"], "ispravka veličine")
    _save(db, protocols, "10800/26", DRAFT, cid=cid, user=u["pat"])
    info = L.signed_report(db.conn, L.IMG, o["id"])
    assert info["state"] == "changing" and info["version"] == 1 and "izveštaj se menja" in info["line"]
    assert "POTPISAN IZVESTAJ v1" in info["text"] and "HER2 negativan" in info["text"] and DRAFT not in repr(info)
    _save(db, protocols, "10800/26", "POTPISAN IZVESTAJ v2", "final", cid, u["pat"])
    info = L.signed_report(db.conn, L.IMG, o["id"])
    assert info["state"] == "final" and info["version"] == 2 and "verzija 2" in info["line"]
    assert info["note"] == "Izmenjen izveštaj (verzija 2), razlog: ispravka veličine"
    assert [e["version"] for e in info["earlier"]] == [1] and "POTPISAN IZVESTAJ v1" in info["earlier"][0]["text"]
    # reopened to be completed: the released report is kept and shown until it is signed again
    db.reopen(cid, u["pat"], "dopuna")
    _save(db, protocols, "10800/26", DRAFT, cid=cid, user=u["pat"])
    info = L.signed_report(db.conn, L.IMG, o["id"])
    assert info["state"] == "changing" and "dopunjuje" in info["line"] and DRAFT not in repr(info)
    assert info["text"].startswith("POTPISAN IZVESTAJ v2") and "DODATAK 1" in info["text"]
    _save(db, protocols, "10800/26", "POTPISAN IZVESTAJ v2 dopunjen", "final", cid, u["pat"])
    info = L.signed_report(db.conn, L.IMG, o["id"])
    assert info["state"] == "final" and info["text"].startswith("POTPISAN IZVESTAJ v2 dopunjen")
    # the history of the case is as before: reopening does not add a replaced version
    assert [v["version"] for v in db.versions(cid)] == [1]


def test_reopen_of_a_draft_keeps_nothing_and_a_deleted_case_lets_the_order_wait_again(db, protocols):
    u = _users(db)
    _r, _s, o = _order(db, u)
    cid = _save(db, protocols, "10900/26", DRAFT, user=u["pat"])
    L.link(db.conn, L.IMG, o["id"], "10900/26", u["pat"])
    db.reopen(cid, u["pat"], "x")
    assert db.conn.execute("SELECT COUNT(*) FROM released_reports").fetchone()[0] == 0
    db.delete(cid, u["admin"])
    info = L.signed_report(db.conn, L.IMG, o["id"])
    assert info["state"] == "waiting" and L.case_of(db.conn, L.IMG, o["id"])["case_id"] is None
    cid2 = _save(db, protocols, "10900/26", "novi", user=u["pat"])
    assert L.case_of(db.conn, L.IMG, o["id"])["case_id"] == cid2


def test_other_cases_of_the_patient_stay_hidden(db, protocols):
    u = _users(db)
    _r, _s, o = _order(db, u)
    _save(db, protocols, "11000/26", "DRUGI SLUCAJ ISTOG PACIJENTA", "final", user=u["pat"], protocol="stomach")
    info = L.signed_report(db.conn, L.IMG, o["id"])
    assert info["state"] == "none" and "DRUGI SLUCAJ" not in repr(info)


def test_suggested_protocol_of_a_new_case():
    def o(proc, prot):
        return {"answers": {"o_procedure": proc, "o_protocol": prot}}
    assert L.suggested_protocol(o("Iglena biopsija (core)", O.PROTOCOL_DEFAULT)) == "breast_invasive_bx"
    assert L.suggested_protocol(o("Iglena biopsija (core)", O.PROTOCOLS[3])) == "breast_dcis_bx"
    assert L.suggested_protocol(o(O.PROCEDURES[2], O.PROTOCOL_LN)) == "nt_lymph_node"
    assert L.suggested_protocol(o(O.FNA, O.PROTOCOL_CYTOLOGY)) == "cy_breast"
    assert L.suggested_protocol(o(O.FNA, O.PROTOCOL_DEFAULT)) == "cy_breast"     # an older FNA order
    assert L.suggested_protocol(None) is None
    assert set(L.SUGGESTED) <= set(O.PROTOCOLS)


def test_who_sees_the_pathology_panel(db):
    u = _users(db)
    assert ui_visible(u["rad"], "imaging_pathology") and ui_visible(u["admin"], "imaging_pathology")
    for k in ("pat", "teh"):
        assert not ui_visible(u[k], "imaging_pathology"), k
    assert "imaging_pathology" in W.ROLE_OPTIONS[W.IMAGING]


# ---------------------------------------------------------------- the windows
def test_imaging_window_shows_the_signed_report_under_the_order(db, protocols, qapp):
    from sinoptik.ui.imaging_window import ImagingWindow
    u = _users(db)
    r, s, o = _order(db, u)
    s.receive(o["id"], db.users, "teh", PW, 4, case_number="11100/26")
    cid = _save(db, protocols, "11100/26", DRAFT, user=u["pat"])
    w = ImagingWindow(db, u["rad"], standalone=False)
    try:
        assert w.show_pathology
        w.open_report(r["id"])
        assert w.orders_list.count() == 1 and "Patologija: PH 11100/26 · u radu" in w.orders_list.item(0).text()
        p = w.pathology
        assert p.order["id"] == o["id"] and p.text.isHidden() and not p.copy_btn.isEnabled()
        assert "još nije potpisan" in p.note.text() and DRAFT not in p.note.text() + p.text.toPlainText()
        _save(db, protocols, "11100/26", "KONACAN NALAZ: invazivni karcinom", "final", cid, u["pat"])
        w._tick()
        assert not p.text.isHidden() and p.text.toPlainText().startswith("KONACAN NALAZ")
        assert "Potpisao/la Petar Patolog" in p.note.text() or "Potpisao/la dr Petar Patolog" in p.note.text()
        assert "<pre>KONACAN NALAZ" in p.html() and "PH 11100/26" in p.html()
        p.copy()
        from PySide6.QtGui import QGuiApplication
        assert QGuiApplication.clipboard().text().startswith("KONACAN NALAZ")
        db.amend(cid, u["pat"], "ispravka")
        _save(db, protocols, "11100/26", "KONACAN NALAZ v2", "final", cid, u["pat"])
        w.refresh_orders()
        assert not p.earlier_btn.isHidden() and len(p.earlier_menu.actions()) == 1
        p.earlier_menu.actions()[0].trigger()
        assert p.text.toPlainText().startswith("KONACAN NALAZ: invazivni") and "RANIJA VERZIJA 1" in p.note.text()
        p.refresh()                    # PP2 (code review 22 Dec 2026): the chosen earlier version stays
        assert p.text.toPlainText().startswith("KONACAN NALAZ: invazivni")
        p.show_current()
        assert p.text.toPlainText().startswith("KONACAN NALAZ v2")
    finally:
        w.dirty = False
        w.close()
        w.deleteLater()


def test_imaging_window_of_a_pathologist_has_no_pathology_panel(db, qapp):
    from sinoptik.ui.imaging_window import ImagingWindow
    u = _users(db)
    w = ImagingWindow(db, u["pat"], standalone=False)
    try:
        assert not w.show_pathology and w.pathology.isHidden()
    finally:
        w.dirty = False
        w.close()
        w.deleteLater()


def test_new_case_from_an_order_links_at_the_first_save(db, protocols, qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings, Qt

    from sinoptik.ui import main_window as MW
    from sinoptik.ui.main_window import MainWindow
    warned = []
    asked = []
    monkeypatch.setattr(MW.QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    monkeypatch.setattr(MW.QMessageBox, "information", lambda *a, **k: warned.append(a[2]))
    monkeypatch.setattr(MW.QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or MW.QMessageBox.Discard)
    u = _users(db)
    _r, _s, o = _order(db, u, protocol=O.PROTOCOLS[3])
    w = MainWindow(db.protocols, db, u["pat"])
    w.settings = QSettings(str(tmp_path / "t.ini"), QSettings.IniFormat)
    try:
        w.f_pid.setText("104242")
        w.refresh_patient_cases()
        p = w.radiology
        assert not p.new_btn.isHidden() and p.link_btn.isHidden()            # no number yet: nothing to link to
        acts = p.new_menu.actions()
        assert len(acts) == 1 and acts[0].text().startswith(f"Uputnica {o['number']}")
        acts[0].trigger()
        assert w.from_order["id"] == o["id"] and w.f_pid.text() == "104242"
        assert w.f_protocol.currentData(Qt.UserRole) == "breast_dcis_bx"
        assert w.l_links.text().startswith(f"Uputnica {o['number']}") and "povezuje se pri čuvanju" in w.l_links.text()
        model = w.f_protocol.model()
        assert not model.item(w.f_protocol.findData("stomach", Qt.UserRole)).isEnabled()
        w.f_case.setText("11200/26")
        assert w.save()
        assert L.case_of(db.conn, L.IMG, o["id"])["case_id"] == w.case_id and w.from_order is None
        assert "povezano sa slučajem 11200/26" in p.orders.text() and not warned
        # an order already linked elsewhere stops the save of another new case, with the reason
        w.new_case(ask=False)
        w.from_order = o
        w.f_case.setText("11201/26")
        w.f_pid.setText("104242")
        assert not w.save() and "već povezana" in warned[-1] and w.case_id is None
    finally:
        w.dirty = False
        w.close()
        w.deleteLater()
