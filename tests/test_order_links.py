"""B1 (Bojan, 2 Dec 2026: "breast biopsies from radiology are linked to CAP breast biopsy protocols exclusively"; his
answers on the cards the same evening): an order of the Centar za imidžing dijagnostiku is linked to the pathology case
that answers it – at the laboratory's reception or from the reporting window – and the case may then have only the
protocols the order allows. A breast tissue biopsy: the two CAP breast biopsy protocols; a lymph node core: those or a
lymph node template; a breast FNA: only the breast cytology template cy_breast (task B, 5 Dec 2026)."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import imaging as I  # noqa: E402
from sinoptik import imaging_orders as O  # noqa: E402
from sinoptik import order_links as L  # noqa: E402
from sinoptik.auth import AuthError  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402
from tests.test_imaging import PW, _complete, _users  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture
def db(tmp_path, protocols):
    d = CaseDB(tmp_path / "links.db", protocols)
    yield d
    d.conn.close()


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _orders(db, u):
    """A signed BI-RADS report with a breast core order (finding 1), a lymph node core (finding 2) and a breast FNA."""
    r = I.ImagingStore(db.conn).finalize(_complete(), u["rad"], {"rad": "dr Ivana Ivić"})
    s = O.OrderStore(db.conn)
    core = s.new_for(r["id"], 1)
    core["answers"].update({"o_needle": "14 G", "o_cores": 4})
    node = s.new_for(r["id"], 2)
    node["answers"].update({"o_needle": "14 G", "o_cores": 2})
    fna = s.new_for(r["id"], 1)
    fna["answers"].update({"o_procedure": O.FNA, "o_needle": "22 G", "o_smears": 4, "o_protocol": O.PROTOCOL_CYTOLOGY})
    return s, s.save(core, u["rad"]), s.save(node, u["rad"]), s.save(fna, u["rad"])


def _case(db, protocols, number, protocol="breast_invasive_bx", user=None, case_id=None):
    return db.save(case_id, {"case_number": number, "patient_id": "104242"}, protocols[protocol], {}, "tekst", "draft",
                   user=user)


# ---------------------------------------------------------------- the rule
def test_allowed_protocols_per_kind_of_biopsy(db):
    u = _users(db)
    _s, core, node, fna = _orders(db, u)
    assert L.allowed_for_order(L.IMG, core) == {"breast_invasive_bx", "breast_dcis_bx"}
    assert L.allowed_for_order(L.IMG, node) == {"breast_invasive_bx", "breast_dcis_bx", "nt_lymph_node",
                                                "heme_lymphoid_bx_res"}
    assert L.allowed_for_order(L.IMG, fna) == {"cy_breast"}          # task B: breast cytology only
    assert L.allowed_for_order(L.NM, {}) == {"cy_thyroid"}
    assert L.LN_CORE == O.PROCEDURES[2] and L.FNA == O.FNA


def test_every_allowed_protocol_exists(protocols):
    for pid in L.BREAST_BX | L.LYMPH_NODE | L.BREAST_CYTOLOGY | L.THYROID_CYTOLOGY:
        assert pid in protocols, pid


def test_order_suggestion_must_fit_the_kind_of_biopsy(db):
    u = _users(db)
    s, core, node, fna = _orders(db, u)
    core["answers"]["o_protocol"] = O.PROTOCOL_LN
    assert ("o_protocol" in {k for k, _t in O.order_missing(core)})
    with pytest.raises(O.OrderError, match="ne odgovara vrsti biopsije"):
        s.save(core, u["rad"])
    core["answers"]["o_protocol"] = O.PROTOCOL_CYTOLOGY
    assert "o_protocol" in {k for k, _t in O.order_missing(core)}
    node["answers"]["o_protocol"] = O.PROTOCOL_LN
    assert s.save(node, u["rad"])["answers"]["o_protocol"] == O.PROTOCOL_LN
    assert O.protocols_for(fna) == (O.PROTOCOL_CYTOLOGY,)
    fna["answers"]["o_protocol"] = O.PROTOCOLS[3]                    # an FNA cannot ask for a CAP biopsy protocol
    assert "o_protocol" in {k for k, _t in O.order_missing(fna)}


# ---------------------------------------------------------------- linking
def test_link_at_reception_to_an_existing_case_and_the_guard(db, protocols):
    u = _users(db)
    s, core, _node, _fna = _orders(db, u)
    cid = _case(db, protocols, "11234/26", user=u["pat"])
    got = s.receive(core["id"], db.users, "teh", PW, 4, case_number="11234 / 26")
    assert got["stage"] == "received"
    row = L.case_of(db.conn, L.IMG, core["id"])
    assert row["case_id"] == cid and row["case_number"] == "11234/26" and row["linked_by"] == "teh"
    assert L.order_case_text(db.conn, L.IMG, core["id"]) == "povezano sa slučajem 11234/26"
    assert [x["action"] for x in s.log(core["id"])][-2:] == ["received", "linked"]
    with pytest.raises(AuthError, match=f"uputnicom {core['number']}.*CAP protokoli biopsije dojke"):
        _case(db, protocols, "11234/26", protocol="breast_invasive_res", user=u["pat"], case_id=cid)
    _case(db, protocols, "11234/26", protocol="breast_dcis_bx", user=u["pat"], case_id=cid)      # allowed
    line = L.link_line(db.conn, cid, "11234/26")
    assert line == (f"Uputnica {core['number']} · Centar za imidžing dijagnostiku · samo CAP protokoli biopsije "
                    "dojke (invazivni karcinom ili DCIS)")


def test_a_wrong_number_or_protocol_stops_the_reception_before_anything_is_written(db, protocols):
    u = _users(db)
    s, core, _node, _fna = _orders(db, u)
    _case(db, protocols, "500/26", protocol="stomach", user=u["pat"])
    with pytest.raises(O.OrderError, match="Prvo promenite protokol slučaja"):
        s.receive(core["id"], db.users, "teh", PW, 4, case_number="500/26")
    assert s.get(core["id"])["stage"] == "biopsied" or s.get(core["id"])["received_at"] is None
    with pytest.raises(O.OrderError, match="nije broj slučaja"):
        s.receive(core["id"], db.users, "teh", PW, 4, case_number="PH-abc")
    assert s.get(core["id"])["received_at"] is None and L.case_of(db.conn, L.IMG, core["id"]) is None
    assert s.receive(core["id"], db.users, "teh", PW, 4)["received_at"]          # without a number, as before


def test_a_link_waits_for_the_case_and_holds_its_first_save(db, protocols):
    u = _users(db)
    _s, core, node, _fna = _orders(db, u)
    L.link(db.conn, L.IMG, core["id"], "11300/26", u["teh"])
    assert L.order_case_text(db.conn, L.IMG, core["id"]) == "čeka slučaj 11300/26"
    allowed, lim = L.allowed_for_case(db.conn, None, "11300/26")
    assert allowed == L.BREAST_BX and lim[0]["label"] == core["number"]
    with pytest.raises(AuthError, match="dozvoljeni su samo CAP protokoli biopsije dojke"):
        _case(db, protocols, "11300/26", protocol="stomach", user=u["pat"])
    cid = _case(db, protocols, "11300/26", user=u["pat"])
    assert L.case_of(db.conn, L.IMG, core["id"])["case_id"] == cid
    # a range case holds every one of its numbers
    L.link(db.conn, L.IMG, node["id"], "11402/26", u["pat"])
    with pytest.raises(AuthError):
        _case(db, protocols, "11401-11403/26", protocol="stomach", user=u["pat"])
    rid = _case(db, protocols, "11401-11403/26", protocol="nt_lymph_node", user=u["pat"])
    assert L.case_of(db.conn, L.IMG, node["id"])["case_id"] == rid
    assert "obrazac limfnog čvora" in L.link_line(db.conn, rid, "11401-11403/26")


def test_a_case_with_several_orders_takes_only_what_all_allow(db, protocols):
    u = _users(db)
    _s, core, node, fna = _orders(db, u)
    cid = _case(db, protocols, "12000/26", protocol="nt_lymph_node", user=u["pat"])
    L.link(db.conn, L.IMG, node["id"], "12000/26", u["pat"])
    with pytest.raises(L.LinkError, match="Prvo promenite protokol"):
        L.link(db.conn, L.IMG, core["id"], "12000/26", u["pat"])          # a breast core needs a CAP breast protocol
    _case(db, protocols, "12000/26", protocol="breast_invasive_bx", user=u["pat"], case_id=cid)
    L.link(db.conn, L.IMG, core["id"], "12000/26", u["pat"])
    with pytest.raises(L.LinkError, match="nijedan zajednički protokol"):
        L.link(db.conn, L.IMG, fna["id"], "12000/26", u["pat"])            # an FNA: breast cytology, never a CAP bx
    allowed, lim = L.allowed_for_case(db.conn, cid, "12000/26")
    assert allowed == L.BREAST_BX and {r["label"] for r in lim} == {core["number"], node["number"]}
    assert len(L.links_of_case(db.conn, cid, "12000/26")) == 2
    assert L.link_line(db.conn, cid, "12000/26").startswith("Uputnice ")
    with pytest.raises(AuthError):
        _case(db, protocols, "12000/26", protocol="nt_lymph_node", user=u["pat"], case_id=cid)


def test_fna_only_on_breast_cytology_and_cancelled_orders_stop_counting(db, protocols):
    u = _users(db)
    s, core, _node, fna = _orders(db, u)
    cid = _case(db, protocols, "13000/26", protocol="stomach", user=u["pat"])
    with pytest.raises(L.LinkError, match="citologija dojke"):
        L.link(db.conn, L.IMG, fna["id"], "13000/26", u["pat"])
    _case(db, protocols, "13000/26", protocol="cy_breast", user=u["pat"], case_id=cid)
    L.link(db.conn, L.IMG, fna["id"], "13000/26", u["pat"])
    assert L.allowed_for_case(db.conn, cid, "13000/26")[0] == {"cy_breast"}
    assert L.link_line(db.conn, cid, "13000/26").endswith("samo citologija dojke (Jokohama sistem)")
    assert "citologija dojke" in L.protocol_error(db.conn, cid, "13000/26", "breast_invasive_bx")
    with pytest.raises(AuthError):
        _case(db, protocols, "13000/26", protocol="stomach", user=u["pat"], case_id=cid)
    _case(db, protocols, "13050/26", protocol="stomach", user=u["pat"])          # a case without links: as before
    L.link(db.conn, L.IMG, core["id"], "13100/26", u["pat"])
    s.cancel(core["id"], u["rad"], "pogrešan nalaz")
    assert L.allowed_for_case(db.conn, None, "13100/26")[0] is None
    with pytest.raises(L.LinkError, match="poništena"):
        L.link(db.conn, L.IMG, core["id"], "13200/26", u["pat"])


def test_an_fna_linked_before_the_rule_never_blocks_its_case(db, protocols):
    """Coordinator, 5 Dec 2026: an existing case is never blocked from saving by the breast cytology rule."""
    u = _users(db)
    _s, _core, _node, fna = _orders(db, u)
    cid = _case(db, protocols, "13500/26", protocol="breast_invasive_bx", user=u["pat"])
    L.ensure(db.conn)
    with db.conn:                       # a link as v0.97.0 made it: an FNA had no restriction then
        db.conn.execute("INSERT INTO order_cases (source, order_id, case_number, case_id, linked_by, linked_at) "
                        "VALUES (?,?,?,?,?,?)", (L.IMG, fna["id"], "13500/26", cid, "pat", "2026-12-04T10:00:00"))
    assert L.allowed_for_case(db.conn, cid, "13500/26") == (None, [])
    assert L.protocol_error(db.conn, cid, "13500/26", "breast_dcis_bx") is None
    assert L.link_line(db.conn, cid, "13500/26").endswith("protokol po izboru patologa")
    _case(db, protocols, "13500/26", protocol="breast_invasive_bx", user=u["pat"], case_id=cid)    # saves as before
    _case(db, protocols, "13500/26", protocol="breast_dcis_bx", user=u["pat"], case_id=cid)
    assert len(L.links_of_case(db.conn, cid, "13500/26")) == 1                                      # the link stays


def test_one_order_one_case_and_only_the_admin_unlinks(db, protocols):
    u = _users(db)
    s, core, _node, _fna = _orders(db, u)
    L.link(db.conn, L.IMG, core["id"], "14000/26", u["teh"])
    L.link(db.conn, L.IMG, core["id"], "14000/26", u["pat"])                # the same again: nothing changes
    with pytest.raises(L.LinkError, match="već povezana"):
        L.link(db.conn, L.IMG, core["id"], "14001/26", u["pat"])
    with pytest.raises(L.LinkError, match="administrator"):
        L.unlink(db.conn, L.IMG, core["id"], u["pat"], "pogrešan broj")
    with pytest.raises(L.LinkError, match="razlog"):
        L.unlink(db.conn, L.IMG, core["id"], u["admin"], " ")
    L.unlink(db.conn, L.IMG, core["id"], u["admin"], "pogrešan broj")
    assert L.case_of(db.conn, L.IMG, core["id"]) is None
    log = s.log(core["id"])
    assert log[-1]["action"] == "unlinked" and "14000/26" in log[-1]["reason"] and "pogrešan broj" in log[-1]["reason"]
    L.link(db.conn, L.IMG, core["id"], "14001/26", u["pat"])
    assert L.case_of(db.conn, L.IMG, core["id"])["case_number"] == "14001/26"


def test_cases_without_links_save_as_before(db, protocols):
    u = _users(db)
    cid = _case(db, protocols, "15000/26", protocol="breast_invasive_res", user=u["pat"])
    assert L.allowed_for_case(db.conn, cid, "15000/26") == (None, [])
    assert L.link_line(db.conn, cid, "15000/26") == "" and L.protocol_error(db.conn, cid, "15000/26", "x") is None


# ---------------------------------------------------------------- the windows
def test_reception_dialog_links_with_the_ph_number(db, protocols, qapp, monkeypatch):
    from sinoptik.ui import imaging_orders as OU
    from sinoptik.ui.imaging_orders import ReceiveDialog
    monkeypatch.setattr(OU.QMessageBox, "question", lambda *a, **k: OU.QMessageBox.Yes)   # no biopsy time on it
    u = _users(db)
    _s, core, _node, _fna = _orders(db, u)
    cid = _case(db, protocols, "10600/26", user=u["pat"])
    d = ReceiveDialog(db, u["teh"])
    try:
        d.pid.setText(core["number"])
        d.find()
        assert d.current()["id"] == core["id"]
        d.case_number.setText("10600/26")
        d.password.setText(PW)
        d.confirm()
        assert "povezano sa slučajem 10600/26" in d.result.text()
        assert L.case_of(db.conn, L.IMG, core["id"])["case_id"] == cid and d.case_number.text() == ""
    finally:
        d.deleteLater()


def test_order_dialog_puts_back_the_default_suggestion_for_a_breast_core(db, qapp):
    from sinoptik.ui.imaging_orders import OrderDialog
    u = _users(db)
    r = I.ImagingStore(db.conn).save(_complete(), u["rad"])
    d = OrderDialog(db, u["rad"], r, None, 1)
    try:
        d.rows["o_procedure"].set_value(O.FNA)
        d._changed()
        assert d.rows["o_protocol"].value() == O.PROTOCOL_CYTOLOGY
        d.rows["o_procedure"].set_value("Iglena biopsija (core)")
        d._changed()
        assert d.rows["o_protocol"].value() == O.PROTOCOL_DEFAULT
    finally:
        d.deleteLater()


def test_reporting_window_greys_other_protocols_and_links_from_radiologija(db, protocols, qapp, tmp_path):
    from PySide6.QtCore import QSettings, Qt

    from sinoptik.ui.main_window import MainWindow
    u = _users(db)
    _s, core, _node, _fna = _orders(db, u)
    cid = _case(db, protocols, "10700/26", user=u["pat"])
    w = MainWindow(db.protocols, db, u["pat"])
    w.settings = QSettings(str(tmp_path / "t.ini"), QSettings.IniFormat)
    try:
        w.open_case(cid)
        model = w.f_protocol.model()

        def enabled(pid):
            return model.item(w.f_protocol.findData(pid, Qt.UserRole)).isEnabled()

        assert enabled("stomach") and enabled("breast_invasive_res") and w.l_links.isHidden()
        w.refresh_patient_cases()
        p = w.radiology
        assert p.case_ref == (cid, "10700/26") and not p.link_btn.isHidden()
        assert "nije povezano sa slučajem" in p.orders.text()
        acts = [a.text() for a in p.link_menu.actions()]
        assert any(t.startswith(f"Uputnica {core['number']} → slučaj 10700/26") for t in acts)
        assert p.link_order(core)
        assert "povezano sa slučajem 10700/26" in p.orders.text()
        assert not enabled("stomach") and not enabled("breast_invasive_res")
        assert enabled("breast_invasive_bx") and enabled("breast_dcis_bx")
        assert not w.l_links.isHidden() and w.l_links.text().startswith(f"Uputnica {core['number']}")
        w.new_case(ask=False)
        assert enabled("stomach") and w.l_links.isHidden()
    finally:
        w.dirty = False
        w.close()
        w.deleteLater()
