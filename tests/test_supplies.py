"""Zalihe potrošnog materijala (L7): the stock of every consumable of the laboratory.

Covers the starter list (seeded once, quantities zero), the append-only movements (receipt, use, write-off, count)
and the quantity as their sum, the rights (technician books, only the Administrator edits), the warnings list
(below the minimum, rok trajanja within the Administrator's days, the antibodies read only), the order proposal and
both Excel exports, the automatic deduction (off by default; IHC slides once each, labels at printing), the log
rows that refresh the boards, an older database getting the tables, and the window and the board's counter."""
import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import lab as L  # noqa: E402
from sinoptik import labels as LB  # noqa: E402
from sinoptik import supplies as Z  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

TODAY = "2026-12-04"


@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("zalihe") / "base.db", protocols)


@pytest.fixture
def lab(base, protocols, tmp_path, monkeypatch):
    clock = {"now": f"{TODAY}T10:00:00"}
    monkeypatch.setattr(L, "_now", lambda: clock["now"])
    db, u = S.fresh(base, tmp_path, protocols)
    db.clock = clock
    yield db, u
    db.conn.close()


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _item(db, name):
    return next(i for i in Z.items(db.conn) if i["name"] == name)


def _new(db, u, name="Test kasete", min_qty=0, **kw):
    cat = Z.categories(db.conn)[0]["id"]
    return Z.save_item(db.conn, u["admin"], category_id=cat, name=name, unit="kom", min_qty=min_qty, **kw)


# ---------------------------------------------------------------- starter list
def test_starter_list_is_seeded_once_with_zero_quantities(lab, protocols):
    db, u = lab
    data = json.loads(Z.STARTER_FILE.read_text(encoding="utf-8"))["categories"]
    names = [it["name"] for c in data for it in c["items"]]
    assert len(names) == len(set(n.casefold() for n in names)), "duplicate starter items"
    cats = [c["name"] for c in Z.categories(db.conn)]
    assert cats == [c["name"] for c in data]
    for wanted in ("Kasete", "Pločice i pokrovna stakla", "Parafin i kalupi", "Fiksativi", "Alkoholi i rastvarači",
                   "Boje – HE", "Boje – specijalna bojenja", "Detekcioni kitovi i puferi", "Nalepnice i ribboni",
                   "Posude", "Zaštitna oprema", "Noževi i sečivo"):
        assert wanted in cats
    items = Z.items(db.conn)
    assert len(items) == len(names)
    assert all(i["qty"] == 0 and i["min_qty"] == 0 and i["auto"] is None for i in items)
    assert Z.warnings(db.conn, TODAY, with_antibodies=False) == []
    Z.create(db.conn)                                         # every start: nothing is added twice
    assert len(Z.items(db.conn)) == len(names) and len(Z.categories(db.conn)) == len(data)


def test_older_database_gets_the_tables(base, protocols, tmp_path):
    db, _u = S.fresh(base, tmp_path, protocols)
    for t in ("lab_supply_moves", "lab_supply_items", "lab_supply_categories"):
        db.conn.execute(f"DROP TABLE {t}")
    db.conn.execute("DELETE FROM settings WHERE key LIKE 'start_ok:%'")   # SU2: an older program left no mark
    db.conn.commit()
    db.conn.close()
    db2 = CaseDB(tmp_path / "lab.db", protocols)
    try:
        assert Z.categories(db2.conn) and Z.items(db2.conn)
        assert db2.conn.execute("PRAGMA user_version").fetchone()[0] == 22      # no schema bump
    finally:
        db2.conn.close()


# ---------------------------------------------------------------- movements
def test_quantity_is_the_sum_of_movements(lab):
    db, u = lab
    it = _item(db, "Parafin")
    Z.book(db.conn, u["his"], it["id"], "received", "12,5", note="otpremnica 12", lot="P-7", expires="03/2027")
    Z.book(db.conn, u["imu"], it["id"], "used", 2)
    Z.book(db.conn, u["admin"], it["id"], "written_off", "0,5", note="prosuto")
    assert Z.quantity(db.conn, it["id"]) == 10
    now = _item(db, "Parafin")
    assert now["qty"] == 10 and now["lot"] == "P-7" and now["expires"] == "2027-03-31"
    Z.book(db.conn, u["his"], it["id"], "correction", "8")              # counted 8: −2 stored
    ms = Z.moves(db.conn, it["id"])
    assert [m["kind"] for m in ms] == ["correction", "written_off", "used", "received"]
    assert ms[0]["qty"] == -2 and ms[0]["counted"] == 8
    assert sum(m["qty"] for m in ms) == 8 == Z.quantity(db.conn, it["id"])
    assert ms[-1]["user"] == "his" and ms[-1]["name"] == "Hana Histić" and ms[-1]["lot"] == "P-7"
    Z.book(db.conn, u["his"], it["id"], "correction", "8")              # the same count: a zero row, kept
    assert Z.moves(db.conn, it["id"])[0]["qty"] == 0
    Z.book(db.conn, u["his"], it["id"], "used", 20)                    # nothing refuses a use below zero
    assert Z.quantity(db.conn, it["id"]) == -12
    assert "ispod" not in " ".join(Z.item_reasons(_item(db, "Parafin"), TODAY))     # no minimum set
    Z.book(db.conn, u["his"], it["id"], "received", 5, lot="P-8")       # a new lot replaces the one in use
    assert _item(db, "Parafin")["lot"] == "P-8" and _item(db, "Parafin")["expires"] is None


def test_movements_write_the_laboratory_log(lab):
    db, u = lab
    before = db.lab.stamp()
    it = _item(db, "Ksilol")
    Z.book(db.conn, u["imu"], it["id"], "received", 4)
    assert db.lab.stamp() > before
    row = db.conn.execute("SELECT * FROM lab_log ORDER BY id DESC LIMIT 1").fetchone()
    assert row["order_id"] is None and row["action"] == "zalihe: prijem" and row["detail"] == "Ksilol: +4 l"
    Z.book(db.conn, u["imu"], it["id"], "correction", 3)
    row = db.conn.execute("SELECT * FROM lab_log ORDER BY id DESC LIMIT 1").fetchone()
    assert row["detail"] == "Ksilol: prebrojano 3 l (razlika −1)"


@pytest.mark.parametrize("text, err", [("", "upišite broj"), ("abc", "nije broj"), ("-1", "veći od 0"),
                                       ("0", "veći od 0"), ("1e12", "veći od 0")])
def test_bad_quantities_are_refused(lab, text, err):
    db, u = lab
    it = _item(db, "Eozin")
    with pytest.raises(Z.SupplyError, match=err):
        Z.book(db.conn, u["imu"], it["id"], "used", text)
    assert Z.moves(db.conn, it["id"]) == []


def test_parse_and_format_numbers():
    assert Z.parse_qty("1.250") == 1250 and Z.parse_qty("12,5") == 12.5 and Z.parse_qty("0,25") == 0.25
    assert Z.parse_qty("0", allow_zero=True) == 0
    assert Z.fmt_qty(1250) == "1.250" and Z.fmt_qty(12.5) == "12,5" and Z.fmt_qty(-3) == "−3"
    assert Z.fmt_qty(0.0) == "0" and Z.fmt_qty(-0.0) == "0" and Z.fmt_qty(None) == ""


# ---------------------------------------------------------------- rights
def test_rights(lab):
    db, u = lab
    it = _item(db, "Rukavice nitrilne")
    for name in ("pat", "rez"):
        with pytest.raises(Z.SupplyError, match="tehničar i administrator"):
            Z.book(db.conn, u[name], it["id"], "received", 1)
    for name in ("imu", "his", "oba", "admin"):
        Z.book(db.conn, u[name], it["id"], "received", 1)
    assert Z.quantity(db.conn, it["id"]) == 4
    for fn, args in ((Z.add_category, ("Nova",)), (Z.set_expiry_days, (10,)), (Z.set_auto, (True,)),
                     (Z.set_item_active, (it["id"], False))):
        with pytest.raises(Z.SupplyError, match="administrator"):
            fn(db.conn, u["imu"], *args)
    with pytest.raises(Z.SupplyError, match="administrator"):
        Z.save_item(db.conn, u["his"], category_id=1, name="X")
    assert isinstance(Z.SupplyError("x"), L.LabError)


# ---------------------------------------------------------------- categories and items
def test_admin_edits_categories_and_items(lab):
    db, u = lab
    cid = Z.add_category(db.conn, u["admin"], "  Mikrotomija  ")
    assert Z.categories(db.conn)[-1]["name"] == "Mikrotomija"
    with pytest.raises(Z.SupplyError, match="već postoji"):
        Z.add_category(db.conn, u["admin"], "mikrotomija")
    Z.rename_category(db.conn, u["admin"], cid, "Mikrotom")
    iid = Z.save_item(db.conn, u["admin"], category_id=cid, name="Vodeno kupatilo – filter", unit="kom",
                      min_qty="2", supplier="Dobavljač d.o.o.", catalog_no="VK-1", place="ormar 3")
    it = Z.item(db.conn, iid)
    assert (it["category"], it["min_qty"], it["supplier"], it["catalog_no"], it["place"]) == \
        ("Mikrotom", 2, "Dobavljač d.o.o.", "VK-1", "ormar 3")
    with pytest.raises(Z.SupplyError, match="već postoji na spisku"):
        Z.save_item(db.conn, u["admin"], category_id=cid, name="parafin")
    with pytest.raises(Z.SupplyError, match="Izaberite kategoriju"):
        Z.save_item(db.conn, u["admin"], category_id=None, name="Bez kategorije")
    with pytest.raises(Z.SupplyError, match="još ima stavke"):
        Z.set_category_active(db.conn, u["admin"], cid, False)
    Z.book(db.conn, u["imu"], iid, "received", 3)
    Z.set_item_active(db.conn, u["admin"], iid, False)
    assert all(i["id"] != iid for i in Z.items(db.conn))
    assert Z.item(db.conn, iid)["qty"] == 3                      # its movements stay
    Z.set_category_active(db.conn, u["admin"], cid, False)
    assert all(c["id"] != cid for c in Z.categories(db.conn))
    Z.set_category_active(db.conn, u["admin"], cid, True)
    Z.set_item_active(db.conn, u["admin"], iid, True)
    assert Z.item(db.conn, iid)["active"] == 1
    Z.save_item(db.conn, u["admin"], iid, category_id=cid, name="Filter vodenog kupatila", unit="kom", min_qty=4)
    log = db.conn.execute("SELECT detail FROM lab_log ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert log == "Vodeno kupatilo – filter: naziv, minimum, dobavljač, kataloški broj, mesto čuvanja"


# ---------------------------------------------------------------- warnings
def test_warnings_below_minimum_and_expiry(lab):
    db, u = lab
    low = _new(db, u, "Pokrovna stakla 24x50", min_qty=100)
    Z.book(db.conn, u["imu"], low, "received", 40)
    soon = _new(db, u, "Hematoksilin Mayer", expires="2026-12-20")
    Z.book(db.conn, u["imu"], soon, "received", 2)
    gone = _new(db, u, "Eozin Y", expires="2026-11-30")
    Z.book(db.conn, u["imu"], gone, "received", 1)
    empty = _new(db, u, "Ksilol zamena", expires="2026-11-01")           # nothing left: its date is no news
    later = _new(db, u, "Giemsa X", expires="2027-06-30")
    Z.book(db.conn, u["imu"], later, "received", 1)
    rows = {r["name"]: r["reasons"] for r in Z.warnings(db.conn, TODAY, with_antibodies=False)}
    assert rows == {"Pokrovna stakla 24x50": ["ispod minimuma"], "Hematoksilin Mayer": ["rok ističe za 16 dana"],
                    "Eozin Y": ["rok istekao"]}
    assert empty and Z.expiry_days(db.conn) == 30
    Z.set_expiry_days(db.conn, u["admin"], 10)                          # the Administrator's number of days
    rows = {r["name"] for r in Z.warnings(db.conn, TODAY, with_antibodies=False)}
    assert rows == {"Pokrovna stakla 24x50", "Eozin Y"}
    with pytest.raises(Z.SupplyError, match="od 0 do"):
        Z.set_expiry_days(db.conn, u["admin"], 1000)
    assert Z.item_reasons({"min_qty": 0, "qty": 1, "expires": TODAY}, TODAY) == ["rok ističe danas"]
    assert Z.item_reasons({"min_qty": 0, "qty": 1, "expires": "2026-12-05"}, TODAY) == ["rok ističe za 1 dan"]


def test_antibodies_are_in_the_list_read_only(lab):
    db, u = lab
    ab = S.add_antibodies(db, u["imu"], ["ER", "PR", "HER2"])
    db.lab.set_antibody_details(ab["ER"], u["imu"], lot="L1", expires="2026-12-10")
    db.lab.set_stock(ab["PR"], "low", u["imu"])
    rows = [r for r in Z.warnings(db.conn, TODAY) if r["antibody"]]
    assert [(r["name"], r["reasons"], r["category"]) for r in rows] == \
        [("ER", ["rok ističe u narednih 30 dana"], "Antitela"), ("PR", ["pri kraju"], "Antitela")]
    assert Z.count(db.conn, TODAY) == 2


# ---------------------------------------------------------------- order proposal and Excel
def test_order_proposal_and_excel(lab, tmp_path):
    from openpyxl import load_workbook
    db, u = lab
    a = _new(db, u, "Nalepnice 25x10", min_qty=1000, supplier="Etiketa", catalog_no="E-25")
    Z.book(db.conn, u["imu"], a, "received", 250)
    b = _new(db, u, "Ribbon 110", min_qty=2)
    Z.book(db.conn, u["imu"], b, "used", 1)                              # −1 counts as zero: 2 are missing
    c = _new(db, u, "Maske FFP2", min_qty=10)
    Z.book(db.conn, u["imu"], c, "received", 10)                         # at the minimum: not proposed
    prop = {r["name"]: r["missing"] for r in Z.order_proposal(db.conn)}
    assert prop == {"Nalepnice 25x10": 750, "Ribbon 110": 2}
    p = tmp_path / Z.export_name("order", TODAY)
    assert p.name == "Predlog narudžbine 04.12.2026.xlsx"
    assert Z.export_order_xlsx(db.conn, p) == 2
    ws = load_workbook(p).active
    assert [c.value for c in ws[1]] == list(Z.ORDER_HEADER)
    rows = {r[1]: r for r in ws.iter_rows(min_row=2, values_only=True)}
    assert rows["Nalepnice 25x10"][3:8] == (250, 1000, 750, "Etiketa", "E-25")
    p2 = tmp_path / "zalihe.xlsx"
    n = Z.export_stock_xlsx(db.conn, p2, TODAY)
    ws = load_workbook(p2).active
    assert n == len(Z.items(db.conn)) == ws.max_row - 1
    assert [c.value for c in ws[1]] == list(Z.STOCK_HEADER)
    row = next(r for r in ws.iter_rows(min_row=2, values_only=True) if r[1] == "Nalepnice 25x10")
    assert row[3] == 250 and row[10] == "ispod minimuma"


# ---------------------------------------------------------------- automatic deduction
def _ihc(db, u, names, block="A1"):
    ab = S.antibodies(db) or S.add_antibodies(db, u["imu"])
    oid = S.order(db, u["pat"], block=block, antibodies=[ab[n] for n in names])
    db.lab.take(oid, u["imu"])
    db.lab.finish(oid, u["imu"])
    return oid


def test_automatic_ihc_deduction(lab):
    db, u = lab
    kit = _new(db, u, "Detekcioni kit X", auto="ihc_slide")
    adh = _new(db, u, "Adhezivna stakla X", auto="ihc_slide", auto_per="1")
    plain = _new(db, u, "Bez veze")
    Z.book(db.conn, u["imu"], kit, "received", 100)
    _ihc(db, u, ["ER", "PR"])                                           # switch off: nothing booked
    assert Z.sync_ihc(db.conn) == 0 and Z.quantity(db.conn, kit) == 100
    assert not Z.auto_on(db.conn)
    db.clock["now"] = f"{TODAY}T11:00:00"
    Z.set_auto(db.conn, u["admin"], True)
    db.clock["now"] = f"{TODAY}T11:30:00"
    oid = _ihc(db, u, ["ER", "PR", "HER2"])
    assert Z.sync_ihc(db.conn) == 6                                    # 3 slides × 2 linked items
    assert Z.sync_ihc(db.conn) == 0                                    # never twice
    assert Z.quantity(db.conn, kit) == 97 and Z.quantity(db.conn, adh) == -3 and Z.quantity(db.conn, plain) == 0
    m = Z.moves(db.conn, kit)[0]
    assert (m["kind"], m["source"], m["name"], m["note"]) == ("used", "ihc_slide", "automatski", "IHC 77/26")
    assert m["ref"] == f"ihc:{kit}:{oid}:3" and Z.move_text(m) == "utrošeno (automatski: IHC pločica)"
    db.clock["now"] = f"{TODAY}T12:00:00"
    late = _new(db, u, "Kasno vezano", auto="ihc_slide")              # linked later: only later slides
    db.clock["now"] = f"{TODAY}T12:30:00"
    _ihc(db, u, ["ER"])
    assert Z.count(db.conn, TODAY) >= 0                                # the board's count syncs first
    assert Z.quantity(db.conn, late) == -1 and Z.quantity(db.conn, kit) == 96
    Z.set_auto(db.conn, u["admin"], False)
    db.clock["now"] = f"{TODAY}T13:00:00"
    _ihc(db, u, ["ER"])
    assert Z.sync_ihc(db.conn) == 0 and Z.quantity(db.conn, kit) == 96


def test_automatic_label_deduction(lab):
    db, u = lab
    cas = _new(db, u, "Kasete X", auto="cassette_label")
    sl = _new(db, u, "Stakla X", auto="slide_label", auto_per=1)
    lbl = _new(db, u, "Nalepnice X", auto="slide_label", auto_per="2")
    labels = LB.cassette_labels("12/26", ["1", "2", "3"]) + \
        LB.slide_labels("12/26", [LB.SlideSpec("000001", "HE", 2)])
    assert Z.book_labels(db.conn, u["imu"], labels) == 0                # switch off
    Z.set_auto(db.conn, u["admin"], True)
    assert Z.book_labels(db.conn, u["imu"], labels) == 3
    assert (Z.quantity(db.conn, cas), Z.quantity(db.conn, sl), Z.quantity(db.conn, lbl)) == (-3, -2, -4)
    m = Z.moves(db.conn, cas)[0]
    assert m["source"] == "cassette_label" and m["note"] == "3 nalepnica: 12/26" and m["user"] == "imu"
    assert Z.book_labels(db.conn, u["imu"], []) == 0


def test_label_dialog_books_only_printed_labels(lab, qapp, tmp_path):
    from PySide6.QtWidgets import QWidget
    from sinoptik.ui import labels as LU
    db, u = lab
    cas = _new(db, u, "Kasete Y", auto="cassette_label")
    Z.set_auto(db.conn, u["admin"], True)
    parent = QWidget()
    parent.db = db
    from PySide6.QtCore import QSettings
    settings = QSettings(str(tmp_path / "labels.ini"), QSettings.IniFormat)
    from numcases import add_cases
    add_cases(db.conn, "12/26")                                          # SB2 (v0.154.0): labels of a real case
    dlg = LU.LabelDialog(parent, "12/26", ["1-4"], None, LB.CASSETTE, settings=settings, user=u["imu"])
    try:
        out = dlg.current_output()
        out.driver, out.path = "zpl_file", str(tmp_path / "n.zpl")      # a real print driver (no PDF since v0.99.0)
        dlg.current_output = lambda: out
        dlg.print_labels()
        assert Z.quantity(db.conn, cas) == -4
        LU._book_supplies(QWidget(), dlg.labels())                       # a parent without a database: nothing
        assert Z.quantity(db.conn, cas) == -4
    finally:
        dlg.close()
        parent.deleteLater()


# ---------------------------------------------------------------- the window and the board
def test_window(lab, qapp, tmp_path, monkeypatch):
    from sinoptik.ui import supplies as ZU
    db, u = lab
    w = ZU.SuppliesDialog(db, u["imu"], today_=TODAY)
    try:
        assert not any(b.isVisibleTo(w) for b in w.admin_buttons)
        assert all(b.isVisibleTo(w) for b in w.move_buttons.values())
        assert w.table.rowCount() == len(Z.items(db.conn))
        assert not w.move_buttons["received"].isEnabled()
        assert w.select_item(_item(db, "Formalin 10 % (puferovan)")["id"])
        assert w.move_buttons["received"].isEnabled()
        assert w.book("received", {"kind": "received", "qty": "20", "lot": "F1", "expires": "1.6.2027"})
        assert _item(db, "Formalin 10 % (puferovan)")["qty"] == 20
        assert not w.book("used", {"kind": "used", "qty": "x"}) and "nije broj" in w.status.text()
        w.search.setText("puferovan")
        w._typed.flush()                          # SU1: the list is filtered 300 ms after the last key
        assert {w.table.item(i, 1).text() for i in range(w.table.rowCount())} == \
            {"Formalin 10 % (puferovan)"}
        w.search.setText("")
        w.only_warn.setChecked(True)
        assert w.table.rowCount() == 0
        path = w.export("stock", str(tmp_path / "z.xlsx"))
        assert path and "Sačuvano" in w.status.text()
        moves = ZU.MovesDialog(db.conn, _item(db, "Formalin 10 % (puferovan)"))
        assert moves.table.rowCount() == 1 and moves.table.item(0, 2).text() == "+20"
        assert "lot F1" in moves.table.item(0, 4).text()
        moves.deleteLater()
        d = ZU.MoveDialog(_item(db, "Parafin"), "correction")
        d.qty.setText("3")
        assert d.values() == {"kind": "correction", "qty": "3", "note": ""}
        d.deleteLater()
    finally:
        w.deleteLater()
    a = ZU.SuppliesDialog(db, u["admin"], today_=TODAY, warnings_only=True)
    try:
        assert all(b.isVisibleTo(a) for b in a.admin_buttons)
        assert a.edit_item(new=True, values={"category_id": Z.categories(db.conn)[0]["id"], "name": "Nova stvar",
                                             "unit": "kom", "min_qty": "5", "auto": None})
        assert a.table.rowCount() == 1 and a.table.item(0, 1).text() == "Nova stvar"
        assert a.table.item(0, 9).text() == "ispod minimuma"
        assert a.edit_settings({"days": 15, "auto": True})
        assert Z.expiry_days(db.conn) == 15 and Z.auto_on(db.conn) and "uključeno" in a.summary.text()
        assert a.edit_item(values={"category_id": Z.categories(db.conn)[0]["id"], "name": "Nova stvar",
                                   "unit": "kom", "min_qty": "", "auto": None})
        assert a.table.rowCount() == 0
        item_dlg = ZU.ItemDialog(Z.categories(db.conn), _item(db, "Nova stvar"))
        v = item_dlg.values()
        assert v["name"] == "Nova stvar" and v["auto"] is None and v["min_qty"] == 0
        item_dlg.deleteLater()
        cats = ZU.CategoriesDialog(db.conn, u["admin"])
        n = cats.list.count()
        cats.add("Ostalo")
        assert cats.list.count() == n + 1
        cats.deleteLater()
        sd = ZU.SettingsDialog(db.conn)
        assert sd.values() == {"days": 15, "auto": True}
        sd.deleteLater()
    finally:
        a.deleteLater()


def test_board_counter(lab, qapp):
    from sinoptik.ui.lab_window import LabWindow
    from sinoptik.ui.supplies import counter_text
    db, u = lab
    assert counter_text(0) == "Zalihe…" and counter_text(3) == "Zalihe (3)…"
    w = LabWindow(db, u["his"], standalone=False)
    try:
        assert w.a_supplies.isVisible() and w.a_supplies.text() == "Zalihe…"
        _new(db, u, "Ispod minimuma", min_qty=5)
        w.reload(force=True)
        assert w.a_supplies.text() == "Zalihe (1)…"
    finally:
        w.close()
