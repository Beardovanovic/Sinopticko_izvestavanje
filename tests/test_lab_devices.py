"""v0.47 (schema 10): „Aparati” – the laboratory's stainers and other devices – and the stainer an IHC order in
„U radu” is done on.

Covers: the upgrade from schema 9; adding, editing, deactivating and deleting devices (unique names among the
active ones, a used device is never deleted); permissions; the stainer of a whole order and an override per
antibody line; frozen at „Završeno i predato”, cleared by „Vrati u naručene”, never needed to finish; the lab log;
the register (Evidencija) and its antibody sheet; not on the printed order; the board's card, its „Stainer…” dialog
and the „Aparati…” dialog."""
import os
from datetime import date, datetime, time, timedelta

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import lab as L  # noqa: E402
from sinoptik.auth import ui_visible  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402


@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("lab") / "base.db", protocols)


@pytest.fixture
def clock(monkeypatch):
    state = {"t": datetime.combine(date.today(), time(8, 0))}

    def now():
        state["t"] += timedelta(minutes=1)
        return state["t"].isoformat(timespec="seconds")
    monkeypatch.setattr(L, "_now", now)
    return state


@pytest.fixture
def lab(base, protocols, tmp_path, clock):
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    try:
        db.conn.close()
    except Exception:  # noqa: BLE001
        pass


@pytest.fixture
def ihc(lab):
    """An IHC order of three antibodies in „U radu” (Mara, Imunolab) and two stainers."""
    db, u = lab
    abs_ = S.add_antibodies(db, u["imu"])
    case = S.new_case(db, u["pat"], "1234/26", "0012345")
    oid = S.order(db, u["pat"], S.IHC, case, block="A1", antibodies=[abs_["ER"], abs_["PR"], abs_["Ki-67"]])
    db.lab.take(oid, u["imu"])
    bond = db.lab.add_device("Bond III", "stainer", "SN 1234", user=u["imu"])
    bench = db.lab.add_device("Benchmark Ultra", user=u["imu"])
    return db, u, oid, bond, bench


def stainers_of(order) -> dict:
    return {a["name"]: a["stainer_name"] for a in order["antibodies"]}


# ---------------------------------------------------------------- schema 10
def test_new_database_is_schema_10(lab):
    db, _u = lab
    assert SCHEMA_VERSION >= 10 and db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert "lab_devices" in {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table, column, _kind in L.V10_COLUMNS:
        assert column in {r[1] for r in db.conn.execute(f"PRAGMA table_info({table})")}


def test_database_of_schema_9_is_upgraded_and_keeps_its_orders(lab, protocols, tmp_path):
    db, u = lab
    abs_ = S.add_antibodies(db, u["imu"])
    case = S.new_case(db, u["pat"], "1234/26", "0012345")
    oid = S.order(db, u["pat"], S.IHC, case, block="A1", antibodies=[abs_["ER"]])
    db.lab.take(oid, u["imu"])
    db.conn.execute("DROP TABLE lab_devices")
    for table, column, _kind in L.V10_COLUMNS:
        db.conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    db.conn.execute("PRAGMA user_version = 9")
    db.conn.commit()
    path = db.path
    db.conn.close()
    db = CaseDB(path, protocols)
    try:
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert list(tmp_path.glob(f"lab_pre-v{SCHEMA_VERSION}_*.db"))   # a copy stands beside it
        o = db.lab.get(oid)
        assert o["status"] == "working" and o["stainer_id"] is None and o["stainer_name"] == ""
        assert [a["name"] for a in o["antibodies"]] == ["ER"] and L.stainer_text(o) == ""
        assert db.lab.devices() == []
        imu = db.users.get("imu")
        d = db.lab.add_device("Bond III", user=imu)
        db.lab.set_stainer(oid, imu, d)
        assert db.lab.get(oid)["stainer_name"] == "Bond III"
        db.lab.create_tables(seed=True)                     # again: nothing changes
        assert db.lab.get(oid)["stainer_name"] == "Bond III"
    finally:
        db.conn.close()


# ---------------------------------------------------------------- the list of devices
def test_add_edit_and_unique_names(lab):
    db, u = lab
    a = db.lab.add_device("  Bond   III ", "stainer", "SN 1", "u sobi 2", user=u["imu"])
    b = db.lab.add_device("Mikrotom 1", "other", user=u["his"])          # a Histolab technician lists his own
    assert [(d["name"], d["kind"], d["model"], d["note"], d["active"]) for d in db.lab.devices()] == [
        ("Bond III", "stainer", "SN 1", "u sobi 2", 1), ("Mikrotom 1", "other", None, None, 1)]
    assert [d["id"] for d in db.lab.devices("stainer")] == [a]
    with pytest.raises(L.LabError, match="već na spisku"):
        db.lab.add_device("bond iii", user=u["imu"])
    with pytest.raises(L.LabError, match="naziv"):
        db.lab.add_device("   ", user=u["imu"])
    with pytest.raises(L.LabError, match="vrstu"):
        db.lab.add_device("X", "centrifuga", user=u["imu"])
    with pytest.raises(L.LabError, match="već na spisku"):
        db.lab.edit_device(b, "BOND III", "other", user=u["his"])
    db.lab.edit_device(b, "Mikrotom Leica", "other", "RM2235", "", user=u["admin"])
    assert db.lab.device(b)["name"] == "Mikrotom Leica" and db.lab.device(b)["model"] == "RM2235"
    # the same name is fine once the other device is off the list
    db.lab.set_device_active(a, False, u["imu"])
    c = db.lab.add_device("Bond III", user=u["imu"])
    with pytest.raises(L.LabError, match="Preimenujte"):
        db.lab.set_device_active(a, True, u["imu"])
    assert db.lab.devices("stainer") == [dict(db.lab.device(c), used=False)]
    log = [r["action"] for r in db.conn.execute("SELECT action FROM lab_log WHERE order_id IS NULL ORDER BY id")]
    assert log[-5:] == ["aparat dodat", "aparat dodat", "aparat izmenjen", "aparat uklonjen sa spiska",
                        "aparat dodat"]


def test_only_technicians_and_the_administrator_manage_devices(lab):
    db, u = lab
    d = db.lab.add_device("Bond III", user=u["admin"])
    for who in ("pat", "rez"):
        with pytest.raises(L.LabError, match="nivo naloga"):
            db.lab.add_device("X", user=u[who])
        with pytest.raises(L.LabError, match="nivo naloga"):
            db.lab.edit_device(d, "Y", user=u[who])
        with pytest.raises(L.LabError, match="nivo naloga"):
            db.lab.remove_device(d, u[who])
        assert not ui_visible(u[who], "lab_devices") and not ui_visible(u[who], "lab_stainer")
    for who in ("imu", "his", "oba", "admin"):
        assert ui_visible(u[who], "lab_devices") and ui_visible(u[who], "lab_stainer")


def test_a_used_device_is_deactivated_never_deleted(ihc):
    db, u, oid, bond, bench = ihc
    spare = db.lab.add_device("Rezervni", user=u["imu"])
    assert db.lab.remove_device(spare, u["imu"]) == "deleted" and db.lab.device(spare) is None
    db.lab.set_stainer(oid, u["imu"], bond, {3: bench})
    assert db.lab.remove_device(bond, u["imu"]) == "deactivated"
    assert db.lab.remove_device(bench, u["imu"]) == "deactivated"
    assert db.lab.device(bond)["active"] == 0 and db.lab.devices("stainer") == []
    assert db.lab.get(oid)["stainer_name"] == "Bond III"                     # the order still reads
    with pytest.raises(L.LabError, match="ostaje stainer"):
        db.lab.edit_device(bond, "Bond III", "other", user=u["imu"])
    db.lab.set_device_active(bond, True, u["imu"])
    assert [d["name"] for d in db.lab.devices("stainer")] == ["Bond III"]


# ---------------------------------------------------------------- the stainer of an order
def test_one_stainer_for_the_order_and_another_for_one_antibody(ihc):
    db, u, oid, bond, bench = ihc
    db.lab.set_stainer(oid, u["imu"], bond)
    o = db.lab.get(oid)
    assert o["stainer_name"] == "Bond III" and L.stainer_text(o) == "Bond III"
    assert stainers_of(o) == {"ER": "", "PR": "", "Ki-67": ""}
    assert [L.antibody_stainer(o, a) for a in o["antibodies"]] == ["Bond III"] * 3
    db.lab.set_stainer(oid, u["imu"], bond, {2: bench, 3: bench})
    o = db.lab.get(oid)
    assert L.stainer_text(o) == "Bond III; PR, Ki-67: Benchmark Ultra"
    assert [L.antibody_stainer(o, a) for a in o["antibodies"]] == ["Bond III", "Benchmark Ultra", "Benchmark Ultra"]
    # a line set to the order's own stainer is no override; lines not given keep theirs
    db.lab.set_stainer(oid, u["imu"], bench, {1: bench})
    o = db.lab.get(oid)
    assert [a["stainer_id"] for a in o["antibodies"]] == [None, None, None]
    assert L.stainer_text(o) == "Benchmark Ultra"
    # only lines, no stainer for the order
    db.lab.set_stainer(oid, u["imu"], None, {1: bond})
    o = db.lab.get(oid)
    assert L.stainer_text(o) == "ER: Bond III" and o["stainer_id"] is None
    db.lab.set_stainer(oid, u["imu"], None, {1: None})
    assert L.stainer_text(db.lab.get(oid)) == ""
    details = [r["detail"] for r in db.conn.execute("SELECT detail FROM lab_log WHERE order_id=? AND action=?"
                                                    " ORDER BY id", (oid, L.STAINER_ACTION))]
    assert details == ["Bond III", "Bond III; PR, Ki-67: Benchmark Ultra", "Benchmark Ultra", "ER: Bond III",
                       "uklonjen"]


def test_who_and_when_the_stainer_can_be_written(ihc):
    db, u, oid, bond, bench = ihc
    for who in ("pat", "rez"):
        with pytest.raises(L.LabError, match="nivo naloga"):
            db.lab.set_stainer(oid, u[who], bond)
    with pytest.raises(L.LabError, match="drugoj laboratoriji"):
        db.lab.set_stainer(oid, u["his"], bond)
    db.lab.set_stainer(oid, u["oba"], bond)                         # a technician of both laboratories may
    db.lab.set_stainer(oid, u["admin"], bench)
    mikro = db.lab.add_device("Mikrotom", "other", user=u["imu"])
    with pytest.raises(L.LabError, match="više nije na spisku"):
        db.lab.set_stainer(oid, u["imu"], mikro)                    # not a stainer
    with pytest.raises(L.LabError, match="više nije na spisku"):
        db.lab.set_stainer(oid, u["imu"], 999)
    with pytest.raises(L.LabError, match="promenjena"):
        db.lab.set_stainer(oid, u["imu"], bond, {9: bond})          # no such antibody line
    # a stainer taken off the list: may stay where it is written, cannot be picked anew
    db.lab.set_stainer(oid, u["imu"], bench)
    db.lab.remove_device(bench, u["imu"])
    db.lab.set_stainer(oid, u["imu"], bench, {1: bond})
    with pytest.raises(L.LabError, match="uklonjen sa spiska"):
        db.lab.set_stainer(oid, u["imu"], bond, {2: bench})
    # a card that was given back and taken by a colleague is not changed from the old card
    seen = db.lab.get(oid)
    db.lab.give_back(oid, u["imu"])
    db.lab.take(oid, u["oba"])
    with pytest.raises(L.LabConflict):
        db.lab.set_stainer(oid, u["imu"], bond, seen=seen)


def test_only_ihc_orders_in_work(lab):
    db, u = lab
    bond = db.lab.add_device("Bond III", user=u["imu"])
    abs_ = S.add_antibodies(db, u["imu"])
    case = S.new_case(db, u["pat"])
    waiting = S.order(db, u["pat"], S.IHC, case, block="A1", antibodies=[abs_["ER"]])
    with pytest.raises(L.LabConflict):
        db.lab.set_stainer(waiting, u["imu"], bond)                    # still in „Naručene”
    view = S.order(db, u["pat"], ("imuno", S.BLOCK_VIEW), case, block="A1")
    db.lab.take(view, u["imu"])
    with pytest.raises(L.LabError, match="samo za imunohistohemiju"):
        db.lab.set_stainer(view, u["imu"], bond)


def test_finish_freezes_the_stainer_and_does_not_need_it(ihc):
    db, u, oid, bond, bench = ihc
    db.lab.set_stainer(oid, u["imu"], bond, {3: bench})
    db.lab.finish(oid, u["imu"])
    db.lab.edit_device(bond, "Bond III (stari)", user=u["imu"])
    o = db.lab.get(oid)
    assert o["stainer"] == "Bond III" and L.stainer_text(o) == "Bond III; Ki-67: Benchmark Ultra"
    with pytest.raises(L.LabConflict):
        db.lab.set_stainer(oid, u["imu"], bench)
    assert L.stainer_text(db.lab.get(oid)) == "Bond III; Ki-67: Benchmark Ultra"
    # another order is finished without any stainer
    abs_ = S.antibodies(db)
    other = S.order(db, u["pat"], S.IHC, None, block="B1", antibodies=[abs_["CD3"]])
    db.lab.take(other, u["imu"])
    db.lab.finish(other, u["imu"])
    assert db.lab.get(other)["status"] == "done" and L.stainer_text(db.lab.get(other)) == ""


def test_give_back_clears_the_stainer(ihc):
    db, u, oid, bond, bench = ihc
    db.lab.set_stainer(oid, u["imu"], bond, {1: bench})
    db.lab.give_back(oid, u["imu"])
    o = db.lab.get(oid)
    assert o["stainer_id"] is None and all(a["stainer_id"] is None for a in o["antibodies"])


# ---------------------------------------------------------------- where it shows, and where not
def test_register_and_its_antibody_sheet(ihc):
    db, u, oid, bond, bench = ihc
    db.lab.set_stainer(oid, u["imu"], bond, {2: bench})
    header, rows = db.lab.registry()
    assert header.index("Stainer") == header.index("Predviđeno") + 1
    assert rows[0][header.index("Stainer")] == "Bond III; PR: Benchmark Ultra"
    view = S.order(db, u["pat"], ("histo", S.BLOCK_VIEW), None, block="A1")
    header, rows = db.lab.registry()
    assert [r[header.index("Stainer")] for r in rows] == ["Bond III; PR: Benchmark Ultra", ""]
    assert view
    h2, rows2 = db.lab.registry_antibodies()
    assert [(r[h2.index("Antitelo")], r[h2.index("Stainer")]) for r in rows2] == [
        ("ER", "Bond III"), ("PR", "Benchmark Ultra"), ("Ki-67", "Bond III")]
    db.lab.finish(oid, u["imu"])
    db.lab.edit_device(bench, "Benchmark (novi naziv)", user=u["imu"])
    h2, rows2 = db.lab.registry_antibodies()
    assert [r[h2.index("Stainer")] for r in rows2] == ["Bond III", "Benchmark Ultra", "Bond III"]


def test_not_on_the_printed_order(ihc):
    db, u, oid, bond, _bench = ihc
    db.lab.set_stainer(oid, u["imu"], bond)
    html = L.order_html(db.lab.get(oid))
    assert "Bond III" not in html and "Stainer" not in html


# ---------------------------------------------------------------- the board
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def board(qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    import sinoptik.ui.lab_window as LW
    said = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: said.append(a[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: said.append(a[2]) or QMessageBox.Ok)
    made = []

    def make(db, user):
        w = LW.LabWindow(db, user, standalone=False)
        made.append(w)
        return w
    make.said = said
    yield make
    for w in made:
        w.close()


def _card(w, oid):
    return next((key, c) for key, col in w.columns.items() for c in col.cards if c.order["id"] == oid)


def _texts(card):
    import re
    from PySide6.QtWidgets import QLabel
    return [re.sub(r"<[^>]+>", "", lb.text()) for lb in card.findChildren(QLabel)]


def test_card_shows_the_stainer_and_its_button(ihc, board):
    db, u, oid, bond, bench = ihc
    view = S.order(db, u["pat"], ("imuno", S.BLOCK_VIEW), None, block="A1")
    db.lab.take(view, u["imu"])
    w = board(db, u["imu"])
    assert w.a_devices.isVisible()
    _key, card = _card(w, oid)
    assert "stainer" in card.buttons and card.buttons["stainer"].text() == "Stainer…"
    assert "Stainer nije upisan" in _texts(card)
    assert "stainer" not in _card(w, view)[1].buttons
    assert not any(t.startswith("Stainer") for t in _texts(_card(w, view)[1]))
    db.lab.set_stainer(oid, u["imu"], bond, {1: bench})
    w.reload(force=True)
    assert "Stainer: Bond III; ER: Benchmark Ultra" in _texts(_card(w, oid)[1])
    db.lab.finish(oid, u["imu"])
    w.reload(force=True)
    key, card = _card(w, oid)
    assert key == "done" and "Stainer: Bond III; ER: Benchmark Ultra" in _texts(card)


def test_stainer_dialog_saves_the_order_and_a_line(ihc, board, monkeypatch):
    import sinoptik.ui.lab_window as LW
    db, u, oid, bond, bench = ihc
    w = board(db, u["imu"])
    shown = {}

    def run(dlg):
        shown["main"] = [dlg.main.itemText(i) for i in range(dlg.main.count())]
        shown["lines"] = sorted(dlg.lines)
        dlg.main.setCurrentIndex(dlg.main.findData(bond))
        dlg.lines[2].setCurrentIndex(dlg.lines[2].findData(bench))
        return 1
    monkeypatch.setattr(LW.StainerDialog, "exec", run)
    w.edit_stainer(oid, db.lab.get(oid))
    assert shown == {"main": ["— nije upisan —", "Benchmark Ultra", "Bond III (SN 1234)"], "lines": [1, 2, 3]}
    assert L.stainer_text(db.lab.get(oid)) == "Bond III; PR: Benchmark Ultra"


def test_no_stainer_on_the_list_says_where_to_add_one(lab, board):
    db, u = lab
    abs_ = S.add_antibodies(db, u["imu"])
    oid = S.order(db, u["pat"], S.IHC, None, block="A1", antibodies=[abs_["ER"]])
    db.lab.take(oid, u["imu"])
    w = board(db, u["imu"])
    w.edit_stainer(oid, db.lab.get(oid))
    assert board.said and "Aparati" in board.said[-1]


def test_devices_dialog_adds_and_removes(lab, qapp, monkeypatch):
    import sinoptik.ui.lab_window as LW
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.Ok)
    db, u = lab
    answers = iter([1, 0])

    def fill(dlg):
        dlg.name.setText("Bond III")
        dlg.model.setText("SN 7")
        return next(answers)
    monkeypatch.setattr(LW.DeviceDialog, "exec", fill)
    d = LW.DevicesDialog(db, u["imu"])
    d.add()
    assert [(x["name"], x["kind"], x["model"]) for x in db.lab.devices()] == [("Bond III", "stainer", "SN 7")]
    assert d.table.rowCount() == 1 and d.table.item(0, 1).text() == "Stainer"
    d.table.selectRow(0)
    assert d.toggle_btn.text() == "Ukloni sa spiska"
    d.toggle()
    assert db.lab.devices(active_only=False) == []                     # never used: deleted
    d.close()


def test_toolbar_shows_aparati_to_every_technician(lab, board):
    db, u = lab
    for who in ("his", "imu", "admin"):
        assert board(db, u[who]).a_devices.isVisible()
