"""L13 „Hemikalije”: the register of hazardous chemicals (starter list inserted once, inactive; GHS codes only from
the fixed list; CAS check digit), safety data sheets as blobs with their issue date and the rule of old sheets,
append-only movements with cancelling rows, quantities per place and per lot, expiry, waste per period, the quiet
counter, rights (Administrator, the users the Administrator names, laboratory users who book), the Excel exports;
in the windows: the board's „Hemikalije…” action and its counter, the register and its tabs, a chemical's window,
booking a movement, and the spill button that appears only when the non-conformance log is part of the build."""
import os
import sqlite3
import sys
import types
from datetime import date, timedelta

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import chemicals as C  # noqa: E402
from sinoptik import live  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

PDF = b"%PDF-1.4\n% bezbednosni list\n%%EOF\n"


@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("chem") / "base.db", protocols)


@pytest.fixture
def lab(base, protocols, tmp_path):
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    try:
        db.conn.close()
    except Exception:  # noqa: BLE001
        pass


def _day(n: int) -> str:
    return (date.today() + timedelta(days=n)).isoformat()


def _xylene(db, u, **extra):
    """The starter xylene, taken into use by the Administrator, with the H statements of its supplier's SDS."""
    it = next(x for x in C.items(db.conn) if x["name"] == "Ksilol")
    C.save_item(db.conn, u["admin"], it["id"], active=True, storage_place="Ormar za zapaljive",
                hazard=["H226", "H304", "H312", "H332", "H315", "H319", "H335", "H373"], **extra)
    return it["id"]


# ---------------------------------------------------------------- the core (no Qt)
def test_tables_without_a_new_schema_number_and_live_triggers(lab):
    db, _ = lab
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 22
    tables = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"chem_items", "chem_sds", "chem_moves", "chem_item_log"} <= tables
    triggers = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert {"live_chem_items_insert", "live_chem_items_update", "live_chem_sds_insert",
            "live_chem_moves_insert"} <= triggers


def test_fixed_lists_and_starter(lab, protocols):
    db, u = lab
    assert len(C.pictograms()) == 9 and "GHS08" in C.pictograms()
    # the official wording of the Serbian GHS rulebook (Prilog 3-5) and of the waste catalogue
    assert C.hazards()["H225"] == "Lako zapaljiva tečnost i para" and "EUH071" in C.hazards()
    assert C.precautions()["P305+P351+P338"].startswith("AKO DOSPE U OČI: Pažljivo ispirati vodom")
    assert len(C.hazards()) > 100 and len(C.precautions()) > 100
    assert all(" " not in code for code in [*C.hazards(), *C.precautions()])
    assert C.pictograms()["GHS02"] == "plamen" and all(C.pictograms().values())
    assert C.waste_codes()["14 06 03*"] == "ostali rastvarači i smeše rastvarača"
    assert C.waste_label("drugo") == C.OTHER_WASTE and C.waste_label("06 01 06*") == "06 01 06* – ostale kiseline"
    assert C.lists()["sources"] and all(src["url"].startswith("https://") for src in C.lists()["sources"])
    names = [x["name"] for x in C.items(db.conn)]
    assert len(names) == len(C.starter()) >= 12
    assert not C.items(db.conn, active_only=True)                           # nothing in use until the Admin says
    checked = {c["cas"] for c in C.lists()["cas_sources"]}
    for it in C.items(db.conn):                                             # name and CAS only: the SDS decides
        assert C.cas_ok(it["cas"]) and it["cas"] in checked, it["name"]
        assert not it["hazard"] and not it["pictograms"] and not it["precaution"] and not it["signal"]
    formalin = next(x for x in C.items(db.conn) if x["name"].startswith("Formalin 10%"))
    assert formalin["cas"] == "50-00-0"
    # renamed by the Administrator: the next start does not bring the old one back
    C.save_item(db.conn, u["admin"], formalin["id"], name="Formalin (naš)")
    db.conn.close()
    db2 = CaseDB(db.path, protocols)
    try:
        assert len(C.items(db2.conn)) == len(names) and C.items(db2.conn, text="naš")
    finally:
        db2.conn.close()


def test_cas_quantity_and_dates_are_checked():
    assert C.cas_ok("50-00-0") and C.cas_ok("7732-18-5") and C.cas_ok("1330-20-7")
    assert not C.cas_ok("50-00-1") and not C.cas_ok("5000") and not C.cas_ok("")
    assert C.parse_qty("1,5") == 1.5 and C.parse_qty("") is None and C.parse_qty("0", allow_zero=True) == 0
    for bad in ("0", "-2", "pet", "1e9"):
        with pytest.raises(C.ChemError):
            C.parse_qty(bad)
    assert C.parse_date("04.12.2026.") == "2026-12-04" and C.qty_text(2.5, "L") == "2,5 L"
    assert C.qty_text(3.0) == "3"


def test_register_edited_by_a_manager_with_its_log(lab):
    db, u = lab
    with pytest.raises(C.ChemError, match="administrator"):
        C.save_item(db.conn, u["imu"], name="Pikrinska kiselina", unit="g")
    iid = C.save_item(db.conn, u["admin"], name="Pikrinska kiselina", unit="g", cas="88-89-1",
                      pictograms=["GHS06", "GHS01", "nepostoji"], hazard="H201 H301 H311 H331 H999",
                      max_qty="250")
    it = C.item(db.conn, iid)
    assert it["active"] == 1 and it["pictograms"] == "GHS01 GHS06" and it["hazard"] == "H201 H301 H311 H331"
    assert it["max_qty"] == 250
    with pytest.raises(C.ChemError, match="CAS"):
        C.save_item(db.conn, u["admin"], iid, cas="88-89-2")
    with pytest.raises(C.ChemError, match="već postoji"):
        C.save_item(db.conn, u["admin"], name="pikrinska KISELINA", unit="g")
    with pytest.raises(C.ChemError, match="naziv"):
        C.save_item(db.conn, u["admin"], name="  ", unit="g")
    C.save_item(db.conn, u["admin"], iid, storage_place="Ormar 2", active=False)
    log = [h["field"] for h in C.item_log(db.conn, iid)]
    assert log == ["name", "storage_place", "active"]
    assert "Ormar 2" in C.log_line(C.item_log(db.conn, iid)[1])
    with pytest.raises(sqlite3.DatabaseError):
        db.conn.execute("DELETE FROM chem_item_log")
    db.conn.rollback()
    # a technician the Administrator names edits the register too
    C.set_settings(db.conn, u["admin"], manager_names=["imu"])
    assert C.may_manage(db.conn, u["imu"]) and not C.may_manage(db.conn, u["his"])
    C.save_item(db.conn, u["imu"], iid, notes="vlažna, ne sme da se osuši")
    with pytest.raises(C.ChemError, match="administrator"):
        C.set_settings(db.conn, u["imu"], days=10)
    assert C.may_read(u["his"]) and C.may_book(u["his"]) and not C.may_read(u["pat"])


def test_safety_data_sheets_and_their_age(lab):
    db, u = lab
    xid = _xylene(db, u)
    assert C.sds_state(db.conn, xid)[0] == "nema"
    with pytest.raises(C.ChemError, match="datum izdanja"):
        C.add_sds(db.conn, u["admin"], xid, "C:\\BL\\ksilol.pdf", PDF, None)
    with pytest.raises(C.ChemError, match="budućnosti"):
        C.add_sds(db.conn, u["admin"], xid, "ksilol.pdf", PDF, _day(3))
    with pytest.raises(C.ChemError, match="administrator"):
        C.add_sds(db.conn, u["imu"], xid, "ksilol.pdf", PDF, _day(-10))
    old = (date.today() - timedelta(days=4 * 365)).isoformat()
    sid = C.add_sds(db.conn, u["admin"], xid, "C:\\BL\\ksilol-2022.pdf", PDF, old)
    assert C.sds_state(db.conn, xid) == ("star", old)
    C.set_settings(db.conn, u["admin"], years=5)
    assert C.sds_state(db.conn, xid)[0] == "ok"
    C.set_settings(db.conn, u["admin"], years=3)
    C.add_sds(db.conn, u["admin"], xid, "ksilol-novi.pdf", PDF, _day(-20))
    assert C.sds_state(db.conn, xid) == ("ok", _day(-20))
    listed = C.sds_list(db.conn, xid)
    assert [s["name"] for s in listed] == ["ksilol-novi.pdf", "ksilol-2022.pdf"]
    assert C.sds_data(db.conn, sid) == ("ksilol-2022.pdf", PDF)
    C.remove_sds(db.conn, u["admin"], sid)
    assert [h["field"] for h in C.item_log(db.conn, xid)].count("sds") == 3


def test_movements_stock_lots_and_cancelling(lab):
    db, u = lab
    xid = _xylene(db, u, max_qty="20")
    with pytest.raises(C.ChemError, match="nije u upotrebi"):
        C.book(db.conn, u["imu"], next(x["id"] for x in C.items(db.conn) if x["name"] == "Aceton"), "prijem",
               qty=1)
    with pytest.raises(C.ChemError, match="količinu"):
        C.book(db.conn, u["imu"], xid, "prijem")
    with pytest.raises(C.ChemError, match="budućnosti"):
        C.book(db.conn, u["imu"], xid, "prijem", qty=1, day=_day(1))
    a = C.book(db.conn, u["imu"], xid, "prijem", qty="10", lot="L-1", expiry=_day(200), supplier="Lab-Hem")
    C.book(db.conn, u["his"], xid, "prijem", qty=5, lot="L-2", expiry=_day(10), place="Histolab")
    C.book(db.conn, u["imu"], xid, "otvoreno", lot="L-1")
    C.book(db.conn, u["imu"], xid, "utroseno", qty="2,5", lot="L-1")
    assert C.total(db.conn, xid) == 12.5
    per_place = {g["place"]: g["qty"] for g in C.stock(db.conn, xid)}
    assert per_place == {"Ormar za zapaljive": 7.5, "Histolab": 5}
    lots = {g["lot"]: g for g in C.lots(db.conn, xid)}
    assert lots["L-1"]["left"] == 7.5 and lots["L-1"]["opened"] == _day(0) and lots["L-2"]["left"] == 5
    assert C.expiry_state(lots["L-2"], 30) == "uskoro" and C.expiry_state(lots["L-1"], 30) == ""
    assert C.expiry_text(lots["L-2"]) == "ističe za 10 dana"
    # spent xylene as waste does not lower the stock; an unused bottle handed over does
    with pytest.raises(C.ChemError, match="kategoriju"):
        C.book(db.conn, u["imu"], xid, "otpad", qty=4)
    with pytest.raises(C.ChemError, match="preuzeo"):
        C.book(db.conn, u["imu"], xid, "otpad", qty=4, waste_code="14 06 03*")
    C.book(db.conn, u["imu"], xid, "otpad", qty=4, waste_code="14 06 03*", taken_by="Eko-Servis",
           document_no="DKO-17")
    assert C.total(db.conn, xid) == 12.5
    w = C.book(db.conn, u["his"], xid, "otpad", qty=5, lot="L-2", waste_code="16 05 06*", from_stock=True,
               taken_by="Eko-Servis", place="Histolab")
    assert C.total(db.conn, xid) == 7.5
    # a mistake: a cancelling row, never a change
    with pytest.raises(C.ChemError, match="razlog"):
        C.cancel(db.conn, u["imu"], a, " ")
    with pytest.raises(C.ChemError, match="upisala"):
        C.cancel(db.conn, u["his"], a, "pogrešna količina")                  # booked by imu
    C.cancel(db.conn, u["imu"], a, "pogrešna količina")
    with pytest.raises(C.ChemError, match="već poništen"):
        C.cancel(db.conn, u["admin"], a, "opet")
    assert C.total(db.conn, xid) == -2.5                                       # shown, never refused
    assert [m["cancelled"] for m in C.moves(db.conn, item_id=xid) if m["id"] == a] == [True]
    with pytest.raises(sqlite3.DatabaseError):
        db.conn.execute("UPDATE chem_moves SET qty=1")
    db.conn.rollback()
    with pytest.raises(sqlite3.DatabaseError):
        db.conn.execute("DELETE FROM chem_moves")
    db.conn.rollback()
    C.cancel(db.conn, u["admin"], w, "ipak nije predato")                     # the Administrator may
    assert C.total(db.conn, xid) == 2.5


def test_problems_counter(lab):
    db, u = lab
    xid = _xylene(db, u, max_qty="5")
    p = C.problems(db.conn)
    assert [s["id"] for s in p["sds"]] == [xid] and p["sds"][0]["sds_state"] == "nema"
    assert C.count_problems(db.conn) == 1 and "bez bezbednosnog lista: 1" in C.problems_text(p)
    C.add_sds(db.conn, u["admin"], xid, "ksilol.pdf", PDF, _day(-1))
    assert C.count_problems(db.conn) == 0
    C.book(db.conn, u["imu"], xid, "prijem", qty=4, lot="A", expiry=_day(-1))
    C.book(db.conn, u["imu"], xid, "prijem", qty=3, lot="B", expiry=_day(20))
    p = C.problems(db.conn)
    assert len(p["expiring"]) == 2 and [o["id"] for o in p["over"]] == [xid]
    assert C.problems_text(p) == "isteklo lotova: 1; uskoro ističe: 1; iznad najveće količine: 1"
    C.set_settings(db.conn, u["admin"], days=7)
    assert len(C.problems(db.conn)["expiring"]) == 1
    C.book(db.conn, u["imu"], xid, "utroseno", qty=4, lot="A")                 # the expired lot is used up
    assert C.count_problems(db.conn) == 0
    # a chemical taken out of use no longer counts
    C.book(db.conn, u["imu"], xid, "utroseno", qty=9, lot="B")
    assert C.problems(db.conn)["below"]
    C.save_item(db.conn, u["admin"], xid, active=False)
    assert C.count_problems(db.conn) == 0


def test_waste_period_totals_and_exports(lab, tmp_path):
    from openpyxl import load_workbook
    db, u = lab
    xid = _xylene(db, u)
    C.book(db.conn, u["imu"], xid, "otpad", qty=4, waste_code="14 06 03*", taken_by="Eko-Servis", day=_day(-40))
    C.book(db.conn, u["imu"], xid, "otpad", qty=6, waste_code="14 06 03*", taken_by="Eko-Servis", day=_day(-2))
    C.book(db.conn, u["imu"], xid, "otpad", qty=1, waste_code="drugo", taken_by="Eko-Servis", note="krpe")
    rows = C.waste(db.conn, _day(-30), _day(0))
    assert sorted(r["qty"] for r in rows) == [1, 6]
    assert {(g["waste_code"], g["qty"]) for g in C.waste_totals(rows)} == {("14 06 03*", 6), ("drugo", 1)}
    with pytest.raises(C.ChemError, match="napomenu"):
        C.book(db.conn, u["imu"], xid, "otpad", qty=1, waste_code="drugo", taken_by="X")
    path = tmp_path / "otpad.xlsx"
    C.export_waste(db.conn, path, _day(-30), _day(0))
    wb = load_workbook(path)
    assert wb.sheetnames == ["Predat otpad", "Ukupno"] and wb["Predat otpad"].max_row == 3
    path = tmp_path / "registar.xlsx"
    C.export_register(db.conn, path)
    wb = load_workbook(path)
    assert wb.sheetnames == ["Registar", "Količine po mestu", "Lotovi i rok", "Kretanja", "Otpad"]
    reg = wb["Registar"]
    assert reg.max_row == len(C.items(db.conn)) + 1
    row = next(r for r in reg.iter_rows(min_row=2, values_only=True) if r[0] == "Ksilol")
    assert row[1] == "1330-20-7" and "H226 Zapaljiva tečnost i para" in row[4] and row[14] == "da"
    assert wb["Otpad"].max_row == 4


def test_nc_text(lab):
    db, u = lab
    xid = _xylene(db, u)
    text = C.nc_description(C.item(db.conn, xid))
    assert text.startswith("Prosipanje / izlaganje hemikaliji: Ksilol; CAS 1330-20-7; mesto čuvanja: Ormar")
    assert "H226" in text


def test_live_counter_moves_on_a_booking(lab):
    db, u = lab
    xid = _xylene(db, u)
    before = live.counters(db.conn)[live.LAB]
    C.book(db.conn, u["imu"], xid, "prijem", qty=1)
    assert live.counters(db.conn)[live.LAB] > before


# ---------------------------------------------------------------- the windows
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def ui(qapp, monkeypatch):
    from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QMessageBox
    said = []
    reply = {"question": QMessageBox.Yes, "save": ("", ""), "open": ("", ""), "text": ("", False)}
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: said.append(("information", a[2])))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: said.append(("warning", a[2])) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a, **k: said.append(("question", a[2])) or reply["question"])
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: reply["save"])
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: reply["open"])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: reply["text"])
    monkeypatch.setattr(QDialog, "exec", lambda self: QDialog.Rejected)     # no dialog ever waits for a hand
    return said, reply


@pytest.fixture
def no_nc(monkeypatch):
    """The build without the non-conformance log (the log is on main since v0.105.0, so hide it fully)."""
    import sinoptik.ui as ui_pkg
    monkeypatch.setitem(sys.modules, "sinoptik.ui.nonconformance", None)
    monkeypatch.delattr(ui_pkg, "nonconformance", raising=False)      # an earlier test may have imported it


def test_board_action_and_its_quiet_counter(lab, ui):          # the board needs the log (main since v0.105.0)
    from sinoptik.ui import chemicals as CU
    from sinoptik.ui.lab_window import LabWindow
    db, u = lab
    w = LabWindow(db, u["imu"], standalone=False)
    try:
        assert w.a_chem.isVisible() and w.a_chem.text() == "Hemikalije…" and w.chem_timer.isActive()
        _xylene(db, u)
        CU.update_board(w)
        assert w.a_chem.text() == "Hemikalije (1)…" and "bez bezbednosnog lista: 1" in w.a_chem.toolTip()
        w._set_user(u["his"])
        assert w.a_chem.isVisible()
    finally:
        w.close()


def test_register_tabs_and_booking(lab, ui, no_nc):
    from sinoptik.ui import chemicals as CU
    said, reply = ui
    db, u = lab
    xid = _xylene(db, u, max_qty="3")
    C.book(db.conn, u["imu"], xid, "prijem", qty=5, lot="L-9", expiry=_day(5))
    d = CU.ChemDialog(db, u["admin"])
    assert d.reg.rowCount() == 1 and d.b_new.isVisibleTo(d) and d.b_settings.isVisibleTo(d)
    assert not d.b_incident.isVisibleTo(d)                                      # no non-conformance log
    assert d.warn_line.text().startswith("Za proveru: uskoro ističe: 1; bez bezbednosnog lista: 1; iznad")
    assert "iznad najveće količine" in d.reg.item(0, 8).text() and d.reg.item(0, 4).text() == "5 L"
    d.f_all.setChecked(True)
    assert d.reg.rowCount() == len(C.items(db.conn))
    d.f_text.setText("1330-20")
    assert d.reg.rowCount() == 1
    d.reg.selectRow(0)
    assert d.move_buttons["utroseno"].isEnabled()
    assert d.stock_table.rowCount() == 1 and d.lot_table.rowCount() == 1 and d.sds_table.rowCount() == 1
    assert "ističe za 5 dana" in d.lot_table.item(0, 7).text()
    # booking through the movement window
    md = CU.MoveDialog(db, u["admin"], C.item(db.conn, xid), "utroseno", d)
    assert md.lot.count() == 1 and md.lot_value() == "L-9"
    md.qty.setText("2")
    md.book()
    assert md.move_id and C.total(db.conn, xid) == 3
    md = CU.MoveDialog(db, u["admin"], C.item(db.conn, xid), "otpad", d)
    md.qty.setText("1")
    md.book()
    assert said[-1][0] == "warning" and "preuzeo" in said[-1][1] and md.move_id is None
    md.taken_by.setText("Eko-Servis")
    md.book()
    assert md.move_id
    d.load()
    assert d.waste_table.rowCount() == 1 and "Ukupno u periodu: Ksilol (18 01 06*): 1 L" == d.waste_total.text()
    assert d.moves_table.rowCount() == 3
    # cancel the waste entry from the movements tab
    d.moves_table.selectRow(0)
    reply["text"] = ("greška", True)
    d.cancel_move()
    assert d.moves_table.rowCount() == 4 and d.waste_table.rowCount() == 0
    d.close()
    t = CU.ChemDialog(db, u["his"])
    assert not t.b_new.isVisibleTo(t) and not t.b_settings.isVisibleTo(t) and t.move_buttons["prijem"].isVisibleTo(t)
    t.close()


def test_item_window_saves_codes_and_sds(lab, ui, no_nc, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDialog
    from sinoptik.ui import chemicals as CU
    said, reply = ui
    db, u = lab
    d = CU.ItemDialog(db, u["admin"])
    assert d.b_save.isVisibleTo(d) and not d.b_sds_add.isEnabled()
    d.e_name.setText("Eozin Y alkoholni")
    d.e_cas.setText("17372-87-1")
    d.c_unit.setCurrentText("L")
    d.pict_boxes["GHS02"].setChecked(True)
    for lst, code in ((d.h_list, "H225"), (d.p_list, "P210")):
        for i in range(lst.list.count()):
            if lst.list.item(i).data(Qt.UserRole) == code:
                lst.list.item(i).setCheckState(Qt.Checked)
    d.h_list.filter.setText("zapaljiva tečnost")
    visible = [d.h_list.list.item(i).data(Qt.UserRole) for i in range(d.h_list.list.count())
               if not d.h_list.list.item(i).isHidden()]
    assert {"H224", "H225", "H226"} <= set(visible) and "H350" not in visible
    d.h_list.only.setChecked(True)
    assert [d.h_list.list.item(i).data(Qt.UserRole) for i in range(d.h_list.list.count())
            if not d.h_list.list.item(i).isHidden()] == ["H225"]
    assert d.dirty() and d.save() and not d.dirty()
    it = C.item(db.conn, d.item_id)
    assert it["pictograms"] == "GHS02" and it["hazard"] == "H225" and it["precaution"] == "P210"
    assert d.b_sds_add.isEnabled()
    pdf = tmp_path / "eozin.pdf"
    pdf.write_bytes(PDF)
    reply["open"] = (str(pdf), "")
    QDialog.exec = lambda self: QDialog.Accepted                               # the issue-date dialog: today
    try:
        d.add_sds()
    finally:
        QDialog.exec = lambda self: QDialog.Rejected
    assert C.sds_state(db.conn, d.item_id)[0] == "ok" and d.sds_table.rowCount() == 1
    assert "Važeći bezbednosni list" in d.sds_line.text()
    d.sds_table.selectRow(0)
    out = tmp_path / "kopija.pdf"
    reply["save"] = (str(out), "")
    d.save_sds()
    assert out.read_bytes() == PDF
    d.remove_sds()
    assert d.sds_table.rowCount() == 0 and "Nema bezbednosnog lista" in d.sds_line.text()
    # a technician sees it read only
    t = CU.ItemDialog(db, u["imu"], d.item_id)
    assert not t.b_save.isVisibleTo(t) and t.e_name.isReadOnly() and not t.pict_boxes["GHS02"].isEnabled()
    assert not t.dirty()


def test_spill_button_only_when_the_module_is_present(lab, ui, monkeypatch):
    from sinoptik.ui import chemicals as CU
    db, u = lab
    calls = []

    def open_entry(parent, db_, user, **prefill):
        calls.append(prefill)
        return 7
    fake = types.ModuleType("sinoptik.ui.nonconformance")
    fake.open_entry = open_entry
    monkeypatch.setitem(sys.modules, "sinoptik.ui.nonconformance", fake)
    import sinoptik.ui as ui_pkg
    monkeypatch.setattr(ui_pkg, "nonconformance", fake, raising=False)
    xid = _xylene(db, u)
    d = CU.ChemDialog(db, u["imu"])
    assert d.b_incident.isVisibleTo(d) and not d.b_incident.isEnabled()
    d.reg.selectRow(0)
    d.incident()
    assert calls == [{"place": "other", "description": C.nc_description(C.item(db.conn, xid)), "source": "chem"}]


def test_settings_window(lab, ui, no_nc):
    from PySide6.QtCore import Qt
    from sinoptik.ui import chemicals as CU
    db, u = lab
    s = CU.SettingsDialog(db, u["admin"])
    names = [s.people.item(i).data(Qt.UserRole) for i in range(s.people.count())]
    assert {"imu", "his", "oba"} <= set(names) and "admin" not in names
    s.days.setValue(14)
    s.years.setValue(5)
    s.people.item(names.index("oba")).setCheckState(Qt.Checked)
    s.accept()
    assert C.warn_days(db.conn) == 14 and C.sds_years(db.conn) == 5 and C.managers(db.conn) == ["oba"]


def test_nonconformance_from_the_register_keeps_its_source(lab):
    """„Hemikalije” is a source of the non-conformance log (v0.105.0): the register's spill keeps it."""
    from sinoptik import nonconformance as N
    db, u = lab
    kid = next(k["id"] for k in N.kinds(db.conn) if k["active"])
    r = N.get(db.conn, N.record(db.conn, u["imu"], kid, C.NC_PLACE, description="Prosut ksilol",
                                source=C.NC_SOURCE))
    assert r["source"] == C.NC_SOURCE == "chem" and N.SOURCES[C.NC_SOURCE] == "Hemikalije"
