"""L8: tissue processor reagent rotation – stations and limits per processor (Administrator), runs and actions on
stations booked append-only by technicians, counters replayed from the log (runs, cassettes, days since fresh
reagent), rotation of a group, cancel of a run, the counter on the entry point of the lab window, history with Excel,
the cassettes of the day only as a suggestion, nothing blocking lab work."""
import os
from datetime import date, timedelta

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import reagent_rotation as R  # noqa: E402
from sinoptik.db import SCHEMA_VERSION  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402


@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("rot") / "base.db", protocols)


@pytest.fixture
def lab(base, protocols, tmp_path):
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    db.conn.close()


def _processor(db, u, name="Leica ASP300"):
    """A processor with formalin, three alcohols 100 % in one group, xylene and paraffin."""
    did = db.lab.add_device(name, "other", "SN-1", "", u["admin"])
    ids = {}
    for n, reagent, grp, runs, cas, days in ((1, "Formalin 10%", None, None, None, 7),
                                            (2, "Alkohol 100%", "Alkohol 100%", 10, None, None),
                                            (3, "Alkohol 100%", "Alkohol 100%", 10, None, None),
                                            (4, "Alkohol 100%", "Alkohol 100%", 10, None, None),
                                            (5, "Ksilol", None, None, 500, None),
                                            (6, "Parafin", None, 20, None, 30)):
        ids[n] = R.add_station(db.conn, did, u["admin"], n, reagent, grp, runs, cas, days)
    return did, ids


def _by_number(db, did, today=None):
    return {s["number"]: s for s in R.state(db.conn, did, today)}


# ---------------------------------------------------------------- tables, processors, stations
def test_tables_without_a_new_schema_number(lab):
    db, _ = lab
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 22
    names = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master")}
    assert {"rot_stations", "rot_log"} <= names
    R.create(db.conn)


def test_a_device_with_stations_is_a_processor(lab):
    db, u = lab
    stainer = db.lab.add_device("Stainer 1", "stainer", "", "", u["admin"])
    other = db.lab.add_device("Procesor B", "other", "", "", u["admin"])
    assert [c["id"] for c in R.candidates(db.conn)] == [other] and R.processors(db.conn) == []
    with pytest.raises(R.RotationError, match="Stainer"):
        R.add_station(db.conn, stainer, u["admin"], 1, "Formalin")
    did, ids = _processor(db, u)
    assert [p["id"] for p in R.processors(db.conn)] == [did]
    assert [c["id"] for c in R.candidates(db.conn)] == [other]
    assert [s["number"] for s in R.stations(db.conn, did)] == [1, 2, 3, 4, 5, 6]
    assert R.groups(db.conn, did) == ["Alkohol 100%"]


def test_only_the_administrator_edits_stations(lab):
    db, u = lab
    did, ids = _processor(db, u)
    for who in ("his", "pat"):
        with pytest.raises(R.RotationError, match="administrator"):
            R.add_station(db.conn, did, u[who], 7, "Ksilol")
        with pytest.raises(R.RotationError, match="administrator"):
            R.edit_station(db.conn, ids[1], u[who], 1, "Formalin", max_days=5)
    with pytest.raises(R.RotationError, match="već postoji"):
        R.add_station(db.conn, did, u["admin"], 3, "Ksilol")
    with pytest.raises(R.RotationError, match="Upišite reagens"):
        R.add_station(db.conn, did, u["admin"], 7, "  ")
    with pytest.raises(R.RotationError, match="Granica"):
        R.add_station(db.conn, did, u["admin"], 7, "Ksilol", max_runs="x")
    R.edit_station(db.conn, ids[1], u["admin"], 1, "Formalin 10%", max_days=5)
    assert R.stations(db.conn, did)[0]["max_days"] == 5
    R.set_station_active(db.conn, ids[5], u["admin"], False)
    assert 5 not in _by_number(db, did)
    R.set_station_active(db.conn, ids[5], u["admin"], True)
    kinds = [r["kind"] for r in R.history(db.conn, did)]
    assert kinds[:3] == ["station_on", "station_off", "station_edit"] and kinds.count("station_add") == 6


def test_technicians_book_doctors_do_not(lab):
    db, u = lab
    did, ids = _processor(db, u)
    with pytest.raises(R.RotationError, match="tehničari"):
        R.book_run(db.conn, did, u["pat"], program="P1", cassettes=10)
    R.book_run(db.conn, did, u["his"], program="P1", cassettes=10)
    R.book_run(db.conn, did, u["imu"], program="P1", cassettes=5)
    R.book_run(db.conn, did, u["admin"], program="P1", cassettes=5)
    with pytest.raises(R.RotationError, match="kasetica"):
        R.book_run(db.conn, did, u["his"], cassettes=-1)
    empty = db.lab.add_device("Prazan", "other", "", "", u["admin"])
    with pytest.raises(R.RotationError, match="nema podešene stanice"):
        R.book_run(db.conn, empty, u["his"], cassettes=1)
    h = R.history(db.conn, did)[0]
    assert h["by_user"] == "admin" and h["by_name"] and h["host"] and h["at"]


# ---------------------------------------------------------------- counters
def test_runs_and_cassettes_count_on_every_station_until_a_change(lab):
    db, u = lab
    did, ids = _processor(db, u)
    for n in (40, 60):
        R.book_run(db.conn, did, u["his"], program="Biopsije", cassettes=n)
    st = _by_number(db, did)
    assert all(s["runs"] == 2 and s["cassettes"] == 100 for s in st.values())
    R.change(db.conn, ids[5], u["his"], lot="X-77", expiry="2027-06-30")
    R.book_run(db.conn, did, u["his"], program="Biopsije", cassettes=30)
    st = _by_number(db, did)
    assert (st[5]["runs"], st[5]["cassettes"], st[5]["lot"], st[5]["expiry"]) == (1, 30, "X-77", "2027-06-30")
    assert (st[1]["runs"], st[1]["cassettes"]) == (3, 130)
    R.topup(db.conn, ids[6], u["his"], "pola litre")
    st = _by_number(db, did)
    assert st[6]["topups"] == 1 and st[6]["runs"] == 3                 # a top-up changes no counter
    assert R.programs(db.conn, did) == ["Biopsije"]


def test_limits_mark_stations_and_count_on_the_entry(lab):
    db, u = lab
    did, ids = _processor(db, u)
    for _ in range(9):
        R.book_run(db.conn, did, u["his"], cassettes=10)
    st = _by_number(db, did)
    assert st[2]["status"] == R.NEAR and st[6]["status"] == R.OK and R.over_count(db.conn) == 0
    R.book_run(db.conn, did, u["his"], cassettes=500)
    st = _by_number(db, did)
    assert st[2]["status"] == R.OVER and st[2]["reasons"] == ["ciklusa 10/10"]
    assert st[5]["status"] == R.OVER and st[5]["reasons"] == ["kasetica 590/500"]
    assert R.over_count(db.conn) == 4                                     # three alcohols and the xylene
    later = date.today() + timedelta(days=8)
    st = _by_number(db, did, later)
    assert st[1]["status"] == R.OVER and st[1]["reasons"] == ["dana 8/7"]
    R.change(db.conn, ids[1], u["his"], expiry=(date.today() - timedelta(days=1)).isoformat())
    st = _by_number(db, did)
    assert st[1]["status"] == R.OVER and "istekao" in st[1]["reasons"][0]  # an expired reagent counts too


def test_rotation_moves_the_bottles_forward(lab):
    db, u = lab
    did, ids = _processor(db, u)
    R.book_run(db.conn, did, u["his"], cassettes=10)
    R.change(db.conn, ids[4], u["his"], lot="L-4")             # station 4 fresh: 0 runs
    R.book_run(db.conn, did, u["his"], cassettes=20)
    R.change(db.conn, ids[3], u["his"], lot="L-3")
    R.book_run(db.conn, did, u["his"], cassettes=5)
    st = _by_number(db, did)
    assert [st[n]["runs"] for n in (2, 3, 4)] == [3, 1, 2]
    with pytest.raises(R.RotationError, match="bar dve"):
        R.rotate(db.conn, did, "Ksilol", u["his"])
    R.rotate(db.conn, did, "Alkohol 100%", u["his"], lot="NOVI", expiry="2027-01-31")
    st = _by_number(db, did)
    assert [st[n]["runs"] for n in (2, 3, 4)] == [1, 2, 0]                # 2 discarded, 3→2, 4→3, fresh in 4
    assert (st[2]["lot"], st[3]["lot"], st[4]["lot"], st[4]["expiry"]) == ("L-3", "L-4", "NOVI", "2027-01-31")
    assert st[5]["runs"] == 3                                             # other stations untouched
    assert R.history(db.conn, did)[0]["grp"] == "Alkohol 100%"


def test_cancel_a_run_appends_and_deletes_nothing(lab):
    db, u = lab
    did, ids = _processor(db, u)
    keep = R.book_run(db.conn, did, u["his"], cassettes=10)
    wrong = R.book_run(db.conn, did, u["his"], cassettes=99)
    with pytest.raises(R.RotationError, match="razlog"):
        R.cancel_run(db.conn, wrong, u["his"], " ")
    R.cancel_run(db.conn, wrong, u["his"], "upisano dva puta")
    with pytest.raises(R.RotationError, match="već storniran"):
        R.cancel_run(db.conn, wrong, u["his"], "opet")
    with pytest.raises(R.RotationError, match="samo upisan ciklus"):
        R.cancel_run(db.conn, ids[1], u["his"], "x")
    st = _by_number(db, did)
    assert st[1]["runs"] == 1 and st[1]["cassettes"] == 10
    hist = R.history(db.conn, did)
    assert {r["id"] for r in hist} >= {keep, wrong} and next(r for r in hist if r["id"] == wrong)["cancelled"]
    rows = R.history_rows(hist)
    assert rows[0][1] == "Storno ciklusa" and rows[0][8].startswith(f"ciklus br. {wrong}: upisano dva puta")
    assert any(r[1] == "Ciklus (stornirano)" for r in rows)


def test_cassettes_suggestion_only_when_labels_are_recorded(lab):
    db, u = lab
    assert R.cassettes_suggestion(db.conn) is None                        # no labels (or no table): nothing
    with db.conn:                                                         # the table is RFZO 4b's (v0.95.0)
        db.conn.execute("CREATE TABLE IF NOT EXISTS label_prints (number TEXT, kind TEXT, code TEXT, slide INTEGER, stain TEXT,"
                        " by_user TEXT, host TEXT, at TEXT)")
        today = date.today().isoformat()
        db.conn.executemany("INSERT INTO label_prints VALUES (?,?,?,0,'',NULL,NULL,?)",
                            [("1/26", "kasetica", "000001", today + "T08:00:00"),
                             ("1/26", "kasetica", "000002", today + "T08:00:00"),
                             ("1/26", "plocica", "000001", today + "T08:05:00"),
                             ("2/26", "kasetica", "000001", "2020-01-01T08:00:00")])
    assert R.cassettes_suggestion(db.conn) == 2
    did, _ = _processor(db, u)
    assert R.state(db.conn, did)[0]["runs"] == 0                          # a suggestion never books


def test_excel_history_and_state(lab, tmp_path):
    db, u = lab
    did, ids = _processor(db, u)
    R.book_run(db.conn, did, u["his"], program="Noćni", cassettes=12)
    R.change(db.conn, ids[1], u["his"], lot="F-1")
    path = tmp_path / "r.xlsx"
    R.to_xlsx(path, db.conn, did)
    from openpyxl import load_workbook
    wb = load_workbook(path)
    hist, st = wb["Istorija"], wb["Stanje stanica"]
    assert hist.cell(1, 1).value.endswith("Leica ASP300") and hist.cell(2, 2).value == "Radnja"
    assert hist.cell(3, 2).value == "Zamenjen reagens" and hist.cell(3, 7).value == "F-1"
    assert st.max_row == 2 + 6 and st.cell(3, 2).value == "Formalin 10%"


# ---------------------------------------------------------------- the windows (Qt)
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_entry_point_and_counter_in_the_lab_window(lab, qapp):
    from sinoptik.ui import reagent_rotation as UI
    from sinoptik.ui.lab_window import LabWindow
    db, u = lab
    boards = []
    try:
        w = LabWindow(db, u["his"], standalone=False)
        boards.append(w)
        UI.update_counter(w, force=True)
        assert w.a_rotation.isVisible() and w.a_rotation.text() == UI.ENTRY + "…"
        imu = LabWindow(db, u["imu"], standalone=False)
        boards.append(imu)
        UI.update_counter(imu, force=True)
        assert not imu.a_rotation.isVisible()                             # no processors at the Imunolab bench
        did, ids = _processor(db, u)
        for _ in range(10):
            R.book_run(db.conn, did, u["his"], cassettes=1)
        UI.update_counter(w)                                              # the stamp changed: reread
        assert w.a_rotation.text() == f"{UI.ENTRY} (3)…"
        actions = w.findChildren(type(w.a_rotation))
        assert w.a_rotation in actions
    finally:
        for b in boards:
            b.close()


def test_window_books_and_marks(lab, qapp, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
    from sinoptik.ui import reagent_rotation as UI
    db, u = lab
    did, ids = _processor(db, u)
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    d = UI.RotationDialog(db, u["his"])
    assert d.proc.currentData() == did and d.table.rowCount() == 6
    assert d.add_proc_btn.isHidden() and d.stations_btn.isHidden()       # the technician books, does not edit

    def run_exec(dlg):
        dlg.program.setCurrentText("Biopsije")
        dlg.cassettes.setValue(10)
        return 1 if not getattr(run_exec, "done", False) and not setattr(run_exec, "done", True) else 0
    monkeypatch.setattr(UI.RunDialog, "exec", run_exec)
    for _ in range(10):
        run_exec.done = False
        d.book_run()
    assert d.state[1]["runs"] == 10 and d.state[1]["status"] == R.OVER
    assert "na granici ili preko: 3" in d.summary.text()
    d.table.selectRow(1)
    assert d.change_btn.isEnabled() and d.rotate_btn.isEnabled()
    assert d.nc_btn.isHidden() == (UI._nonconformance() is None)

    def reagent_exec(dlg):
        if getattr(reagent_exec, "done", False):
            return 0
        reagent_exec.done = True
        dlg.lot.setText("NOVI")
        return 1
    monkeypatch.setattr(UI.ReagentDialog, "exec", reagent_exec)
    d.rotate()
    assert [s["runs"] for s in d.state[1:4]] == [10, 10, 0] and d.state[3]["lot"] == "NOVI"
    d.history.selectRow(1)                                               # the last run (the rotation is row 0)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("greška", True))
    assert d.cancel_btn.isEnabled()
    d.cancel_run()
    assert d.state[0]["runs"] == 9 and d.hist[0]["kind"] == "cancel"
    path = tmp_path / "p.xlsx"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))
    d.export()
    assert path.is_file() and not warned
    d.close()


def test_administrator_adds_a_processor_and_stations(lab, qapp, monkeypatch):
    from PySide6.QtWidgets import QInputDialog, QMessageBox
    from sinoptik.ui import reagent_rotation as UI
    db, u = lab
    did = db.lab.add_device("Tissue-Tek VIP", "other", "", "", u["admin"])
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    d = UI.RotationDialog(db, u["admin"])
    assert not d.empty.isHidden() and not d.add_proc_btn.isHidden()
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: ("Tissue-Tek VIP", True))
    added = []

    def stations_exec(sd):
        def station_exec(dlg):
            if added:
                return 0
            dlg.reagent.setCurrentText("Formalin 10%")
            dlg.limits["max_days"].setValue(7)
            added.append(1)
            return 1
        monkeypatch.setattr(UI.StationDialog, "exec", station_exec)
        sd.add()
        assert sd.table.rowCount() == 1
        return 0
    monkeypatch.setattr(UI.StationsDialog, "exec", stations_exec)
    d.add_processor()
    assert d.proc.currentData() == did and d.empty.isHidden() and d.table.rowCount() == 1
    s = R.stations(db.conn, did)[0]
    assert (s["number"], s["reagent"], s["max_days"], s["max_runs"]) == (1, "Formalin 10%", 7, None)
    d.close()


def test_nonconformance_from_the_rotation_log_keeps_its_source(lab):
    """„Procesor tkiva” is a source of the non-conformance log (v0.105.0), so a record opened here keeps it."""
    from sinoptik import nonconformance as N
    db, u = lab
    kid = next(k["id"] for k in N.kinds(db.conn) if k["active"])
    r = N.get(db.conn, N.record(db.conn, u["his"], kid, "histo", description="Ksilol zamenjen kasno",
                                source="processor"))
    assert r["source"] == "processor" and N.SOURCES["processor"] == "Procesor tkiva"
