"""RFZO 4a-1: the code sheet for BIRPIS (sinoptik/rfzo.py, ui/rfzo.py).

Covers: the code list from the data file (363 rows of oblast X, 361 codes, no prices), the starting workplaces and
ticks, the default codes of each event (IHC per antibody line with the therapy antibodies, Prekalupljivanje per
block, levels, ex tempore, external material), the Administrator's mapping and ticks (a code moved to another
workplace, a code nobody ticks left out), the sheet for a period, „uneto u BIRPIS” and the correction list, the
Excel export, the permissions and the two windows."""
import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import external as X  # noqa: E402
from sinoptik import rfzo as R  # noqa: E402
from sinoptik.auth import AuthError, ui_visible  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

PREKALUP = ("histo", "Prekalupljivanje")


@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("rfzo") / "base.db", protocols)


@pytest.fixture
def lab(base, protocols, tmp_path):
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    try:
        db.conn.close()
    except Exception:  # noqa: BLE001
        pass


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _done(db, user, order_id):
    db.lab.take(order_id, user)
    db.lab.finish(order_id, user)


def _ihc(db, u, names, case=None):
    ids = S.add_antibodies(db, u["imu"])
    oid = S.order(db, u["pat"], S.IHC, case=case, block="A1", antibodies=[ids[n] for n in names])
    _done(db, u["imu"], oid)
    return oid


def db_day():
    from datetime import date
    return date.today().isoformat()


def _codes(rows, number):
    r = next(r for r in rows if r["case_number"] == number)
    return {c["code"]: c["count"] for c in r["codes"]}


# ---------------------------------------------------------------- data and start
def test_code_list_and_start(lab):
    db, _u = lab
    data = json.loads(R.DATA_FILE.read_text(encoding="utf-8"))
    assert sum(len(g["sifre"]) for g in data["grupe"]) == 361 and len(data["grupe"]) == 19
    assert all(len(row) == 2 for g in data["grupe"] for row in g["sifre"])        # code and name, no price
    names = R.code_names(db.conn)
    assert len(names) == 361
    assert names["L026534"] == "Bojenje jednog serijskog preparata HE metodom"
    assert [w["name"] for w in R.workplaces(db.conn)] == [n for _k, n in R.WORKPLACES]
    assert {"L029587", "L025179"} <= R.ticks(db.conn, "imunolab")
    assert len(R.ticks(db.conn, "citologija")) == 18
    R.create(db.conn)                                   # again: nothing doubles, the ticks are not reset
    assert len(R.code_names(db.conn)) == 361
    R.set_ticks(db.conn, None, "ex_tempore", [])
    R.create(db.conn)
    assert R.ticks(db.conn, "ex_tempore") == set()


def test_blocks_in():
    assert R.blocks_in("A1, A2; B3") == 3
    assert R.blocks_in("") == 1 and R.blocks_in(None) == 1 and R.blocks_in("A1") == 1


# ---------------------------------------------------------------- default codes
def test_ihc_lines_and_therapy_antibodies(lab):
    db, u = lab
    _ihc(db, u, ("ER", "HER2", "CD3", "CK7"))
    open_ihc = S.order(db, u["pat"], S.IHC, block="A2", antibodies=[S.antibodies(db)["CD20"]])   # not done
    rows = R.sheet(db.conn, "imunolab", db_day(), db_day())
    assert _codes(rows, "77/26") == {"L025179": 2, "L029587": 2}
    assert rows[0]["patient_id"] == "0099"
    assert R.sheet(db.conn, "histolab", db_day(), db_day()) == []
    assert db.lab.get(open_ihc)["status"] == "ordered"


def test_histolab_services(lab, protocols):
    db, u = lab
    case = S.new_case(db, u["pat"], number="500/26", patient="P500")
    _done(db, u["his"], S.order(db, u["pat"], PREKALUP, case=case, block="A1, A2, B1"))
    _done(db, u["his"], S.order(db, u["pat"], S.LEVELS, case=case, block="A1", levels=3))
    _done(db, u["his"], S.order(db, u["pat"], ("histo", S.BLOCK_VIEW), case=case, block="A1"))
    rows = R.sheet(db.conn, "histolab", db_day(), db_day())
    assert _codes(rows, "500/26") == {"L025620": 3}       # 4b: level slides count through their printed labels


def test_ex_tempore_and_external(lab):
    db, u = lab
    case = S.new_case(db, u["pat"], number="600/26", patient="P600")
    db.set_et_stage(case["case_id"], "finding", u["pat"])
    assert _codes(R.sheet(db.conn, "ex_tempore", db_day(), db_day()), "600/26") == {"L026542": 1}
    X.hand_over(db.conn, u["his"], number="610/26", kind="revizija", sender="Opšta bolnica Proba",
                slide_marks="H-1", block_marks="H-1", slides=2, blocks=1)
    X.hand_over(db.conn, u["his"], number="611/26", kind="konsultacija", sender="Opšta bolnica Proba",
                slide_marks="H-2", block_marks="", slides=2, blocks=0)
    X.hand_over(db.conn, u["his"], number="612/26", kind="drugo_misljenje", sender="Opšta bolnica Proba",
                slide_marks="", block_marks="H-3", slides=0, blocks=2)
    X.hand_over(db.conn, u["his"], number="613/26", kind="ihc", sender="Opšta bolnica Proba",
                slide_marks="", block_marks="H-4", slides=0, blocks=1)
    rows = R.sheet(db.conn, "spoljasnji", db_day(), db_day())
    assert {r["case_number"]: _codes(rows, r["case_number"]) for r in rows} == {
        "610/26": {"L010888": 1}, "611/26": {"L026559": 1}, "612/26": {"L026567": 1}}
    # the Histolab card of a receipt carries no code of its own, even when it is finished
    for o in db.lab.board("histo")["ordered"]:
        _done(db, u["his"], o["id"])
    assert R.sheet(db.conn, "histolab", db_day(), db_day()) == []


# ---------------------------------------------------------------- the Administrator's mapping and ticks
def test_mapping_ticks_and_moving_a_code(lab):
    db, u = lab
    _ihc(db, u, ("CD3",))
    with pytest.raises(AuthError):
        R.set_code(db.conn, u["imu"], "ab:cd3", "L029595")
    with pytest.raises(R.RfzoError):
        R.set_code(db.conn, u["admin"], "ab:cd3", "L999999")
    R.set_code(db.conn, u["admin"], "ab:cd3", "l029595")
    assert _codes(R.sheet(db.conn, "imunolab", db_day(), db_day()), "77/26") == {"L029595": 1}
    rows = {r["key"]: r for r in R.event_rows(db.conn)}
    assert rows["ab:cd3"]["code"] == "L029595" and rows["ab:er"]["code"] == "L025179"
    assert rows["ab:cd20"]["code"] == "L029587" and rows["et"]["code"] == "L026542"
    assert rows["svc:histo:prekalupljivanje"]["unit"] == "block"
    assert "svc:imuno:imunohistohemija" not in rows            # its antibody lines carry the codes
    # the code moved: Imunolab no longer ticks it, Histolab does – the line goes to Histolab
    R.set_ticks(db.conn, u["admin"], "imunolab", R.ticks(db.conn, "imunolab") - {"L029595"})
    assert R.sheet(db.conn, "imunolab", db_day(), db_day()) == []
    assert R.sheet(db.conn, "histolab", db_day(), db_day()) == []          # ticked nowhere: left out
    R.set_ticks(db.conn, u["admin"], "histolab", R.ticks(db.conn, "histolab") | {"L029595"})
    assert _codes(R.sheet(db.conn, "histolab", db_day(), db_day()), "77/26") == {"L029595": 1}
    with pytest.raises(AuthError):
        R.set_ticks(db.conn, u["his"], "histolab", [])
    # a code of no event: „bez šifre”
    R.set_code(db.conn, u["admin"], "ab:cd3", "")
    assert R.sheet(db.conn, "histolab", db_day(), db_day()) == []


def test_new_workplace(lab):
    db, u = lab
    key = R.add_workplace(db.conn, u["admin"], "  Molekularna   patologija ")
    assert R.workplaces(db.conn)[-1] == dict(key=key, name="Molekularna patologija", active=True)
    with pytest.raises(R.RfzoError):
        R.add_workplace(db.conn, u["admin"], "molekularna patologija")
    with pytest.raises(AuthError):
        R.add_workplace(db.conn, u["his"], "Drugo")


# ---------------------------------------------------------------- uneto u BIRPIS and corrections
def test_entered_and_corrections(lab):
    db, u = lab
    _ihc(db, u, ("ER", "CD3"))
    day = db_day()
    with pytest.raises(AuthError):
        R.mark_entered(db.conn, u["pat"], "imunolab", ["77/26"])
    assert R.mark_entered(db.conn, u["imu"], "imunolab", ["77/26"]) == 1
    row = R.sheet(db.conn, "imunolab", day, day)[0]
    assert row["entered"]["by_name"] == u["imu"].display and not row["changed"]
    assert R.corrections(db.conn, "imunolab") == []
    _ihc(db, u, ("CD3", "CK7"))                       # a second IHC order on the same case after the entry
    row = R.sheet(db.conn, "imunolab", day, day)[0]
    assert row["changed"]
    fix = R.corrections(db.conn, "imunolab")
    assert [(f["code"], f["was"], f["now"]) for f in fix] == [("L029587", 1, 3)]
    assert "ima ispravku" in R.flat(R.sheet(db.conn, "imunolab", day, day))[0][6]
    R.mark_entered(db.conn, u["imu"], "imunolab", ["77/26"])
    assert R.corrections(db.conn, "imunolab") == []


def test_period_and_export(lab, tmp_path):
    db, u = lab
    oid = _ihc(db, u, ("CD3",))
    db.conn.execute("UPDATE lab_orders SET done_at='2026-11-02T10:00:00' WHERE id=?", (oid,))
    db.conn.commit()
    _ihc(db, u, ("CK7",), case=S.new_case(db, u["pat"], number="700/26", patient="P700"))
    assert [r["case_number"] for r in R.sheet(db.conn, "imunolab", "2026-11-01", "2026-11-30")] == ["77/26"]
    rows = R.sheet(db.conn, "imunolab", "2026-11-01", db_day())
    assert [r["case_number"] for r in rows] == ["77/26", "700/26"]
    path = tmp_path / R.export_name("Imunolab", "2026-11-01", db_day())
    R.export_xlsx(db.conn, path, "imunolab", "2026-11-01", db_day())
    from openpyxl import load_workbook
    ws = load_workbook(path).active
    assert ws.cell(2, 1).value.startswith("Kalupi i pločice")             # 4b: from which day the counts are full
    assert [c.value for c in ws[3]] == list(R.HEADER)
    assert [ws.cell(r, 2).value for r in (4, 5)] == ["77/26", "700/26"]
    assert ws.cell(4, 4).value == "L029587" and ws.cell(4, 6).value == 1
    html = R.sheet_html(db.conn, "imunolab", "2026-11-01", db_day())
    assert "700/26" in html and "L029587" in html


# ---------------------------------------------------------------- who sees it, the windows
def test_permissions(lab):
    _db, u = lab
    assert ui_visible(u["imu"], "rfzo_sheet") and ui_visible(u["admin"], "rfzo_sheet")
    assert not ui_visible(u["pat"], "rfzo_sheet") and not ui_visible(u["rez"], "rfzo_sheet")
    assert ui_visible(u["admin"], "rfzo_admin") and not ui_visible(u["imu"], "rfzo_admin")


def test_sheet_window(lab, qapp, tmp_path):
    from sinoptik.ui import rfzo as RU
    db, u = lab
    _ihc(db, u, ("ER", "CD3"))
    d = RU.SheetDialog(db, u["imu"])
    assert d.wp.currentData() == "imunolab"
    assert d.table.rowCount() == 2 and d.table.item(0, 1).text() == "77/26"
    assert d.b_mark.isEnabled() and d.fixes.isHidden()
    assert d.mark_all(ask=False)
    assert not d.b_mark.isEnabled()
    _ihc(db, u, ("CK7",))
    d.reload()
    assert d.fixes.rowCount() == 1 and not d.fixes.isHidden()
    d.fixes.selectRow(0)
    assert d.mark_fix() and d.fixes.rowCount() == 0
    path = d.export(str(tmp_path / "s.xlsx"))
    assert path and os.path.getsize(path) > 0
    printer = S.pdf_printer(tmp_path / "s.pdf")
    assert d.print_sheet(printer) and (tmp_path / "s.pdf").stat().st_size > 0
    d.close()
    assert RU.SheetDialog(db, u["his"]).wp.currentData() == "histolab"


def test_admin_window(lab, qapp):
    from sinoptik.ui import rfzo as RU
    db, u = lab
    S.add_antibodies(db, u["imu"])
    d = RU.AdminDialog(db, u["admin"])
    assert d.wp_list.count() == len(R.WORKPLACES)
    d.wp_list.setCurrentRow([w["key"] for w in d.wps].index("ex_tempore"))
    assert d.checked() == ["L026542"]
    d.filter.setText("L026534")
    shown = [d.code_list.item(i) for i in range(d.code_list.count()) if not d.code_list.item(i).isHidden()]
    assert len(shown) == 1
    from PySide6.QtCore import Qt
    shown[0].setCheckState(Qt.Checked)
    assert d.save_ticks() and R.ticks(db.conn, "ex_tempore") == {"L026542", "L026534"}
    i = [r["key"] for r in d.event_rows].index("ab:cd3")
    d.events.selectRow(i)
    assert d.edit_event(("L029603", "order"))
    assert d.events.item(i, 1).text() == "L029603"
    dlg = RU.CodeDialog(db.conn, d.event_rows[i], d)
    assert dlg.values() == ("L029603", "order") and not dlg.unit.isEnabled()
    key = d.add_workplace("Molekularna patologija")
    assert key and d.wp_list.currentItem().text() == "Molekularna patologija"
    d.close()
