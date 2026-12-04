"""The cytology bench (3 Dec 2026, coordinator's design after Bojan: "start cytology bench"): a third laboratory
„Citologija” beside Imunolab and Histolab – its accounts, its analyses, its board, the samples it receives by hand
(„Prijem citološkog uzorka…”) and by itself from an FNA order of the Centar za imidžing dijagnostiku.

Covers sinoptik/cyto_bench.py, the bench's part of sinoptik/lab.py and auth.py, the hook in
imaging_orders.OrderStore.receive, and the board window (ui/lab_window.py)."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import auth  # noqa: E402
from sinoptik import cyto_bench as CB  # noqa: E402
from sinoptik import hitno as H  # noqa: E402
from sinoptik import lab as L  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402


@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    path = S.template(tmp_path_factory.mktemp("cyto") / "base.db", protocols)
    from sinoptik.db import CaseDB
    db = CaseDB(path, protocols)
    db.users.create("cit", "Cveta Citić", "technician", S.PASSWORD, must_change=False, lab="cyto")
    db.conn.close()
    return path


@pytest.fixture
def lab(base, protocols, tmp_path):
    db, users = S.fresh(base, tmp_path, protocols)
    users["cit"] = db.users.get("cit")
    yield db, users
    db.conn.close()


@pytest.fixture
def idb(tmp_path, protocols):
    """A database of its own for the imaging centre's accounts (tests.test_imaging._users)."""
    from sinoptik.db import CaseDB
    d = CaseDB(tmp_path / "img.db", protocols)
    yield d
    d.conn.close()


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


# ---------------------------------------------------------------- the bench and its accounts
def test_bench_is_a_third_laboratory():
    assert L.LABS == {"imuno": "Imunolab", "histo": "Histolab", "cyto": "Citologija"}
    assert auth.USER_LABS["cyto"] == "Citologija" and auth.USER_LABS["both"] == "Imunolab i Histolab"
    assert CB.LAB == "cyto" and L.BOTH == ("imuno", "histo")


def test_user_labs(lab):
    _db, u = lab
    assert L.user_labs(u["cit"]) == ("cyto",)
    assert L.user_labs(u["oba"]) == ("imuno", "histo")          # "both" never includes the cytology bench
    assert L.user_labs(u["imu"]) == ("imuno",)
    assert L.user_labs(u["admin"]) == ("imuno", "histo", "cyto")
    assert L.user_labs(u["pat"]) == ()
    assert u["cit"].level_label == "Laboratorijski tehničar (Citologija)"


def test_technician_account_needs_a_laboratory(lab):
    db, _u = lab
    with pytest.raises(auth.AuthError, match="Citologija"):
        db.users.create("x", "X Y", "technician", S.PASSWORD, must_change=False, lab="")
    db.users.create("cit2", "Druga Citić", "technician", S.PASSWORD, must_change=False, lab="cyto")
    assert db.users.get("cit2").lab == "cyto"


def test_bench_adds_its_own_analyses_and_doctors_order_them(lab):
    db, u = lab
    assert db.lab.services("cyto", active_only=False) == []        # nothing seeded, no send-out: it receives samples
    sid = db.lab.add_service("Ćelijski blok", "plain", "cyto", u["cit"])
    with pytest.raises(L.LabError, match="svoju laboratoriju"):
        db.lab.add_service("Dodatno bojenje", "plain", "cyto", u["his"])
    labs = [x["lab"] for x in db.lab.services()]
    assert labs == sorted(labs, key=["imuno", "histo", "cyto"].index)     # Imunolab, Histolab, then Citologija
    case = S.new_case(db, u["pat"])
    oid = db.lab.create(service_id=sid, user=u["pat"], block="R1", **case)
    o = db.lab.get(oid)
    assert o["lab"] == "cyto" and o["status"] == "ordered"
    assert [c["id"] for c in db.lab.board("cyto")["ordered"]] == [oid]
    assert db.lab.board("both")["ordered"] == [] and db.lab.board("imuno")["ordered"] == []
    assert [c["id"] for c in db.lab.board(L.ALL)["ordered"]] == [oid]
    db.lab.take(oid, u["cit"])
    db.lab.finish(oid, u["cit"])
    assert db.lab.get(oid)["status"] == "done"


def test_other_technicians_cannot_work_on_the_bench(lab):
    db, u = lab
    oid = CB.receive(db.conn, u["cit"], number="77/26", source="nm", smears=3)
    with pytest.raises(L.LabError):
        db.lab.take(oid, u["his"])
    with pytest.raises(L.LabError):
        db.lab.take(oid, u["oba"])
    db.lab.take(oid, u["admin"])
    assert db.lab.get(oid)["status"] == "working"


# ---------------------------------------------------------------- receiving a sample
def test_receive_by_hand(lab):
    db, u = lab
    stamp = db.lab.stamp()
    oid = CB.receive(db.conn, u["cit"], number=" 0123 / 26 ", source="nm", material="smears", smears=3,
                     patient_id="104242", order_ref="NM-12/26", note="desni režanj")
    o = db.lab.get(oid)
    assert o["case_number"] == "123/26" and o["patient_id"] == "104242"
    assert (o["lab"], o["kind"], o["status"], o["service"]) == ("cyto", CB.ORDER_KIND, "ordered", CB.SERVICE)
    assert o["request"] == "Nuklearna medicina · razmazi, 3 razmaza · NM-12/26 · desni režanj"
    assert L.analysis_text(o) == f"{CB.SERVICE}: {o['request']}"
    assert o["ordered_by"] == "cit" and o["ordered_name"] == u["cit"].display
    assert db.lab.stamp() > stamp                                # every board reloads
    assert db.lab.history(oid)[-1]["action"] == CB.RECEIVED_ACTION
    assert [c["id"] for c in db.lab.board("cyto")["ordered"]] == [oid]
    db.lab.take(oid, u["cit"])
    assert [c["id"] for c in db.lab.board("cyto")["working"]] == [oid]
    db.lab.finish(oid, u["cit"])
    assert [c["id"] for c in db.lab.board("cyto")["done"]] == [oid]
    assert [c["id"] for c in db.lab.board("cyto", done_number="123/26")["done"]] == [oid]


@pytest.mark.parametrize("kw, message", [
    ({"number": "abc"}, "PH broj"),
    ({"number": ""}, "PH broj"),
    ({"source": "mars"}, "odakle"),
    ({"material": "kamen"}, "vrstu materijala"),
    ({"material": "smears", "smears": 0}, "koliko je razmaza"),
    ({"smears": CB.MAX_SMEARS + 1}, "od 0 do"),
    ({"smears": "x"}, "nije ispravan"),
    ({"order_ref": "x" * (CB.MAX_TEXT + 1)}, "najviše"),
    ({"patient_id": "1" * (CB.MAX_PATIENT_ID + 1)}, "najviše"),
])
def test_receive_refuses(lab, kw, message):
    db, u = lab
    args = {"number": "5/26", "source": "other", "material": "smears", "smears": 2, **kw}
    stamp = db.lab.stamp()
    with pytest.raises(CB.CytoError, match=message):
        CB.receive(db.conn, u["cit"], **args)
    assert db.lab.stamp() == stamp and db.lab.board("cyto")["ordered"] == []


def test_fluid_needs_no_smear_count(lab):
    db, u = lab
    oid = CB.receive(db.conn, u["cit"], number="6/26", source="other", material="fluid", smears=0)
    assert db.lab.get(oid)["request"] == "Prijem (drugo odeljenje) · tečnost"


def test_who_receives(lab):
    db, u = lab
    for name in ("imu", "his", "oba", "pat", "rez"):
        with pytest.raises(CB.CytoError, match="tehničar citologije"):
            CB.receive(db.conn, u[name], number="8/26", source="nm", smears=1)
    assert CB.receive(db.conn, u["admin"], number="8/26", source="nm", smears=1)
    assert CB.may_receive(None)


def test_urgent_sample_is_red_on_top(lab):
    db, u = lab
    first = CB.receive(db.conn, u["cit"], number="9/26", source="other", smears=1)
    urgent = CB.receive(db.conn, u["cit"], number="10/26", source="img", smears=1, hitno=True)
    assert H.is_on(db.lab.get(urgent)) and not H.is_on(db.lab.get(first))
    assert [c["id"] for c in db.lab.board("cyto")["ordered"]] == [urgent, first]
    assert H.ON_ACTION in [h["action"] for h in db.lab.history(urgent)]


def test_smears_text():
    assert [CB.smears_text(n) for n in (1, 2, 5, 11, 21, 22)] == [
        "1 razmaz", "2 razmaza", "5 razmaza", "11 razmaza", "21 razmaz", "22 razmaza"]


# ---------------------------------------------------------------- the Centar za imidžing dijagnostiku
def _imaging(db):
    from sinoptik import imaging as I
    from sinoptik import imaging_orders as O
    from tests.test_imaging import _complete, _users
    u = _users(db)
    r = I.ImagingStore(db.conn).finalize(_complete(), u["rad"], {"rad": "dr Ivana Ivić"})
    s = O.OrderStore(db.conn)
    core = s.new_for(r["id"], 1)
    core["answers"].update({"o_needle": "14 G", "o_cores": 4})
    fna = s.new_for(r["id"], 1)
    fna["answers"].update({"o_procedure": O.FNA, "o_needle": "22 G", "o_smears": 4, "o_protocol": O.PROTOCOL_CYTOLOGY})
    return O, s, u, s.save(core, u["rad"]), s.save(fna, u["rad"])


def test_imaging_fna_lands_on_the_bench(idb):
    db = idb
    from tests.test_imaging import PW
    O, s, u, core, fna = _imaging(db)
    s.receive(fna["id"], db.users, "teh", PW, 4, note="2 suva, 2 u alkoholu", case_number="300/26")
    cards = db.lab.board("cyto")["ordered"]
    assert len(cards) == 1
    c = cards[0]
    assert (c["case_number"], c["kind"], c["lab"]) == ("300/26", CB.ORDER_KIND, "cyto")
    assert c["patient_id"] == str(fna["patient_id"])
    assert c["request"] == (f"Centar za imidžing dijagnostiku · razmazi, 4 razmaza · {O.number_text(fna)}"
                            " · 2 suva, 2 u alkoholu")
    assert c["ordered_by"] == "teh"
    # a core biopsy is not cytology: no card on the bench
    s.receive(core["id"], db.users, "teh", PW, 4, case_number="301/26")
    assert len(db.lab.board(L.ALL)["ordered"]) == 1


def test_imaging_fna_without_a_ph_number_waits(idb):
    db = idb
    from tests.test_imaging import PW
    _O, s, _u2, _core, fna = _imaging(db)
    s.receive(fna["id"], db.users, "teh", PW, 4)
    assert db.lab.board("cyto")["ordered"] == []


def test_urgent_imaging_fna_stays_urgent(idb):
    db = idb
    from tests.test_imaging import PW
    _O, s, u, _core, fna = _imaging(db)
    assert s.set_hitno(fna["id"], u["pat"], True)
    s.receive(fna["id"], db.users, "teh", PW, 4, case_number="302/26")
    assert H.is_on(db.lab.board("cyto")["ordered"][0])


# ---------------------------------------------------------------- the board window
def _window(db, user, qapp):
    from sinoptik.ui.lab_window import LabWindow
    return LabWindow(db, user, standalone=False)


def test_board_of_the_cytology_technician(lab, qapp):
    db, u = lab
    w = _window(db, u["cit"], qapp)
    try:
        assert w.scope == "cyto" and not w.a_scope.isVisible()
        assert w.a_cyto.isVisible() and not w.a_antibodies.isVisible() and not w.a_usage.isVisible()
        assert not w.a_sendouts.isVisible()                          # the bench sends nothing out
        oid = CB.receive(db.conn, u["cit"], number="400/26", source="nm", smears=2)
        w.reload(force=True)
        heads = [w.columns[k].head.text() for k in ("ordered", "working", "done")]
        assert heads == ["Primljeno (1)", "Bojenje – u radu (0)", "Predato patologu (0)"]
        card = w.columns["ordered"].cards[0]
        assert card.order["id"] == oid
        texts = " ".join(lbl.text() for lbl in card.findChildren(__import__("PySide6.QtWidgets").QtWidgets.QLabel))
        assert "Citološki uzorak" in texts and "Primljeno:" in texts and "Naručeno:" not in texts
        assert "Kalup:" not in texts
    finally:
        w.close()


def test_board_of_the_administrator_and_of_both(lab, qapp):
    db, u = lab
    w = _window(db, u["admin"], qapp)
    try:
        assert w.scope == L.ALL
        assert [w.scope_box.itemData(i) for i in range(w.scope_box.count())] == ["imuno", "histo", "cyto", L.ALL]
        assert w.scope_box.itemText(3) == "Sve laboratorije"
        CB.receive(db.conn, u["cit"], number="401/26", source="nm", smears=2)
        w.reload(force=True)
        assert w.columns["ordered"].head.text() == "Naručene (1)"          # the bench's titles only on its own board
        tag = w.columns["ordered"].cards[0].findChild(__import__("PySide6.QtWidgets").QtWidgets.QLabel, "labTag")
        assert tag.text() == "Citologija" and not tag.isHidden()
    finally:
        w.close()
    w = _window(db, u["oba"], qapp)
    try:
        assert w.scope == "both" and w.scope_box.itemText(2) == "Obe laboratorije"
        assert not w.a_cyto.isVisible()
        w.reload(force=True)
        assert w.columns["ordered"].cards == []
    finally:
        w.close()


def test_receipt_dialog(lab, qapp, monkeypatch):
    db, u = lab
    from sinoptik.ui import lab_window as LW
    w = _window(db, u["cit"], qapp)
    try:
        def fake_exec(self):
            self.number.setText("402/26")
            self.source.setCurrentIndex(self.source.findData("nm"))
            self.smears.setValue(5)
            self.order_ref.setText("NM-3/26")
            return 1
        monkeypatch.setattr(LW.CytoReceiptDialog, "exec", fake_exec)
        w.show_cyto_receipt()
        cards = db.lab.board("cyto")["ordered"]
        assert len(cards) == 1 and cards[0]["request"] == "Nuklearna medicina · razmazi, 5 razmaza · NM-3/26"
        assert [c.order["id"] for c in w.columns["ordered"].cards] == [cards[0]["id"]]
    finally:
        w.close()


def test_printer_keys_cover_every_laboratory():
    from sinoptik.ui import lab_orders as LO
    assert set(LO.PRINTER_KEYS) == set(L.LABS) == set(LO.IN_LAB)


# ---------------------------------------------------------------- „Razmaz” instead of „Kalup” (v0.84.0)
def test_block_word():
    assert CB.block_word("cyto") == "Razmaz"
    assert [CB.block_word(x) for x in ("imuno", "histo", None, "")] == ["Kalup"] * 4


def test_order_form_names_a_smear_for_a_cytology_analysis(lab, qapp, tmp_path):
    db, u = lab
    from sinoptik.ui.lab_orders import LabOrderPanel
    sid = db.lab.add_service("Ćelijski blok", "plain", "cyto", u["cit"])
    case = S.new_case(db, u["pat"])
    w = S.fake_window(db, u["pat"], tmp_path, case)
    p = LabOrderPanel(w)
    w.setCentralWidget(p)
    try:
        p.set_case(case["case_id"])

        def pick(lab_, name):
            p.service.setCurrentIndex(next(i for i in range(p.service.count())
                                           if (p.service.itemData(i) or {}).get("lab") == lab_
                                           and p.service.itemData(i)["name"] == name))
        pick("cyto", "Ćelijski blok")
        assert p.block_label.text() == "Razmaz:" and p.block.placeholderText() == "npr. R1"
        assert not p.block.isHidden()
        pick(*S.LEVELS)
        assert p.block_label.text() == "Kalup:" and p.block.placeholderText() == "npr. A3"
    finally:
        p._timer.stop()
        w.close()
    with pytest.raises(L.LabError, match="oznaku razmaza"):
        db.lab.create(service_id=sid, user=u["pat"], **case)
    with pytest.raises(L.LabError, match="broj kalupa"):
        db.lab.create(service_id=S.services(db)[S.LEVELS], user=u["pat"], levels=2, **case)


def test_paper_order_names_a_smear_on_the_cytology_bench(lab, qapp):
    db, u = lab
    from sinoptik.ui.lab_paper import PaperOrderDialog
    db.lab.add_service("Dodatno bojenje razmaza", "plain", "cyto", u["cit"])
    d = PaperOrderDialog(db, u["cit"], "cyto")
    try:
        i = next(i for i in range(d.service.count()) if (d.service.itemData(i) or {}).get("lab") == "cyto")
        d.service.setCurrentIndex(i)
        assert d.block_label.text() == "Razmaz:"
    finally:
        d.close()


def test_card_of_a_cytology_analysis_names_the_smear(lab, qapp):
    db, u = lab
    from PySide6.QtWidgets import QLabel
    sid = db.lab.add_service("Ćelijski blok", "plain", "cyto", u["cit"])
    db.lab.create(service_id=sid, user=u["pat"], block="R2", **S.new_case(db, u["pat"]))
    w = _window(db, u["cit"], qapp)
    try:
        texts = " ".join(lbl.text() for lbl in w.columns["ordered"].cards[0].findChildren(QLabel))
        assert "Razmaz: <b>R2</b>" in texts and "Kalup:" not in texts
    finally:
        w.close()
