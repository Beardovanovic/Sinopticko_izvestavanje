"""Biopsy and cytology orders of the Centar za imidžing dijagnostiku (design approved by Bojan, 29 Nov 2026):
number IMG-nnnn/yy per year, the finding taken over from the BI-RADS report, cold ischaemia, the patient ID bar code
on the order and the container sticker, acceptance in the laboratory with the technician's own password, and the
Administrator's tracking board (Popunjeno -> Biopsirano -> Primljeno u lab.)."""
import os
from datetime import date, datetime, timedelta

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import imaging as I  # noqa: E402
from sinoptik import imaging_orders as O  # noqa: E402
from sinoptik import workplace as W  # noqa: E402
from sinoptik.auth import ui_visible  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402

from tests.test_imaging import PW, _complete, _users  # noqa: E402


@pytest.fixture
def db(tmp_path):
    d = CaseDB(tmp_path / "ord.db", {})
    yield d
    d.conn.close()


def _saved(db, users, **kw):
    return I.ImagingStore(db.conn).save(_complete(**kw), users["rad"])


def _core(store, report, n=1, **times):
    o = store.new_for(report["id"], n)
    o["answers"].update({"o_needle": "14 G", "o_cores": 4, "o_clip": "Da", "o_calc": "Nije rađeno"})
    o.update(times)
    return o


def test_order_takes_over_the_finding_and_gets_a_number_per_year(db):
    u = _users(db)
    r = _saved(db, u)
    s = O.OrderStore(db.conn)
    o = s.new_for(r["id"], 1)
    assert o["finding"] == "Nalaz 1 – masa, desno 10 h, 30 mm od bradavice, 14 × 11 × 12 mm, BI-RADS 4C"
    assert o["answers"]["o_procedure"] == "Iglena biopsija (core)" and o["answers"]["o_guidance"] == "Ultrazvuk"
    assert o["answers"]["o_protocol"] == O.PROTOCOL_DEFAULT and o["answers"]["o_fixative"] == O.FORMALIN
    assert o["answers"]["o_clinical"].startswith("Ultrazvuk: Nalaz 1 – masa")
    ln = s.new_for(r["id"], 2)
    assert ln["finding"] == "Nalaz 2 – limfni čvor, desno – aksilarni, nivo I, BI-RADS 4A"
    assert ln["answers"]["o_procedure"] == "Biopsija limfnog čvora (core)"
    missing = {k for k, _t in O.order_missing(o)}
    assert missing == {"o_needle", "o_cores"}
    with pytest.raises(O.OrderError):
        s.save(o, u["rad"])
    a = s.save(_core(s, r), u["rad"])
    b = s.save(_core(s, r, 2), u["rad"])
    yy = date.today().year % 100
    assert (a["number"], b["number"]) == (f"IMG-0001/{yy:02d}", f"IMG-0002/{yy:02d}")
    assert a["stage"] == "ordered" and a["ordered_by"] == "rad" and a["patient_id"] == "104242"
    # the next year starts again from 1
    db.conn.execute("UPDATE imaging_orders SET year=year-1")
    c = s.save(_core(s, r), u["rad"])
    assert c["number"] == f"IMG-0001/{yy:02d}" and s.by_number(f"img 1/{yy:02d}")["id"] == c["id"]
    assert O.parse_number("IMG-0042/26") == (2026, 42) and O.parse_number("42/26") is None
    assert [x["id"] for x in s.of_report(r["id"])] == [a["id"], b["id"], c["id"]]


def test_only_the_radiologist_and_admin_write_orders(db):
    u = _users(db)
    r = _saved(db, u)
    s = O.OrderStore(db.conn)
    for who in ("pat", "teh"):
        with pytest.raises(O.OrderError):
            s.save(_core(s, r), u[who])
    assert s.save(_core(s, r), u["admin"])["ordered_by"] == "admin"


def test_cytology_order_keeps_its_own_fields(db):
    u = _users(db)
    r = _saved(db, u)
    s = O.OrderStore(db.conn)
    o = s.new_for(r["id"], 2)
    o["answers"].update({"o_procedure": O.FNA, "o_needle": "22 G", "o_cores": 3, "o_passes": 2, "o_smears": 4,
                         "o_smear_fix": ["Osušeni na vazduhu", "Alkohol 95 %"], "o_rinse": ["Ispirak igle"],
                         "o_aspirate": "Bez tečnosti", "o_protocol": O.PROTOCOL_CYTOLOGY})
    o["taken_at"] = "2026-11-29T10:05"
    o["formalin_at"] = "2026-11-29T10:06"
    stored = s.save(o, u["rad"])
    a = stored["answers"]
    assert "o_cores" not in a and "o_fixative" not in a and a["o_smears"] == 4
    assert stored["formalin_at"] is None and O.cold_ischaemia(stored) is None
    lines = O.order_lines(stored)
    assert any(x.startswith("Aspiracija tankom iglom (citologija), pod kontrolom: ultrazvuk, igla 22 G, 2 prolaza, "
                            "4 razmaza") for x in lines)
    assert "Razmazi: osušeni na vazduhu, alkohol 95 %; ispirak igle" in lines
    assert O.label_lines(stored)[0].endswith("· D · nalaz 2 · 4 razm.")


def test_cold_ischaemia_and_times(db):
    u = _users(db)
    r = _saved(db, u)
    s = O.OrderStore(db.conn)
    o = _core(s, r, taken_at="2026-11-29T09:38", formalin_at="2026-11-29T09:40")
    assert O.cold_ischaemia(o) == 2 and O.cold_ischaemia_text(o)[1] == "ok"
    late = dict(o, formalin_at="2026-11-29T10:50")
    assert O.cold_ischaemia(late) == 72 and O.cold_ischaemia_text(late)[1] == "warn"
    wrong = dict(o, formalin_at="2026-11-29T09:00")
    assert O.cold_ischaemia_text(wrong)[1] == "alarm" and "formalin_at" in {k for k, _ in O.order_missing(wrong)}
    future = dict(o, taken_at=(datetime.now() + timedelta(hours=2)).isoformat(timespec="minutes"), formalin_at=None)
    assert "taken_at" in {k for k, _ in O.order_missing(future)}
    stored = s.save(o, u["rad"])
    assert stored["stage"] == "biopsied"
    assert O.in_formalin_text(stored, datetime(2026, 11, 29, 11, 5)) == "U formalinu od 09:40 · 1 h 25 min"
    lines = O.order_lines(stored, {"rad": "dr Ivana Ivić"})
    assert lines[0].endswith(f"Uputnica {stored['number']}") and "ID pacijenta: 104242" in lines
    assert any(x.startswith("Uputio: dr Ivana Ivić, radiolog") for x in lines)
    assert "Uzeto: 29.11.2026. 09:38     U formalinu (10 % NBF): 29.11.2026. 09:40" in lines
    assert "Hladna ishemija: 2 min" in lines
    assert lines[-1].startswith("Primio u laboratoriji: ____")
    assert O.label_lines(stored) == ["ID 104242 · D · nalaz 1 · 4 cil.", "29.11.2026. 09:40"]   # RO5: number in the code
    assert not any("Ivić" in x for x in O.label_lines(stored))          # the sticker: number and ID only


def test_order_is_refused_for_another_patient_or_a_missing_finding(db):
    u = _users(db)
    r = _saved(db, u)
    s = O.OrderStore(db.conn)
    o = _core(s, r)
    with pytest.raises(O.OrderError):
        s.save(dict(o, patient_id="555"), u["rad"])
    with pytest.raises(O.OrderError):
        s.save(dict(o, finding_n=9), u["rad"])
    with pytest.raises(O.OrderError):
        s.new_for(999, 1)


def test_conflict_and_cancel(db):
    u = _users(db)
    r = _saved(db, u)
    s = O.OrderStore(db.conn)
    o = s.save(_core(s, r), u["rad"])
    s.save(dict(o, taken_at="2026-11-29T09:38"), u["rad"])
    with pytest.raises(O.OrderConflict):
        s.save(dict(o, taken_at="2026-11-29T09:30"), u["rad2"])          # opened before the other save
    with pytest.raises(O.OrderError):
        s.cancel(o["id"], u["rad"], "")
    c = s.cancel(o["id"], u["rad"], "Pacijentkinja odustala")
    assert c["stage"] == "cancelled" and c["cancel_reason"] == "Pacijentkinja odustala"
    assert [x["action"] for x in s.log(o["id"])] == ["created", "saved", "cancelled"]
    with pytest.raises(O.OrderError):
        s.receive(o["id"], db.users, "teh", PW, 4)
    nxt = s.save(_core(s, r), u["rad"])                                  # a cancelled number is never given again
    assert nxt["seq"] == 2


def test_laboratory_accepts_with_the_technicians_own_password(db):
    u = _users(db)
    r = _saved(db, u)
    s = O.OrderStore(db.conn)
    o = s.save(_core(s, r, taken_at="2026-11-29T09:38", formalin_at="2026-11-29T09:40"), u["rad"])
    assert [x["id"] for x in s.of_patient("104242", open_only=True)] == [o["id"]]
    with pytest.raises(O.OrderError):
        s.receive(o["id"], db.users, "teh", "pogresna", 4)
    with pytest.raises(O.OrderError):
        s.receive(o["id"], db.users, "teh", PW, 0)
    with pytest.raises(O.OrderError):
        s.receive(o["id"], db.users, "pat", PW, 4)                       # a pathologist does not accept it
    got = s.receive(o["id"], db.users, "teh", PW, 4, "  posuda zatvorena ")
    assert got["stage"] == "received" and got["received_by"] == "teh" and got["received_count"] == 4
    assert got["received_note"] == "posuda zatvorena" and s.of_patient("104242", open_only=True) == []
    assert O.in_formalin_text(got) == ""
    with pytest.raises(O.OrderError):
        s.receive(o["id"], db.users, "teh", PW, 4)
    with pytest.raises(O.OrderConflict):
        s.save(got, u["rad"])                                            # the lab has it: the order stays as it is
    with pytest.raises(O.OrderError):
        s.cancel(o["id"], u["rad"], "greška")
    lines = O.order_lines(got, {"teh": "Tea Tehničar"})
    assert lines[-1].startswith("Primio u laboratoriji: Tea Tehničar, ") and lines[-1].endswith("4 posuda/cilindara")
    with pytest.raises(O.OrderError):
        s.undo_receive(o["id"], u["rad"], "pogrešna uputnica")
    back = s.undo_receive(o["id"], u["admin"], "pogrešna uputnica")
    assert back["stage"] == "biopsied" and back["received_by"] is None
    assert [x["action"] for x in s.log(o["id"])][-2:] == ["received", "receipt_undone"]


def test_board_columns(db):
    u = _users(db)
    r = _saved(db, u)
    s = O.OrderStore(db.conn)
    a = s.save(_core(s, r), u["rad"])
    b = s.save(_core(s, r, 2, taken_at="2026-11-29T09:38", formalin_at="2026-11-29T09:40"), u["rad"])
    c = s.save(_core(s, r, taken_at="2026-11-29T09:00", formalin_at="2026-11-29T09:05"), u["rad"])
    s.receive(c["id"], db.users, "teh", PW, 4)
    board = s.board()
    assert [x["id"] for x in board["ordered"]] == [a["id"]]
    assert [x["id"] for x in board["biopsied"]] == [b["id"]]
    assert [x["id"] for x in board["received"]] == [c["id"]]
    assert s.board(date.today() - timedelta(days=1))["received"] == []
    assert [x["id"] for x in s.board(date(2000, 1, 1), "104242")["received"]] == [c["id"]]
    assert [x["id"] for x in s.board(date(2000, 1, 1), c["number"])["received"]] == [c["id"]]
    assert s.board(date(2000, 1, 1), "nešto")["received"] == []


def test_tables_are_made_when_first_needed_without_a_schema_bump(db):
    from sinoptik import db as dbmod
    before = dbmod.SCHEMA_VERSION
    O.OrderStore(db.conn)
    names = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"imaging_orders", "imaging_order_log", "imaging_reports"} <= names and dbmod.SCHEMA_VERSION == before


def test_who_sees_receiving_and_the_board(db):
    u = _users(db)
    assert ui_visible(u["teh"], "imaging_receive") and ui_visible(u["admin"], "imaging_receive")
    assert not ui_visible(u["rad"], "imaging_receive") and not ui_visible(u["pat"], "imaging_receive")
    assert ui_visible(u["admin"], "imaging_board")
    assert not any(ui_visible(u[k], "imaging_board") for k in ("rad", "pat", "teh"))
    assert "imaging_receive" in W.ROLE_OPTIONS[W.LAB] and "imaging_receive" in W.ROLE_OPTIONS[W.MAKROSKOP]
    assert "imaging_board" not in set().union(*W.ROLE_OPTIONS.values())


# ---------------------------------------------------------------- the windows
@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(db, qapp):
    from sinoptik.ui.imaging_window import ImagingWindow
    u = _users(db)
    w = ImagingWindow(db, u["rad"], standalone=False)
    w.users_ = u
    yield w
    w.dirty = False
    w.close()
    w.deleteLater()


def test_order_from_the_window_saves_the_report_first(win, monkeypatch):
    import sinoptik.ui.imaging_orders as OU
    from tests.test_imaging import _fill
    _fill(win)
    seen = {}

    def fake_exec(d):
        seen["finding"] = d.finding.currentText()
        seen["missing"] = d.missing.text()
        assert not d.save_btn.isEnabled()
        d.rows["o_needle"].set_value("14 G")
        d.rows["o_cores"].set_value(4)
        d.rows["o_clip"].set_value("Da")
        d.taken.set_value("2026-11-29T09:38")
        d.formalin.set_value("2026-11-29T09:40")
        d._changed()
        seen["ci"] = d.ci.text()
        assert d.save_btn.isEnabled()
        assert d.save(print_after=False)
        return 1
    monkeypatch.setattr(OU.OrderDialog, "exec", fake_exec)
    assert win.a_order.isEnabled() and win.new_order()
    assert win.report["id"] and not win.dirty                         # the report was saved for the order
    assert seen["finding"].startswith("Nalaz 1 – masa, desno 10 h, 30 mm od bradavice")
    assert "Igla" in seen["missing"] and seen["ci"].startswith("Hladna ishemija: 2 min")
    assert win.tabs.tabText(3) == "Uputnice (1)" and win.tabs.currentIndex() == 3
    o = win._current_order()
    assert o["number"].startswith("IMG-0001/") and o["stage"] == "biopsied" and o["ordered_by"] == "rad"


def test_order_needs_a_finding(win, monkeypatch):
    import sinoptik.ui.imaging_window as IW
    said = []
    monkeypatch.setattr(IW.QMessageBox, "information", lambda *a, **k: said.append(a[2]))
    assert not win.new_order() and "prvo dodajte nalaz" in said[0]


def test_dialog_switches_to_cytology(db, qapp):
    from sinoptik.ui.imaging_orders import OrderDialog
    u = _users(db)
    r = _saved(db, u)
    d = OrderDialog(db, u["rad"], r, None, 2)
    try:
        assert d.finding.currentData() == 2 and d.rows["o_procedure"].value() == "Biopsija limfnog čvora (core)"
        d.rows["o_procedure"].set_value(O.FNA)
        d._changed()
        assert d.g_fix.title().startswith("Citologija") and d.rows["o_protocol"].value() == O.PROTOCOL_CYTOLOGY
        assert d.rows["o_cores"].isHidden() and d.formalin.isHidden() and not d.cyto_rows[0].isHidden()
        d.rows["o_needle"].set_value("22 G")
        d.rows["o_smears"].set_value(4)
        d._changed()
        assert d.save()
        assert d.order["answers"]["o_smears"] == 4 and "o_cores" not in d.order["answers"]
    finally:
        d.deleteLater()


def test_received_order_is_read_only(db, qapp):
    from sinoptik.ui.imaging_orders import OrderDialog
    u = _users(db)
    r = _saved(db, u)
    s = O.OrderStore(db.conn)
    o = s.save(_core(s, r, taken_at="2026-11-29T09:38", formalin_at="2026-11-29T09:40"), u["rad"])
    o = s.receive(o["id"], db.users, "teh", PW, 4)
    d = OrderDialog(db, u["rad"], r, o)
    try:
        assert [a.text() for a in d.pmenu.actions()] == ["Štampaj uputnicu…", "Štampaj nalepnicu za posudu…"]
        assert d.save_btn.isHidden() and d.cancel_btn.isHidden() and not d.finding.isEnabled()
        assert "Laboratorija je primila uzorak (Tea Tehničar" in d.state.text()
    finally:
        d.deleteLater()


def test_paper_has_the_patient_id_bar_code(db, qapp):
    from PySide6.QtGui import QColor, QImage, QPainter
    from sinoptik.ui import imaging_orders as OU
    u = _users(db)
    r = _saved(db, u)
    s = O.OrderStore(db.conn)
    o = s.save(_core(s, r, taken_at="2026-11-29T09:38", formalin_at="2026-11-29T09:40"), u["rad"])
    dpmm = 4.0

    def dark(img, x0, y0, x1, y1):
        return sum(1 for x in range(int(x0), int(x1), 2) for y in range(int(y0), int(y1), 2)
                   if img.pixelColor(x, y).lightness() < 80)
    page = QImage(int(210 * dpmm), int(297 * dpmm), QImage.Format_RGB32)
    page.fill(QColor(255, 255, 255))
    p = QPainter(page)
    OU.paint_order(p, dpmm, o, OU.names_of(db))
    p.end()
    assert dark(page, 160 * dpmm, 8 * dpmm, 200 * dpmm, 22 * dpmm) > 200       # the bar code, top right
    assert dark(page, 15 * dpmm, 30 * dpmm, 120 * dpmm, 90 * dpmm) > 50        # the lines
    label = QImage(int(56 * dpmm), int(30 * dpmm), QImage.Format_RGB32)
    label.fill(QColor(255, 255, 255))
    p = QPainter(label)
    OU.paint_label(p, dpmm, o)
    p.end()
    assert dark(label, 2 * dpmm, 2 * dpmm, 40 * dpmm, 15 * dpmm) > 100
    assert dark(label, 2 * dpmm, 21 * dpmm, 50 * dpmm, 29 * dpmm) > 10
    assert not hasattr(OU, "order_pdf") and not hasattr(OU, "save_order_pdf")   # no PDF of the order (5 Dec 2026)


def test_receive_dialog_with_the_password(db, qapp, monkeypatch):
    from sinoptik.ui import imaging_orders as OU
    u = _users(db)
    r = _saved(db, u)
    s = O.OrderStore(db.conn)
    ready = s.save(_core(s, r, taken_at="2026-11-29T09:38", formalin_at="2026-11-29T09:40"), u["rad"])
    s.save(_core(s, r, 2), u["rad"])
    d = OU.ReceiveDialog(db, u["teh"])
    try:
        assert d.who.currentData() == "teh" and [d.who.itemData(i) for i in range(d.who.count())] == ["teh", "admin"]
        d.pid.setText("104242")                         # an older paper: the patient ID in the code
        d.find()
        assert d.list.count() == 2 and d.current() is None and not d.ok.isEnabled()      # RO5: nothing preselected
        assert "više uputnica" in d.result.text()
        assert "još nije upisano vreme biopsije" in d.list.item(0).text()        # the newest first
        d.list.setCurrentRow(1)                         # the technician picks by the number on the container
        assert d.current()["id"] == ready["id"] and d.count.value() == 4 and d.ok.isEnabled()
        assert "biopsirano 29.11. 09:38" in d.list.currentItem().text()
        d.password.setText("pogresna")
        d.confirm()
        assert "Pogrešno" in d.result.text() and s.get(ready["id"])["stage"] == "biopsied"
        d.password.setText(PW)
        d.confirm()
        assert s.get(ready["id"])["received_by"] == "teh" and d.result.text().startswith("Lozinka potvrđena: Tea")
        assert d.list.count() == 1 and d.password.text() == ""
        monkeypatch.setattr(OU.QMessageBox, "question", lambda *a, **k: OU.QMessageBox.No)
        d.password.setText(PW)
        d.confirm()                                     # not biopsied yet: asked first, refused
        assert len(d.received) == 1
        d.pid.setText(f"IMG-0001/{date.today().year % 100:02d}")
        d.find()
        assert d.list.count() == 0 and "ne čeka prijem ovde" in d.result.text()        # received already
    finally:
        d.deleteLater()


def test_receive_by_the_order_code(db, qapp):
    """RO5 (v0.157.0): the bar code of the sheet and of the sticker carries the order number, so a scan opens that one
    order even when the patient has two open orders; the keyboard layout of the PC does not matter."""
    from PySide6.QtGui import QValidator
    from sinoptik.ui import imaging_orders as OU
    u = _users(db)
    r = _saved(db, u)
    s = O.OrderStore(db.conn)
    first = s.save(_core(s, r, taken_at="2026-11-29T09:38", formalin_at="2026-11-29T09:40"), u["rad"])
    second = s.save(_core(s, r, 2, taken_at="2026-11-29T09:50", formalin_at="2026-11-29T09:52"), u["rad"])
    yy = f"{date.today().year % 100:02d}"
    d = OU.ReceiveDialog(db, u["teh"])
    try:
        for typed in (second["number"], f"img 2/{yy}", f"IMG'0002-{yy}", f"ИМГ-0002/{yy}"):
            assert d.pid.validator().validate(typed, 0)[0] == QValidator.Acceptable, typed   # any keyboard layout
            d.pid.setText(typed)
            d.find()
            assert d.list.count() == 1 and d.current()["id"] == second["id"] and d.ok.isEnabled(), typed
            assert d.result.text() == ""
        d.pid.setText("")
        d.find()                                        # nothing typed: no list here, nothing picked
        assert d.current() is None and not d.ok.isEnabled()
        d.pid.setText(first["number"])
        d.find()
        assert d.current()["id"] == first["id"]
        assert d.pid.validator().validate("Petar", 0)[0] == QValidator.Invalid     # never a name: 3 letters at most
    finally:
        d.deleteLater()


def test_admin_board(db, qapp):
    from PySide6.QtWidgets import QLabel
    from sinoptik.ui.imaging_orders import ImagingBoard
    u = _users(db)
    r = _saved(db, u)
    s = O.OrderStore(db.conn)
    s.save(_core(s, r), u["rad"])
    b = s.save(_core(s, r, 2, taken_at="2026-11-29T09:38", formalin_at="2026-11-29T09:40"), u["rad"])
    c = s.save(_core(s, r, taken_at="2026-11-29T09:00", formalin_at="2026-11-29T09:05"), u["rad"])
    s.receive(c["id"], db.users, "teh", PW, 4)
    w = ImagingBoard(db, u["admin"])
    try:
        heads = [w.columns[k].head.text() for k in ("ordered", "biopsied", "received")]
        assert heads == ["Popunjene – čeka biopsiju (1)", "Biopsirane – čeka prijem u laboratoriji (1)",
                         "Primljene u laboratoriji (1)"]
        card = w.columns["biopsied"].cards.itemAt(0).widget()
        assert card.order["id"] == b["id"] and card.property("state") == "working"
        texts = [lab.text() for lab in card.findChildren(QLabel)]
        assert "104242" in texts and any(t.startswith("U formalinu od 09:40") for t in texts)
        assert any("dodaje se kasnije" in t for t in texts)
        done = w.columns["received"].cards.itemAt(0).widget()
        assert any("Tea Tehničar (lozinka potvrđena)" in lab.text() for lab in done.findChildren(QLabel))
        w.search.setText("999")
        w.reload(force=True)
        assert w.columns["received"].head.text() == "Primljene u laboratoriji (0)"
    finally:
        w.close()
        w.deleteLater()


def test_laboratory_and_admin_menus_carry_the_new_actions():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    lab = (root / "sinoptik" / "ui" / "lab_window.py").read_text(encoding="utf-8")
    main = (root / "sinoptik" / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert 'self.a_biopsies.setVisible(ui_visible(user, "imaging_receive"))' in lab
    assert '"imaging_board": [self.a_imaging_board]' in main and "ImagingBoard(self.db, self.user" in main


def test_lab_window_shows_receipt_to_the_technician(db, qapp):
    from sinoptik.ui.lab_window import LabWindow
    u = _users(db)
    w = LabWindow(db, u["teh"], standalone=False)
    try:
        assert w.a_biopsies.isVisible()
        w._set_user(u["pat"])
        assert not w.a_biopsies.isVisible()
    finally:
        w.close()
        w.deleteLater()
