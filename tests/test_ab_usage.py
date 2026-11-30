"""Antibody usage in Imunolab („Potrošnja antitela”).

Covers the statistics (the exact one-sided test of two counts, the periods of 1/3/6/12 months), the slide marks
(set_areas, in work and later, permission), the volumes (per antibody, 1/3 and 2/3 shares, kept at „Završeno i
predato”), the stock (count, receipt, amount left, time until empty), the overview and its flags (more than 10 %,
p < 0.05, the minimum counts), the suggestions in Serbian, the Excel export, the upgrade of an older database and
the window on the board."""
import os
from datetime import date, datetime, timedelta
from fractions import Fraction
from math import comb

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import ab_usage as U  # noqa: E402
from sinoptik import auth as A  # noqa: E402
from sinoptik import lab as L  # noqa: E402
from sinoptik import workplace as W  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

TODAY = date(2026, 11, 29)


@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("lab") / "base.db", protocols)


@pytest.fixture
def lab(base, protocols, tmp_path, monkeypatch):
    monkeypatch.setattr(L, "_now", lambda: "2026-11-29T10:00:00")
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    db.conn.close()


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _stained(db, u, names, day: str, block="A1", areas=None, finish=True):
    """An IHC order of `names` that went into staining on `day` (YYYY-MM-DD) and was finished then."""
    ab = S.antibodies(db) or S.add_antibodies(db, u["imu"])
    oid = S.order(db, u["pat"], block=block, antibodies=[ab[n] for n in names])
    db.lab.take(oid, u["imu"])
    db.lab.set_staining(oid, u["imu"], {n: True for n in range(1, len(names) + 1)})
    if areas:
        U.set_areas(db.lab, oid, u["imu"], areas)
    if finish:
        db.lab.finish(oid, u["imu"])
    db.conn.execute("UPDATE lab_order_antibodies SET staining_at=? WHERE order_id=?", (f"{day}T09:00:00", oid))
    db.conn.execute("UPDATE lab_orders SET done_at=? WHERE id=? AND done_at IS NOT NULL", (f"{day}T12:00:00", oid))
    db.conn.commit()
    return oid


def _many(db, u, name, n, day):
    for _ in range(n):
        _stained(db, u, [name], day)


def _row(db, name, months, today_=TODAY):
    return next(r for r in U.overview(db.conn, months, today_) if r["name"] == name)


# ---------------------------------------------------------------- statistics
def test_rise_p_is_the_exact_binomial_tail():
    exact = float(sum(Fraction(comb(30, k), 2 ** 30) for k in range(20, 31)))
    assert U.rise_p(20, 10) == pytest.approx(exact, rel=1e-9)            # 0.0494
    assert U.rise_p(20, 10) < 0.05 < U.rise_p(19, 11)
    assert U.rise_p(0, 0) is None and U.rise_p(0, 7) == 1.0
    assert U.rise_p(5, 0) == pytest.approx(1 / 32)
    # unequal days: the expected share follows them (31 against 30 days)
    p0 = 31 / 61
    exact = sum(comb(40, k) * p0 ** k * (1 - p0) ** (40 - k) for k in range(25, 41))
    assert U.rise_p(25, 15, 31, 30) == pytest.approx(exact, rel=1e-9)
    assert U.rise_p(2000, 1800) < 0.001                                  # large counts do not overflow


def test_period_words_read_as_serbian():
    assert [U.period_word(m) for m in (1, 3, 6, 12)] == ["poslednjem mesecu", "poslednja 3 meseca",
                                                         "poslednjih 6 meseci", "poslednjih 12 meseci"]
    assert [U.period_word(m, True) for m in (1, 3, 6, 12)] == ["prethodnom mesecu", "prethodna 3 meseca",
                                                               "prethodnih 6 meseci", "prethodnih 12 meseci"]


def test_change_and_periods():
    assert U.change_pct(11, 10) == pytest.approx(10.0)
    assert U.change_pct(5, 0) is None
    assert U.periods(1, TODAY) == ((date(2026, 10, 30), TODAY), (date(2026, 9, 30), date(2026, 10, 29)))
    cur, prev = U.periods(12, TODAY)
    assert cur == (date(2025, 11, 30), TODAY) and prev == (date(2024, 11, 30), date(2025, 11, 29))
    assert U.months_back(date(2026, 3, 31), 1) == date(2026, 2, 28)


def test_numbers_in_serbian():
    assert U.fmt_ul(12500) == "12.500 µl" and U.fmt_ul(12.5) == "12,5 µl"
    assert U.fmt_pct(48.4) == "+48 %" and U.fmt_p(0.0123) == "p = 0,012" and U.fmt_p(0.0001) == "p < 0,001"
    assert U.parse_amount("1.250") == 1250 and U.parse_amount("12,5") == 12.5 and U.parse_amount("300 µl") == 300
    with pytest.raises(U.UsageError):
        U.parse_amount("abc")
    with pytest.raises(U.UsageError):
        U.parse_amount("0", allow_zero=False)
    assert U.export_name("2026-11-01", "2026-11-30") == "export za period 01.11.2026-30.11.2026.xlsx"


# ---------------------------------------------------------------- settings, marks, volumes
def test_volume_settings_and_per_slide(lab):
    db, u = lab
    ab = S.add_antibodies(db, u["imu"])
    U.set_volume(db.lab, ab["ER"], u["imu"], "150")
    a = db.lab.antibody(ab["ER"])
    assert a["whole_ul"] == 150 and a["pct_third"] is None                 # the default share
    assert U.per_slide(a, "1") == 150 and U.per_slide(a, "1/3") == pytest.approx(50)
    U.set_volume(db.lab, ab["ER"], u["admin"], "150", "40", "75")
    a = db.lab.antibody(ab["ER"])
    assert U.per_slide(a, "1/3") == pytest.approx(60) and U.per_slide(a, "2/3") == pytest.approx(112.5)
    with pytest.raises(U.UsageError, match="1/3 pločice ne može"):
        U.set_volume(db.lab, ab["ER"], u["imu"], "150", "80", "60")
    for who in ("his", "pat", "rez"):
        with pytest.raises(U.UsageError, match="Imunolab"):
            U.set_volume(db.lab, ab["ER"], u[who], "100")
    assert U.per_slide(db.lab.antibody(ab["PR"]), "1") is None


def test_marks_in_work_and_later_and_the_kept_volume(lab):
    db, u = lab
    ab = S.add_antibodies(db, u["imu"])
    U.set_volume(db.lab, ab["ER"], u["imu"], "150")
    U.set_volume(db.lab, ab["PR"], u["imu"], "90")
    oid = _stained(db, u, ["ER", "PR"], "2026-11-20", areas={1: "1/3"})
    o = db.lab.get(oid)
    assert [(a["area"], a["used_ul"]) for a in o["antibodies"]] == [("1/3", pytest.approx(50)), (None, 90)]
    U.set_volume(db.lab, ab["ER"], u["imu"], "300")                       # history stays
    assert [x["ul"] for x in U.lines(db.conn)] == [pytest.approx(50), 90]
    U.set_areas(db.lab, oid, u["imu"], {1: "1", 2: "2/3"})                  # changed later: present setting
    assert [x["ul"] for x in U.lines(db.conn)] == [300, pytest.approx(60)]
    logged = db.conn.execute("SELECT detail FROM lab_log WHERE action=? ORDER BY id", (U.AREA_ACTION,)).fetchall()
    assert logged[-1][0] == "ER: cela, PR: 2/3"
    with pytest.raises(L.LabError):
        U.set_areas(db.lab, oid, u["his"], {1: "1/3"})                     # another laboratory's card
    with pytest.raises(L.LabError, match="1/3, 2/3 ili cela"):
        U.set_areas(db.lab, oid, u["imu"], {1: "1/2"})


def test_lines_count_finished_and_ticked_in_work_only(lab):
    db, u = lab
    ab = S.add_antibodies(db, u["imu"])
    U.set_volume(db.lab, ab["ER"], u["imu"], "100")
    _stained(db, u, ["ER"], "2026-11-10")
    _stained(db, u, ["ER"], "2026-11-11", finish=False)                     # ticked, still in work
    waiting = S.order(db, u["pat"], block="B1", antibodies=[ab["ER"]])        # ordered: nothing used
    db.lab.take(waiting, u["imu"])                                          # in work, not ticked: nothing yet
    assert [(x["day"], x["status"], x["ul"]) for x in U.lines(db.conn)] == [
        ("2026-11-10", "done", 100), ("2026-11-11", "working", 100)]
    assert [x["day"] for x in U.lines(db.conn, "2026-11-11", "2026-11-30")] == ["2026-11-11"]


# ---------------------------------------------------------------- stock
def test_stock_count_receipt_and_amount_left(lab, monkeypatch):
    db, u = lab
    ab = S.add_antibodies(db, u["imu"])
    a = db.lab.antibody(ab["ER"])
    assert U.left(db.conn, a) is None
    U.set_volume(db.lab, ab["ER"], u["imu"], "100")
    _stained(db, u, ["ER"], "2026-11-01")                                  # before the first count: not counted
    monkeypatch.setattr(L, "_now", lambda: "2026-11-05T08:00:00")
    U.add_stock(db.lab, ab["ER"], u["imu"], "set", "1000")
    _stained(db, u, ["ER"], "2026-11-06")
    _stained(db, u, ["ER"], "2026-11-07", areas={1: "1/3"})
    monkeypatch.setattr(L, "_now", lambda: "2026-11-08T08:00:00")
    U.add_stock(db.lab, ab["ER"], u["imu"], "add", "500", "nova bočica")
    assert U.left(db.conn, a) == pytest.approx(1000 - 100 - 100 / 3 + 500)
    monkeypatch.setattr(L, "_now", lambda: "2026-11-09T08:00:00")
    U.add_stock(db.lab, ab["ER"], u["imu"], "set", "700")                  # a new count replaces the book
    assert U.left(db.conn, a) == 700
    assert [m["kind"] for m in U.stock_moves(db.conn, ab["ER"])] == ["set", "add", "set"]
    with pytest.raises(U.UsageError):
        U.add_stock(db.lab, ab["ER"], u["imu"], "add", "0")
    with pytest.raises(U.UsageError, match="Imunolab"):
        U.add_stock(db.lab, ab["ER"], u["his"], "add", "10")


# ---------------------------------------------------------------- overview, flags, suggestions
def test_overview_flags_a_significant_rise(lab):
    db, u = lab
    S.add_antibodies(db, u["imu"])
    ab = S.antibodies(db)
    U.set_volume(db.lab, ab["Ki-67"], u["imu"], "100")
    _many(db, u, "Ki-67", 10, "2026-07-15")                                # previous 3 months
    _many(db, u, "Ki-67", 20, "2026-10-15")                                # last 3 months
    _many(db, u, "CD3", 6, "2026-07-15")
    _many(db, u, "CD3", 7, "2026-10-15")                                   # +17 % but not significant
    _many(db, u, "CD20", 2, "2026-07-15")
    _many(db, u, "CD20", 4, "2026-10-15")                                  # +100 % on tiny counts: no flag
    ki = _row(db, "Ki-67", 3)
    assert (ki["slides"], ki["prev_slides"], ki["ul"], ki["prev_ul"], ki["by_volume"]) == (20, 10, 2000, 1000, True)
    (c0, c1), (p0, p1) = U.periods(3, TODAY)
    dc, dp = (c1 - c0).days + 1, (p1 - p0).days + 1
    assert ki["change"] == pytest.approx((2000 / dc) / (1000 / dp) * 100 - 100)
    assert ki["p"] < 0.05 and set(ki["flags"]) == {"rise", "significant"}
    cd3 = _row(db, "CD3", 3)
    assert cd3["flags"] == ["rise"] and cd3["p"] > 0.05 and not cd3["by_volume"]
    assert _row(db, "CD20", 3)["flags"] == []
    tips = U.suggestions(db.conn, TODAY)
    texts = [t["text"] for t in tips if t["months"] == 3]
    assert any(t.startswith("Ki-67: u poslednja 3 meseca 20 pločica (2.000 µl), u prethodna 3 meseca 10 pločica "
                            "(1.000 µl) – više za ") and "statistički značajno)" in t for t in texts)
    assert any(t.startswith("CD3: ") and "nije statistički značajno" in t for t in texts)
    assert not any(t["name"] == "CD20" for t in tips)


def test_time_until_empty(lab, monkeypatch):
    db, u = lab
    ab = S.add_antibodies(db, u["imu"])
    U.set_volume(db.lab, ab["ER"], u["imu"], "100")
    monkeypatch.setattr(L, "_now", lambda: "2026-08-01T08:00:00")
    U.add_stock(db.lab, ab["ER"], u["imu"], "set", "10000")
    _many(db, u, "ER", 9, "2026-11-01")                                    # 900 µl in 90 days = 10 µl a day
    r = _row(db, "ER", 3)
    assert r["left"] == 9100 and r["days_left"] == pytest.approx(910)
    assert U.days_text(r["days_left"]) == "više od godinu dana" and U.days_text(45.7) == "oko 45 dana"
    assert U.days_text(0) == "potrošeno" and U.days_text(None) == ""


# ---------------------------------------------------------------- export
def test_excel_export_of_a_period(lab, tmp_path):
    from openpyxl import load_workbook
    db, u = lab
    ab = S.add_antibodies(db, u["imu"])
    U.set_volume(db.lab, ab["ER"], u["imu"], "150")
    _stained(db, u, ["ER", "PR"], "2026-11-10", areas={1: "2/3"})
    _stained(db, u, ["ER"], "2026-10-10")                                  # outside the period
    path = tmp_path / U.export_name("2026-11-01", "2026-11-30")
    U.export_xlsx(db.conn, path, "2026-11-01", "2026-11-30")
    wb = load_workbook(path)
    ws = wb["Potrošnja"]
    header = [c.value for c in ws[2]]
    rows = {r[0]: dict(zip(header, r)) for r in ws.iter_rows(min_row=3, values_only=True)}
    assert rows["ER"]["Pločica"] == 1 and rows["ER"]["2/3 pločice"] == 1 and rows["ER"]["Utrošeno (µl)"] == 100
    assert rows["PR"]["Pločica"] == 1 and rows["PR"]["Utrošeno (µl)"] is None   # no volume set
    lines = list(wb["Pločice"].iter_rows(min_row=2, values_only=True))
    assert [(r[1], r[3], r[4], r[5]) for r in lines] == [("77/26", "ER", "2/3 pločice", 100),
                                                         ("77/26", "PR", "cela pločica", None)]
    assert isinstance(lines[0][0], datetime)


# ---------------------------------------------------------------- permissions, upgrade
def test_permission_tables():
    assert A.PERMISSIONS["lab_usage"] == {"admin", "technician"}
    assert A.UI_OPTIONS["lab_usage"] == ("lab_usage",)
    assert "lab_usage" in W.ROLE_OPTIONS[W.MAKROSKOP] and "lab_usage" in W.ROLE_OPTIONS[W.LAB]


def test_older_database_gets_the_columns(lab):
    db, _u = lab
    for table, column, _kind in U.COLUMNS:
        db.conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    db.conn.execute("DROP TABLE lab_stock_moves")
    db.conn.execute("PRAGMA user_version = 17")
    db.conn.commit()
    db.upgrade()
    for table, column, _kind in U.COLUMNS:
        assert column in {r[1] for r in db.conn.execute(f"PRAGMA table_info({table})")}
    assert db.conn.execute("SELECT COUNT(*) FROM lab_stock_moves").fetchone()[0] == 0
    from sinoptik.db import SCHEMA_VERSION
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


# ---------------------------------------------------------------- the window
def test_usage_window_and_the_board(lab, qapp, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui.ab_usage import UsageDialog
    from sinoptik.ui.lab_window import LabWindow, StainingDialog
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.Ok)
    db, u = lab
    S.add_antibodies(db, u["imu"])
    _many(db, u, "Ki-67", 10, "2026-07-15")
    _many(db, u, "Ki-67", 20, "2026-10-15")
    d = UsageDialog(db, u["imu"], today_=TODAY)
    names = [d.table.item(i, 0).text() for i in range(d.table.rowCount())]
    assert "Ki-67" in names
    i = names.index("Ki-67")
    assert d.table.item(i, 6).text().startswith("▲ ") and d.table.item(i, 2).text() == "20"
    assert any("Ki-67" in d.suggest.item(k).text() for k in range(d.suggest.count()))
    out = d.export(str(tmp_path / "x.xlsx"), ("2026-10-01", "2026-10-31"))
    assert out and (tmp_path / "x.xlsx").exists()
    d.deleteLater()
    boards = []
    try:
        w = LabWindow(db, u["imu"], standalone=False)
        boards.append(w)
        assert w.a_usage.isVisible()
        w2 = LabWindow(db, u["his"], standalone=False)
        boards.append(w2)
        assert not w2.a_usage.isVisible()
        oid = S.order(db, u["pat"], block="A1", antibodies=[S.antibodies(db)["ER"]])
        db.lab.take(oid, u["imu"])
        dlg = StainingDialog(db.lab.get(oid), w, areas=True)
        assert list(dlg.area_boxes) == [1] and dlg.areas() == {1: "1"}
        dlg.area_boxes[1].setCurrentIndex(dlg.area_boxes[1].findData("1/3"))
        assert dlg.areas() == {1: "1/3"} and dlg.values() == {"lines": {1: False}}
        dlg.deleteLater()
    finally:
        for b in boards:
            b.close()


def test_finished_card_has_the_area_button(lab, qapp, monkeypatch):
    from sinoptik.ui import ab_usage as AU
    from sinoptik.ui.lab_window import LabWindow
    db, u = lab
    S.add_antibodies(db, u["imu"])
    oid = _stained(db, u, ["ER", "PR"], date.today().isoformat())
    w = LabWindow(db, u["imu"], standalone=False)
    try:
        card = next(c for c in w.columns["done"].cards if c.order["id"] == oid)
        assert "areas" in card.buttons

        def run(dlg):
            dlg.boxes[2].setCurrentIndex(dlg.boxes[2].findData("1/3"))
            return True
        monkeypatch.setattr(AU.AreaDialog, "exec", run)
        assert w.edit_areas(oid, card.order) is None
        assert [a["area"] for a in db.lab.get(oid)["antibodies"]] == [None, "1/3"]
        card = next(c for c in w.columns["done"].cards if c.order["id"] == oid)
        from PySide6.QtWidgets import QLabel
        assert any("Površina: PR 1/3" in lb.text() for lb in card.findChildren(QLabel))
    finally:
        w.close()
