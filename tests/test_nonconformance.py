"""L5 Neusaglašenosti: the laboratory's log of process errors – kinds (Administrator's list), records with the place,
PH number, block and slide, immediate action, later cause and corrective action, open / closed; who sees what;
statistics per kind, place and month (never per person); Excel; the quick entry on the board cards, in the grossing
window and the reception of outside material; the list window."""
import os
from datetime import date

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import live  # noqa: E402
from sinoptik import nonconformance as N  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402


@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("nc") / "base.db", protocols)


@pytest.fixture
def lab(base, protocols, tmp_path):
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    try:
        db.conn.close()
    except Exception:  # noqa: BLE001
        pass


def _kid(db, name: str) -> int:
    return next(k["id"] for k in N.kinds(db.conn, active_only=False) if k["name"] == name)


FLOATER = "Strano tkivo na preparatu (floater)"
RECUT = "Ponovno sečenje"
STAIN = "Neuspelo bojenje"


# ---------------------------------------------------------------- the core (no Qt)
def test_tables_without_a_new_schema_number_and_seeded_once(lab, protocols):
    db, _ = lab
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 22
    names = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master")}
    assert {"nonconformances", "nc_kinds", "live_nonconformances_insert", "live_nc_kinds_update"} <= names
    kinds = N.kinds(db.conn)
    assert [k["name"] for k in kinds] == [n for n, _ in N.SEED_KINDS]
    assert {k["name"] for k in kinds if k["reason_required"]} == {RECUT, "Drugo"}
    N.update_kind(db.conn, _kid(db, "Drugo"), None, name="Ostalo")
    db.conn.close()
    again = CaseDB(db.path, protocols)            # a second start seeds nothing again
    assert len(N.kinds(again.conn)) == len(N.SEED_KINDS) and _kid(again, "Ostalo")
    again.conn.close()


def test_record_rules_and_live_counter(lab):
    db, u = lab
    with pytest.raises(N.NcError, match="laboratorija"):
        N.record(db.conn, u["pat"], _kid(db, FLOATER), "histo")              # a pathologist does not record
    with pytest.raises(N.NcError, match="vrstu"):
        N.record(db.conn, u["his"], 9999, "histo")
    with pytest.raises(N.NcError, match="gde"):
        N.record(db.conn, u["his"], _kid(db, FLOATER), "nowhere")
    with pytest.raises(N.NcError, match="razlog"):
        N.record(db.conn, u["his"], _kid(db, RECUT), "histo", description="   ")
    before = live.counters(db.conn)[live.LAB]
    nid = N.record(db.conn, u["his"], _kid(db, RECUT), "histo", " 1234 / 26 ", " A2 ", "3",
                   "  preparat   presavijen \n\n ", "presečeno ponovo", order_id=7, source="card")
    assert live.counters(db.conn)[live.LAB] == before + 1
    r = N.get(db.conn, nid)
    assert (r["case_number"], r["block"], r["slide"], r["description"]) == ("1234/26", "A2", "3", "preparat presavijen")
    assert r["status"] == "open" and r["by_name"] == "Hana Histić" and r["kind_name"] == RECUT
    assert r["order_id"] == 7 and r["source"] == "card" and r["immediate_action"] == "presečeno ponovo"
    assert N.where_text(r) == "1234/26 · blok A2 · pločica 3"
    bare = N.get(db.conn, N.record(db.conn, u["his"], _kid(db, FLOATER), "gross", source="weird"))
    assert bare["case_number"] is None and bare["source"] == "general" and N.where_text(bare) == ""


def test_who_sees_what(lab):
    db, u = lab
    k = _kid(db, FLOATER)
    imuno = N.record(db.conn, u["imu"], k, "imuno")
    histo = N.record(db.conn, u["his"], k, "histo")
    cyto = N.record(db.conn, u["admin"], k, "cyto")
    shared = N.record(db.conn, u["admin"], k, "intake")
    mine_elsewhere = N.record(db.conn, u["imu"], k, "histo")      # recorded by imu at Histolab: he still sees it

    def ids(user, **kw):
        return {r["id"] for r in N.query(db.conn, user, **kw)}
    assert ids(u["admin"]) == {imuno, histo, cyto, shared, mine_elsewhere}
    assert ids(u["imu"]) == {imuno, shared, mine_elsewhere}
    assert ids(u["his"]) == {histo, shared, mine_elsewhere}
    assert ids(u["oba"]) == {imuno, histo, shared, mine_elsewhere}
    assert ids(u["pat"]) == set() and N.places_seen(u["pat"]) == ()
    assert N.places_seen(u["imu"]) == ("imuno", "gross", "intake", "external", "other")
    with pytest.raises(N.NcError, match="radnog mesta"):
        N.follow_up(db.conn, u["imu"], cyto, "uzrok", "mera")
    assert ids(u["admin"], place="histo") == {histo, mine_elsewhere}
    assert N.open_count(db.conn, u["admin"]) == 5 and N.open_count(db.conn, u["his"]) == 3


def test_follow_up_close_reopen_and_correct(lab):
    db, u = lab
    nid = N.record(db.conn, u["his"], _kid(db, STAIN), "histo", "55/26")
    N.follow_up(db.conn, u["oba"], nid, " reagens istekao ", "nova boca, kontrola roka svakog jutra")
    r = N.get(db.conn, nid)
    assert r["cause"] == "reagens istekao" and r["cause_name"] == "Olga Obe" and r["cause_at"]
    for fn in (N.close, N.reopen):
        with pytest.raises(N.NcError, match="administrator"):
            fn(db.conn, u["his"], nid)
    with pytest.raises(N.NcError, match="administrator"):
        N.correct(db.conn, u["his"], nid, place="imuno")
    N.close(db.conn, u["admin"], nid)
    r = N.get(db.conn, nid)
    assert r["status"] == "closed" and r["closed_name"] == "dr Ana Admin"
    with pytest.raises(N.NcError, match="već zatvorena"):
        N.close(db.conn, u["admin"], nid)
    with pytest.raises(N.NcError, match="zatvorena"):
        N.follow_up(db.conn, u["his"], nid, "drugo", "")
    open_ = N.record(db.conn, u["his"], _kid(db, FLOATER), "histo")
    assert [x["id"] for x in N.query(db.conn, u["admin"])] == [open_, nid]          # open ones first
    N.reopen(db.conn, u["admin"], nid)
    assert N.get(db.conn, nid)["status"] == "open" and N.get(db.conn, nid)["closed_by"] is None
    N.correct(db.conn, u["admin"], nid, kind_id=_kid(db, FLOATER), place="imuno", case_number="56 /26", block="B1",
              slide="", description="ispravljeno")
    r = N.get(db.conn, nid)
    assert (r["kind_name"], r["place"], r["case_number"], r["block"], r["slide"]) == (FLOATER, "imuno", "56/26",
                                                                                     "B1", None)
    with pytest.raises(N.NcError, match="razlog"):
        N.correct(db.conn, u["admin"], nid, kind_id=_kid(db, RECUT), description="")


def test_kinds_of_the_administrator(lab):
    db, u = lab
    with pytest.raises(N.NcError, match="administrator"):
        N.add_kind(db.conn, "Pogrešan protokol", user=u["his"])
    kid = N.add_kind(db.conn, "  Pogrešan   protokol ", True, u["admin"])
    assert N.kind(db.conn, kid)["name"] == "Pogrešan protokol" and N.kinds(db.conn)[-1]["id"] == kid
    with pytest.raises(N.NcError, match="već postoji"):
        N.add_kind(db.conn, "pogrešan protokol", user=u["admin"])
    with pytest.raises(N.NcError, match="naziv"):
        N.update_kind(db.conn, kid, u["admin"], name="  ")
    nid = N.record(db.conn, u["his"], kid, "histo", description="tkivo u pogrešnoj kaseti")
    N.update_kind(db.conn, kid, u["admin"], name="Pogrešna kaseta", reason_required=False)
    assert N.get(db.conn, nid)["kind_name"] == "Pogrešna kaseta" and not N.kind(db.conn, kid)["reason_required"]
    N.move_kind(db.conn, kid, -1, u["admin"])
    assert [k["id"] for k in N.kinds(db.conn)][-2] == kid
    N.update_kind(db.conn, kid, u["admin"], active=False)
    assert kid not in [k["id"] for k in N.kinds(db.conn)] and N.get(db.conn, nid)["kind_active"] == 0
    with pytest.raises(N.NcError, match="vrstu"):
        N.record(db.conn, u["his"], kid, "histo")                               # retired: no new records
    for k in N.kinds(db.conn)[:-1]:
        N.update_kind(db.conn, k["id"], u["admin"], active=False)
    with pytest.raises(N.NcError, match="Bar jedna"):
        N.update_kind(db.conn, N.kinds(db.conn)[0]["id"], u["admin"], active=False)


def test_statistics_and_excel(lab, tmp_path):
    db, u = lab
    fl, st = _kid(db, FLOATER), _kid(db, STAIN)
    ids = [N.record(db.conn, u["his"], fl, "histo"), N.record(db.conn, u["imu"], st, "imuno"),
           N.record(db.conn, u["imu"], st, "imuno"), N.record(db.conn, u["his"], fl, "gross")]
    db.conn.execute("UPDATE nonconformances SET at='2026-01-15T09:00:00' WHERE id=?", (ids[0],))
    db.conn.execute("UPDATE nonconformances SET at='2025-06-15T09:00:00' WHERE id=?", (ids[3],))
    db.conn.commit()
    N.close(db.conn, u["admin"], ids[1])
    old = N.add_kind(db.conn, "Stara vrsta", user=u["admin"])
    N.update_kind(db.conn, old, u["admin"], active=False)
    today = date.today().isoformat()
    recs = N.query(db.conn, u["admin"], "2026-01-01", today)
    assert len(recs) == 3
    kinds = {name: (n, o) for name, n, o in N.by_kind(db.conn, recs)}
    assert kinds[FLOATER] == (1, 1) and kinds[STAIN] == (2, 1) and "Stara vrsta (van upotrebe)" not in kinds
    places = {name: (n, o) for name, n, o in N.by_place(recs)}
    assert places["Histolab"] == (1, 1) and places["Imunolab"] == (2, 1) and places["Makroskopija"] == (0, 0)
    assert N.months("2025-11-03", "2026-02-01") == ["2025-11", "2025-12", "2026-01", "2026-02"]
    month = dict(N.by_month(recs, "2026-01-01", today, fl))
    assert month["01.2026."] == 1 and sum(month.values()) == 1
    assert sum(n for _, n in N.by_month(recs, "2026-01-01", today)) == 3
    rows = N.table_rows(recs)
    assert rows[0][10] == "otvoreno" and N.HEADER[10] == "Status" and len(rows[0]) == len(N.HEADER)
    assert not any("Hana" in str(c) or "Mara" in str(c) for name, *c in N.by_kind(db.conn, recs))   # never per person
    path = tmp_path / "nc.xlsx"
    N.to_xlsx(path, db.conn, recs, "2026-01-01", today, st)
    from openpyxl import load_workbook
    wb = load_workbook(path)
    assert wb.sheetnames == [N.TITLE, "Po vrsti", "Po mestu", "Po mesecima"]
    assert wb.worksheets[0].max_row == 4 and wb.worksheets[0].cell(1, 2).value == "Vrsta"
    by_kind = {r[0]: r[1:] for r in wb["Po vrsti"].iter_rows(min_row=2, values_only=True)}
    assert by_kind[STAIN] == (2, 1) and by_kind["Ukupno"] == (3, 2)
    assert wb["Po mesecima"].cell(1, 2).value == STAIN
    start, end = N.default_period()
    assert start.endswith("-01") and end == today and start < end


# ---------------------------------------------------------------- the windows (Qt)
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def said(qapp, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
    texts = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: texts.append(a[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: texts.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: texts.append(a[2]) or QMessageBox.Yes)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (texts.append(a[2]), ("", False))[1])
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: ("", ""))
    return texts


@pytest.fixture
def entries(said, monkeypatch):
    """EntryDialog.exec: remembers the dialog and clicks the kind of plan[0] (no click: cancelled)."""
    from sinoptik.ui import nonconformance as UI
    seen, plan = [], []

    def exec_(d):
        seen.append(d)
        if not plan:
            return 0
        kind_name, text = plan.pop(0)
        if text is not None:
            d.description.setPlainText(text)
        d.kind_buttons[next(k for k, b in d.kind_buttons.items() if b.text().rstrip(" *") == kind_name)].click()
        return d.result()
    monkeypatch.setattr(UI.EntryDialog, "exec", exec_)
    return seen, plan


def test_entry_dialog_two_clicks_and_the_reason(lab, qapp, said, monkeypatch):
    from sinoptik.ui import nonconformance as UI
    db, u = lab
    d = UI.EntryDialog(db, u["imu"], case_number="88/26", block="C1")
    assert d.place.currentData() == "imuno" and d.number.text() == "88/26" and d.block.text() == "C1"
    assert [b.text() for b in d.kind_buttons.values()][0] == RECUT + " *"
    d.kind_buttons[_kid(db, FLOATER)].click()                         # one click on the kind saves
    r = N.get(db.conn, d.saved_id)
    assert d.result() == 1 and r["kind_name"] == FLOATER and r["place"] == "imuno" and r["case_number"] == "88/26"
    d2 = UI.EntryDialog(db, u["his"], place="gross")
    monkeypatch.setattr(d2, "ask_reason", lambda name: None)          # cancelled: nothing saved
    assert d2.save_as(_kid(db, RECUT)) is None and d2.saved_id is None
    monkeypatch.setattr(d2, "ask_reason", lambda name: "nabran rez")
    nid = d2.save_as(_kid(db, RECUT))
    assert N.get(db.conn, nid)["description"] == "nabran rez" and N.get(db.conn, nid)["place"] == "gross"
    assert UI.EntryDialog(db, u["admin"]).place.currentData() == "other"
    assert UI.open_entry(None, db, u["pat"]) is None and any("laboratorija" in t for t in said)


def test_board_cards_and_count(lab, qapp, said, entries, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from sinoptik.ui.lab_window import LabWindow
    db, u = lab
    seen, plan = entries
    view = S.order(db, u["pat"], ("histo", S.BLOCK_VIEW), block="B9")
    gone = S.order(db, u["pat"], ("histo", S.BLOCK_VIEW), block="A1")
    db.lab.take(gone, u["his"])
    db.lab.impossible(gone, u["his"], "nema tkiva u kalupu")
    made = []
    try:
        w = LabWindow(db, u["his"], standalone=False)
        made.append(w)
        assert w.a_nc.isVisible() and w.a_nc.text() == "Neusaglašenosti…"      # no count for a technician
        card = next(c for c in w.columns["ordered"].cards if c.order["id"] == view)
        assert card.contextMenuPolicy() == Qt.CustomContextMenu and "Neusaglašenost" in card.toolTip()
        done = next(c for c in w.columns["done"].cards if c.order["id"] == gone)
        assert done.buttons == {} and done.nc_button.text() == "Upiši kao neusaglašenost…"
        plan.append((STAIN, None))
        done.nc_button.click()
        d = seen[-1]
        assert d.place.currentData() == "histo" and d.number.text() == "77/26" and d.block.text() == "A1"
        assert d.description.toPlainText() == "Nije moguće: nema tkiva u kalupu"
        r = N.query(db.conn, u["admin"])[0]
        assert r["order_id"] == gone and r["source"] == "impossible" and r["kind_name"] == STAIN
        a = LabWindow(db, u["admin"], standalone=False)
        made.append(a)
        assert a.a_nc.text() == "Neusaglašenosti (1)…"
        N.record(db.conn, u["imu"], _kid(db, FLOATER), "imuno")
        a._tick()                                                          # another PC's record: the next tick
        assert a.a_nc.text() == "Neusaglašenosti (2)…"
        a.user = u["pat"]
        from sinoptik.ui import nonconformance as UI
        UI.update_board(a)
        assert not a.a_nc.isVisible()
        a.user = u["admin"]
        lst = UI.show_list(a, db, u["admin"])
        assert lst is UI.show_list(a, db, u["admin"]) and lst.table.rowCount() == 2
        lst.close()
    finally:
        for x in made:
            x.close()
            f = getattr(x, "_activity", None)
            if f is not None:
                QApplication.instance().removeEventFilter(f)


def test_list_window_detail_statistics_and_kinds(lab, qapp, said, entries, monkeypatch, tmp_path):
    from sinoptik.ui import nonconformance as UI
    db, u = lab
    seen, plan = entries
    a = N.record(db.conn, u["his"], _kid(db, FLOATER), "histo", "10/26")
    b = N.record(db.conn, u["imu"], _kid(db, STAIN), "imuno", "11/26", description="slabo obojeno")
    N.close(db.conn, u["admin"], b)
    d = UI.ListDialog(db, u["his"])
    assert d.table.rowCount() == 1 and d.table.item(0, 3).text() == "10/26" and d.b_kinds.isHidden()
    assert d.place.count() == 1 + len(N.places_seen(u["his"]))
    plan.append((FLOATER, "drugi"))
    d.new_record()
    assert d.table.rowCount() == 2
    d.close()
    adm = UI.ListDialog(db, u["admin"])
    assert adm.table.rowCount() == 3 and not adm.b_kinds.isHidden()
    assert adm.table.item(2, 5).text() == "zatvoreno"                          # closed ones last
    adm.status.setCurrentIndex(adm.status.findData("closed"))
    assert adm.table.rowCount() == 1
    adm.status.setCurrentIndex(0)
    kinds = {adm.by_kind.item(i, 0).text(): adm.by_kind.item(i, 1).text() for i in range(adm.by_kind.rowCount())}
    assert kinds[FLOATER] == "2" and kinds[STAIN] == "1"
    adm.month_kind.setCurrentIndex(adm.month_kind.findData(_kid(db, STAIN)))
    assert sum(int(adm.by_month.item(i, 1).text()) for i in range(adm.by_month.rowCount())) == 1
    # the record: the technician writes the cause, the Administrator closes
    row = next(i for i, r in enumerate(adm.recs) if r["id"] == a)
    det = UI.DetailDialog(db, u["his"], N.get(db.conn, a))
    assert not det.b_save.isHidden()
    assert det.b_close.isHidden() and det.b_reopen.isHidden()
    det.cause.setPlainText("loše čišćenje vodenog kupatila")
    det.corrective.setPlainText("čišćenje posle svakog bloka")
    det.save_and_close()
    assert N.get(db.conn, a)["cause"] == "loše čišćenje vodenog kupatila"
    det = UI.DetailDialog(db, u["admin"], N.get(db.conn, a))
    assert not det.b_close.isHidden()
    det.block.setText("A3")
    det.close_record()
    r = N.get(db.conn, a)
    assert r["status"] == "closed" and r["block"] == "A3"
    closed = UI.DetailDialog(db, u["his"], N.get(db.conn, a))
    assert closed.cause.isReadOnly() and closed.b_save.isHidden()
    reo = UI.DetailDialog(db, u["admin"], N.get(db.conn, a))
    assert not reo.b_reopen.isHidden()
    reo.reopen_record()
    assert N.get(db.conn, a)["status"] == "open"
    adm.refresh()
    assert row >= 0
    path = tmp_path / "lista.xlsx"
    assert adm.export(str(path)) == str(path) and path.exists()
    monkeypatch.setattr(UI.QFileDialog, "getSaveFileName", lambda *x, **k: ("", ""))
    assert adm.export() is None
    # the list of kinds
    kd = UI.KindsDialog(db, u["admin"])
    monkeypatch.setattr(UI.QInputDialog, "getText", lambda *x, **k: ("Pogrešna kaseta", True))
    kd.add()
    new = _kid(db, "Pogrešna kaseta")
    assert kd.selected()["id"] == new
    kd.toggle_reason()
    assert N.kind(db.conn, new)["reason_required"] == 1
    kd.move(-1)
    assert [k["id"] for k in N.kinds(db.conn)][-2] == new
    kd.toggle_active()
    assert N.kind(db.conn, new)["active"] == 0 and kd.buttons["active"].text() == "Vrati u upotrebu"
    kd.close()
    adm.close()


def test_grossing_window_and_external_reception(lab, qapp, said, entries, protocols, tmp_path):
    from PySide6.QtCore import QSettings
    from sinoptik.ui.external import ExternalWindow
    from sinoptik.ui.main_window import MainWindow
    db, u = lab
    seen, plan = entries
    built = []
    try:
        w = MainWindow(protocols, db, u["admin"])
        w.settings = QSettings(str(tmp_path / "a.ini"), QSettings.IniFormat)
        built.append(w)
        assert w.a_nc_list in w.lab_menu.actions() and w.a_nc_list.isVisible()
        p = MainWindow(protocols, db, u["pat"])
        p.settings = QSettings(str(tmp_path / "p.ini"), QSettings.IniFormat)
        built.append(p)
        assert not p.a_nc_list.isVisible() and not p.a_nc_gross.isVisible()       # a pathologist: none of it
        t = MainWindow(protocols, db, u["his"])
        t.settings = QSettings(str(tmp_path / "t.ini"), QSettings.IniFormat)
        built.append(t)
        assert t.grossing and t.a_nc_gross.isVisible()
        t.f_case.setText("321/26")
        plan.append(("Neadekvatna fiksacija", None))
        t.a_nc_gross.trigger()
        assert seen[-1].place.currentData() == "gross" and seen[-1].number.text() == "321/26"
        r = N.query(db.conn, u["admin"])[0]
        assert r["source"] == "gross" and r["case_number"] == "321/26"
        ex = ExternalWindow(db, u["his"], standalone=False)
        ex.number.setText("400/26")
        ex.a_nc.trigger()                                                       # cancelled: nothing saved
        assert seen[-1].place.currentData() == "external" and seen[-1].number.text() == "400/26"
        assert len(N.query(db.conn, u["admin"])) == 1
        ex.close()
    finally:
        for x in built:
            S.close_window(x)
