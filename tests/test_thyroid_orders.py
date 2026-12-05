"""NM-3 (ulazi.md 4.2, steps 1-3): the FNA order of Nuklearna medicina to cytology. One nodule of a saved thyroid
report, number NM-nnnn/yy per year, the cytology fields, the fixed Bethesda thyroid protocol, the A4 lines and the
sticker; the laboratory accepts the smears with its own password and may link the PH number – that case may then
only be the Bethesda thyroid cytology template (Bojan, 2 Dec 2026: "Linked reporting for it is Bethesda Thyroid
reporting system exlusively"). No risk of malignancy and no MKB code (Bojan, 2 Dec 20:41)."""
import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import hitno as H  # noqa: E402
from sinoptik import order_links as L  # noqa: E402
from sinoptik import thyroid as T  # noqa: E402
from sinoptik import thyroid_orders as N  # noqa: E402
from sinoptik.auth import AuthError, PERMISSIONS, UI_OPTIONS  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402
from tests.test_thyroid import _complete, _nod  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PW = "lozinka12345"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture
def db(tmp_path, protocols):
    d = CaseDB(tmp_path / "nmo.db", protocols)
    yield d
    d.conn.close()


def _users(db):
    u = db.users
    return {"admin": u.create("admin", "Ana Admin", "admin", PW, must_change=False),
            "nm": u.create("nm", "Nina Nuklearna", "nuclear", PW, title="dr", must_change=False),
            "res": u.create("res", "Sava Specijalizant", "resident", PW, title="dr", must_change=False),
            "pat": u.create("pat", "Petar Patolog", "pathologist", PW, title="dr", must_change=False),
            "teh": u.create("teh", "Tea Tehničar", "technician", PW, must_change=False, lab="cyto"),
            "histo": u.create("histo", "Hana Histolab", "technician", PW, must_change=False, lab="histo")}


def _report(db, u, **nod):
    r = _complete(**nod)
    f2 = T.new_nodule(2)
    f2["values"] = _nod(composition="spongiform_entire", lobe="left", third="upper", size_mm=["9", "8", "7"])
    r["nodules"].append(f2)
    return T.NmStore(db.conn).save(r, u["nm"])


def _order(db, u, report=None, n=1, **answers):
    s = N.NmOrderStore(db.conn)
    report = report or _report(db, u)
    o = s.new_for(report["id"], n)
    o["answers"].update({"o_needle": "25 G", "o_passes": 2, "o_smears": 4, "o_smear_fix": ["Alkohol 95 %"]})
    o["answers"].update(answers)
    return s, report, o


def _case(db, protocols, number, protocol="cy_thyroid", user=None, case_id=None):
    return db.save(case_id, {"case_number": number, "patient_id": "104242"}, protocols[protocol], {}, "tekst", "draft",
                   user=user)


# ---------------------------------------------------------------- the order
def test_number_parse_and_stage():
    o = {"year": 2026, "seq": 42}
    assert N.number_text(o) == "NM-0042/26"
    assert N.parse_number(" nm 42/26 ") == (2026, 42) and N.parse_number("NM-0042/26") == (2026, 42)
    assert N.parse_number("IMG-0042/26") is None and N.parse_number("NM-0/26") is None
    assert N.stage({}) == "ordered" and N.stage({"taken_at": "2026-12-03T09:00:00"}) == "punctured"
    assert N.stage({"taken_at": "x", "received_at": "y"}) == "received"
    assert N.stage({"status": "cancelled", "received_at": "y"}) == "cancelled"


def test_the_fixed_protocol_is_the_bethesda_thyroid_template(protocols):
    title = json.loads((ROOT / "protocols" / "cy_thyroid.json").read_text(encoding="utf-8"))["title"]
    assert N.PROTOCOL_TEXT == title
    assert N.PROTOCOL_ID in protocols
    assert L.allowed_for_order(L.NM, {"answers": {}}) == frozenset({N.PROTOCOL_ID})


def test_new_order_starts_from_the_most_suspicious_nodule_with_the_clinical_line(db):
    u = _users(db)
    s = N.NmOrderStore(db.conn)
    r = _report(db, u)
    o = s.new_for(r["id"])
    assert o["nodule_n"] == 1 and o["patient_id"] == "104242" and o["report_id"] == r["id"]
    assert o["answers"]["o_guidance"] == "Ultrazvuk"
    assert o["answers"]["o_clinical"] == ("EU-TIRADS 5, ACR TI-RADS TR4 (5 bodova); čvor 1, desni režanj, donja "
                                          "trećina, 18 × 12 × 10 mm")
    assert o["nodule"].startswith("Čvor 1 – Desni režanj, donja trećina, 18 × 12 × 10 mm, EU-TIRADS 5")
    other = s.new_for(r["id"], 2)
    assert other["answers"]["o_clinical"].startswith("EU-TIRADS 2, ACR TI-RADS TR1 (0 bodova); čvor 2, levi režanj")
    for text in (o["answers"]["o_clinical"], other["answers"]["o_clinical"], o["nodule"]):
        assert "%" not in text and "MKB" not in text                # no ROM, no code


def test_a_child_gets_the_note_on_the_order(db):
    u = _users(db)
    r = _complete()
    r["answers"]["age_years"] = "15"
    r = T.NmStore(db.conn).save(r, u["nm"])
    o = N.NmOrderStore(db.conn).new_for(r["id"], 1)
    assert o["answers"]["o_clinical"].endswith(f"Pacijent mlađi od 18 godina ({T.CHILD_TAG})")


def test_missing_fields():
    o = {"patient_id": "", "report_id": None, "nodule_n": None, "answers": {}}
    keys = [k for k, _t in N.order_missing(o)]
    assert keys == ["patient_id", "report_id", "nodule_n", "o_guidance", "o_needle", "o_smears"]
    ok = {"patient_id": "104242", "report_id": 1, "nodule_n": 1,
          "answers": {"o_guidance": "Ultrazvuk", "o_needle": "25 G", "o_rinse": ["Tečna citologija"]}}
    assert N.order_missing(ok) == []
    future = (datetime.now() + timedelta(hours=2)).replace(microsecond=0).isoformat()
    assert [k for k, _t in N.order_missing(dict(ok, taken_at=future))] == ["taken_at"]


def test_save_numbers_per_year_and_only_a_specialist_or_admin_orders(db):
    u = _users(db)
    s, r, o = _order(db, u)
    with pytest.raises(N.OrderError, match="specijalista nuklearne medicine"):
        s.save(o, u["res"])                                       # residents print nothing, so no order either
    with pytest.raises(N.OrderError, match="specijalista nuklearne medicine"):
        s.save(o, u["teh"])
    a = s.save(o, u["nm"])
    b = s.save(s.new_for(r["id"], 2) | {"answers": dict(o["answers"])}, u["admin"])
    yy = date.today().year % 100
    assert (a["number"], b["number"]) == (f"NM-0001/{yy}", f"NM-0002/{yy}")
    assert a["stage"] == "ordered" and a["ordered_by"] == "nm" and a[H.COLUMN] == 0
    assert [x["action"] for x in s.log(a["id"])] == ["created"]
    assert [x["number"] for x in s.of_report(r["id"])] == [a["number"], b["number"]]
    assert {x["number"] for x in s.of_patient("104242", open_only=True)} == {a["number"], b["number"]}
    assert s.by_number(f"nm {1}/{yy}")["id"] == a["id"]


def test_change_conflict_punctured_and_the_wrong_patient(db):
    u = _users(db)
    s, r, o = _order(db, u)
    a = s.save(o, u["nm"])
    a2 = dict(a, taken_at=datetime.now().replace(microsecond=0).isoformat())
    b = s.save(a2, u["nm"])
    assert b["stage"] == "punctured" and b["version"] == a["version"] + 1
    with pytest.raises(N.OrderConflict, match="u međuvremenu sačuvao nm"):
        s.save(a2, u["nm"])                                      # the version opened is older
    with pytest.raises(N.OrderError, match="nije isti"):
        s.save(dict(o, patient_id="555"), u["nm"])
    with pytest.raises(N.OrderError, match="nema čvora 7"):
        s.save(dict(o, nodule_n=7), u["nm"])


def test_hitno_only_by_a_pathologist_or_admin_and_urgent_first(db):
    u = _users(db)
    s, r, o = _order(db, u)
    with pytest.raises(N.OrderError, match="patolog ili administrator"):
        s.save(o, u["nm"], hitno=True)
    a = s.save(o, u["nm"])
    b = s.save(dict(o), u["admin"], hitno=True)
    assert b[H.COLUMN] == 1 and [x["id"] for x in s.waiting()] == [b["id"], a["id"]]
    assert N.stage_line(b).startswith("HITNO · NM-")
    with pytest.raises(N.OrderError, match="patolog ili administrator"):
        s.set_hitno(a["id"], u["nm"], True)
    assert s.set_hitno(a["id"], u["pat"], True) is True and s.set_hitno(a["id"], u["pat"], True) is False
    assert s.log(a["id"])[-1]["action"] == H.ON_ACTION
    assert "nm_orders" in H.TABLES


def test_receive_with_password_links_the_ph_number_and_only_cy_thyroid(db, protocols):
    u = _users(db)
    s, _r, o = _order(db, u)
    a = s.save(o, u["nm"])
    cid = _case(db, protocols, "11234/26", user=u["pat"])
    with pytest.raises(N.OrderError):
        s.receive(a["id"], db.users, "teh", "pogresna", 4)
    with pytest.raises(N.OrderError, match="tehničar"):
        s.receive(a["id"], db.users, "nm", PW, 4)
    with pytest.raises(N.OrderError, match="koliko je razmaza"):
        s.receive(a["id"], db.users, "teh", PW, 0)
    got = s.receive(a["id"], db.users, "teh", PW, 4, note="4 pločice", case_number="11234 / 26")
    assert got["stage"] == "received" and got["received_by"] == "teh" and got["received_count"] == 4
    assert L.case_of(db.conn, L.NM, a["id"])["case_id"] == cid
    assert [x["action"] for x in s.log(a["id"])][-2:] == ["received", "linked"]
    assert L.link_line(db.conn, cid, "11234/26") == (f"Uputnica {a['number']} · Nuklearna medicina · samo Betezda "
                                                     "citologija štitaste žlezde")
    with pytest.raises(AuthError, match="Betezda citologija štitaste žlezde"):
        _case(db, protocols, "11234/26", protocol="thyroid", user=u["pat"], case_id=cid)
    with pytest.raises(N.OrderError, match="već primljeni"):
        s.receive(a["id"], db.users, "teh", PW, 4)
    with pytest.raises(N.OrderConflict, match="već primila"):
        s.save(got, u["nm"])


def test_a_case_with_another_protocol_stops_the_reception_before_anything_is_written(db, protocols):
    u = _users(db)
    s, _r, o = _order(db, u)
    a = s.save(o, u["nm"])
    _case(db, protocols, "500/26", protocol="stomach", user=u["pat"])
    with pytest.raises(N.OrderError, match="Prvo promenite protokol slučaja"):
        s.receive(a["id"], db.users, "teh", PW, 4, case_number="500/26")
    assert s.get(a["id"])["received_at"] is None and L.case_of(db.conn, L.NM, a["id"]) is None


def test_the_signed_cytology_report_is_seen_back_by_the_order(db, protocols):
    u = _users(db)
    s, _r, o = _order(db, u)
    a = s.save(o, u["nm"])
    s.receive(a["id"], db.users, "teh", PW, 4, case_number="777/26")
    assert L.signed_report(db.conn, L.NM, a["id"])["state"] == "waiting"
    cid = _case(db, protocols, "777/26", user=u["pat"])
    assert L.signed_report(db.conn, L.NM, a["id"])["state"] == "work"
    assert L.case_of(db.conn, L.NM, a["id"])["case_id"] == cid


def test_cancel_and_undo_receive(db):
    u = _users(db)
    s, _r, o = _order(db, u)
    a = s.save(o, u["nm"])
    with pytest.raises(N.OrderError, match="razlog"):
        s.cancel(a["id"], u["nm"], " ")
    c = s.cancel(a["id"], u["nm"], "pacijent nije došao")
    assert c["stage"] == "cancelled" and c["cancel_reason"] == "pacijent nije došao"
    with pytest.raises(N.OrderError, match="poništena"):
        s.receive(a["id"], db.users, "teh", PW, 4)
    b = s.save(dict(o), u["nm"])
    s.receive(b["id"], db.users, "teh", PW, 3, case_number="778/26")
    assert L.case_of(db.conn, L.NM, b["id"]) is not None
    with pytest.raises(N.OrderError, match="ne poništava"):
        s.cancel(b["id"], u["nm"], "kasno")
    with pytest.raises(N.OrderError, match="samo administrator"):
        s.undo_receive(b["id"], u["nm"], "pogrešna uputnica")
    back = s.undo_receive(b["id"], u["admin"], "pogrešna uputnica")
    assert back["stage"] == "ordered" and back["received_by"] is None
    assert [x["action"] for x in s.log(b["id"])][-2:] == ["receipt_undone", "unlinked"]
    assert L.case_of(db.conn, L.NM, b["id"]) is None


def test_only_the_cytology_bench_receives_and_the_smears_get_a_card(db):
    from sinoptik import cyto_bench as CB
    u = _users(db)
    s, _r, o = _order(db, u)
    a = s.save(o, u["nm"])
    with pytest.raises(N.OrderError, match="tehničar citologije"):
        s.receive(a["id"], db.users, "histo", PW, 4, case_number="779/26")
    with pytest.raises(N.OrderError, match="broj slučaja"):
        s.receive(a["id"], db.users, "teh", PW, 4)
    assert s.get(a["id"])["received_at"] is None and L.case_of(db.conn, L.NM, a["id"]) is None
    assert N.may_receive(u["admin"]) and N.may_receive(u["teh"]) and not N.may_receive(u["histo"])
    s.set_hitno(a["id"], u["pat"], True)
    s.receive(a["id"], db.users, "teh", PW, 4, note="desni režanj", case_number="779/26")
    cards = [dict(r) for r in db.conn.execute("SELECT * FROM lab_orders WHERE lab=?", (CB.LAB,))]
    assert len(cards) == 1
    card = cards[0]
    assert card["case_number"] == "779/26" and card["kind"] == CB.ORDER_KIND and card["status"] == "ordered"
    assert card["patient_id"] == "104242" and card["hitno"] == 1 and card["ordered_by"] == "teh"
    assert card["request"] == f"Nuklearna medicina · razmazi, 4 razmaza · {a['number']} · desni režanj"


def test_paper_lines_and_sticker(db):
    u = _users(db)
    s, _r, o = _order(db, u, o_aspirate="Koloidna", o_rinse=["Ćelijski blok"])
    a = s.save(o, u["nm"])
    lines = N.order_lines(a, {"nm": "dr Nina Nuklearna"})
    assert lines[0].startswith("Nuklearna medicina → Patologija (citologija)") and a["number"] in lines[0]
    text = "\n".join(lines)
    assert "ID pacijenta: 104242" in text and "Uputio: dr Nina Nuklearna, nuklearna medicina" in text
    assert "Aspiracija tankom iglom, pod kontrolom: ultrazvuk, igla 25 G, 2 prolaza, 4 razmaza" in text
    assert "Razmazi: alkohol 95 %; ćelijski blok" in text and "Izgled aspirata: koloidna" in text
    assert f"Protokol patologije: {N.PROTOCOL_TEXT}" in text and "Punktirano: ______________" in text
    assert "Primio u laboratoriji: ____" in text
    assert "%" not in text.replace("95 %", "") and "MKB" not in text
    first, second = N.label_lines(a)
    assert first == f"{a['number']} · čvor 1 · 4 razm." and second == "vreme: __________"


def test_permissions_and_workplace():
    from sinoptik import workplace as W
    assert PERMISSIONS[N.PERM_ORDER] == {"admin", "nuclear"}
    assert UI_OPTIONS["nm_order"] == (N.PERM_ORDER,)
    assert "nm_order" in W.ROLE_OPTIONS[W.NUCLEAR]


# ---------------------------------------------------------------- the window (NM-3)
@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def quiet(monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    said = []
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: said.append(("warning", a[2]))))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: said.append(("info", a[2]))))
    return said


def test_order_dialog_saves_a_new_order_and_shows_the_stage_on_the_card(db, qapp, quiet, monkeypatch):
    import sinoptik.ui.thyroid_orders as UO
    from sinoptik.ui.thyroid_window import ThyroidWindow
    u = _users(db)
    r = _report(db, u)
    rez = ThyroidWindow(db, u["res"], standalone=False)
    rez.open_report(r["id"])
    assert rez.form.cards[0].fna_btn.isHidden()                       # a resident does not order
    w = ThyroidWindow(db, u["nm"], standalone=False)
    w.open_report(r["id"])
    card = w.form.cards[0]
    assert not card.fna_btn.isHidden() and card.orders_line.isHidden()
    made = []

    def fake_exec(dlg):
        made.append(dlg)
        assert dlg.nodule.currentData() == 1 and not dlg.save_btn.isEnabled()      # needle and smears missing
        assert dlg.hitno.isHidden()                                   # only a pathologist or the Administrator
        dlg.rows["o_needle"].set_value("25 G")
        dlg.rows["o_smears"].set_value(4)
        dlg._changed()
        assert dlg.save_btn.isEnabled()
        printed = []
        monkeypatch.setattr(UO, "print_order", lambda *a, **k: printed.append("A4") or True)
        monkeypatch.setattr(UO, "print_label", lambda *a, **k: printed.append("label") or True)
        assert dlg.save(print_after=True)
        assert printed == ["A4", "label"]
        return 1
    monkeypatch.setattr(UO.NmOrderDialog, "exec", fake_exec)
    w.order_fna(1)
    o = made[0].order
    assert o["number"].startswith("NM-") and o["nodule_n"] == 1 and o["answers"]["o_smears"] == 4
    assert not card.orders_line.isHidden()
    assert card.orders_line.text() == f"{o['number']} · Popunjeno – čeka punkciju"
    # the same nodule again: the open order is shown, not a new one
    monkeypatch.setattr(UO.NmOrderDialog, "exec", lambda dlg: made.append(dlg) or 0)
    w.order_fna(1)
    assert made[-1].order["id"] == o["id"] and not made[-1].cancel_btn.isHidden()
    assert [a.text() for a in made[-1].pmenu.actions()] == ["Štampaj uputnicu…", "Štampaj nalepnicu za razmaze…"]
    s = N.NmOrderStore(db.conn)
    s.receive(o["id"], db.users, "teh", PW, 4, case_number="900/26")
    w._load_orders()
    assert card.orders_line.text() == (f"{o['number']} · Primljeno u laboratoriji · Citologija: čeka slučaj PH "
                                       "900/26")
    for x in (w, rez):
        x.dirty = False
        x.close()
        x.deleteLater()


def test_an_unsaved_report_is_saved_before_the_order(db, qapp, quiet, monkeypatch):
    import sinoptik.ui.thyroid_orders as UO
    from sinoptik.ui.thyroid_window import ThyroidWindow
    from tests.test_thyroid_window import _fill
    u = _users(db)
    w = ThyroidWindow(db, u["nm"], standalone=False)
    _fill(w)
    assert w.report.get("id") is None and w.dirty
    seen = []
    monkeypatch.setattr(UO.NmOrderDialog, "exec", lambda dlg: seen.append(dlg.report["id"]) or 0)
    w.order_fna(1)
    assert seen and seen[0] == w.report["id"] and not w.dirty
    w.close()
    w.deleteLater()


def test_paper_paints_and_no_pdf(db, qapp):
    import sinoptik.ui.thyroid_orders as UO
    u = _users(db)
    s, _r, o = _order(db, u)
    a = s.save(o, u["nm"])
    assert not hasattr(UO, "order_pdf") and not hasattr(UO, "save_order_pdf")   # no PDF of the order (5 Dec 2026)
    from PySide6.QtGui import QImage, QPainter
    img = QImage(560, 300, QImage.Format_RGB32)
    img.fill(0xFFFFFF)
    p = QPainter(img)
    UO.paint_label(p, 10.0, a)
    p.end()
    assert any(img.pixel(x, y) != 0xFFFFFFFF for x in range(0, 560, 4) for y in range(0, 300, 4))


def test_cytology_bench_reception_dialog(db, qapp, quiet):
    from sinoptik import cyto_bench as CB
    from sinoptik.ui.lab_window import LabWindow
    from sinoptik.ui.thyroid_orders import NmReceiveDialog
    u = _users(db)
    s, _r, o = _order(db, u)
    a = s.save(dict(o, taken_at="2026-12-03T10:15:00"), u["nm"])
    lab = LabWindow(db, u["teh"], standalone=False)
    histo = LabWindow(db, u["histo"], standalone=False)
    try:
        assert lab.a_nm.isVisible() and not histo.a_nm.isVisible()
    finally:
        lab.deleteLater()
        histo.deleteLater()
    d = NmReceiveDialog(db, u["teh"])
    try:
        assert d.list.count() == 1 and d.current()["id"] == a["id"] and d.count.value() == 4    # all waiting ones
        assert d.who.currentData() == "teh" and "histo" not in [d.who.itemData(i) for i in range(d.who.count())]
        d.pid.setText("104243")
        d.find()
        assert d.list.count() == 0 and not d.ok.isEnabled()
        d.pid.setText(a["number"])
        d.find()
        assert d.list.count() == 1
        d.password.setText(PW)
        assert not d.confirm() and "broj slučaja" in d.result.text()
        d.password.setText(PW)
        d.case_number.setText("780/26")
        assert d.confirm() and d.received[0]["id"] == a["id"]
        assert "čeka slučaj 780/26" in d.result.text() and d.list.count() == 0
        assert db.conn.execute("SELECT COUNT(*) FROM lab_orders WHERE lab=?", (CB.LAB,)).fetchone()[0] == 1
    finally:
        d.deleteLater()
