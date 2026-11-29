"""v0.38: the stock of reagents behind the list of antibodies.

Covers schema 8 and the upgrade of a database made by v0.34; the dates people, boxes and Excel write
(parse_date); what the laboratory set and what the doctors get (stored_stock, stock_state, cannot_order); the
warnings (alerts_of, alerts_text); the register's set_stock / set_antibody_details with the laboratory's log and
two technicians on one antibody; ordering an antibody that is out or expired; klon and lot kept with a finished
order and the second sheet of the register; the import of klon, proizvođač, lot and rok trajanja from a file
(guess_details, data_columns, rows_from, check_antibody_rows, import_antibodies, the preview); the windows
„Antitela” and „Podaci i lot”; the line „Reagensi: …” on the board of the Imunolab; and the marks in the
doctor's menu of antibodies."""
import os
import sqlite3
from datetime import date, datetime
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
import sinoptik.lab as L  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

NOW = "2026-11-26T10:15:00"
TODAY = "2026-11-26"
V8 = {"lab_antibodies": {"low", "clone", "maker", "lot", "expires"}, "lab_order_antibodies": {"clone", "lot"},
      "lab_orders": {"dest", "material", "request", "sent_on", "result_on", "result",       # send-outs
                     "corrected_name", "corrected_at", "result_before"}}                      # and their corrections
NO_DATA = {"low": 0, "clone": None, "maker": None, "lot": None, "expires": None,
           "whole_ul": None, "pct_third": None, "pct_two_thirds": None}     # + antibody usage
from sinoptik.ui import theme as _theme                               # v0.55: colours from the theme (light)
DARK_RED, GREY, AMBER = (_theme.TOKENS[_theme.LIGHT][k] for k in ("alarm", "inactive", "expired"))
# a list as a laboratory keeps it in Excel
FILE = [["Antitelo", "Klon", "Proizvođač", "Lot", "Rok trajanja"],
        ["ER", "SP1", "Roche", "0012", "30.09.2027."],
        ["Ki-67", "MIB-1", "Dako", "K-77", "2027-06"],
        ["CD3", "", "", "", ""],
        ["PR", "", "", "", ""]]
ALL_FOUR = {"clone": 1, "maker": 2, "lot": 3, "expires": 4}


# ---------------------------------------------------------------- fixtures and helpers
@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("lab") / "base.db", protocols)


@pytest.fixture
def clock(monkeypatch):
    """The register's clock stands at NOW; clock["now"] moves it."""
    state = {"now": NOW}
    monkeypatch.setattr(L, "_now", lambda: state["now"])
    return state


@pytest.fixture
def lab(base, protocols, tmp_path, clock):
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    db.conn.close()


@pytest.fixture
def stocked(lab):
    """(db, users, {name: id}) with the sixteen antibodies of lab_support on the list."""
    db, u = lab
    return db, u, S.add_antibodies(db, u["imu"])


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def boxes(qapp, monkeypatch):
    """Message and input boxes answer by themselves: said[kind] collects the texts, reply["question"] is the
    answer to a question. Nothing can block."""
    from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
    said = {"information": [], "warning": [], "question": [], "critical": []}
    reply = {"question": QMessageBox.Yes}
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: said["information"].append(a[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: said["warning"].append(a[2]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: said["critical"].append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: said["question"].append(a[2]) or reply["question"])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("", False))
    monkeypatch.setattr(QInputDialog, "getMultiLineText", lambda *a, **k: ("", False))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: ("", ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: ("", ""))
    return said, reply


@pytest.fixture
def dialogs(qapp, boxes):
    """antibodies(db, user) · details(db, user, antibody) · preview(db, tables) build the dialogs; all are
    closed at the end."""
    from sinoptik.ui.lab_window import AntibodiesDialog, AntibodyDetailsDialog, ImportAntibodiesDialog
    made = []

    class Make:
        @staticmethod
        def antibodies(db, user, **kw):
            made.append(AntibodiesDialog(db, user, **kw))
            return made[-1]

        @staticmethod
        def details(db, user, antibody):
            made.append(AntibodyDetailsDialog(db, user, antibody))
            return made[-1]

        @staticmethod
        def preview(db, tables, file_name="spisak.xlsx"):
            made.append(ImportAntibodiesDialog(db, file_name, tables))
            return made[-1]
    yield Make
    for d in made:
        d.close()
        d.deleteLater()
    qapp.processEvents()


@pytest.fixture
def boards(qapp, boxes, monkeypatch):
    """board(db, user, standalone=True) -> LabWindow. Its dialogs do not open: opened collects, for every
    „Antitela” window, whether it showed only the warnings. All boards are closed at the end."""
    from PySide6.QtWidgets import QApplication
    import sinoptik.ui.lab_window as LW
    made, opened = [], []
    monkeypatch.setattr(LW.AntibodiesDialog, "exec", lambda self: opened.append(self.only_alerts.isChecked()) or 0)
    for cls in (LW.EtaDialog, LW.ServicesDialog, LW.LoginDialog, LW.ChangePasswordDialog):
        monkeypatch.setattr(cls, "exec", lambda self: 0)

    def board(db, user, standalone=True):
        made.append(LW.LabWindow(db, user, standalone=standalone))
        return made[-1]
    board.opened = opened
    yield board
    for w in made:
        w.close()
        f = getattr(w, "_activity", None)
        if f is not None:
            QApplication.instance().removeEventFilter(f)


@pytest.fixture
def grids(qapp):
    from sinoptik.ui.lab_orders import AntibodyGrid
    made = []

    def make(items=None):
        made.append(AntibodyGrid())
        if items is not None:
            made[-1].set_antibodies(items)
        return made[-1]
    yield make
    for g in made:
        g.close()
        g.deleteLater()


@pytest.fixture
def strips(qapp, tmp_path, boxes, monkeypatch):
    """strip(db, user, case) -> a LabOrderPanel on a stand-in for the reporting window; nothing is printed and
    the question at sending answers „samo elektronski”."""
    import sinoptik.ui.lab_orders as LO
    monkeypatch.setattr(LO, "ask_send", lambda *a, **k: "electronic")
    monkeypatch.setattr(LO, "print_order", lambda *a, **k: None)
    made = []

    def notice(_parent, expired):                    # the notice about expired antibodies: make.notices, make.go
        if expired:
            make.notices.append([list(x) for x in expired])
        return make.go or not expired

    monkeypatch.setattr(LO, "ask_expired", notice)

    def make(db, user, case=None):
        w = S.fake_window(db, user, tmp_path, case)
        p = LO.LabOrderPanel(w)
        w.setCentralWidget(p)
        if case is not None:
            p.set_case(case["case_id"])
        made.append((w, p))
        return p
    make.notices, make.go = [], True
    yield make
    for w, p in made:
        p._timer.stop()
        w.close()
        w.deleteLater()


def ab(**fields) -> dict:
    """A row of the list of antibodies as Lab.antibodies() gives it."""
    return {"id": 1, "name": "Ki-67", "available": 1, "active": 1, **NO_DATA, **fields}


def columns(db, table) -> set:
    return {r[1] for r in db.conn.execute(f"PRAGMA table_info({table})")}


def catalog_log(db, since: int = 0) -> list[tuple]:
    """(action, detail) of the changes of the lists – the rows of the laboratory's log that belong to no order."""
    return [(r["action"], r["detail"]) for r in db.conn.execute(
        "SELECT action, detail FROM lab_log WHERE order_id IS NULL AND id > ? ORDER BY id", (since,))]


def data(db, antibody_id) -> tuple:
    a = db.lab.antibody(antibody_id)
    return a["clone"], a["maker"], a["lot"], a["expires"]


def stock(db, antibody_id) -> str:
    return L.stored_stock(db.lab.antibody(antibody_id))


def workbook(path: Path, *sheets) -> Path:
    from openpyxl import Workbook
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in sheets:
        ws = wb.create_sheet(title)
        for r in rows:
            ws.append(list(r))
    wb.save(path)
    return path


def table(d) -> list[tuple]:
    """The rows of a dialog's table as texts of its visible columns."""
    cols = [j for j in range(d.table.columnCount()) if not d.table.isColumnHidden(j)]
    return [tuple(d.table.item(i, j).text() for j in cols) for i in range(d.table.rowCount())]


def colours(d, name: str) -> list[str]:
    """The text colours of the cells of an antibody's row in „Antitela”."""
    i = next(i for i in range(d.table.rowCount()) if d.table.item(i, 0).text() == name)
    return [d.table.item(i, j).foreground().color().name() for j in range(d.table.columnCount())]


def select(d, *names):
    from PySide6.QtCore import QItemSelectionModel
    d.table.clearSelection()
    shown = [d.table.item(i, 0).text() for i in range(d.table.rowCount())]
    for n in names:
        d.table.selectionModel().select(d.table.model().index(shown.index(n), 0),
                                        QItemSelectionModel.Select | QItemSelectionModel.Rows)


def menu_item(grid, antibody_id):
    from PySide6.QtCore import Qt
    return next(grid.model.item(r) for r in range(grid.model.rowCount())
                if grid.model.item(r).data(Qt.UserRole) == antibody_id)


def can_pick(item) -> bool:
    from PySide6.QtCore import Qt
    return bool(item.flags() & Qt.ItemIsEnabled) and bool(item.flags() & Qt.ItemIsSelectable)


# ---------------------------------------------------------------- schema 8 and the upgrade from v0.34
def test_new_database_has_the_reagent_columns(lab):
    db, _u = lab
    assert SCHEMA_VERSION >= 8 and db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    for table_, cols in V8.items():
        assert cols <= columns(db, table_)
    assert {(t, c) for t, c, _kind in L.V8_COLUMNS} == {(t, c) for t, cols in V8.items() for c in cols}


def test_new_antibody_has_no_reagent_data_and_never_expires(lab):
    db, u = lab
    aid = db.lab.add_antibody("Ki-67", u["imu"])
    a = db.lab.antibody(aid)
    assert a == {"id": aid, "name": "Ki-67", "available": 1, "active": 1, **NO_DATA}
    assert L.stock_state(a) == "ok" and L.days_left(a) is None and L.cannot_order(a) is None
    assert db.lab.antibody(aid + 100) is None


def _as_v034(db):
    """Puts the open database back into the layout of v0.34 (schema 7): antibodies without reagent data, orders
    without the columns of a send-out, no analysis „Spoljna laboratorija” and no lists for it."""
    S.as_v034_orders(db)
    db.conn.executescript("""
        ALTER TABLE lab_antibodies RENAME TO old_antibodies;
        CREATE TABLE lab_antibodies (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
            available  INTEGER NOT NULL DEFAULT 1,
            active     INTEGER NOT NULL DEFAULT 1
        );
        INSERT INTO lab_antibodies (id, name, available, active) SELECT id, name, available, active FROM old_antibodies;
        DROP TABLE old_antibodies;
        ALTER TABLE lab_order_antibodies RENAME TO old_order_antibodies;
        CREATE TABLE lab_order_antibodies (
            order_id    INTEGER NOT NULL,
            n           INTEGER NOT NULL,
            antibody_id INTEGER,
            name        TEXT NOT NULL,
            PRIMARY KEY (order_id, n)
        );
        INSERT INTO lab_order_antibodies SELECT order_id, n, antibody_id, name FROM old_order_antibodies;
        DROP TABLE old_order_antibodies;
        PRAGMA user_version = 7;
    """)
    db.conn.commit()


def test_database_from_v034_is_upgraded_and_keeps_everything(base, protocols, tmp_path, clock):
    db, u = S.fresh(base, tmp_path, protocols, name="old.db")
    abs_ = S.add_antibodies(db, u["imu"], ("ER", "PR", "Ki-67"))
    db.lab.set_available(abs_["PR"], False, u["imu"])
    db.lab.set_antibody_active(abs_["Ki-67"], False, u["imu"])
    case = S.new_case(db, u["pat"])
    done = S.order(db, u["pat"], S.IHC, case, block="A1", antibodies=[abs_["ER"]])
    db.lab.take(done, u["imu"])
    db.lab.finish(done, u["imu"])
    waiting = S.order(db, u["pat"], S.IHC, case, block="A2", antibodies=[abs_["ER"]])
    db.lab.set_service_active(S.services(db)[("histo", "Prekalupljivanje")], False, u["admin"])
    db.lab.add_service("Bojenje PAS", "plain", "histo", u["his"])
    stamp = db.lab.stamp()
    _as_v034(db)
    assert not V8["lab_antibodies"] & columns(db, "lab_antibodies")
    db.conn.close()
    assert not list(tmp_path.glob(f"old_pre-v{SCHEMA_VERSION}_*.db"))
    db = CaseDB(tmp_path / "old.db", protocols)
    try:
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert list(tmp_path.glob(f"old_pre-v{SCHEMA_VERSION}_*.db"))   # a copy stands beside it
        for table_, cols in V8.items():
            assert cols <= columns(db, table_)
        rows = {a["name"]: a for a in db.lab.antibodies(active_only=False)}
        assert rows["ER"] == {"id": abs_["ER"], "name": "ER", "available": 1, "active": 1, **NO_DATA}
        assert rows["PR"] == {"id": abs_["PR"], "name": "PR", "available": 0, "active": 1, **NO_DATA}
        assert rows["Ki-67"] == {"id": abs_["Ki-67"], "name": "Ki-67", "available": 1, "active": 0, **NO_DATA}
        # the doctors' menu is as it was: nothing is „pri kraju”, nothing expires, nothing needs a look
        assert [(a["name"], L.stock_state(a)) for a in db.lab.antibodies()] == [("ER", "ok"), ("PR", "out")]
        assert L.alerts_text(db.lab.stock_alerts()) == ""
        o = db.lab.get(done)
        assert o["status"] == "done" and o["antibodies"] == [
            {"order_id": done, "n": 1, "antibody_id": abs_["ER"], "name": "ER", "clone": None, "lot": None,
             "stainer_id": None, "stainer": None, "stainer_name": "",
             "staining_by": None, "staining_name": None, "staining_at": None,
             "area": None, "used_ul": None}]   # schema 10: no stainer written; usage: no mark, no volume
        assert db.lab.get(waiting)["status"] == "ordered"
        # the analyses are not seeded a second time, and what the laboratories changed stays changed
        offer = [(s["lab"], s["name"], s["active"]) for s in db.lab.services(active_only=False)]
        assert len(offer) == 12 and ("histo", "Bojenje PAS", 1) in offer and ("histo", "Prekalupljivanje", 0) in offer
        assert offer[3] == ("imuno", L.SENDOUT, 1) and offer[-1] == ("histo", L.SENDOUT, 1)    # new, last in each part
        assert db.lab.stamp() == stamp                                    # the upgrade is no change of the register
        # … and the new data can be written at once
        imu = db.users.get("imu")
        db.lab.set_antibody_details(abs_["ER"], imu, clone="SP1", lot="A1", expires="31.12.2027.")
        db.lab.take(waiting, imu)
        db.lab.finish(waiting, imu)
        assert [(a["clone"], a["lot"]) for a in db.lab.get(waiting)["antibodies"]] == [("SP1", "A1")]
    finally:
        db.conn.close()


def test_upgraded_database_opens_again_without_another_copy(base, protocols, tmp_path, clock):
    db, u = S.fresh(base, tmp_path, protocols, name="old.db")
    S.new_case(db, u["pat"])
    _as_v034(db)
    db.conn.close()
    CaseDB(tmp_path / "old.db", protocols).conn.close()
    copies = sorted(p.name for p in tmp_path.glob("old_pre-v*.db"))
    assert len(copies) == 1
    db = CaseDB(tmp_path / "old.db", protocols)
    try:
        assert sorted(p.name for p in tmp_path.glob("old_pre-v*.db")) == copies
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    finally:
        db.conn.close()


def test_create_tables_again_changes_nothing(stocked):
    db, u, abs_ = stocked
    db.lab.set_antibody_details(abs_["ER"], u["imu"], clone="SP1", lot="A1", expires="31.12.2027.")
    before, stamp = db.lab.antibodies(), db.lab.stamp()
    db.lab.create_tables(seed=True)
    assert db.lab.antibodies() == before and db.lab.stamp() == stamp and len(db.lab.services()) == 11


# ---------------------------------------------------------------- dates
@pytest.mark.parametrize("text, iso", [
    ("31.03.2027.", "2027-03-31"), ("31.03.2027", "2027-03-31"), ("31. 3. 2027.", "2027-03-31"),
    ("  31.03.2027.  ", "2027-03-31"), ("1.2.2027", "2027-02-01"), ("31/3/27", "2027-03-31"),
    ("31-03-2027", "2027-03-31"), ("1.1.00", "2000-01-01"), ("31.12.2100", "2100-12-31"),
    ("03/04/2027", "2027-04-03"),                     # day.month.year is tried first
    ("03/31/2027", "2027-03-31"),                     # … and month/day/year when that is no date
    ("2027-03-31", "2027-03-31"), ("2027-3-5", "2027-03-05"),
    ("2027-03-31 00:00:00", "2027-03-31"),            # a date cell of Excel
    ("2027-03-31T00:00:00", "2027-03-31"), ("31.03.2027 00:00", "2027-03-31"),
    ("03/2027", "2027-03-31"),                        # as printed on a vial: the last day of the month
    ("3.2027.", "2027-03-31"), ("02-2028", "2028-02-29"), ("02/2027", "2027-02-28"),
    ("2027-03", "2027-03-31"), ("2027/03", "2027-03-31"), ("2027.04", "2027-04-30"),
])
def test_parse_date_reads_what_people_boxes_and_excel_write(text, iso):
    assert L.parse_date(text) == iso


@pytest.mark.parametrize("text", ["sutra", "31.02.2027.", "32.01.2027", "0.0.2027", "13/2027", "2027-13",
                                  "1999-12-31", "31.12.2101", "46477", "31.03.", "mart 2027", "2027"])
def test_parse_date_refuses_what_is_not_a_date(text):
    with pytest.raises(L.LabError) as e:
        L.parse_date(text)
    assert str(e.value) == f"Datum „{text}” nije prepoznat. Upišite ga kao dan.mesec.godina, npr. 31.03.2027."


@pytest.mark.parametrize("text", ["", "   ", None])
def test_parse_date_of_nothing_is_no_date(text):
    assert L.parse_date(text) is None


def test_fmt_date_and_today(clock):
    assert L.fmt_date("2027-03-31") == "31.03.2027." and L.fmt_date("2027-03-31T10:00:00") == "31.03.2027."
    assert L.fmt_date(None) == "" and L.fmt_date("") == ""
    assert L.today() == TODAY
    clock["now"] = "2027-01-01T00:00:00"
    assert L.today() == "2027-01-01"


# ---------------------------------------------------------------- what the laboratory set, what the doctors get
@pytest.mark.parametrize("expires, left", [
    (None, None), ("", None), ("nije datum", None), ("2026-11-26", 0), ("2026-11-27", 1), ("2026-11-25", -1),
    ("2026-12-26", 30), ("2027-11-26", 365)])
def test_days_left(clock, expires, left):
    assert L.days_left(ab(expires=expires), TODAY) == left
    assert L.days_left(ab(expires=expires)) == left                       # the register's own day
    clock["now"] = "2026-11-27T00:00:00"
    assert L.days_left(ab(expires=expires)) == (None if left is None else left - 1)


@pytest.mark.parametrize("fields, stored, state, text", [
    ({}, "ok", "ok", "dostupno"),
    ({"low": 1}, "low", "low", "pri kraju"),
    ({"available": 0}, "out", "out", "nije trenutno dostupno"),
    ({"available": 0, "low": 1}, "out", "out", "nije trenutno dostupno"),
    ({"expires": "2026-11-25"}, "ok", "expired", "istekao rok"),
    ({"expires": "2026-11-25", "low": 1}, "low", "expired", "istekao rok"),
    ({"expires": "2026-11-25", "available": 0}, "out", "out", "nije trenutno dostupno"),
    ({"expires": "2026-11-26"}, "ok", "ok", "dostupno"),                  # today is the last day of the lot
    ({"expires": "2026-11-27", "low": 1}, "low", "low", "pri kraju"),
    ({"expires": "2031-01-01", "available": 0}, "out", "out", "nije trenutno dostupno"),
])
def test_stored_stock_stock_state_and_stock_text(fields, stored, state, text):
    a = ab(**fields)
    assert (L.stored_stock(a), L.stock_state(a, TODAY), L.stock_text(a, TODAY)) == (stored, state, text)
    assert L.stock_text({**a, "active": 0}, TODAY) == "uklonjeno sa spiska"
    assert L.STOCK == {"ok": "dostupno", "low": "pri kraju", "out": "nije trenutno dostupno"}


def test_rows_of_v034_without_the_new_fields_are_plain_antibodies():
    old = {"id": 6, "name": "HER2", "available": 0}                       # as the windows of v0.34 passed them
    assert (L.stored_stock(old), L.stock_state(old, TODAY), L.days_left(old, TODAY)) == ("out", "out", None)
    assert L.stock_state({"id": 1, "name": "ER", "available": 1}, TODAY) == "ok"


def test_cannot_order_says_why():
    assert L.cannot_order(ab(), TODAY) is None
    assert L.cannot_order(ab(low=1), TODAY) is None                       # „pri kraju” can still be ordered
    assert L.cannot_order(ab(expires="2026-11-26"), TODAY) is None
    assert L.cannot_order(ab(available=0), TODAY) == "Antitelo „Ki-67” trenutno nije dostupno."
    assert L.cannot_order(ab(expires="2026-11-25"), TODAY) is None         # expired: ordered with a notice (v0.46)
    gone = ab(expires="2026-11-25", available=0)                          # set aside by the laboratory: says only that
    assert L.cannot_order(gone, TODAY) == "Antitelo „Ki-67” trenutno nije dostupno."


@pytest.mark.parametrize("expires, text", [
    (None, ""), ("2027-03-31", "31.03.2027."), ("2026-12-27", "27.12.2026."),
    ("2026-12-26", "26.12.2026. (još 30 dana)"), ("2026-12-17", "17.12.2026. (još 21 dan)"),
    ("2026-12-07", "07.12.2026. (još 11 dana)"), ("2026-11-28", "28.11.2026. (još 2 dana)"),
    ("2026-11-27", "27.11.2026. (još 1 dan)"), ("2026-11-26", "26.11.2026. (ističe danas)"),
    ("2026-11-25", "25.11.2026. (istekao)"), ("2020-01-01", "01.01.2020. (istekao)")])
def test_expiry_text(expires, text):
    assert L.expiry_text(ab(expires=expires), TODAY) == text
    assert L.EXPIRY_WARNING_DAYS == 30


def test_alerts_of_sorts_the_list_into_what_needs_a_look(clock):
    rows = [ab(name="A"), ab(name="B", low=1), ab(name="C", available=0), ab(name="D", expires="2026-11-25"),
            ab(name="E", expires="2026-12-26"), ab(name="F", expires="2026-12-27"), ab(name="G", expires="2026-11-26"),
            ab(name="H", expires="2026-11-20", available=0),      # already „nije dostupno”: its date is no news
            ab(name="I", expires="2026-12-01", low=1), ab(name="J", expires="2026-12-01", available=0),
            ab(name="K", expires="2026-11-01", active=0), ab(name="L", available=0, active=0)]
    want = {"expired": ["D"], "soon": ["E", "G", "I"], "low": ["B", "I"], "out": ["C", "H", "J"]}
    assert L.alerts_of(rows, TODAY) == want
    assert L.alerts_of(rows) == want                                      # the register's own day
    assert L.alerts_of([]) == {"expired": [], "soon": [], "low": [], "out": []}
    clock["now"] = "2026-12-27T08:00:00"
    assert L.alerts_of(rows) == {"expired": ["D", "E", "G", "I"], "soon": ["F"], "low": ["B", "I"],
                                 "out": ["C", "H", "J"]}


@pytest.mark.parametrize("expired, soon, text", [
    (0, 0, ""), (1, 0, "Reagensi: 1 istekao"), (2, 0, "Reagensi: 2 istekla"), (4, 0, "Reagensi: 4 istekla"),
    (5, 0, "Reagensi: 5 isteklo"), (11, 0, "Reagensi: 11 isteklo"), (12, 0, "Reagensi: 12 isteklo"),
    (21, 0, "Reagensi: 21 istekao"), (22, 0, "Reagensi: 22 istekla"), (25, 0, "Reagensi: 25 isteklo"),
    (0, 1, "Reagensi: 1 ističe u narednih 30 dana"), (0, 3, "Reagensi: 3 ističu u narednih 30 dana"),
    (0, 5, "Reagensi: 5 ističe u narednih 30 dana"), (0, 13, "Reagensi: 13 ističe u narednih 30 dana"),
    (0, 21, "Reagensi: 21 ističe u narednih 30 dana"), (0, 23, "Reagensi: 23 ističu u narednih 30 dana"),
    (1, 3, "Reagensi: 1 istekao, 3 ističu u narednih 30 dana"),
    (2, 1, "Reagensi: 2 istekla, 1 ističe u narednih 30 dana")])
def test_alerts_text_counts_only_the_dates(expired, soon, text):
    alerts = {"expired": ["x"] * expired, "soon": ["y"] * soon, "low": ["a", "b"], "out": ["c"]}
    assert L.alerts_text(alerts) == text
    assert L.alerts_text({}) == ""


# ---------------------------------------------------------------- the register: the state of an antibody
def test_set_stock_three_states_and_the_log(stocked):
    db, u, abs_ = stocked
    aid, mark = abs_["Ki-67"], db.lab.stamp()
    db.lab.set_stock(aid, "low", u["imu"])
    a = db.lab.antibody(aid)
    assert (a["available"], a["low"], stock(db, aid)) == (1, 1, "low")
    db.lab.set_stock(aid, "out", u["oba"])
    a = db.lab.antibody(aid)
    assert (a["available"], a["low"], stock(db, aid)) == (0, 0, "out")
    db.lab.set_stock(aid, "ok", u["admin"])
    a = db.lab.antibody(aid)
    assert (a["available"], a["low"], stock(db, aid)) == (1, 0, "ok")
    assert catalog_log(db, mark) == [("antitelo pri kraju", "Ki-67"), ("antitelo nije trenutno dostupno", "Ki-67"),
                                     ("antitelo dostupno", "Ki-67")]
    who = [r["user"] for r in db.conn.execute("SELECT user FROM lab_log WHERE id > ? ORDER BY id", (mark,))]
    assert who == ["imu", "oba", "admin"]
    assert {n: stock(db, i) for n, i in abs_.items() if n != "Ki-67"} == {n: "ok" for n in abs_ if n != "Ki-67"}


def test_set_stock_to_the_same_state_is_no_change(stocked):
    db, u, abs_ = stocked
    db.lab.set_stock(abs_["ER"], "low", u["imu"])
    stamp = db.lab.stamp()
    db.lab.set_stock(abs_["ER"], "low", u["imu"])
    db.lab.set_stock(abs_["PR"], "ok", u["imu"])
    db.lab.set_stock(99999, "out", u["imu"])                              # no such antibody: nothing happens
    assert db.lab.stamp() == stamp                                        # the windows do not reload


def test_set_available_is_dostupno_or_nije_dostupno(stocked):
    db, u, abs_ = stocked
    db.lab.set_stock(abs_["ER"], "low", u["imu"])
    db.lab.set_available(abs_["ER"], True, u["imu"])                      # „Dostupno” takes „pri kraju” off too
    assert stock(db, abs_["ER"]) == "ok"
    db.lab.set_available(abs_["ER"], False, u["imu"])
    assert stock(db, abs_["ER"]) == "out"


def test_set_stock_unknown_state(stocked):
    db, u, abs_ = stocked
    for state in ("expired", "", "dostupno", None):
        with pytest.raises(L.LabError) as e:
            db.lab.set_stock(abs_["ER"], state, u["imu"])
        assert str(e.value) == "Nepoznato stanje antitela."
    assert stock(db, abs_["ER"]) == "ok"


@pytest.mark.parametrize("who, message", [
    ("his", "Spisak antitela vodi Imunolab."), ("pat", "Ovo nije dozvoljeno za vaš nivo naloga."),
    ("rez", "Ovo nije dozvoljeno za vaš nivo naloga.")])
def test_only_the_imunolab_and_the_administrator_keep_the_stock(stocked, who, message):
    db, u, abs_ = stocked
    aid, stamp = abs_["ER"], db.lab.stamp()
    for call in (lambda: db.lab.set_stock(aid, "low", u[who]),
                 lambda: db.lab.set_antibody_details(aid, u[who], lot="A1"),
                 lambda: db.lab.import_antibodies([{"name": "Novo", "lot": "N1"}, {"name": "ER", "lot": "A1"}],
                                                  u[who])):
        with pytest.raises(L.LabError) as e:
            call()
        assert str(e.value) == message
    assert db.lab.antibody(aid) == {"id": aid, "name": "ER", "available": 1, "active": 1, **NO_DATA}
    assert "Novo" not in S.antibodies(db) and db.lab.stamp() == stamp


@pytest.mark.parametrize("who", ["imu", "oba", "admin"])
def test_imunolab_both_and_the_administrator_may(stocked, who):
    db, u, abs_ = stocked
    db.lab.set_stock(abs_["ER"], "low", u[who])
    db.lab.set_antibody_details(abs_["ER"], u[who], lot="A1")
    assert db.lab.import_antibodies([{"name": "Novo", "lot": "N1"}], u[who])["added"] == ["Novo"]
    assert (stock(db, abs_["ER"]), db.lab.antibody(abs_["ER"])["lot"]) == ("low", "A1")


# ---------------------------------------------------------------- the register: klon, proizvođač, lot, rok trajanja
def test_details_are_tidied_written_and_logged(stocked):
    db, u, abs_ = stocked
    aid, mark = abs_["Ki-67"], db.lab.stamp()
    db.lab.set_antibody_details(aid, u["imu"], clone="  MIB-1 ", maker="Dako   Agilent", lot=" 0012345 ",
                                expires="03/2027")
    assert data(db, aid) == ("MIB-1", "Dako Agilent", "0012345", "2027-03-31")     # the lot keeps its zeros
    assert stock(db, aid) == "ok" and db.lab.antibody(aid)["active"] == 1
    assert catalog_log(db, mark) == [
        ("antitelo: novi lot", "Ki-67: bez lota → lot 0012345, rok 31.03.2027."),
        ("antitelo: podaci izmenjeni", "Ki-67: klon – → MIB-1; proizvođač – → Dako Agilent")]


def test_new_lot_replaces_the_old_one_and_the_old_one_stays_in_the_log(stocked):
    db, u, abs_ = stocked
    aid = abs_["Ki-67"]
    db.lab.set_antibody_details(aid, u["imu"], clone="MIB-1", maker="Dako", lot="0012", expires="31.03.2027.")
    mark = db.lab.stamp()
    db.lab.set_antibody_details(aid, u["oba"], clone="MIB-1", maker="Dako", lot="0099", expires="30.09.2027.")
    assert data(db, aid) == ("MIB-1", "Dako", "0099", "2027-09-30")
    assert catalog_log(db, mark) == [("antitelo: novi lot", "Ki-67: lot 0012, rok 31.03.2027. → lot 0099, "
                                                             "rok 30.09.2027.")]
    row = db.conn.execute("SELECT user, name, at FROM lab_log ORDER BY id DESC LIMIT 1").fetchone()
    assert (row["user"], row["name"], row["at"]) == ("oba", "Olga Obe", NOW)


def test_corrected_date_cleared_lot_and_changed_klon_have_their_own_log_lines(stocked):
    db, u, abs_ = stocked
    aid = abs_["Ki-67"]
    db.lab.set_antibody_details(aid, u["imu"], clone="MIB-1", maker="Dako", lot="0099", expires="30.09.2027.")
    mark = db.lab.stamp()
    db.lab.set_antibody_details(aid, u["imu"], clone="MIB-1", maker="Dako", lot="0099", expires="31.10.2027.")
    db.lab.set_antibody_details(aid, u["imu"], clone="MIB-5", maker="Dako", lot="0099", expires="31.10.2027.")
    db.lab.set_antibody_details(aid, u["imu"], clone="MIB-5", maker="Dako", lot="0099")          # no date any more
    db.lab.set_antibody_details(aid, u["imu"])                                                   # everything empty
    assert catalog_log(db, mark) == [
        ("antitelo: rok trajanja izmenjen", "Ki-67: lot 0099, rok 30.09.2027. → lot 0099, rok 31.10.2027."),
        ("antitelo: podaci izmenjeni", "Ki-67: klon MIB-1 → MIB-5"),
        ("antitelo: rok trajanja izmenjen", "Ki-67: lot 0099, rok 31.10.2027. → lot 0099"),
        ("antitelo: lot obrisan", "Ki-67: lot 0099 → bez lota"),
        ("antitelo: podaci izmenjeni", "Ki-67: klon MIB-5 → –; proizvođač Dako → –")]
    assert data(db, aid) == (None, None, None, None)
    assert L.days_left(db.lab.antibody(aid)) is None                      # without a date it never expires


def test_details_written_again_unchanged_are_no_change(stocked):
    db, u, abs_ = stocked
    aid = abs_["Ki-67"]
    db.lab.set_antibody_details(aid, u["imu"], clone="MIB-1", lot="0099", expires="30.09.2027.")
    stamp = db.lab.stamp()
    db.lab.set_antibody_details(aid, u["imu"], clone=" MIB-1", lot="0099 ", expires="2027-09-30")
    db.lab.set_antibody_details(aid, u["imu"], clone="MIB-1", lot="0099", expires="09/2027", state="ok")
    assert db.lab.stamp() == stamp


def test_details_a_date_only_or_a_lot_only(stocked):
    db, u, abs_ = stocked
    db.lab.set_antibody_details(abs_["ER"], u["imu"], expires="25.11.2026.")              # a date without a lot
    db.lab.set_antibody_details(abs_["PR"], u["imu"], lot="P-1")                          # a lot without a date
    assert data(db, abs_["ER"]) == (None, None, None, "2026-11-25")
    assert L.stock_state(db.lab.antibody(abs_["ER"])) == "expired"
    assert data(db, abs_["PR"]) == (None, None, "P-1", None)
    assert L.stock_state(db.lab.antibody(abs_["PR"])) == "ok"
    assert catalog_log(db)[-2:] == [("antitelo: rok trajanja izmenjen", "ER: bez lota → bez lota, rok 25.11.2026."),
                                    ("antitelo: novi lot", "PR: bez lota → lot P-1")]


@pytest.mark.parametrize("field, label", [("clone", "Klon"), ("maker", "Proizvođač"), ("lot", "Lot")])
def test_details_longer_than_sixty_characters_are_refused(stocked, field, label):
    db, u, abs_ = stocked
    aid, stamp = abs_["ER"], db.lab.stamp()
    with pytest.raises(L.LabError) as e:
        db.lab.set_antibody_details(aid, u["imu"], **{"clone": "SP1", "lot": "A1", field: "x" * 61})
    assert str(e.value) == f"{label} može da ima najviše 60 znakova."
    assert data(db, aid) == (None, None, None, None) and db.lab.stamp() == stamp
    db.lab.set_antibody_details(aid, u["imu"], **{field: "x" * 60})
    assert db.lab.antibody(aid)[field] == "x" * 60 and L.MAX_DETAIL == 60


def test_details_with_a_date_that_is_no_date_write_nothing(stocked):
    db, u, abs_ = stocked
    aid, stamp = abs_["ER"], db.lab.stamp()
    with pytest.raises(L.LabError, match="Datum „31.02.2027.” nije prepoznat"):
        db.lab.set_antibody_details(aid, u["imu"], clone="SP1", lot="A1", expires="31.02.2027.", state="low")
    assert data(db, aid) == (None, None, None, None) and stock(db, aid) == "ok" and db.lab.stamp() == stamp


def test_details_can_set_the_state_too(stocked):
    db, u, abs_ = stocked
    aid, mark = abs_["ER"], db.lab.stamp()
    db.lab.set_antibody_details(aid, u["imu"], lot="A1", state="low")
    assert (db.lab.antibody(aid)["lot"], stock(db, aid)) == ("A1", "low")
    db.lab.set_antibody_details(aid, u["imu"], lot="A1", state="out")
    db.lab.set_antibody_details(aid, u["imu"], lot="A1")                  # state not named: it stays
    assert stock(db, aid) == "out"
    assert [a for a, _d in catalog_log(db, mark)] == ["antitelo: novi lot", "antitelo pri kraju",
                                                      "antitelo nije trenutno dostupno"]
    with pytest.raises(L.LabError) as e:
        db.lab.set_antibody_details(aid, u["imu"], lot="A2", state="expired")
    assert str(e.value) == "Nepoznato stanje antitela." and db.lab.antibody(aid)["lot"] == "A1"


def test_details_of_an_antibody_that_does_not_exist(stocked):
    db, u, _abs = stocked
    with pytest.raises(L.LabConflict) as e:
        db.lab.set_antibody_details(99999, u["imu"], lot="A1")
    assert str(e.value) == "Antitelo više ne postoji."


def test_two_technicians_on_one_antibody_the_second_is_told(stocked):
    db, u, abs_ = stocked
    aid = abs_["Ki-67"]
    db.lab.set_antibody_details(aid, u["imu"], clone="MIB-1", lot="A1", expires="31.03.2027.")
    seen = db.lab.antibody(aid)                                           # both windows show this
    db.lab.set_antibody_details(aid, u["oba"], clone="MIB-1", lot="B2", expires="30.06.2027.", seen=seen)
    stamp = db.lab.stamp()
    with pytest.raises(L.LabConflict) as e:
        db.lab.set_antibody_details(aid, u["imu"], clone="MIB-1", lot="C3", expires="31.12.2027.", state="low",
                                    seen=seen)
    assert str(e.value) == ("Podatke antitela „Ki-67” je u međuvremenu izmenio neko drugi – sada je: lot B2, "
                            "rok 30.06.2027. Pogledajte ih ponovo.")
    assert data(db, aid) == ("MIB-1", None, "B2", "2027-06-30") and stock(db, aid) == "ok"
    assert db.lab.stamp() == stamp
    # with what is there now, the same change goes through
    db.lab.set_antibody_details(aid, u["imu"], clone="MIB-1", lot="C3", expires="31.12.2027.",
                                seen=db.lab.antibody(aid))
    assert db.lab.antibody(aid)["lot"] == "C3"


def test_a_changed_state_alone_is_no_conflict_for_the_data(stocked):
    db, u, abs_ = stocked
    aid = abs_["Ki-67"]
    seen = db.lab.antibody(aid)
    db.lab.set_stock(aid, "out", u["oba"])                                # the colleague only marked it
    db.lab.rename_antibody(abs_["ER"], "ER (SP1)", u["oba"])
    db.lab.set_antibody_details(aid, u["imu"], lot="A1", seen=seen)
    assert (db.lab.antibody(aid)["lot"], stock(db, aid)) == ("A1", "out")  # … and his mark stays


def test_antibody_that_returns_to_the_list_is_available_and_keeps_its_lot(stocked):
    db, u, abs_ = stocked
    aid = abs_["Ki-67"]
    db.lab.set_antibody_details(aid, u["imu"], clone="MIB-1", lot="K1", expires="31.03.2027.", state="low")
    db.lab.set_antibody_active(aid, False, u["imu"])
    assert "Ki-67" not in db.lab.stock_alerts()["low"]                     # off the list: nothing to look at
    assert db.lab.add_antibody("ki-67", u["imu"]) == aid
    a = db.lab.antibody(aid)
    assert (a["active"], a["available"], a["low"]) == (1, 1, 0)
    assert data(db, aid) == ("MIB-1", None, "K1", "2027-03-31")


def test_stock_alerts_of_the_register(stocked, clock):
    db, u, abs_ = stocked
    assert db.lab.stock_alerts() == {"expired": [], "soon": [], "low": [], "out": []}
    db.lab.set_antibody_details(abs_["ER"], u["imu"], lot="E1", expires="25.11.2026.")
    db.lab.set_antibody_details(abs_["PR"], u["imu"], lot="P1", expires="10.12.2026.")
    db.lab.set_antibody_details(abs_["CD20"], u["imu"], lot="C1", expires="01.12.2026.")
    db.lab.set_antibody_details(abs_["CD3"], u["imu"], lot="C3", expires="01.03.2027.")
    db.lab.set_stock(abs_["HER2"], "low", u["imu"])
    db.lab.set_stock(abs_["Ki-67"], "out", u["imu"])
    db.lab.set_antibody_details(abs_["CD10"], u["imu"], lot="X", expires="01.01.2026.")
    db.lab.set_antibody_active(abs_["CD10"], False, u["imu"])             # expired, but no longer on the list
    alerts = db.lab.stock_alerts()
    assert alerts == {"expired": ["ER"], "soon": ["CD20", "PR"], "low": ["HER2"], "out": ["Ki-67"]}
    assert L.alerts_text(alerts) == "Reagensi: 1 istekao, 2 ističu u narednih 30 dana"
    assert db.lab.stock_alerts("2026-10-01") == {"expired": [], "soon": [], "low": ["HER2"], "out": ["Ki-67"]}
    db.lab.set_stock(abs_["ER"], "out", u["imu"])                         # „we have seen it”
    assert L.alerts_text(db.lab.stock_alerts()) == "Reagensi: 2 ističu u narednih 30 dana"
    clock["now"] = "2027-03-02T07:00:00"
    assert db.lab.stock_alerts()["expired"] == ["CD3", "CD20", "PR"]


# ---------------------------------------------------------------- ordering
def test_out_cannot_be_ordered_low_expired_and_the_last_day_can(stocked):
    db, u, abs_ = stocked
    case = S.new_case(db, u["pat"])
    ihc = S.services(db)[S.IHC]
    db.lab.set_stock(abs_["ER"], "low", u["imu"])
    db.lab.set_stock(abs_["PR"], "out", u["imu"])
    db.lab.set_antibody_details(abs_["HER2"], u["imu"], lot="H1", expires="25.11.2026.")   # yesterday
    db.lab.set_antibody_details(abs_["Ki-67"], u["imu"], lot="K1", expires="26.11.2026.")  # today is its last day
    for name, text in (("PR", "Antitelo „PR” trenutno nije dostupno."),):
        with pytest.raises(L.LabError) as e:
            S.order(db, u["pat"], S.IHC, case, block="A1", antibodies=[abs_["ER"], abs_[name]])
        assert str(e.value) == text
        with pytest.raises(L.LabError) as e:
            db.lab.check(ihc, block="A1", antibodies=[abs_[name]])
        assert str(e.value) == text
        with pytest.raises(L.LabError) as e:                              # a resident's proposal is checked too
            S.order(db, u["rez"], S.IHC, case, block="A1", antibodies=[abs_[name]])
        assert str(e.value) == text
    assert db.lab.for_case(case["case_id"]) == []
    db.lab.check(ihc, block="A1", antibodies=[abs_["ER"], abs_["Ki-67"], abs_["HER2"]])
    oid = S.order(db, u["pat"], S.IHC, case, block="A1", antibodies=[abs_["ER"], abs_["Ki-67"], abs_["HER2"]])
    o = db.lab.get(oid)
    assert [a["name"] for a in o["antibodies"]] == ["ER", "Ki-67", "HER2"]
    assert o["expired"] == [["HER2", "2026-11-25"]]                       # Ki-67's last day is not expired
    assert L.expired_line(o) == "Istekao rok: HER2 (25.11.2026.)"


def test_a_lot_expires_at_midnight(stocked, clock):
    db, u, abs_ = stocked
    case = S.new_case(db, u["pat"])
    db.lab.set_antibody_details(abs_["Ki-67"], u["imu"], lot="K1", expires="26.11.2026.")
    clock["now"] = "2026-11-26T23:59:59"
    S.order(db, u["pat"], S.IHC, case, block="A1", antibodies=[abs_["Ki-67"]])
    clock["now"] = "2026-11-27T00:00:00"
    late = S.order(db, u["pat"], S.IHC, case, block="A2", antibodies=[abs_["Ki-67"]])
    assert db.lab.get(late)["expired"] == [["Ki-67", "2026-11-26"]]
    assert db.lab.stock_alerts()["expired"] == ["Ki-67"]
    db.lab.set_antibody_details(abs_["Ki-67"], u["imu"], lot="K2", expires="31.12.2027.")   # the new lot
    fresh = S.order(db, u["pat"], S.IHC, case, block="A3", antibodies=[abs_["Ki-67"]])
    assert db.lab.get(fresh)["expired"] == []                             # a valid lot: no mark
    assert db.lab.get(late)["expired"] == [["Ki-67", "2026-11-26"]]       # judged on the day it was sent
    assert [o["expired"] for o in db.lab.for_case(case["case_id"])].count([]) == 2


def test_proposal_with_an_expired_antibody_is_judged_on_the_day_it_is_confirmed(stocked, clock):
    db, u, abs_ = stocked
    case = S.new_case(db, u["pat"])
    db.lab.set_antibody_details(abs_["ER"], u["imu"], lot="E1", expires="26.11.2026.")
    pid = S.order(db, u["rez"], S.IHC, case, block="A1", antibodies=[abs_["ER"], abs_["PR"]])
    assert db.lab.get(pid)["expired"] == []                               # a proposal carries no mark yet
    clock["now"] = "2026-11-27T08:00:00"
    db.lab.update_proposal(pid, u["rez"], block="A2", antibodies=[abs_["ER"], abs_["PR"]])   # can be changed
    assert db.lab.expired_antibodies([abs_["PR"], abs_["ER"]]) == [["ER", "2026-11-26"]]
    db.lab.confirm(pid, u["pat"])
    o = db.lab.get(pid)
    assert o["status"] == "ordered" and o["expired"] == [["ER", "2026-11-26"]]
    assert [h["action"] for h in db.lab.history(pid)].count(L.EXPIRED_ACTION) == 1
    other = S.order(db, u["rez"], S.IHC, case, block="B1", antibodies=[abs_["ER"]])
    db.lab.set_antibody_details(abs_["ER"], u["imu"], lot="E2", expires="31.12.2027.")   # a new lot before confirming
    db.lab.confirm(other, u["pat"])
    assert db.lab.get(other)["expired"] == []


def test_order_already_sent_is_finished_although_the_antibody_ran_out(stocked):
    db, u, abs_ = stocked
    oid = S.order(db, u["pat"], S.IHC, block="A1", antibodies=[abs_["ER"]])
    db.lab.set_antibody_details(abs_["ER"], u["imu"], clone="SP1", lot="E1", expires="25.11.2026.", state="out")
    db.lab.take(oid, u["imu"])
    db.lab.finish(oid, u["imu"])                                          # the laboratory's own matter
    assert db.lab.get(oid)["status"] == "done"


# ---------------------------------------------------------------- klon and lot stay with a finished order
def test_finished_order_keeps_klon_and_lot_as_they_stood(stocked):
    db, u, abs_ = stocked
    imu = u["imu"]
    case = S.new_case(db, u["pat"])
    db.lab.set_antibody_details(abs_["ER"], imu, clone="SP1", maker="Roche", lot="E-001", expires="31.12.2027.")
    db.lab.set_antibody_details(abs_["PR"], imu, clone="1E2")             # no lot written
    oid = S.order(db, u["pat"], S.IHC, case, block="A1", antibodies=[abs_["ER"], abs_["PR"], abs_["CD3"]])
    assert [(a["clone"], a["lot"]) for a in db.lab.get(oid)["antibodies"]] == [(None, None)] * 3
    db.lab.take(oid, imu)
    assert [(a["clone"], a["lot"]) for a in db.lab.get(oid)["antibodies"]] == [(None, None)] * 3
    # the new lot arrives while the card is in work: it is the one that is written at „Završeno i predato”
    db.lab.set_antibody_details(abs_["ER"], imu, clone="SP1", maker="Roche", lot="E-002", expires="30.06.2028.")
    db.lab.finish(oid, imu)
    want = [("ER", "SP1", "E-002"), ("PR", "1E2", None), ("CD3", None, None)]
    assert [(a["name"], a["clone"], a["lot"]) for a in db.lab.get(oid)["antibodies"]] == want
    # what happens to the antibodies later does not reach the finished order
    db.lab.set_antibody_details(abs_["ER"], imu, clone="EP1", lot="E-003")
    db.lab.rename_antibody(abs_["PR"], "PgR", imu)
    db.lab.set_antibody_details(abs_["CD3"], imu, clone="2GV6", lot="C-1")
    db.lab.set_antibody_active(abs_["CD3"], False, imu)
    assert [(a["name"], a["clone"], a["lot"]) for a in db.lab.get(oid)["antibodies"]] == want
    assert [(a["name"], a["clone"], a["lot"])
            for a in db.lab.for_case(case["case_id"])[0]["antibodies"]] == want


def test_only_the_finished_order_gets_the_copy(stocked):
    db, u, abs_ = stocked
    db.lab.set_antibody_details(abs_["ER"], u["imu"], clone="SP1", lot="E-001")
    one = S.order(db, u["pat"], S.IHC, block="A1", antibodies=[abs_["ER"]])
    two = S.order(db, u["pat"], S.IHC, block="A2", antibodies=[abs_["ER"]])
    three = S.order(db, u["pat"], S.IHC, block="A3", antibodies=[abs_["ER"]])
    for oid in (one, two, three):
        db.lab.take(oid, u["imu"])
    db.lab.finish(one, u["imu"])
    db.lab.impossible(two, u["imu"], "nema tkiva u kalupu")
    got = {oid: [(a["clone"], a["lot"]) for a in db.lab.get(oid)["antibodies"]] for oid in (one, two, three)}
    assert got == {one: [("SP1", "E-001")], two: [(None, None)], three: [(None, None)]}


# ---------------------------------------------------------------- the second sheet of the register
def test_registry_antibodies_one_row_per_antibody_of_an_order(stocked, clock):
    db, u, abs_ = stocked
    imu = u["imu"]
    c1 = S.new_case(db, u["pat"], "1234/26", "0012345")
    c2 = S.new_case(db, u["pat"], "0077/26", "")
    db.lab.set_antibody_details(abs_["ER"], imu, clone="SP1", lot="0012")
    db.lab.set_antibody_details(abs_["Ki-67"], imu, clone="MIB-1")
    one = S.order(db, u["pat"], S.IHC, c1, block="A1", antibodies=[abs_["Ki-67"], abs_["ER"]])
    db.lab.take(one, imu)
    clock["now"] = "2026-11-26T12:30:00"
    db.lab.finish(one, imu)
    two = S.order(db, u["pat"], S.IHC, c2, block="B2", antibodies=[abs_["ER"]])             # still waiting
    S.order(db, u["rez"], S.IHC, c1, block="A9", antibodies=[abs_["PR"]])                   # a proposal: no order yet
    S.order(db, u["pat"], ("histo", S.BLOCK_VIEW), c1, block="A1")                          # no antibodies
    three = S.order(db, u["pat"], S.IHC, c1, block="A2", antibodies=[abs_["HER2"]])
    db.lab.cancel(three, u["pat"])
    header, rows = db.lab.registry_antibodies()
    assert header == ["PH broj", "ID pacijenta", "Kalup", "Antitelo", "Klon", "Lot", "Stainer", "Završeno i predato",
                      "Stanje", "Rezultat", "Procenat", "Intenzitet", "Napomena"]
    none = ["", None, "", ""]                         # v0.49: no result written for these lines
    assert rows == [
        ["1234/26", "0012345", "A1", "Ki-67", "MIB-1", "", "", datetime(2026, 11, 26, 12, 30), "završeno i predato",
         *none],
        ["1234/26", "0012345", "A1", "ER", "SP1", "0012", "", datetime(2026, 11, 26, 12, 30), "završeno i predato",
         *none],
        ["0077/26", "", "B2", "ER", "", "", "", None, "naručeno", *none],
        ["1234/26", "0012345", "A2", "HER2", "", "", "", None, "otkazano", *none]]
    assert db.lab.get(two)["status"] == "ordered"
    # the same period as the first sheet: by the day the order was sent
    assert db.lab.registry_antibodies(TODAY, TODAY) == (header, rows)
    assert db.lab.registry_antibodies("2026-11-27", None) == (header, [])
    assert db.lab.registry_antibodies(None, "2026-11-25") == (header, [])
    assert len(db.lab.registry(TODAY, TODAY)[1]) == 4                     # the orders of the same day, one row each


def test_registry_to_xlsx_writes_the_sheet_antitela(stocked, tmp_path):
    from openpyxl import load_workbook
    db, u, abs_ = stocked
    case = S.new_case(db, u["pat"], "1234/26", "0012345")
    db.lab.set_antibody_details(abs_["ER"], u["imu"], clone="=SP1", lot="0012")
    oid = S.order(db, u["pat"], S.IHC, case, block="A1", antibodies=[abs_["ER"], abs_["PR"]])
    db.lab.take(oid, u["imu"])
    db.lab.finish(oid, u["imu"])
    header, rows = db.lab.registry()
    header2, rows2 = db.lab.registry_antibodies()
    path = tmp_path / "evidencija.xlsx"
    L.registry_to_xlsx(path, header, rows, [("Antitela", header2, rows2, "A2")])
    wb = load_workbook(path)
    try:
        assert wb.sheetnames == ["Evidencija laboratorije", "Antitela"]
        first, ws = wb["Evidencija laboratorije"], wb["Antitela"]
        assert [c.value for c in first[1]] == header and first.max_row == 2 and first.freeze_panes == "F2"
        assert [[c.value for c in row] for row in ws.iter_rows()] == [
            header2,
            ["1234/26", "0012345", "A1", "ER", "=SP1", "0012", None, datetime.fromisoformat(NOW), "završeno i predato",
             None, None, None, None],
            ["1234/26", "0012345", "A1", "PR", None, None, None, datetime.fromisoformat(NOW), "završeno i predato",
             None, None, None, None]]
        assert ws.freeze_panes == "A2" and all(c.font.bold for c in ws[1])
        cells = {header2[c.column - 1]: c for c in ws[2]}
        assert cells["Lot"].data_type == "s" and cells["Lot"].number_format == "@"      # the zeros of a lot stay
        assert cells["ID pacijenta"].data_type == "s" and cells["Klon"].data_type == "s"
        assert cells["Završeno i predato"].is_date
        assert cells["Završeno i predato"].number_format == "DD.MM.YYYY HH:MM"
    finally:
        wb.close()
    import zipfile
    with zipfile.ZipFile(path) as z:
        for name in ("xl/worksheets/sheet1.xml", "xl/worksheets/sheet2.xml"):
            sheet = z.read(name).decode("utf-8")
            assert "<f>" not in sheet and "<f " not in sheet               # a klon typed „=…” is no formula


def test_registry_to_xlsx_without_more_sheets_is_one_sheet(stocked, tmp_path):
    from openpyxl import load_workbook
    db, _u, _abs = stocked
    header, rows = db.lab.registry()
    L.registry_to_xlsx(tmp_path / "e.xlsx", header, rows)
    wb = load_workbook(tmp_path / "e.xlsx")
    try:
        assert wb.sheetnames == ["Evidencija laboratorije"]
    finally:
        wb.close()


# ---------------------------------------------------------------- import: which column holds what
def test_guess_details_reads_the_titles_of_the_header_row():
    assert L.guess_import(FILE) == (0, 1)
    assert L.guess_details(FILE, 1, 0) == ALL_FOUR
    assert L.guess_details(FILE, 1) == ALL_FOUR                           # „Antitelo” names none of the four
    assert L.guess_details(FILE, 0, 0) == {}                              # no title row: nothing to tell them by
    assert L.guess_details(FILE, 2, 0) == {}                              # row 2 holds data, not titles
    assert L.guess_details(FILE, 9, 0) == {} and L.guess_details([], 1) == {}


@pytest.mark.parametrize("field, titles", [
    ("clone", ["Klon", "KLON", "klon:", "Clone", "Klon antitela", "Klon / clone"]),
    ("maker", ["Proizvođač", "Proizvodjac", "PROIZVOĐAČ", "Manufacturer", "Vendor", "Dobavljač", "Firma"]),
    ("lot", ["Lot", "LOT", "Lot broj", "Lot No.", "Lot/serija", "Serija", "Šarža", "Batch", "Broj lota",
             "Br. lota", "Serijski broj"]),
    ("expires", ["Rok", "Rok trajanja", "Rok upotrebe", "ROK", "Exp", "Exp.", "Exp. date", "Expiry", "Expires",
                 "Expiration date", "Valid until", "Važi do", "Vazi do", "Ističe", "Datum isteka",
                 "Upotrebljivo do", "Use by", "Best before"]),
])
def test_titles_of_the_reagent_columns(field, titles):
    for title in titles:
        assert L.guess_details([["Antitelo", title], ["ER", "x"]], 1, 0) == {field: 1}, title


@pytest.mark.parametrize("title", ["Antitelo", "Naziv", "Razblaženje", "Napomena", "Kataloški broj", "Lokacija",
                                   "Klonalnost", "R.br.", "", "Količina", "Datum prijema",
                                   "Rok " + "veoma dugačak naslov kolone " * 2])
def test_titles_that_name_no_reagent_column(title):
    assert L.guess_details([["Antitelo", title], ["ER", "x"]], 1, 0) == {}


def test_guess_details_first_column_wins_and_the_names_column_is_never_taken():
    rows = [["Klon", "Antitelo", "Lot", "Klon", "Lot broj"], ["SP1", "ER", "A1", "x", "y"]]
    assert L.guess_details(rows, 1, 1) == {"clone": 0, "lot": 2}
    assert L.guess_details(rows, 1, 0) == {"lot": 2, "clone": 3}          # the names stand under the first „Klon”
    # the header row is the last title row: a caption of the whole list may stand above it
    rows = [["Spisak antitela – Imunolab 2026", "", ""], ["Antitelo", "Lot", "Rok trajanja"], ["ER", "A1", "03/2027"]]
    assert L.guess_import(rows) == (0, 2)
    assert L.guess_details(rows, 2, 0) == {"lot": 1, "expires": 2}


def test_data_columns_for_the_menus_of_the_preview():
    assert L.data_columns(FILE, 1) == [
        {"index": 0, "letter": "A", "title": "Antitelo"}, {"index": 1, "letter": "B", "title": "Klon"},
        {"index": 2, "letter": "C", "title": "Proizvođač"}, {"index": 3, "letter": "D", "title": "Lot"},
        {"index": 4, "letter": "E", "title": "Rok trajanja"}]
    plain = [["ER", "SP1", "", "0012"], ["PR", "", "", "0034"], ["CD3"]]
    assert L.data_columns(plain) == [                                     # no title row: the first value stands in
        {"index": 0, "letter": "A", "title": "ER"}, {"index": 1, "letter": "B", "title": "SP1"},
        {"index": 3, "letter": "D", "title": "0012"}]                     # the empty column C is left out
    titled = [["Antitelo", "Klon", "Napomena"], ["ER", "SP1", ""], ["PR", "", ""]]
    assert [c["title"] for c in L.data_columns(titled, 1)] == ["Antitelo", "Klon"]     # nothing under „Napomena”
    assert L.data_columns([], 0) == [] and L.data_columns(titled, 3) == []


def test_rows_from_reads_the_cells_of_each_antibody():
    assert L.rows_from(FILE, 0, 1, ALL_FOUR) == [
        {"name": "ER", "clone": "SP1", "maker": "Roche", "lot": "0012", "expires": "30.09.2027."},
        {"name": "Ki-67", "clone": "MIB-1", "maker": "Dako", "lot": "K-77", "expires": "2027-06"},
        {"name": "CD3", "clone": "", "maker": "", "lot": "", "expires": ""},
        {"name": "PR", "clone": "", "maker": "", "lot": "", "expires": ""}]
    assert L.rows_from(FILE, 0, 1) == [{"name": "ER"}, {"name": "Ki-67"}, {"name": "CD3"}, {"name": "PR"}]
    assert L.rows_from(FILE, 0, 1, {"lot": 3, "clone": None}) == [
        {"name": "ER", "lot": "0012"}, {"name": "Ki-67", "lot": "K-77"}, {"name": "CD3", "lot": ""},
        {"name": "PR", "lot": ""}]
    # rows shorter than the table, numbering in front of a name, a row number instead of a name
    rows = [["1. ER", "SP1", "A1"], ["2) PR"], ["3", "x", "y"], ["", "1E2", "B1"], ["- CD3", "2GV6"]]
    assert L.rows_from(rows, 0, 0, {"clone": 1, "lot": 2, "maker": 0, "expires": 7}) == [
        {"name": "ER", "clone": "SP1", "lot": "A1"}, {"name": "PR"}, {"name": "CD3", "clone": "2GV6"}]
    assert L.rows_from(rows, 5, 0, {"clone": 1}) == [] and L.rows_from([], 0) == []


def test_rows_from_keeps_the_first_row_of_a_name_and_marks_other_data():
    rows = [["ER", "A1", "SP1"], ["PR", "B1", ""], ["er", "A2", "SP1"], ["PR", "B1", ""], ["PR", "", ""],
            ["1. ER", "A1", ""], ["CD3", "", ""], ["CD3", "", ""]]
    assert L.rows_from(rows, 0, 0, {"lot": 1, "clone": 2}) == [
        {"name": "ER", "lot": "A1", "clone": "SP1", "more": True},        # a row for every vial: lot A2 too
        {"name": "PR", "lot": "B1", "clone": ""},                         # repeated with the same or with nothing
        {"name": "CD3", "lot": "", "clone": ""}]
    assert L.rows_from(rows, 0, 0) == [{"name": "ER"}, {"name": "PR"}, {"name": "CD3"}]
    late = [["ER", ""], ["ER", "A2"]]                                     # the first row is empty, a later one is not
    assert L.rows_from(late, 0, 0, {"lot": 1}) == [{"name": "ER", "lot": "", "more": True}]


# ---------------------------------------------------------------- import: what it would do, and doing it
def _prepared(stocked):
    db, u, abs_ = stocked
    db.lab.set_antibody_details(abs_["ER"], u["imu"], clone="SP1", lot="A1", expires="31.03.2027.")
    db.lab.set_antibody_active(abs_["CD3"], False, u["imu"])
    return db, u, abs_


ITEMS = [{"name": "ER", "clone": "SP1", "lot": "A2", "expires": "30.09.2027."},        # another lot
         {"name": "pr", "clone": "1E2"},                                                # on the list, gets a klon
         {"name": "HER2", "lot": "", "clone": " "},                                     # on the list, empty cells
         {"name": "CD3", "lot": "C9"},                                                  # was removed, returns
         {"name": "Nov", "maker": "Dako", "expires": "sutra", "lot": "L" * 61},         # new, two cells left out
         {"name": "X" * 61, "lot": "Z1", "expires": "sutra"},                           # too long to be a name
         {"name": "ER", "lot": "A3"},                                                   # repeats: the first row counts
         {"name": "  "}, {"clone": "bez naziva"}]


def test_check_antibody_rows_says_what_an_import_would_do(stocked):
    db, _u, _abs = _prepared(stocked)
    stamp = db.lab.stamp()
    assert db.lab.check_antibody_rows(ITEMS) == [
        {"name": "ER", "state": "listed", "details": {"clone": "SP1", "lot": "A2", "expires": "2027-09-30"},
         "update": True, "was": {"lot": "A1", "expires": "2027-03-31"}, "notes": []},
        {"name": "pr", "state": "listed", "details": {"clone": "1E2"}, "update": True, "was": {}, "notes": []},
        {"name": "HER2", "state": "listed", "details": {}, "update": False, "was": {}, "notes": []},
        {"name": "CD3", "state": "removed", "details": {"lot": "C9"}, "update": True, "was": {}, "notes": []},
        {"name": "Nov", "state": "new", "details": {"maker": "Dako"}, "update": False, "was": {},
         "notes": ["lot je predugačak", "rok trajanja „sutra” nije prepoznat kao datum"]},
        {"name": "X" * 61, "state": "long", "details": {}, "update": False, "was": {}, "notes": []}]
    assert db.lab.stamp() == stamp                                        # a preview writes nothing
    assert db.lab.check_antibody_rows([]) == []


def test_check_antibody_rows_same_data_is_no_update_and_repeats_are_noted(stocked):
    db, _u, _abs = _prepared(stocked)
    same = db.lab.check_antibody_rows([{"name": "er", "clone": " SP1 ", "lot": "A1", "expires": "03/2027"}])
    assert same == [{"name": "er", "state": "listed", "details": {"clone": "SP1", "lot": "A1", "expires": "2027-03-31"},
                     "update": False, "was": {}, "notes": []}]
    [row] = db.lab.check_antibody_rows([{"name": "Nov", "lot": "N1", "more": True}])
    assert row["notes"] == ["u fajlu više puta, uzet je prvi red"] and row["details"] == {"lot": "N1"}
    [row] = db.lab.check_antibody_rows([{"name": "Y" * 61, "lot": "N1", "more": True}])
    assert row["notes"] == [] and row["state"] == "long"


def test_import_antibodies_adds_updates_and_skips(stocked):
    db, u, abs_ = _prepared(stocked)
    mark = db.lab.stamp()
    result = db.lab.import_antibodies(ITEMS, u["imu"])
    assert result == {"added": ["CD3", "Nov"], "updated": ["ER", "PR"], "skipped": ["HER2", "X" * 61]}
    assert data(db, abs_["ER"]) == ("SP1", None, "A2", "2027-09-30")
    assert data(db, abs_["PR"]) == ("1E2", None, None, None)
    assert data(db, abs_["HER2"]) == (None, None, None, None)
    assert data(db, abs_["CD3"]) == (None, None, "C9", None) and db.lab.antibody(abs_["CD3"])["active"] == 1
    assert data(db, S.antibodies(db)["Nov"]) == (None, "Dako", None, None)
    assert "X" * 61 not in S.antibodies(db) and "pr" not in S.antibodies(db)        # „pr” is the listed PR
    assert catalog_log(db, mark) == [
        ("antitelo: novi lot", "ER: lot A1, rok 31.03.2027. → lot A2, rok 30.09.2027."),
        ("antitelo: podaci izmenjeni", "PR: klon – → 1E2"),
        ("antitelo vraćeno na spisak", "CD3"), ("antitelo: novi lot", "CD3: bez lota → lot C9"),
        ("antitelo dodato", "Nov"), ("antitelo: podaci izmenjeni", "Nov: proizvođač – → Dako")]
    # the same file again changes nothing more
    stamp = db.lab.stamp()
    again = db.lab.import_antibodies(ITEMS, u["imu"])
    assert again == {"added": [], "updated": [], "skipped": ["ER", "PR", "HER2", "CD3", "Nov", "X" * 61]}
    assert db.lab.stamp() == stamp


def test_import_empty_cells_change_nothing_and_the_state_stays(stocked):
    db, u, abs_ = _prepared(stocked)
    db.lab.set_stock(abs_["ER"], "out", u["imu"])
    result = db.lab.import_antibodies([{"name": "ER", "clone": "", "maker": "Roche", "lot": "", "expires": ""}],
                                      u["imu"])
    assert result == {"added": [], "updated": ["ER"], "skipped": []}
    assert data(db, abs_["ER"]) == ("SP1", "Roche", "A1", "2027-03-31")   # only the filled cell was written
    assert stock(db, abs_["ER"]) == "out"                                  # a file does not make it available


def test_import_of_names_only_is_the_import_of_v034(lab):
    db, u = lab
    S.add_antibodies(db, u["imu"], ("ER",))
    result = db.lab.import_antibodies([{"name": "CD3"}, {"name": "er"}, {"name": "CD5"}, {"name": "cd3"}], u["imu"])
    assert result == {"added": ["CD3", "CD5"], "updated": [], "skipped": ["ER"]}
    assert [a["name"] for a in db.lab.antibodies()] == ["CD3", "CD5", "ER"]
    assert all(data(db, a["id"]) == (None, None, None, None) for a in db.lab.antibodies())


def test_import_name_added_on_another_computer_meanwhile_takes_its_data(lab, protocols):
    # the preview said „novo”; a colleague typed the same antibody before „Dodaj” was pressed
    db, u = lab
    other = CaseDB(db.path, protocols)
    try:
        other.lab.add_antibody("CD3", u["oba"])
    finally:
        other.conn.close()
    result = db.lab.import_antibodies([{"name": "cd3", "lot": "C1"}, {"name": "CD5", "lot": "C5"}], u["imu"])
    assert result == {"added": ["CD5"], "updated": ["CD3"], "skipped": []}
    assert {a["name"]: a["lot"] for a in db.lab.antibodies()} == {"CD3": "C1", "CD5": "C5"}


def test_import_is_one_transaction(stocked, monkeypatch):
    db, u, abs_ = _prepared(stocked)
    real, calls = db.lab._write_details, []

    def failing(old, new, user):
        calls.append(old["name"])
        if len(calls) == 2:
            raise sqlite3.OperationalError("disk I/O error")
        return real(old, new, user)
    monkeypatch.setattr(db.lab, "_write_details", failing)
    with pytest.raises(sqlite3.OperationalError):
        db.lab.import_antibodies(ITEMS, u["imu"])
    assert calls == ["ER", "PR"]
    assert data(db, abs_["ER"]) == ("SP1", None, "A1", "2027-03-31")      # the first row was taken back too
    assert "Nov" not in S.antibodies(db)


# ---------------------------------------------------------------- the preview of an import
def test_preview_picks_the_reagent_columns_and_shows_what_changes(stocked, dialogs):
    db, u, abs_ = stocked
    db.lab.set_antibody_details(abs_["ER"], u["imu"], clone="SP1", lot="A1", expires="31.03.2027.")
    db.lab.set_antibody_active(abs_["Ki-67"], False, u["imu"])
    db.lab.set_antibody_active(abs_["CD3"], False, u["imu"])
    d = dialogs.preview(db, [list(r) for r in FILE])
    assert not d.details_box.isHidden() and d.details_box.title() == "Podaci o reagensu u fajlu"
    assert {f: c.currentData() for f, c in d.detail.items()} == ALL_FOUR
    assert [d.detail["lot"].itemText(i) for i in range(d.detail["lot"].count())] == [
        "– nema –", "kolona B – Klon", "kolona C – Proizvođač", "kolona D – Lot",
        "kolona E – Rok trajanja"]
    assert [d.table.horizontalHeaderItem(j).text() for j in range(d.table.columnCount())] == [
        "Antitelo", "Šta će biti", "Klon", "Proizvođač", "Lot", "Rok trajanja"]
    assert table(d) == [
        ("ER", "menja podatke", "SP1", "Roche", "0012 (bilo: A1)", "30.09.2027. (bilo: 31.03.2027.)"),
        ("Ki-67", "vraća se na spisak", "MIB-1", "Dako", "K-77", "30.06.2027."),
        ("CD3", "vraća se na spisak", "", "", "", ""),
        ("PR", "već na spisku", "", "", "", "")]
    assert d.summary.text() == ("U fajlu: 4 · novih: 0 · vraća se na spisak: 2 · menja podatke: 1 · "
                                "već na spisku: 1")
    assert d.ok.text() == "Dodaj 2 i izmeni podatke za 1" and d.ok.isEnabled()
    assert d.items() == [
        {"name": "ER", "clone": "SP1", "maker": "Roche", "lot": "0012", "expires": "2027-09-30"},
        {"name": "Ki-67", "clone": "MIB-1", "maker": "Dako", "lot": "K-77", "expires": "2027-06-30"},
        {"name": "CD3"}]
    assert d.names() == ["Ki-67", "CD3"]
    # the row that changes nothing is grey, the others are not
    grey = [d.table.item(i, 0).foreground().color().name() == GREY for i in range(d.table.rowCount())]
    assert grey == [False, False, False, True]
    assert db.lab.antibody(abs_["ER"])["lot"] == "A1"                     # a preview writes nothing


def test_preview_column_set_to_nema_is_not_read(lab, dialogs):
    db, u = lab
    abs_ = S.add_antibodies(db, u["imu"], ("ER", "PR"))
    db.lab.set_antibody_details(abs_["ER"], u["imu"], clone="SP1", lot="A1", expires="31.03.2027.")
    d = dialogs.preview(db, [list(r) for r in FILE])
    d.detail["lot"].setCurrentIndex(0)                                    # „– nema –”
    assert [d.table.isColumnHidden(j) for j in range(6)] == [False, False, False, False, True, False]
    assert table(d)[0] == ("ER", "menja podatke", "SP1", "Roche", "30.09.2027. (bilo: 31.03.2027.)")
    assert d.items()[0] == {"name": "ER", "clone": "SP1", "maker": "Roche", "expires": "2027-09-30"}
    for field in ("maker", "expires"):
        d.detail[field].setCurrentIndex(0)
    assert table(d)[0] == ("ER", "već na spisku", "SP1")                   # the klon is the one already written
    assert d.summary.text() == "U fajlu: 4 · novih: 2 · već na spisku: 2"
    assert d.ok.text() == "Dodaj 2 na spisak"
    d.detail["clone"].setCurrentIndex(0)
    assert [d.table.isColumnHidden(j) for j in range(6)] == [False, False, True, True, True, True]
    assert d.items() == [{"name": "Ki-67"}, {"name": "CD3"}]


def test_preview_without_titles_the_user_picks_the_columns_and_the_pick_stays(lab, dialogs):
    db, _u = lab
    d = dialogs.preview(db, [["ER", "SP1", "A1"], ["PR", "1E2", "B1"], ["CD3", "2GV6", "C1"]])
    assert not d.details_box.isHidden()
    assert {f: c.currentData() for f, c in d.detail.items()} == dict.fromkeys(ALL_FOUR)     # nothing guessed
    assert [d.detail["clone"].itemText(i) for i in range(d.detail["clone"].count())] == [
        "– nema –", "kolona B – SP1", "kolona C – A1"]
    assert table(d) == [("ER", "novo"), ("PR", "novo"), ("CD3", "novo")]
    d.detail["clone"].setCurrentIndex(d.detail["clone"].findData(1))
    d.detail["lot"].setCurrentIndex(d.detail["lot"].findData(2))
    assert table(d) == [("ER", "novo", "SP1", "A1"), ("PR", "novo", "1E2", "B1"), ("CD3", "novo", "2GV6", "C1")]
    d.skip.setValue(1)                                                     # the first row is a title after all
    assert (d.detail["clone"].currentData(), d.detail["lot"].currentData()) == (1, 2)
    assert table(d) == [("PR", "novo", "1E2", "B1"), ("CD3", "novo", "2GV6", "C1")]
    assert d.items() == [{"name": "PR", "clone": "1E2", "lot": "B1"}, {"name": "CD3", "clone": "2GV6", "lot": "C1"}]
    assert d.ok.text() == "Dodaj 2 na spisak"


def test_preview_notes_what_is_left_out(lab, dialogs):
    db, _u = lab
    rows = [["Antitelo", "Lot", "Rok"], ["ER", "A1", "sutra"], ["PR", "B1", "31.12.2027."],
            ["PR", "B2", "31.12.2028."], ["CD3", "L" * 61, ""]]
    d = dialogs.preview(db, rows)
    assert table(d) == [
        ("ER", "novo · rok trajanja „sutra” nije prepoznat kao datum", "A1", ""),
        ("PR", "novo · u fajlu više puta, uzet je prvi red", "B1", "31.12.2027."),
        ("CD3", "novo · lot je predugačak", "", "")]
    assert d.items() == [{"name": "ER", "lot": "A1"}, {"name": "PR", "lot": "B1", "expires": "2027-12-31"},
                         {"name": "CD3"}]


def test_preview_button_says_what_will_happen(stocked, dialogs):
    db, u, abs_ = stocked
    db.lab.set_antibody_details(abs_["ER"], u["imu"], clone="SP1")
    only_changes = dialogs.preview(db, [["Antitelo", "Klon"], ["ER", "EP1"], ["PR", ""], ["CD3", "2GV6"]])
    assert table(only_changes) == [("ER", "menja podatke", "EP1 (bilo: SP1)"), ("PR", "već na spisku", ""),
                                   ("CD3", "menja podatke", "2GV6")]
    assert only_changes.summary.text() == "U fajlu: 3 · novih: 0 · menja podatke: 2 · već na spisku: 1"
    assert only_changes.ok.text() == "Izmeni podatke za 2" and only_changes.ok.isEnabled()
    nothing = dialogs.preview(db, [["Antitelo", "Klon"], ["ER", "SP1"], ["PR", ""], ["X" * 61, "y"]])
    assert table(nothing) == [("ER", "već na spisku", "SP1"), ("PR", "već na spisku", ""),
                              ("X" * 61, "predugačak naziv – preskače se", "")]
    assert nothing.summary.text() == "U fajlu: 3 · novih: 0 · već na spisku: 2 · predugačkih: 1"
    assert nothing.ok.text() == "Nema šta da se doda" and not nothing.ok.isEnabled() and nothing.items() == []


def test_preview_reagent_columns_only_for_one_sheet_and_one_column_of_names(lab, dialogs):
    db, _u = lab
    one_column = dialogs.preview(db, [["ER"], ["PR"]])
    assert one_column.details_box.isHidden() and one_column.items() == [{"name": "ER"}, {"name": "PR"}]
    d = dialogs.preview(db, [list(r) for r in FILE])
    assert not d.details_box.isHidden()
    d.column.setCurrentIndex(d.column.findData(None))                     # „sve kolone”: names all over the table
    assert d.details_box.isHidden() and all(d.table.isColumnHidden(j) for j in range(2, 6))
    assert {"name": "SP1"} in d.items() and all(set(i) == {"name"} for i in d.items())
    d.column.setCurrentIndex(d.column.findData(0))
    assert not d.details_box.isHidden() and d.items()[0]["lot"] == "0012"
    d.commas.setChecked(True)                                             # several names in a cell: no row of its own
    assert d.details_box.isHidden() and all(set(i) == {"name"} for i in d.items())
    d.commas.setChecked(False)
    assert not d.details_box.isHidden()
    both = dialogs.preview(db, [{"name": "Prvi", "rows": [list(r) for r in FILE]},
                                {"name": "Drugi", "rows": [["Antitelo", "Lot"], ["CD20", "C1"]]}])
    assert not both.details_box.isHidden()
    both.sheet.setCurrentIndex(both.sheet.findData(both.ALL))             # „svi listovi”
    assert both.details_box.isHidden()
    assert [i["name"] for i in both.items()] == ["ER", "Ki-67", "CD3", "PR", "CD20"]
    assert all(set(i) == {"name"} for i in both.items())


def test_import_file_with_reagent_columns_through_the_window(stocked, dialogs, boxes, tmp_path, monkeypatch):
    from sinoptik.ui.lab_window import ImportAntibodiesDialog
    db, u, abs_ = stocked
    said, _ = boxes
    db.lab.set_antibody_details(abs_["ER"], u["imu"], clone="SP1", lot="A1", expires="31.03.2027.")
    seen = []

    def exec_(self):
        seen.append((table(self), self.ok.text()))
        return 1
    monkeypatch.setattr(ImportAntibodiesDialog, "exec", exec_)
    f = workbook(tmp_path / "zalihe.xlsx", ("Antitela", [
        ("R.br.", "Antitelo", "Klon", "Proizvođač", "Lot", "Rok trajanja"),
        (1, "ER", "SP1", "Roche", "0012", date(2027, 9, 30)),             # a date cell, a lot typed as text
        (2, "Ki-67", "MIB-1", "Dako", 4411, "06/2027"),                    # a lot typed as a number
        (3, "Novo-1", None, None, None, None),
        (4, "PR", None, None, None, None)]))
    d = dialogs.antibodies(db, u["imu"])
    d.import_file(str(f))
    assert seen == [([("ER", "menja podatke", "SP1", "Roche", "0012 (bilo: A1)", "30.09.2027. (bilo: 31.03.2027.)"),
                      ("Ki-67", "menja podatke", "MIB-1", "Dako", "4411", "30.06.2027."),
                      ("Novo-1", "novo", "", "", "", ""),
                      ("PR", "već na spisku", "", "", "", "")], "Dodaj 1 i izmeni podatke za 2")]
    assert said["information"] == ["Dodato na spisak: 1.\nIzmenjeni podaci (klon, proizvođač, lot ili rok "
                                   "trajanja): 2."]
    assert data(db, abs_["ER"]) == ("SP1", "Roche", "0012", "2027-09-30")
    assert data(db, abs_["Ki-67"]) == ("MIB-1", "Dako", "4411", "2027-06-30")
    assert "Novo-1" in S.antibodies(db) and not said["warning"]
    row = next(r for r in table(d) if r[0] == "ER")
    assert row == ("ER", "dostupno", "SP1", "Roche", "0012", "30.09.2027.")       # the list behind shows it at once


def test_import_file_message_counts_only_what_happened(lab, dialogs, boxes, tmp_path, monkeypatch):
    from sinoptik.ui.lab_window import ImportAntibodiesDialog
    db, u = lab
    said, _ = boxes
    monkeypatch.setattr(ImportAntibodiesDialog, "exec", lambda self: 1)
    d = dialogs.antibodies(db, u["imu"])
    (tmp_path / "s.csv").write_text("Antitelo;Lot\nER;A1\nPR;\n", encoding="utf-8")
    d.import_file(str(tmp_path / "s.csv"))
    assert said["information"] == ["Dodato na spisak: 2."]
    (tmp_path / "s2.csv").write_text("Antitelo;Lot\nER;A2\nPR;\n", encoding="utf-8")
    d.import_file(str(tmp_path / "s2.csv"))
    assert said["information"][-1] == ("Dodato na spisak: 0.\nIzmenjeni podaci (klon, proizvođač, lot ili rok "
                                       "trajanja): 1.")
    assert {a["name"]: a["lot"] for a in db.lab.antibodies()} == {"ER": "A2", "PR": None}


# ---------------------------------------------------------------- the window „Antitela”
def _mixed(stocked):
    """ER expired · PR not available · HER2 pri kraju · Ki-67 expires in 14 days · CD10 off the list."""
    db, u, abs_ = stocked
    imu = u["imu"]
    db.lab.set_antibody_details(abs_["ER"], imu, lot="E1", expires="25.11.2026.")
    db.lab.set_stock(abs_["PR"], "out", imu)
    db.lab.set_stock(abs_["HER2"], "low", imu)
    db.lab.set_antibody_details(abs_["Ki-67"], imu, clone="MIB-1", maker="Dako", lot="K1", expires="10.12.2026.")
    db.lab.set_antibody_details(abs_["CD10"], imu, lot="X", expires="01.01.2026.")
    db.lab.set_antibody_active(abs_["CD10"], False, imu)
    return db, u, abs_


def test_window_shows_the_stock_of_every_antibody(stocked, dialogs):
    db, u, _abs = _mixed(stocked)
    d = dialogs.antibodies(db, u["imu"])
    assert d.windowTitle() == "Antitela"
    assert [d.table.horizontalHeaderItem(j).text() for j in range(d.table.columnCount())] == [
        "Antitelo", "Stanje", "Klon", "Proizvođač", "Lot", "Rok trajanja"]
    rows = {r[0]: r for r in table(d)}
    assert len(rows) == 15 and "CD10" not in rows
    assert rows["ER"] == ("ER", "istekao rok", "", "", "E1", "25.11.2026. (istekao)")
    assert rows["PR"] == ("PR", "nije trenutno dostupno", "", "", "", "")
    assert rows["HER2"] == ("HER2", "pri kraju", "", "", "", "")
    assert rows["Ki-67"] == ("Ki-67", "dostupno", "MIB-1", "Dako", "K1", "10.12.2026. (još 14 dana)")
    assert rows["CD3"] == ("CD3", "dostupno", "", "", "", "")
    assert d.count.text() == ("Na spisku: 15 · trenutno nedostupno: 1 · pri kraju: 1 · istekao rok: 1 · "
                              "rok ističe u narednih 30 dana: 1")
    # what the doctors cannot order is dark red; „pri kraju” and a date that is near are amber
    plain = colours(d, "CD3")[0]
    assert colours(d, "ER") == [DARK_RED] * 6 and colours(d, "PR") == [DARK_RED] * 6
    assert colours(d, "HER2") == [AMBER, AMBER, plain, plain, plain, plain]
    assert colours(d, "Ki-67") == [plain] * 5 + [AMBER]
    assert plain not in (DARK_RED, AMBER, GREY)
    d.show_removed.setChecked(True)
    rows = {r[0]: r for r in table(d)}
    assert rows["CD10"] == ("CD10", "uklonjeno sa spiska", "", "", "X", "01.01.2026. (istekao)")
    assert colours(d, "CD10") == [GREY] * 6
    assert d.count.text().startswith("Na spisku: 15 · ")                  # the removed one is not counted


def test_window_count_without_anything_to_look_at(stocked, dialogs):
    db, u, _abs = stocked
    d = dialogs.antibodies(db, u["imu"])
    assert d.count.text() == "Na spisku: 16 · trenutno nedostupno: 0"
    assert not d.only_alerts.isChecked()


def test_window_samo_upozorenja(stocked, dialogs):
    db, u, abs_ = _mixed(stocked)
    d = dialogs.antibodies(db, u["imu"])
    d.only_alerts.setChecked(True)
    assert [r[0] for r in table(d)] == ["ER", "HER2", "Ki-67", "PR"]
    d.filter.setText("er")                                                # the search works inside the warnings
    assert [r[0] for r in table(d)] == ["ER", "HER2"]
    d.filter.clear()
    d.show_removed.setChecked(True)                                       # a removed one is never a warning
    assert [r[0] for r in table(d)] == ["ER", "HER2", "Ki-67", "PR"]
    db.lab.set_stock(abs_["PR"], "ok", u["imu"])
    d.refresh()
    assert [r[0] for r in table(d)] == ["ER", "HER2", "Ki-67"]
    d.only_alerts.setChecked(False)
    assert len(table(d)) == 16
    opened = dialogs.antibodies(db, u["imu"], alerts_only=True)           # from the board's line „Reagensi: …”
    assert opened.only_alerts.isChecked() and [r[0] for r in table(opened)] == ["ER", "HER2", "Ki-67"]
    assert "istekao rok" in opened.only_alerts.toolTip() and "30 dana" in opened.only_alerts.toolTip()


def test_window_buttons_follow_the_selection(stocked, dialogs):
    db, u, _abs = _mixed(stocked)
    d = dialogs.antibodies(db, u["imu"])
    d.show_removed.setChecked(True)

    def enabled():
        return tuple(b.isEnabled() for b in (d.b_on, d.b_low, d.b_off, d.b_details))
    assert (d.b_on.text(), d.b_low.text(), d.b_off.text(), d.b_details.text()) == (
        "Dostupno", "Pri kraju", "Nije trenutno dostupno", "Podaci i lot…")
    assert enabled() == (False, False, False, False)                      # nothing selected
    for name, want in (("CD3", (False, True, True, True)), ("HER2", (True, False, True, True)),
                       ("PR", (True, True, False, True)),
                       ("ER", (False, True, True, True)),                 # expired: it needs a new lot first
                       ("CD10", (False, False, False, False))):          # off the list
        select(d, name)
        assert enabled() == want, name
    select(d, "CD3", "HER2")
    assert enabled() == (True, True, True, False)                         # the data of one antibody at a time
    select(d, "CD3", "CD10")
    assert enabled() == (False, True, True, False)


def test_window_buttons_set_the_state_of_every_selected_antibody(stocked, dialogs):
    db, u, abs_ = _mixed(stocked)
    d = dialogs.antibodies(db, u["imu"])
    select(d, "CD3", "PR", "HER2")
    d.b_low.click()
    assert [stock(db, abs_[n]) for n in ("CD3", "PR", "HER2")] == ["low", "low", "low"]
    assert {r[0]: r[1] for r in table(d)}["PR"] == "pri kraju"
    select(d, "CD3", "CD20")
    d.b_off.click()
    assert [stock(db, abs_[n]) for n in ("CD3", "CD20", "PR")] == ["out", "out", "low"]
    select(d, "CD3", "PR", "CD20", "CK7")
    d.b_on.click()
    assert [stock(db, abs_[n]) for n in ("CD3", "PR", "CD20", "CK7")] == ["ok"] * 4
    assert d.count.text() == ("Na spisku: 15 · trenutno nedostupno: 0 · pri kraju: 1 · istekao rok: 1 · "
                              "rok ističe u narednih 30 dana: 1")
    assert d.b_low.toolTip() and d.b_off.toolTip() and "dvoklik" in d.b_details.toolTip()


def test_window_state_buttons_as_a_technician_of_the_other_laboratory(stocked, dialogs, boxes):
    db, u, abs_ = stocked
    said, _ = boxes
    d = dialogs.antibodies(db, u["his"])                                  # only reachable by a mistake of the menu
    select(d, "CD3", "CD20")
    d.b_low.click()
    assert said["warning"] == ["Spisak antitela vodi Imunolab."]          # said once, not for every row
    assert stock(db, abs_["CD3"]) == "ok" and stock(db, abs_["CD20"]) == "ok"


def test_window_opens_podaci_i_lot_by_button_and_by_double_click(stocked, dialogs, monkeypatch):
    from sinoptik.ui.lab_window import AntibodyDetailsDialog
    db, u, abs_ = _mixed(stocked)
    opened = []

    def exec_(self):
        opened.append(self.antibody["name"])
        db.lab.set_antibody_details(self.antibody["id"], u["imu"], lot="NOVI")      # what „Sačuvaj” would do
        return 1
    monkeypatch.setattr(AntibodyDetailsDialog, "exec", exec_)
    d = dialogs.antibodies(db, u["imu"])
    d.show_removed.setChecked(True)
    select(d, "CD3")
    d.b_details.click()
    assert opened == ["CD3"] and {r[0]: r[4] for r in table(d)}["CD3"] == "NOVI"    # the list shows it at once
    select(d, "CD20")
    d.table.itemDoubleClicked.emit(d.table.item(d.table.currentRow(), 0))
    assert opened == ["CD3", "CD20"]
    select(d, "CD10")                                                     # off the list: nothing opens
    d.table.itemDoubleClicked.emit(d.table.item(0, 0))
    d.edit_details()
    select(d, "CD3", "CD20")
    d.edit_details()
    assert opened == ["CD3", "CD20"] and db.lab.antibody(abs_["CD10"])["lot"] == "X"


# ---------------------------------------------------------------- the window „Podaci i lot”
def closings(dialog) -> list:
    """How the dialog closes, as it happens: [] while it stays open, then [QDialog.Accepted] or [QDialog.Rejected].
    (result() alone cannot tell a dialog that was closed without saving from one that is still open.)"""
    codes = []
    dialog.finished.connect(codes.append)
    return codes


def _with_lot(stocked, **more):
    db, u, abs_ = stocked
    aid = abs_["Ki-67"]
    db.lab.set_antibody_details(aid, u["imu"], clone="MIB-1", maker="Dako", lot="A1", expires="31.03.2027.", **more)
    return db, u, aid


def test_details_window_shows_what_is_written(stocked, dialogs):
    db, u, aid = _with_lot(stocked, state="low")
    d = dialogs.details(db, u["imu"], db.lab.antibody(aid))
    assert d.windowTitle() == "Podaci i lot"
    assert (d.clone.text(), d.maker.text(), d.lot.text(), d.expires.text()) == ("MIB-1", "Dako", "A1", "31.03.2027.")
    assert d.state.currentData() == "low" and d.state.currentText() == "pri kraju"
    assert [d.state.itemText(i) for i in range(d.state.count())] == ["dostupno", "pri kraju",
                                                                     "nije trenutno dostupno"]
    assert (d.clone.maxLength(), d.maker.maxLength(), d.lot.maxLength()) == (60, 60, 60)
    assert d.expires_note.text() == "Ističe 31.03.2027." and d.hint.isHidden()
    assert d.ok.text() == "Sačuvaj"
    empty = dialogs.details(db, u["imu"], db.lab.antibody(S.antibodies(db)["CD3"]))
    assert (empty.clone.text(), empty.maker.text(), empty.lot.text(), empty.expires.text()) == ("", "", "", "")
    assert empty.state.currentData() == "ok"
    assert empty.expires_note.text() == "Bez roka trajanja: antitelo ne ističe."
    assert "03/2027" in empty.expires.placeholderText()


@pytest.mark.parametrize("typed, note", [
    ("", "Bez roka trajanja: antitelo ne ističe."),
    ("31.03.2027.", "Ističe 31.03.2027."), ("03/2027", "Ističe 31.03.2027."),
    ("10.12.2026", "Ističe 10.12.2026. (još 14 dana)"), ("27.11.2026.", "Ističe 27.11.2026. (još 1 dan)"),
    ("26.11.2026.", "Ističe danas, 26.11.2026."),
    ("25.11.2026.", "Rok je istekao 25.11.2026. Lekari mogu da naruče antitelo uz upozorenje, a narudžbenica nosi "
                    "oznaku „Istekao rok”."),
    ("sutra", "Datum nije prepoznat. Upišite ga kao dan.mesec.godina, npr. 31.03.2027."),
    ("31.02.2027.", "Datum nije prepoznat. Upišite ga kao dan.mesec.godina, npr. 31.03.2027."),
])
def test_details_window_says_what_the_typed_date_means(stocked, dialogs, typed, note):
    db, u, aid = _with_lot(stocked)
    d = dialogs.details(db, u["imu"], db.lab.antibody(aid))
    d.expires.setText(typed)
    assert d.expires_note.text() == note
    assert data(db, aid) == ("MIB-1", "Dako", "A1", "2027-03-31")         # nothing is written while typing


def test_details_window_reminds_of_the_state_when_a_new_lot_is_typed(stocked, dialogs):
    db, u, aid = _with_lot(stocked, state="out")
    d = dialogs.details(db, u["imu"], db.lab.antibody(aid))
    assert d.hint.isHidden()
    d.lot.setText("B2")
    assert not d.hint.isHidden() and d.hint.text() == (
        "Stanje je i dalje „nije trenutno dostupno”. Ako je novi lot stigao, izaberite „dostupno”.")
    d.state.setCurrentIndex(d.state.findData("ok"))
    assert d.hint.isHidden()
    d.state.setCurrentIndex(d.state.findData("out"))
    assert not d.hint.isHidden()
    d.lot.setText(" A1 ")                                                 # the lot that is written: nothing new
    assert d.hint.isHidden()
    d.lot.setText("")
    assert d.hint.isHidden()


def test_details_window_saves_the_first_lot_without_a_question(stocked, dialogs, boxes):
    from PySide6.QtWidgets import QDialog
    db, u, abs_ = stocked
    said, _ = boxes
    d = dialogs.details(db, u["imu"], db.lab.antibody(abs_["CD3"]))
    d.clone.setText(" 2GV6 ")
    d.maker.setText("Roche")
    d.lot.setText("  C-1 ")
    d.expires.setText("06/2027")
    d.state.setCurrentIndex(d.state.findData("low"))
    closed = closings(d)
    d.save()
    assert closed == [QDialog.Accepted] and said == {"information": [], "warning": [], "question": [],
                                                     "critical": []}
    assert data(db, abs_["CD3"]) == ("2GV6", "Roche", "C-1", "2027-06-30") and stock(db, abs_["CD3"]) == "low"


def test_details_window_asks_before_a_lot_is_replaced(stocked, dialogs, boxes):
    from PySide6.QtWidgets import QDialog, QMessageBox
    db, u, aid = _with_lot(stocked)
    said, reply = boxes
    d = dialogs.details(db, u["imu"], db.lab.antibody(aid))
    d.lot.setText("B2")
    d.expires.setText("30.09.2027.")
    reply["question"] = QMessageBox.No
    closed = closings(d)
    d.save()
    assert said["question"] == [
        "Antitelo „Ki-67” ima upisan lot A1 (rok 31.03.2027).\nZameniti ga lotom B2 (rok 30.09.2027)?\n\n"
        "Stari lot ostaje u dnevniku laboratorije i na narudžbenicama koje su njime završene."]
    assert closed == [] and data(db, aid) == ("MIB-1", "Dako", "A1", "2027-03-31")
    assert (d.lot.text(), d.expires.text()) == ("B2", "30.09.2027.")      # what was typed stays to be corrected
    reply["question"] = QMessageBox.Yes
    d.save()
    assert closed == [QDialog.Accepted] and data(db, aid) == ("MIB-1", "Dako", "B2", "2027-09-30")
    assert catalog_log(db)[-1] == ("antitelo: novi lot", "Ki-67: lot A1, rok 31.03.2027. → lot B2, rok 30.09.2027.")


def test_details_window_asks_before_a_lot_is_erased(stocked, dialogs, boxes):
    db, u, aid = _with_lot(stocked)
    said, _ = boxes
    d = dialogs.details(db, u["imu"], db.lab.antibody(aid))
    d.lot.setText("  ")
    d.expires.setText("")
    d.save()
    assert said["question"] == [
        "Antitelo „Ki-67” ima upisan lot A1 (rok 31.03.2027).\nObrisati lot?\n\n"
        "Stari lot ostaje u dnevniku laboratorije i na narudžbenicama koje su njime završene."]
    assert data(db, aid) == ("MIB-1", "Dako", None, None)


def test_details_window_no_question_when_the_lot_stays(stocked, dialogs, boxes):
    db, u, aid = _with_lot(stocked)
    said, _ = boxes
    d = dialogs.details(db, u["imu"], db.lab.antibody(aid))
    d.expires.setText("30.04.2027.")                                      # the date was mistyped
    d.clone.setText("MIB-5")
    d.lot.setText(" A1 ")
    d.save()
    assert said["question"] == [] and data(db, aid) == ("MIB-5", "Dako", "A1", "2027-04-30")
    db.lab.set_antibody_details(aid, u["imu"], clone="MIB-5", maker="Dako", lot="A1")      # a lot without a date
    d = dialogs.details(db, u["imu"], db.lab.antibody(aid))
    d.lot.setText("B2")
    d.save()
    assert said["question"][-1].startswith("Antitelo „Ki-67” ima upisan lot A1.\nZameniti ga lotom B2?\n\n")


def test_details_window_refuses_a_date_that_is_no_date(stocked, dialogs, boxes):
    db, u, aid = _with_lot(stocked)
    said, _ = boxes
    d = dialogs.details(db, u["imu"], db.lab.antibody(aid))
    d.lot.setText("B2")
    d.expires.setText("31.02.2027.")
    closed = closings(d)
    d.save()
    assert said["warning"] == ["Datum „31.02.2027.” nije prepoznat. Upišite ga kao dan.mesec.godina, "
                               "npr. 31.03.2027."]
    assert said["question"] == [] and closed == []                        # asked nothing, saved nothing, stays open
    assert d.expires.text() == "31.02.2027."
    assert data(db, aid) == ("MIB-1", "Dako", "A1", "2027-03-31")


def test_details_window_colleague_changed_the_antibody_meanwhile(stocked, dialogs, boxes):
    from PySide6.QtWidgets import QDialog
    db, u, aid = _with_lot(stocked)
    said, _ = boxes
    d = dialogs.details(db, u["imu"], db.lab.antibody(aid))
    db.lab.set_antibody_details(aid, u["oba"], clone="MIB-1", maker="Dako", lot="Z9", expires="31.12.2027.")
    d.clone.setText("MIB-5")
    d.state.setCurrentIndex(d.state.findData("out"))
    closed = closings(d)
    d.save()
    assert said["information"] == ["Podatke antitela „Ki-67” je u međuvremenu izmenio neko drugi – sada je: "
                                   "lot Z9, rok 31.12.2027. Pogledajte ih ponovo."]
    assert closed == [QDialog.Rejected]                                   # closes: the list behind shows the new data
    assert data(db, aid) == ("MIB-1", "Dako", "Z9", "2027-12-31") and stock(db, aid) == "ok"


def test_details_window_changes_the_state_only_when_it_was_changed_here(stocked, dialogs, boxes):
    db, u, aid = _with_lot(stocked)
    d = dialogs.details(db, u["imu"], db.lab.antibody(aid))
    db.lab.set_stock(aid, "out", u["oba"])                                # the colleague marked it meanwhile
    d.maker.setText("Agilent")
    d.save()
    assert data(db, aid)[1] == "Agilent" and stock(db, aid) == "out"       # his mark stays
    d = dialogs.details(db, u["imu"], db.lab.antibody(aid))
    d.state.setCurrentIndex(d.state.findData("ok"))
    d.save()
    assert stock(db, aid) == "ok"


def test_details_window_refusals_keep_it_open(stocked, dialogs, boxes, monkeypatch):
    from sinoptik.ui.lab_window import DB_AWAY
    db, u, aid = _with_lot(stocked)
    said, _ = boxes
    d = dialogs.details(db, u["his"], db.lab.antibody(aid))               # not his list
    d.clone.setText("MIB-5")
    closed = closings(d)
    d.save()
    assert said["warning"] == ["Spisak antitela vodi Imunolab."] and closed == []
    d = dialogs.details(db, u["imu"], db.lab.antibody(aid))
    closed = closings(d)

    def away(*a, **k):
        raise sqlite3.OperationalError("unable to open database file")
    monkeypatch.setattr(db.lab, "set_antibody_details", away)
    d.clone.setText("MIB-5")
    d.save()
    assert said["information"] == [DB_AWAY] and closed == []
    assert d.clone.text() == "MIB-5"                                      # what was typed is not lost


# ---------------------------------------------------------------- the line „Reagensi: …” on the board
def test_board_line_only_when_a_date_needs_a_look(stocked, boards):
    db, u, abs_ = stocked
    w = boards(db, u["imu"])
    assert w.stock_line.isHidden() and w.stock_text == "" and w.stock_line.text() == ""
    db.lab.set_stock(abs_["PR"], "out", u["imu"])                         # no date: the list shows it, not the line
    db.lab.set_stock(abs_["HER2"], "low", u["imu"])
    w.reload()
    assert w.stock_line.isHidden()
    db.lab.set_antibody_details(abs_["ER"], u["imu"], lot="E1", expires="25.11.2026.")
    w.reload()                                                            # the change itself makes the board reload
    assert not w.stock_line.isHidden() and w.stock_text == "Reagensi: 1 istekao"
    assert w.stock_line.text() == 'Reagensi: 1 istekao – <a href="#antitela">prikaži</a>'
    db.lab.set_antibody_details(abs_["CD3"], u["imu"], lot="C1", expires="10.12.2026.")
    db.lab.set_antibody_details(abs_["CD20"], u["imu"], lot="C2", expires="26.11.2026.")
    w.reload()
    assert w.stock_text == "Reagensi: 1 istekao, 2 ističu u narednih 30 dana"
    db.lab.set_antibody_details(abs_["ER"], u["imu"], lot="E2", expires="31.12.2027.")
    db.lab.set_stock(abs_["CD3"], "out", u["imu"])
    w.reload()
    assert w.stock_text == "Reagensi: 1 ističe u narednih 30 dana"
    db.lab.set_antibody_active(abs_["CD20"], False, u["imu"])
    w.reload()
    assert w.stock_line.isHidden() and w.stock_text == ""


def test_board_line_opens_the_list_with_only_the_warnings(stocked, boards):
    db, u, abs_ = stocked
    db.lab.set_antibody_details(abs_["ER"], u["imu"], lot="E1", expires="25.11.2026.")
    w = boards(db, u["imu"])
    w.stock_line.linkActivated.emit("#antitela")
    assert boards.opened == [True]
    w.a_antibodies.trigger()                                              # the menu opens the whole list
    assert boards.opened == [True, False]


def test_board_line_belongs_to_the_imunolab(stocked, boards):
    db, u, abs_ = stocked
    db.lab.set_antibody_details(abs_["ER"], u["imu"], lot="E1", expires="25.11.2026.")
    histo = boards(db, u["his"])
    assert histo.stock_line.isHidden() and histo.stock_text == ""
    both = boards(db, u["oba"])
    assert both.scope == "both" and both.stock_text == "Reagensi: 1 istekao"
    i = both.scope_box.findData("histo")
    both.scope_box.setCurrentIndex(i)
    both.scope_box.activated.emit(i)
    assert both.scope == "histo" and both.stock_line.isHidden()
    i = both.scope_box.findData("imuno")
    both.scope_box.setCurrentIndex(i)
    both.scope_box.activated.emit(i)
    assert not both.stock_line.isHidden() and both.stock_text == "Reagensi: 1 istekao"
    admin = boards(db, u["admin"], standalone=False)                      # the administrator's board
    assert admin.stock_text == "Reagensi: 1 istekao"


def test_board_line_goes_with_the_button_antitela(stocked, boards):
    """An account with neither laboratory has no button „Antitela…”, so it gets no line that opens that window.
    (The program does not make such a technician; a database edited by hand could hold one.)"""
    from dataclasses import replace
    db, u, abs_ = stocked
    db.lab.set_antibody_details(abs_["ER"], u["imu"], lot="E1", expires="25.11.2026.")
    w = boards(db, u["imu"])
    assert w.a_antibodies.isVisible() and w.stock_text == "Reagensi: 1 istekao"
    w = boards(db, replace(u["imu"], lab=""))
    assert L.user_labs(w.user) == () and not w.a_antibodies.isVisible()
    assert w.stock_line.isHidden() and w.stock_text == ""


def test_board_line_on_a_locked_board_has_no_link(stocked, boards):
    db, u, abs_ = stocked
    db.lab.set_antibody_details(abs_["ER"], u["imu"], lot="E1", expires="25.11.2026.")
    w = boards(db, u["imu"])
    w.lock("Tabla je zaključana.")
    assert w.locked and w.stock_line.text() == "Reagensi: 1 istekao" and not w.stock_line.isHidden()
    w.stock_line.linkActivated.emit("#antitela")
    w.show_antibodies(alerts_only=True)
    assert boards.opened == []                                            # the buttons wait for a sign-in


def test_board_line_changes_at_midnight(stocked, boards, clock):
    from datetime import timedelta
    db, u, abs_ = stocked
    db.lab.set_antibody_details(abs_["ER"], u["imu"], lot="E1", expires="26.11.2026.")
    w = boards(db, u["imu"])
    assert w.stock_text == "Reagensi: 1 ističe u narednih 30 dana"
    clock["now"] = "2026-11-27T00:00:05"
    w.reload()
    assert w.stock_text == "Reagensi: 1 ističe u narednih 30 dana"        # nothing changed in the register …
    w._shown_today = date.today() - timedelta(days=1)                     # … until the board sees the new day
    w.reload()
    assert w.stock_text == "Reagensi: 1 istekao"


# ---------------------------------------------------------------- the doctor's menu of antibodies
MENU = [ab(id=1, name="ER"), ab(id=2, name="Ki-67", low=1), ab(id=3, name="CD30", available=0),
        ab(id=4, name="CD20", expires="2026-11-25"), ab(id=5, name="PR", expires="2026-11-26"),
        ab(id=6, name="p53", low=1, expires="2026-11-25")]


def test_menu_marks_pri_kraju_and_greys_what_cannot_be_ordered(grids, clock):
    g = grids(MENU)
    assert [g.model.item(r).text() for r in range(g.model.rowCount())] == [
        "ER", "Ki-67 (pri kraju)", "CD30 (nije dostupno)", "CD20 (istekao rok 25.11.2026.)", "PR",
        "p53 (istekao rok 25.11.2026.)"]
    assert [can_pick(menu_item(g, i)) for i in range(1, 7)] == [True, True, False, True, True, True]
    plain = menu_item(g, 1).foreground().color().name()
    assert menu_item(g, 2).foreground().color().name() == plain           # „pri kraju” is not grey
    assert menu_item(g, 3).foreground().color().name() == _theme.TOKENS[_theme.LIGHT]["disabled"]   # only „nije dostupno” is grey
    assert {menu_item(g, i).foreground().color().name() for i in (4, 6)} == {AMBER}   # warning colour
    assert g.SUFFIXES == {"low": " (pri kraju)", "out": " (nije dostupno)", "expired": " (istekao rok)"}


def test_menu_pri_kraju_can_be_ordered_the_others_say_why_not(grids, clock):
    g = grids(MENU)
    g.set_picked([1, 2, 5])
    assert [c.currentText() for _n, c in g.rows] == ["ER", "Ki-67 (pri kraju)", "PR"]
    assert g.picked() == [1, 2, 5]
    g.set_picked([4, 6])                                                  # expired: can be chosen
    assert [c.currentText() for _n, c in g.rows] == ["CD20 (istekao rok 25.11.2026.)", "p53 (istekao rok 25.11.2026.)"]
    assert g.picked() == [4, 6]
    for aid, message in ((3, "Antitelo „CD30” trenutno nije dostupno."),):
        g.set_picked([1, aid])                                            # it ran out after it was chosen
        with pytest.raises(L.LabError) as e:
            g.picked()
        assert str(e.value) == message


@pytest.mark.parametrize("typed, want", [
    ("ki-67", [2]), ("Ki-67 (pri kraju)", [2]), ("  KI-67   (pri kraju) ", [2]), ("er", [1]), ("pr", [5]),
    ("cd20 (istekao rok)", [4]), ("CD20 (istekao rok 25.11.2026.)", [4])])
def test_menu_typed_name_with_or_without_the_mark(grids, clock, typed, want):
    g = grids(MENU)
    g.rows[0][1].setEditText(typed)
    assert g.picked() == want


@pytest.mark.parametrize("typed, message", [
    ("cd30", "Antitelo „CD30” trenutno nije dostupno."),
    ("CD30 (nije dostupno)", "Antitelo „CD30” trenutno nije dostupno."),
    ("Ki-67 (", "„Ki-67 (” nije na spisku antitela. Izaberite antitelo iz menija."),
    ("(pri kraju)", "„(pri kraju)” nije na spisku antitela. Izaberite antitelo iz menija."),
    ("Ki", "„Ki” nije na spisku antitela. Slični nazivi: Ki-67. Izaberite antitelo iz menija."),
])
def test_menu_typed_text_that_cannot_be_ordered(grids, clock, typed, message):
    g = grids(MENU)
    g.rows[0][1].setEditText(typed)
    with pytest.raises(L.LabError) as e:
        g.picked()
    assert str(e.value) == message


def test_menu_is_rebuilt_when_a_lot_expires_overnight(grids, clock):
    g = grids(MENU)
    g.set_picked([5, 1])
    first = g.model.item(0)
    g.set_antibodies([dict(a) for a in MENU])                             # the same list on the same day
    assert g.model.item(0) is first                                       # nothing is rebuilt under the user's hands
    clock["now"] = "2026-11-27T00:00:01"
    g.set_antibodies([dict(a) for a in MENU])                             # the same list, a day later
    assert menu_item(g, 5).text() == "PR (istekao rok 26.11.2026.)" and can_pick(menu_item(g, 5))
    assert [c.currentText() for _n, c in g.rows] == ["PR (istekao rok 26.11.2026.)", "ER"]   # the choice stays
    assert g.picked() == [5, 1]


def _choose_ihc(panel):
    i = next(i for i in range(panel.service.count())
             if (panel.service.itemData(i) or {}).get("name") == "Imunohistohemija")
    panel.service.setCurrentIndex(i)


def test_strip_orders_pri_kraju_and_an_expired_antibody_after_one_notice(stocked, strips, boxes):
    db, u, abs_ = stocked
    said, _ = boxes
    db.lab.set_stock(abs_["ER"], "low", u["imu"])
    db.lab.set_stock(abs_["PR"], "out", u["imu"])
    db.lab.set_antibody_details(abs_["HER2"], u["imu"], lot="H1", expires="25.11.2026.")
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    _choose_ihc(p)
    assert menu_item(p.grid, abs_["ER"]).text() == "ER (pri kraju)" and can_pick(menu_item(p.grid, abs_["ER"]))
    assert menu_item(p.grid, abs_["PR"]).text() == "PR (nije dostupno)"
    assert menu_item(p.grid, abs_["HER2"]).text() == "HER2 (istekao rok 25.11.2026.)"
    assert can_pick(menu_item(p.grid, abs_["HER2"]))
    assert p.note.text() == ("Antitelo koje nije dostupno je sivo u spisku, „(pri kraju)” znači da reagensa ima još "
                             "malo, a antitelo kome je istekao rok može da se naruči uz upozorenje. Kucanjem se "
                             "spisak sužava, a „+” dodaje sledeće antitelo. „Dodaj kalup” dodaje još jedan kalup "
                             "ovog slučaja sa njegovim antitelima.")
    p.block.setText("A1")
    p.grid.set_picked([abs_["ER"], abs_["Ki-67"]])
    p.send()
    [o] = db.lab.for_case(case["case_id"])
    assert [a["name"] for a in o["antibodies"]] == ["ER", "Ki-67"] and said["warning"] == []
    assert strips.notices == [] and o["expired"] == []                    # nothing expired: no notice
    db.lab.set_antibody_details(abs_["CD20"], u["imu"], lot="C1", expires="20.11.2026.")
    p.reload(force=True)
    _choose_ihc(p)                                                        # the strip is empty again after sending
    p.block.setText("A2")
    p.grid.set_picked([abs_["HER2"], abs_["ER"], abs_["CD20"]])
    strips.go = False                                                     # „Otkaži”: nothing is sent
    p.send()
    assert strips.notices == [[["HER2", "2026-11-25"], ["CD20", "2026-11-20"]]]
    assert len(db.lab.for_case(case["case_id"])) == 1
    assert [c.currentText() for _n, c in p.grid.rows][0] == "HER2 (istekao rok 25.11.2026.)"   # still entered
    strips.go = True                                                      # „Pošalji”
    p.send()
    assert len(strips.notices) == 2                                       # one notice per order, not per antibody
    assert said["warning"] == []
    new = next(x for x in db.lab.for_case(case["case_id"]) if x["block"] == "A2")
    assert new["expired"] == [["HER2", "2026-11-25"], ["CD20", "2026-11-20"]]


def test_strip_menu_follows_the_laboratory_and_the_calendar(stocked, strips, clock):
    db, u, abs_ = stocked
    db.lab.set_antibody_details(abs_["Ki-67"], u["imu"], lot="K1", expires="26.11.2026.")
    case = S.new_case(db, u["pat"])
    p = strips(db, u["pat"], case)
    _choose_ihc(p)
    p.reload()
    assert menu_item(p.grid, abs_["Ki-67"]).text() == "Ki-67"
    db.lab.set_stock(abs_["ER"], "low", u["imu"])                         # the laboratory marks it meanwhile
    p.reload()
    assert menu_item(p.grid, abs_["ER"]).text() == "ER (pri kraju)"
    clock["now"] = "2026-11-27T07:30:00"                                  # the program stayed open overnight
    p.reload()                                                            # nothing changed in the register
    assert menu_item(p.grid, abs_["Ki-67"]).text() == "Ki-67 (istekao rok 26.11.2026.)"
    assert can_pick(menu_item(p.grid, abs_["Ki-67"]))
    db.lab.set_antibody_details(abs_["Ki-67"], u["imu"], lot="K2", expires="31.12.2027.")
    p.reload()
    assert menu_item(p.grid, abs_["Ki-67"]).text() == "Ki-67" and can_pick(menu_item(p.grid, abs_["Ki-67"]))


# ---------------------------------------------------------------- the register window
def test_registry_window_exports_the_second_sheet(stocked, boxes, tmp_path, qapp, monkeypatch):
    from openpyxl import load_workbook
    from sinoptik.ui.lab_orders import LabRegistryDialog
    db, u, abs_ = stocked
    said, _ = boxes
    monkeypatch.setattr(L, "_now", lambda: f"{date.today().isoformat()}T10:15:00")     # the window starts at this month
    case = S.new_case(db, u["pat"], "1234/26", "0012345")
    db.lab.set_antibody_details(abs_["ER"], u["imu"], clone="SP1", lot="0012")
    oid = S.order(db, u["pat"], S.IHC, case, block="A1", antibodies=[abs_["ER"], abs_["PR"]])
    db.lab.take(oid, u["imu"])
    db.lab.finish(oid, u["imu"])
    S.order(db, u["pat"], ("histo", S.BLOCK_VIEW), case, block="A1")
    d = LabRegistryDialog(db)
    try:
        assert d.table.rowCount() == 2 and len(d.antibody_rows) == 2
        assert d.antibody_header[:6] == ["PH broj", "ID pacijenta", "Kalup", "Antitelo", "Klon", "Lot"]
        path = tmp_path / "evidencija"
        d.export(str(path))
        assert said["information"] == [f"Sačuvano: {path}.xlsx\nRedova: 2.\nList „Antitela”: 2."]
        wb = load_workbook(f"{path}.xlsx")
        try:
            assert wb.sheetnames == ["Evidencija laboratorije", "Antitela"]
            assert [[c.value for c in row][:6] for row in wb["Antitela"].iter_rows(min_row=2)] == [
                ["1234/26", "0012345", "A1", "ER", "SP1", "0012"], ["1234/26", "0012345", "A1", "PR", None, None]]
        finally:
            wb.close()
        from PySide6.QtWidgets import QLabel
        assert any("list „Antitela”" in w.text() for w in d.findChildren(QLabel))
    finally:
        d.close()
        d.deleteLater()


def test_registry_window_without_antibody_orders_says_only_the_rows(stocked, boxes, tmp_path, monkeypatch):
    from openpyxl import load_workbook
    from sinoptik.ui.lab_orders import LabRegistryDialog
    db, u, _abs = stocked
    said, _ = boxes
    monkeypatch.setattr(L, "_now", lambda: f"{date.today().isoformat()}T10:15:00")
    S.order(db, u["pat"], ("histo", S.BLOCK_VIEW), S.new_case(db, u["pat"]), block="A1")
    d = LabRegistryDialog(db)
    try:
        d.export(str(tmp_path / "e.xlsx"))
        assert said["information"] == [f"Sačuvano: {tmp_path / 'e.xlsx'}\nRedova: 1."]
        wb = load_workbook(tmp_path / "e.xlsx")
        try:
            assert wb.sheetnames == ["Evidencija laboratorije", "Antitela"] and wb["Antitela"].max_row == 1
        finally:
            wb.close()
    finally:
        d.close()
        d.deleteLater()


# ---------------------------------------------------------------- v0.46: an expired antibody can be ordered
def _expired_order(stocked):
    db, u, abs_ = stocked
    db.lab.set_antibody_details(abs_["HER2"], u["imu"], lot="H1", expires="25.11.2026.")
    db.lab.set_antibody_details(abs_["ER"], u["imu"], lot="E1", expires="31.12.2027.")
    case = S.new_case(db, u["pat"])
    return S.order(db, u["pat"], S.IHC, case, block="A1", antibodies=[abs_["ER"], abs_["HER2"]])


def test_expired_mark_on_the_board_card_and_the_technician_is_not_asked_again(stocked, boards, boxes):
    from PySide6.QtWidgets import QLabel
    db, u, abs_ = stocked
    said, _ = boxes
    oid = _expired_order(stocked)
    w = boards(db, u["imu"])
    card = next(c for col in w.columns.values() for c in col.cards if c.order["id"] == oid)
    [mark] = [lb for lb in card.findChildren(QLabel) if lb.objectName() == "labExpired"]
    assert mark.text() == "<b>Istekao rok: HER2 (25.11.2026.)</b>"
    db.lab.take(oid, u["imu"])                                            # processed as any other order
    db.lab.finish(oid, u["imu"])
    o = db.lab.get(oid)
    assert o["status"] == "done" and o["expired"] == [["HER2", "2026-11-25"]]
    assert [a["lot"] for a in o["antibodies"]] == ["E1", "H1"]
    assert said["question"] == [] and said["warning"] == []


def test_card_without_expired_antibodies_has_no_mark(stocked, boards):
    from PySide6.QtWidgets import QLabel
    db, u, abs_ = stocked
    case = S.new_case(db, u["pat"])
    oid = S.order(db, u["pat"], S.IHC, case, block="A1", antibodies=[abs_["ER"]])
    w = boards(db, u["imu"])
    card = next(c for col in w.columns.values() for c in col.cards if c.order["id"] == oid)
    assert not [lb for lb in card.findChildren(QLabel) if lb.objectName() == "labExpired"]
    assert "Istekao rok" not in L.order_html(db.lab.get(oid))


def test_expired_mark_on_the_printed_order(stocked):
    db, u, abs_ = stocked
    html = L.order_html(db.lab.get(_expired_order(stocked)))
    assert "<td width='24%' valign='top'>Istekao rok:</td><td valign='top'><b>HER2 (25.11.2026.)</b></td>" in html


def test_expired_mark_in_the_doctors_overview(stocked, tmp_path, boxes):
    import sinoptik.ui.lab_orders as LO
    db, u, abs_ = stocked
    oid = _expired_order(stocked)
    w = S.fake_window(db, u["pat"], tmp_path)
    d = LO.LabOverviewDialog(w)
    try:
        row = next(i for i, o in enumerate(d._rows) if o["id"] == oid)
        cell = d.table.item(row, 3)
        assert cell.text().endswith(" · Istekao rok: HER2 (25.11.2026.)")
        assert cell.foreground().color().name() == AMBER
    finally:
        d.close()
        w.close()


def test_expired_helpers():
    rows = [ab(name="A"), ab(name="B", expires="2026-11-25"), ab(name="C", expires="2026-11-26"),
            ab(name="D", expires="2026-11-01", available=0), ab(name="E", expires="2026-11-20", low=1)]
    assert L.expired_of(rows, TODAY) == [["B", "2026-11-25"], ["E", "2026-11-20"]]
    assert L.expired_list([["B", "2026-11-25"], ["E", "2026-11-20"]]) == "B (25.11.2026.), E (20.11.2026.)"
    assert L.expired_line({"expired": []}) == "" and L.expired_line({}) == ""
    assert L.expired_notice([["CD30", "2026-10-31"]]) == (
        "Reagensu je istekao rok trajanja: CD30 (31.10.2026.). Narudžbenica se može poslati, laboratorija će "
        "videti oznaku.")


def test_ask_expired_is_one_box_with_send_and_cancel(qapp, monkeypatch):
    import sinoptik.ui.lab_orders as LO
    from PySide6.QtWidgets import QMessageBox
    seen, press = [], {"text": "Pošalji"}

    def exec_(box):
        buttons = {b.text(): b for b in box.buttons()}
        seen.append((box.windowTitle(), box.text(), sorted(buttons)))
        buttons[press["text"]].click()
        return 0
    monkeypatch.setattr(QMessageBox, "exec", exec_)
    assert LO.ask_expired(None, []) is True and seen == []               # nothing expired: no box
    two = [["CD30", "2026-10-31"], ["ER", "2026-11-01"]]
    assert LO.ask_expired(None, two) is True
    press["text"] = "Otkaži"
    assert LO.ask_expired(None, two) is False
    assert seen[0] == ("Istekao rok antitela", L.expired_notice(two), ["Otkaži", "Pošalji"]) and len(seen) == 2


def test_pathologist_gets_the_notice_again_when_confirming(stocked, strips, clock):
    import sinoptik.ui.lab_orders as LO
    db, u, abs_ = stocked
    db.lab.set_antibody_details(abs_["ER"], u["imu"], lot="E1", expires="25.11.2026.")
    case = S.new_case(db, u["pat"])
    rez = strips(db, u["rez"], case)
    _choose_ihc(rez)
    rez.block.setText("A1")
    rez.grid.set_picked([abs_["ER"], abs_["PR"]])
    rez.send()
    assert strips.notices == [[["ER", "2026-11-25"]]]                     # the resident, when proposing
    [p] = db.lab.for_case(case["case_id"])
    assert p["status"] == "proposed" and p["expired"] == []
    pat = strips(db, u["pat"], case)
    strips.go = False
    assert pat.desk.confirm(p) is False and db.lab.get(p["id"])["status"] == "proposed"
    strips.go = True
    assert pat.desk.confirm(db.lab.get(p["id"])) is True
    assert len(strips.notices) == 3
    o = db.lab.get(p["id"])
    assert o["status"] == "ordered" and o["expired"] == [["ER", "2026-11-25"]]
