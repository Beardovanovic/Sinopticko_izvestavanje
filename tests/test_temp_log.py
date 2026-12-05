"""L4 „Temperature”: the laboratory's temperature log (sinoptik/temp_log.py, sinoptik/ui/temp_log.py).

Covers: the tables made at every start without a schema bump, and their live-refresh triggers; measuring points set
by the Administrator only (a device of „Aparati…” linked by id, its name read from that list; ranges; humidity for a
room only; retired, deleted when never read); the benches each level enters; readings (time and user saved, the
limits kept with the reading, „Preduzeta mera” required out of range, a same-day correction kept as superseded,
today only); due and missing readings (working days, every day, weekly); the monthly sheet (missing days, out of
range rows, corrections, a retired point), its page, its Excel workbook and the sign-off „Pregledao/la”; the
Administrator's pick-list; the entry window, the board's „Temperature…” and badge, the points window and the
sheet window.

The day is fixed (a Wednesday) so that the tests do not depend on the day they run on."""
import os
from datetime import date, datetime, time, timedelta

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import live  # noqa: E402
from sinoptik import temp_log as T  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

WED = date(2026, 12, 2)           # a Wednesday
SAT = date(2026, 12, 5)


@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("temp") / "base.db", protocols)


@pytest.fixture
def clock(monkeypatch):
    """temp_log's today and now: a fixed day, one minute later at every write."""
    state = {"day": WED, "t": time(8, 0)}

    class FakeDate(date):
        @classmethod
        def today(cls):
            d = state["day"]
            return cls(d.year, d.month, d.day)

    def now():
        t = datetime.combine(state["day"], state["t"]) + timedelta(minutes=1)
        state["t"] = t.time()
        return t.isoformat(timespec="seconds")

    def go(day, hour=8):
        state["day"], state["t"] = day, time(hour, 0)
    monkeypatch.setattr(T, "date", FakeDate)
    monkeypatch.setattr(T, "_now", now)
    state["go"] = go
    return state


@pytest.fixture
def lab(base, protocols, tmp_path, clock):
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    try:
        db.conn.close()
    except Exception:  # noqa: BLE001
        pass


def _fridge(db, u, **kw):
    args = dict(name="Frižider za antitela", kind="frizider", bench="imuno", t_min=2, t_max=8)
    args.update(kw)
    return T.add_point(db.conn, u["admin"], **args)


# ---------------------------------------------------------------- tables
def test_tables_without_a_schema_bump_and_live_triggers(lab):
    db, _u = lab
    tables = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"temp_points", "temp_readings", "temp_signoffs"} <= tables
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 22
    triggers = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert {"live_temp_points_insert", "live_temp_readings_insert", "live_temp_signoffs_insert"} <= triggers
    before = live.counters(db.conn)[live.LAB]
    _fridge(db, _u)
    assert live.counters(db.conn)[live.LAB] == before + 1


def test_reopened_database_keeps_everything(lab, protocols):
    db, u = lab
    pid = _fridge(db, u)
    T.record(db.conn, u["imu"], pid, "4,5")
    path = db.conn.execute("PRAGMA database_list").fetchone()[2]
    db.conn.close()
    db2 = CaseDB(path, protocols)
    assert [p["label"] for p in T.points(db2.conn)] == ["Frižider za antitela"]
    assert T.readings(db2.conn, pid, "2026-12-01", "2026-12-31")[0]["value"] == 4.5
    db2.conn.close()


# ---------------------------------------------------------------- points
def test_only_the_administrator_sets_points(lab):
    db, u = lab
    for who in ("imu", "his", "pat"):
        with pytest.raises(T.TempError, match="nije dozvoljeno"):
            T.add_point(db.conn, u[who], name="X", kind="frizider", bench="imuno", t_min=2, t_max=8)
    pid = _fridge(db, u)
    with pytest.raises(T.TempError):
        T.set_point_active(db.conn, pid, False, u["imu"])
    with pytest.raises(T.TempError):
        T.set_actions(db.conn, ["x"], u["imu"])


def test_point_fields_are_checked(lab):
    db, u = lab
    with pytest.raises(T.TempError, match="naziv"):
        _fridge(db, u, name="  ")
    with pytest.raises(T.TempError, match="manja od najviše"):
        _fridge(db, u, t_min=8, t_max=2)
    with pytest.raises(T.TempError, match="nije broj"):
        _fridge(db, u, t_min="četiri")
    with pytest.raises(T.TempError, match="radno mesto"):
        _fridge(db, u, bench="nm")
    with pytest.raises(T.TempError, match="vrstu"):
        _fridge(db, u, kind="sauna")
    with pytest.raises(T.TempError, match="i najnižu i najvišu"):
        _fridge(db, u, name="Sala", kind="prostorija", t_min=18, t_max=25, h_min=30)
    # humidity only for a room: dropped for a fridge
    pid = _fridge(db, u, h_min=30, h_max=70)
    p = T.point(db.conn, pid)
    assert p["h_min"] is None and p["humidity_label"] == "" and p["range_label"] == "2 do 8 °C"
    room = T.add_point(db.conn, u["admin"], name="Sala za sečenje", kind="prostorija", bench="histo", t_min="18",
                       t_max="25,5", h_min=30, h_max=70)
    assert T.point(db.conn, room)["humidity_label"] == "30 do 70 %"
    assert T.point(db.conn, room)["range_label"] == "18 do 25,5 °C"
    assert T.point(db.conn, room)["frequency"] == "workdays"


def test_a_device_of_the_list_is_linked_not_typed_again(lab):
    db, u = lab
    dev = db.lab.add_device("Termostat Leica EG", "other", user=u["his"])
    pid = T.add_point(db.conn, u["admin"], name="ignored", kind="parafin", bench="histo", device_id=dev,
                      t_min=56, t_max=62)
    p = T.point(db.conn, pid)
    assert p["name"] is None and p["device_id"] == dev and p["label"] == "Termostat Leica EG"
    db.lab.edit_device(dev, "Termostat za parafin 1", "other", user=u["his"])
    assert T.point(db.conn, pid)["label"] == "Termostat za parafin 1"        # read from the list, live
    with pytest.raises(T.TempError, match="nije na spisku"):
        T.add_point(db.conn, u["admin"], kind="parafin", bench="histo", device_id=999, t_min=56, t_max=62)


def test_retired_and_deleted_points(lab):
    db, u = lab
    pid = _fridge(db, u)
    other = _fridge(db, u, name="Frižider 2")
    T.record(db.conn, u["imu"], pid, "5")
    assert T.remove_point(db.conn, pid, u["admin"]) == "retired"
    assert T.remove_point(db.conn, other, u["admin"]) == "deleted"
    assert T.points(db.conn) == []
    assert [p["active"] for p in T.points(db.conn, active_only=False)] == [0]
    with pytest.raises(T.TempError, match="nije više u upotrebi"):
        T.record(db.conn, u["imu"], pid, "5")
    T.set_point_active(db.conn, pid, True, u["admin"])
    assert [p["id"] for p in T.points(db.conn)] == [pid]


def test_benches_of_each_level(lab):
    _db, u = lab
    assert T.user_benches(u["imu"]) == ("imuno", "gross")
    assert T.user_benches(u["his"]) == ("histo", "gross")
    assert T.user_benches(u["oba"]) == ("histo", "imuno", "gross")
    assert T.user_benches(u["admin"]) == tuple(T.BENCHES)
    assert T.user_benches(u["pat"]) == () and T.user_benches(u["rez"]) == ()


# ---------------------------------------------------------------- readings
def test_a_reading_saves_time_user_and_its_limits(lab):
    db, u = lab
    pid = _fridge(db, u)
    rid = T.record(db.conn, u["imu"], pid, "4,5", host="LAB-PC")
    r = db.conn.execute("SELECT * FROM temp_readings WHERE id=?", (rid,)).fetchone()
    assert (r["day"], r["value"], r["by_user"], r["by_name"], r["host"], r["out_of_range"]) == \
        ("2026-12-02", 4.5, "imu", "Mara Marković", "LAB-PC", 0)
    assert r["at"].startswith("2026-12-02T08:") and (r["t_min"], r["t_max"]) == (2, 8)
    # a later change of the range never changes the history
    T.edit_point(db.conn, pid, u["admin"], name="Frižider za antitela", kind="frizider", bench="imuno", t_min=5,
                 t_max=8)
    r = db.conn.execute("SELECT * FROM temp_readings WHERE id=?", (rid,)).fetchone()
    assert (r["t_min"], r["out_of_range"]) == (2, 0)


def test_out_of_range_needs_an_action_and_never_blocks(lab):
    db, u = lab
    pid = _fridge(db, u)
    with pytest.raises(T.TempError, match="Preduzeta mera"):
        T.record(db.conn, u["imu"], pid, "9,1")
    assert T.readings(db.conn, pid, "2026-12-01", "2026-12-31") == []
    T.record(db.conn, u["imu"], pid, "9,1", action="  Ponovljeno   merenje ")
    r = T.readings(db.conn, pid, "2026-12-01", "2026-12-31")[0]
    assert (r["out_of_range"], r["action"]) == (1, "Ponovljeno merenje")
    # an action typed for a value in range is not kept
    other = _fridge(db, u, name="Frižider 2")
    T.record(db.conn, u["imu"], other, "4", action="nešto")
    assert T.readings(db.conn, other, "2026-12-01", "2026-12-31")[0]["action"] is None
    # the edges belong to the range
    edge = _fridge(db, u, name="Frižider 3")
    T.record(db.conn, u["imu"], edge, "8")
    assert T.readings(db.conn, edge, "2026-12-01", "2026-12-31")[0]["out_of_range"] == 0


def test_room_humidity(lab):
    db, u = lab
    room = T.add_point(db.conn, u["admin"], name="Sala", kind="prostorija", bench="histo", t_min=18, t_max=25,
                       h_min=30, h_max=70)
    with pytest.raises(T.TempError, match="vlažnost"):
        T.record(db.conn, u["his"], room, "21")
    with pytest.raises(T.TempError, match="Preduzeta mera"):
        T.record(db.conn, u["his"], room, "21", "75")
    T.record(db.conn, u["his"], room, "21", "75", "Uključen odvlaživač")
    r = T.readings(db.conn, room, "2026-12-01", "2026-12-31")[0]
    assert (r["humidity"], r["out_of_range"], r["h_max"]) == (75, 1, 70)
    no_h = T.add_point(db.conn, u["admin"], name="Hodnik", kind="prostorija", bench="histo", t_min=18, t_max=25)
    T.record(db.conn, u["his"], no_h, "20", "99")                   # no humidity range: humidity not kept
    assert T.readings(db.conn, no_h, "2026-12-01", "2026-12-31")[0]["humidity"] is None


def test_a_correction_keeps_the_old_value(lab):
    db, u = lab
    pid = _fridge(db, u)
    first = T.record(db.conn, u["imu"], pid, "9,1", action="Ponovljeno merenje")
    assert T.record(db.conn, u["imu"], pid, "9,1", action="Ponovljeno merenje") is None     # nothing changed
    second = T.record(db.conn, u["oba"], pid, "4,1")
    rows = T.readings(db.conn, pid, "2026-12-02", "2026-12-02")
    assert [(r["id"], r["value"], r["superseded_by"], r["corrects"]) for r in rows] == \
        [(first, 9.1, second, None), (second, 4.1, None, first)]
    assert [r["value"] for r in T.readings(db.conn, pid, "2026-12-02", "2026-12-02", current_only=True)] == [4.1]
    sheet = T.month_sheet(db.conn, f"point:{pid}", "2026-12")
    row = sheet["points"][0]["rows"][1]
    assert row["reading"]["value"] == 4.1 and row["status"] == "ok"
    assert T.row_cells(row)["ispravke"] == "ispravljeno; ranije 9,1 °C u 08:02 (Mara Marković)"


def test_only_today_and_only_own_benches(lab, clock):
    db, u = lab
    imuno = _fridge(db, u)
    gross = T.add_point(db.conn, u["admin"], name="Frižider za uzorke", kind="frizider", bench="gross", t_min=2,
                        t_max=8)
    with pytest.raises(T.TempError, match="Imunolab"):
        T.record(db.conn, u["his"], imuno, "4")
    with pytest.raises(T.TempError, match="samo današnje"):
        T.record(db.conn, u["imu"], imuno, "4", day="2026-12-01")
    with pytest.raises(T.TempError, match="nije dozvoljeno"):
        T.record(db.conn, u["pat"], imuno, "4")
    with pytest.raises(T.TempError, match="nije broj"):
        T.record(db.conn, u["imu"], imuno, "4.5.1")
    with pytest.raises(T.TempError, match="nije moguća"):
        T.record(db.conn, u["imu"], imuno, "450")
    with pytest.raises(T.TempError, match="Upišite temperaturu"):
        T.record(db.conn, u["imu"], imuno, " ")
    T.record(db.conn, u["his"], gross, "4")                  # Makroskopija: every technician
    T.record(db.conn, u["imu"], gross, "5")
    assert [r["by_user"] for r in T.readings(db.conn, gross, "2026-12-02", "2026-12-02", True)] == ["imu"]


def test_parse_and_format():
    assert T.parse_number("−18,5") == -18.5 and T.parse_number("4.5 °C") == 4.5 and T.parse_number("") is None
    assert T.fmt(-18.0) == "−18 °C" and T.fmt(4.5) == "4,5 °C"
    assert T.fmt(55, "%") == "55 %" and T.fmt(None) == ""
    assert T.month_text("2026-12") == "decembar 2026."


# ---------------------------------------------------------------- due and missing
def test_due_and_missing(lab, clock):
    db, u = lab
    work = _fridge(db, u)
    daily = _fridge(db, u, name="Zamrzivač", kind="zamrzivac", t_min=-25, t_max=-15, frequency="daily")
    weekly = _fridge(db, u, name="Kupatilo", kind="kupatilo", t_min=40, t_max=47, frequency="weekly")
    T.add_point(db.conn, u["admin"], name="Histolab frižider", kind="frizider", bench="histo", t_min=2, t_max=8)
    assert {p["id"] for p in T.missing(db.conn, u["imu"])} == {work, weekly, daily}
    assert len(T.missing(db.conn, u["admin"])) == 4
    T.record(db.conn, u["imu"], weekly, "44")
    T.record(db.conn, u["imu"], work, "5")
    assert [p["id"] for p in T.missing(db.conn, u["imu"])] == [daily]
    assert T.badge_text(1) == "Temperature: 1 nije upisano" and T.badge_text(0) == ""
    clock["go"](date(2026, 12, 3))                           # Thursday: the weekly point was read this week
    assert {p["id"] for p in T.missing(db.conn, u["imu"])} == {work, daily}
    items = {p["id"]: p for p in T.today_list(db.conn, u["imu"])}
    assert items[weekly]["due"] is False and items[weekly]["missing"] is False
    clock["go"](SAT)                                         # Saturday: only the point read every day
    assert [p["id"] for p in T.missing(db.conn, u["imu"])] == [daily]
    clock["go"](date(2026, 12, 7))                           # Monday: a new week
    assert {p["id"] for p in T.missing(db.conn, u["imu"])} == {work, daily, weekly}


# ---------------------------------------------------------------- the monthly sheet
def test_month_sheet_marks_missing_days_out_of_range_and_signs_off(lab, clock):
    db, u = lab
    clock["go"](date(2026, 11, 30))
    pid = _fridge(db, u)
    clock["go"](date(2026, 12, 1))
    T.record(db.conn, u["imu"], pid, "5")
    clock["go"](date(2026, 12, 3))
    T.record(db.conn, u["imu"], pid, "9", action="Vrata zatvorena / podešen termostat")
    clock["go"](date(2026, 12, 4))
    sheet = T.month_sheet(db.conn, f"point:{pid}", "2026-12")
    part = sheet["points"][0]
    status = {r["day"]: r["status"] for r in part["rows"]}
    assert status["2026-12-01"] == "ok" and status["2026-12-02"] == "missing" and status["2026-12-03"] == "out"
    assert status["2026-12-04"] == "pending" and status["2026-12-05"] == "none" and status["2026-12-31"] == "none"
    assert part["counts"] == {"readings": 2, "out": 1, "missing": 1}
    cells = T.row_cells(part["rows"][2])
    assert cells["datum"] == "03.12.2026. čet" and cells["status"] == "van opsega"
    assert cells["vrednost"] == "9 °C" and cells["mera"] == "Vrata zatvorena / podešen termostat"
    assert T.row_cells(part["rows"][1])["status"] == "nije upisano"
    nov = T.month_sheet(db.conn, f"point:{pid}", "2026-11")
    assert nov["points"][0]["counts"]["missing"] == 1        # 30 Nov, the day the point was made
    html = T.sheet_html(sheet)
    assert "van opsega" in html and "nije upisano" in html and "Pregledao/la: ____" in html
    # sign-off: the Administrator only, once, not for a month to come
    with pytest.raises(T.TempError, match="nije dozvoljeno"):
        T.sign_off(db.conn, u["imu"], f"point:{pid}", "2026-12")
    with pytest.raises(T.TempError, match="nije počeo"):
        T.sign_off(db.conn, u["admin"], f"point:{pid}", "2027-01")
    T.sign_off(db.conn, u["admin"], f"point:{pid}", "2026-11")
    with pytest.raises(T.TempError, match="već pregledan"):
        T.sign_off(db.conn, u["admin"], f"point:{pid}", "2026-11")
    nov = T.month_sheet(db.conn, f"point:{pid}", "2026-11")
    assert nov["signoff"]["by_name"] == "dr Ana Admin"
    assert "Pregledao/la: dr Ana Admin, 04.12.2026." in T.sheet_html(nov)


def test_bench_sheet_and_a_retired_point(lab, clock):
    db, u = lab
    clock["go"](date(2026, 11, 2))
    a = _fridge(db, u)
    b = _fridge(db, u, name="Frižider 2")
    c = _fridge(db, u, name="Frižider 3")
    T.record(db.conn, u["imu"], b, "4")
    T.set_point_active(db.conn, b, False, u["admin"])
    T.set_point_active(db.conn, c, False, u["admin"])
    T.add_point(db.conn, u["admin"], name="Histo", kind="frizider", bench="histo", t_min=2, t_max=8)
    clock["go"](WED)
    nov = T.month_sheet(db.conn, "bench:imuno", "2026-11")
    assert [p["point"]["id"] for p in nov["points"]] == [a, b]  # c: retired and never read
    assert nov["label"] == "Imunolab"
    dec = T.month_sheet(db.conn, "bench:imuno", "2026-12")
    assert [p["point"]["id"] for p in dec["points"]] == [a]
    retired = {r["day"]: r["status"] for r in nov["points"][1]["rows"]}
    assert retired["2026-11-03"] == "none"                  # a retired point is never missing
    with pytest.raises(T.TempError):
        T.month_sheet(db.conn, "bench:nm", "2026-11")


def test_excel_export(lab, clock, tmp_path):
    from openpyxl import load_workbook
    db, u = lab
    clock["go"](date(2026, 12, 1))
    a = _fridge(db, u)
    _fridge(db, u, name="Frižider [2]: rezerva")
    T.record(db.conn, u["imu"], a, "9,5", action="Prijavljeno servisu")
    clock["go"](WED)
    sheet = T.month_sheet(db.conn, "bench:imuno", "2026-12")
    path = tmp_path / T.export_name(sheet)
    assert path.name == "Temperature Imunolab 2026-12.xlsx"
    T.export_xlsx(sheet, path)
    wb = load_workbook(path)
    assert wb.sheetnames == ["Frižider -2-- rezerva", "Frižider za antitela"]      # sorted by name
    ws = wb["Frižider za antitela"]
    assert ws["A1"].value == "Temperature – Imunolab, decembar 2026."
    header = [c.value for c in ws[5]]
    assert header[:4] == ["Datum", "Dan", "Temperatura (°C)", "Vlažnost (%)"]
    first = [c.value for c in ws[6]]
    assert first[0] == "01.12.2026." and first[2] == 9.5 and first[6] == "van opsega" and first[7] == \
        "Prijavljeno servisu"
    assert ws.cell(6, 1).font.bold
    assert [c.value for c in ws[7]][6] == "još nije upisano"
    assert ws.max_row == 5 + 31 + 2
    assert ws.cell(ws.max_row, 1).value.startswith("Pregledao/la:")


def test_the_pick_list(lab):
    db, u = lab
    assert T.actions(db.conn) == list(T.DEFAULT_ACTIONS)
    assert T.set_actions(db.conn, "Ponovljeno merenje\n\n  Pozvan   servis \nponovljeno merenje", u["admin"]) == \
        ["Ponovljeno merenje", "Pozvan servis"]
    assert T.actions(db.conn) == ["Ponovljeno merenje", "Pozvan servis"]


# ---------------------------------------------------------------- windows
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def said(monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    out = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: out.append(a[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: out.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    return out


def test_entry_window_warns_asks_for_an_action_and_saves(lab, qapp, said):
    from sinoptik.ui import temp_log as TU
    db, u = lab
    pid = _fridge(db, u)
    other = _fridge(db, u, name="Frižider 2")
    T.add_point(db.conn, u["admin"], name="Histo", kind="frizider", bench="histo", t_min=2, t_max=8)
    d = TU.EntryDialog(db, u["imu"])
    assert [r.p["id"] for r in d.rows] == [other, pid]      # by name; the Histolab point is not hers
    assert not d.points_btn.isVisibleTo(d)                  # the technician does not set points
    rows = {r.p["id"]: r for r in d.rows}
    row = rows[pid]
    assert row.state.text() == "nije upisano" and not row.action.isEnabled()
    row.value.setText("9,1")
    d._check(row)
    assert row.value.property("tone") == "warn" and row.action.isEnabled()
    assert "van opsega" in row.state.text()
    rows[other].value.setText("4")
    assert d.save() is False and "Preduzeta mera" in said[-1]
    rows = {r.p["id"]: r for r in d.rows}
    assert rows[pid].value.text() == "9,1"                  # nothing typed is lost
    assert rows[other].p["reading"]["value"] == 4           # the row before it was written
    rows[pid].action.setCurrentText("Ponovljeno merenje")
    assert d.save() is True
    assert [r["value"] for r in T.readings(db.conn, pid, "2026-12-02", "2026-12-02")] == [9.1]
    rows = {r.p["id"]: r for r in d.rows}
    assert rows[other].state.text().startswith("upisano 08:")
    assert d.intro.text().startswith("Sačuvano: 1.") and "Sva današnja merenja su upisana." in d.intro.text()
    d.close()


def test_entry_window_corrects_and_never_deletes(lab, qapp, said):
    from sinoptik.ui import temp_log as TU
    db, u = lab
    pid = _fridge(db, u)
    T.record(db.conn, u["imu"], pid, "5")
    d = TU.EntryDialog(db, u["imu"])
    assert d.rows[0].value.text() == "5" and not d.rows[0].changed()
    d.rows[0].value.setText("")
    assert d.save() is False and "ne briše" in said[-1]
    d.rows[0].value.setText("6")
    assert d.save() is True
    assert [(r["value"], r["superseded_by"] is None) for r in T.readings(db.conn, pid, "2026-12-02", "2026-12-02")] \
        == [(5, False), (6, True)]
    assert "(ispravljeno)" in d.rows[0].state.text()
    d.close()


def test_board_shows_temperature_and_the_badge(lab, qapp, said, monkeypatch):
    import sinoptik.ui.lab_window as LW
    from sinoptik.ui import temp_log as TU
    db, u = lab
    pid = _fridge(db, u)
    w = LW.LabWindow(db, u["imu"], standalone=False)
    try:
        assert w.a_temp.isVisible()
        assert w.temp_badge.count == 1 and w.temp_badge.action.isVisible()
        assert "Temperature: 1 nije upisano" in w.temp_badge.text()
        opened = []

        def fill(dlg):
            opened.append(dlg)
            dlg.rows[0].value.setText("4")
            dlg.save()
            return 0
        monkeypatch.setattr(TU.EntryDialog, "exec", fill)
        w.temp_badge.mousePressEvent(None)
        assert opened and w.temp_badge.count == 0 and not w.temp_badge.action.isVisible()
        T.record(db.conn, u["imu"], pid, "5")                # another PC corrects: the board sees no change
        w.reload()
        assert w.temp_badge.count == 0
    finally:
        w.close()
    p = LW.LabWindow(db, u["admin"], standalone=False)
    try:
        assert p.a_temp.isVisible()
    finally:
        p.close()


def test_points_window_adds_a_point_on_a_device(lab, qapp, said, monkeypatch):
    from sinoptik.ui import temp_log as TU
    db, u = lab
    dev = db.lab.add_device("Zamrzivač Liebherr", "other", user=u["imu"])

    def fill(dlg):
        dlg.kind.setCurrentIndex(dlg.kind.findData("zamrzivac"))
        assert (dlg.t_min.value(), dlg.t_max.value()) == (-25, -15)     # the usual range of the kind
        assert not dlg.humidity_box.isVisibleTo(dlg)
        dlg.device.setCurrentIndex(dlg.device.findData(dev))
        assert not dlg.name.isEnabled() and dlg.name.text() == "Zamrzivač Liebherr"
        dlg.frequency.setCurrentIndex(dlg.frequency.findData("daily"))
        dlg.accept()
        return dlg.result()
    monkeypatch.setattr(TU.PointDialog, "exec", fill)
    d = TU.PointsDialog(db, u["admin"])
    d.add()
    p = T.points(db.conn)[0]
    assert (p["label"], p["device_id"], p["bench"], p["t_min"], p["frequency"]) == \
        ("Zamrzivač Liebherr", dev, "histo", -25, "daily")
    assert d.table.rowCount() == 1 and d.table.item(0, 0).text() == "Zamrzivač Liebherr"
    d.table.selectRow(0)
    d.remove()                                              # never read: deleted
    assert T.points(db.conn, active_only=False) == []
    d.close()


def test_point_dialog_room_with_humidity(lab, qapp, said):
    from sinoptik.ui import temp_log as TU
    db, u = lab
    dlg = TU.PointDialog(db, u["admin"])
    dlg.kind.setCurrentIndex(dlg.kind.findData("prostorija"))
    dlg.bench.setCurrentIndex(dlg.bench.findData("gross"))
    dlg.name.setText("Sala za uzorkovanje")
    assert dlg.humidity_box.isVisibleTo(dlg)
    dlg.humidity_box.setChecked(True)
    dlg.accept()
    p = T.point(db.conn, dlg.point_id)
    assert (p["bench"], p["t_min"], p["t_max"], p["h_min"], p["h_max"]) == ("gross", 18, 25, 30, 70)
    bad = TU.PointDialog(db, u["admin"])
    bad.name.setText("")
    bad.accept()
    assert bad.point_id is None and "naziv" in said[-1]


def test_sheet_window_signs_off_for_the_administrator_only(lab, qapp, said):
    from PySide6.QtCore import QDate
    from sinoptik.ui import temp_log as TU
    db, u = lab
    pid = _fridge(db, u)
    T.record(db.conn, u["imu"], pid, "5")
    tech = TU.SheetDialog(db, u["imu"], "bench:imuno")
    assert not tech.sign_btn.isVisibleTo(tech)
    assert tech.scope.currentData() == "bench:imuno" and "Frižider za antitela" in tech.view.toPlainText()
    assert tech.scope.findData(f"point:{pid}") >= 0
    tech.close()
    adm = TU.SheetDialog(db, u["admin"], f"point:{pid}")
    adm.month.setDate(QDate(2026, 12, 1))
    assert adm.sign_btn.isVisibleTo(adm) and adm.sign_btn.isEnabled()
    adm.sign()
    assert T.signoff(db.conn, f"point:{pid}", "2026-12")["by_user"] == "admin"
    assert not adm.sign_btn.isEnabled() and "Pregledao/la: dr Ana Admin" in adm.view.toPlainText()
    adm.close()


def test_actions_window(lab, qapp, said):
    from sinoptik.ui import temp_log as TU
    db, u = lab
    d = TU.ActionsDialog(db, u["admin"])
    d.text.setPlainText("Ponovljeno merenje\nPozvan servis")
    d.accept()
    assert T.actions(db.conn) == ["Ponovljeno merenje", "Pozvan servis"]
