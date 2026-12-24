"""Histolab special stains and the daily HE control (3b, 3c).

Covers which Histolab analyses are special stains (not the seeded ones) and the Administrator's list that switches a
stain's control off; a special stain joining the Histolab run of the day at „Završeno i predato” (one control per
stain, only Histolab judges it); a failed control, „Ponoviti” and „Na bojenju ponovo” kept apart from Imunolab;
the HE tick per stainer per day (corrected the same day, a new day starts empty, history, Excel); and the window,
the board card, the Administrator's column in „Analize…” and the pathologist's strip."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import ihc_runs as R  # noqa: E402
from sinoptik import lab as L  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

NOW = "2026-12-03T10:00:00"


@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("lab") / "base.db", protocols)


@pytest.fixture
def lab(base, protocols, tmp_path, monkeypatch):
    clock = {"now": NOW}
    monkeypatch.setattr(L, "_now", lambda: clock["now"])
    db, u = S.fresh(base, tmp_path, protocols)
    db.clock = clock
    for name in ("PAS", "Giemsa"):
        db.lab.add_service(name, "plain", "histo", user=u["his"])
    yield db, u
    db.conn.close()


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def quiet(qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    texts = []
    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, lambda *a, **k: texts.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: texts.append(a[2]) or QMessageBox.Yes)
    return texts


def _stain(db, u, name="PAS", block="A1", number="1234/26", finish=True):
    case = S.new_case(db, u["pat"], number=number) if not db.conn.execute(
        "SELECT 1 FROM cases WHERE case_number=?", (number,)).fetchone() else {
        "case_id": db.conn.execute("SELECT id FROM cases WHERE case_number=?", (number,)).fetchone()[0],
        "case_number": number, "patient_id": "0012345", "organ": "Dojka", "pathologist": "Petar Petrović",
        "pathologist_user": "pat"}
    oid = S.order(db, u["pat"], service=("histo", name), case=case, block=block)
    db.lab.take(oid, u["his"])
    if finish:
        db.lab.finish(oid, u["his"])
    return oid


def _sid(db, name, lab_="histo"):
    return S.services(db)[(lab_, name)]


# ---------------------------------------------------------------- which analyses, the Administrator's list
def test_special_stains_and_the_administrators_list(lab):
    db, u = lab
    names = [s["name"] for s in R.stains(db.conn)]
    assert names == ["PAS", "Giemsa"]                               # the seeded Histolab analyses are no stains
    assert all(s["control"] for s in R.stains(db.conn))
    assert not R.is_stain(db.lab.service(_sid(db, L.SEED_SERVICES[3][1])))         # Kalup(i) na uvid, Histolab
    assert not R.is_stain(db.lab.service(_sid(db, "Prekalupljivanje", "imuno")))   # Imunolab never
    with pytest.raises(R.RunError, match="administrator"):
        R.set_stain_control(db.conn, _sid(db, "PAS"), False, u["his"])
    with pytest.raises(R.RunError, match="specijalno bojenje"):
        R.set_stain_control(db.conn, _sid(db, "Prekalupljivanje"), False, u["admin"])
    R.set_stain_control(db.conn, _sid(db, "PAS"), False, u["admin"])
    assert {s["name"]: s["control"] for s in R.stains(db.conn)} == {"PAS": False, "Giemsa": True}
    assert db.setting(R.STAIN_OFF_KEY) == f"[{_sid(db, 'PAS')}]"
    off = _stain(db, u, "PAS")
    assert R.runs(db.conn, lab="histo") == [] and R.states(db.conn, [off]) == {}
    R.set_stain_control(db.conn, _sid(db, "PAS"), True, u["admin"])
    assert db.setting(R.STAIN_OFF_KEY) is None
    assert db.conn.execute("SELECT COUNT(*) FROM lab_log WHERE action=?", (R.STAIN_ACTION,)).fetchone()[0] == 2
    view = _stain(db, u, L.SEED_SERVICES[3][1], block="B1")         # Kalup(i) na uvid: no run, no control
    assert R.runs(db.conn, lab="histo") == [] and R.states(db.conn, [view]) == {}


# ---------------------------------------------------------------- the Histolab run of the day
def test_finished_stains_join_todays_histolab_run(lab):
    db, u = lab
    a = _stain(db, u, "PAS", block="A1")
    b = _stain(db, u, "PAS", block="A2", number="1235/26")
    c = _stain(db, u, "Giemsa", block="A3")
    working = _stain(db, u, "Giemsa", block="A4", finish=False)
    assert R.runs(db.conn, lab="imuno") == []
    [run] = R.runs(db.conn, lab="histo")
    assert (run["lab"], run["day"], run["tura"], run["stainer_id"]) == ("histo", NOW[:10], "1", None)
    assert R.run_label(run) == "03.12.2026. · tura 1"
    assert [(x["order_id"], x["n"], x["name"]) for x in run["lines"]] == [(a, 0, "PAS"), (b, 0, "PAS"),
                                                                          (c, 0, "Giemsa")]
    assert [(k["antibody"], k["slides"], k["state"]) for k in run["controls"]] == [("PAS", 2, R.PENDING),
                                                                                 ("Giemsa", 1, R.PENDING)]
    assert R.states(db.conn, [a, b, c, working]) == {(a, 0): R.PENDING, (b, 0): R.PENDING, (c, 0): R.PENDING}
    db.clock["now"] = "2026-12-04T09:00:00"                          # the next day: a new run
    d = _stain(db, u, "PAS", block="B1")
    assert [r["day"] for r in R.runs(db.conn, lab="histo")] == ["2026-12-04", "2026-12-03"]
    assert R.line_state(db.conn, d, 0) == R.PENDING


def test_only_histolab_judges_and_a_failed_stain_is_repeated(lab):
    db, u = lab
    a = _stain(db, u, "PAS")
    g = _stain(db, u, "Giemsa", block="A2")
    run_id = R.runs(db.conn, lab="histo")[0]["id"]
    with pytest.raises(R.RunError, match="Histolab"):
        R.judge(db.conn, run_id, "PAS", u["imu"], pos_ok=True, neg_ok=True)
    with pytest.raises(R.RunError, match="nije bojeno"):
        R.judge(db.conn, run_id, "Gomori", u["his"], pos_ok=True, neg_ok=True)
    R.judge(db.conn, run_id, "PAS", u["his"], pos_ok=False, neg_ok=True, tissue="jetra", comment="slabo")
    assert R.all_ok(db.conn, run_id, u["oba"]) == 1                  # Giemsa; PAS keeps „nije u redu”
    assert R.states(db.conn, [a, g]) == {(a, 0): R.FAILED, (g, 0): R.OK}
    assert [x["order_id"] for x in R.to_repeat(db.conn, "histo")] == [a]
    assert R.to_repeat(db.conn, "imuno") == []
    with pytest.raises(R.RunError, match="Imunolab"):
        R.repeat(db.conn, [x["id"] for x in R.to_repeat(db.conn)], u["his"], lab="imuno")
    with pytest.raises(R.RunError, match="drugu turu"):
        R.repeat(db.conn, [x["id"] for x in R.to_repeat(db.conn, "histo")], u["his"], lab="histo")
    assert R.repeat(db.conn, [x["id"] for x in R.to_repeat(db.conn, "histo")], u["his"], tura="2", lab="histo") == 1
    assert R.line_state(db.conn, a, 0) == R.REPEATING and R.to_repeat(db.conn, "histo") == []
    new = next(r for r in R.runs(db.conn, lab="histo") if r["tura"] == "2")
    R.judge(db.conn, new["id"], "PAS", u["his"], pos_ok=True, neg_ok=True)
    assert R.line_state(db.conn, a, 0) == R.OK
    texts = [r[0] for r in db.conn.execute("SELECT detail FROM lab_log WHERE action=? ORDER BY id", (R.RUN_ACTION,))]
    assert texts[0] == "03.12.2026. · tura 1 · PAS: kontrola nije prošla – ponoviti"


# ---------------------------------------------------------------- 3c: HE
def test_he_tick_per_stainer_per_day(lab, tmp_path):
    db, u = lab
    [only] = R.he_today(db.conn)
    assert (only["stainer_id"], only["stainer"], only["ok"]) == (None, R.NO_STAINER, None)
    s2 = db.lab.add_device("Leica ST5020", "stainer", user=u["his"])
    s1 = db.lab.add_device("Bond III-1", "stainer", user=u["imu"])
    db.lab.add_device("Mikrotom", "other", user=u["his"])
    assert [(x["stainer_id"], x["ok"]) for x in R.he_today(db.conn)] == [(s1, None), (s2, None)]
    with pytest.raises(R.RunError, match="Histolab"):
        R.he_mark(db.conn, s1, True, u["imu"])
    R.he_mark(db.conn, s1, True, u["his"])
    db.clock["now"] = "2026-12-03T11:30:00"
    R.he_mark(db.conn, s1, False, u["oba"], comment="  bledo   jedro ")         # corrected the same day
    R.he_mark(db.conn, s2, True, u["his"])
    today = {x["stainer_id"]: x for x in R.he_today(db.conn)}
    assert (today[s1]["ok"], today[s1]["comment"], today[s1]["by_name"]) == (0, "bledo jedro", "Olga Obe")
    assert db.conn.execute("SELECT COUNT(*) FROM lab_he_controls").fetchone()[0] == 2
    db.clock["now"] = "2026-12-04T07:00:00"
    assert [x["ok"] for x in R.he_today(db.conn)] == [None, None]                 # a new day starts empty
    assert [(x["day"], x["stainer"]) for x in R.he_history(db.conn)] == [("2026-12-03", "Bond III-1"),
                                                                       ("2026-12-03", "Leica ST5020")]
    path = tmp_path / "h.xlsx"
    R.export_xlsx(db.conn, path, "2026-12-01", "2026-12-31", "histo")
    from openpyxl import load_workbook
    wb = load_workbook(path)
    assert wb.sheetnames == ["Kontrole bojenja", "Pločice", "HE kontrola"]
    rows = list(wb["HE kontrola"].iter_rows(values_only=True))
    assert rows[0] == tuple(R.HE_HEADER) and rows[1][1:4] == ("Bond III-1", "nije u redu", "bledo jedro")
    R.export_xlsx(db.conn, tmp_path / "i.xlsx", "2026-12-01", "2026-12-31")
    assert load_workbook(tmp_path / "i.xlsx").sheetnames == ["Kontrole bojenja", "Pločice po lotu"]


def test_older_database_gets_the_he_table(tmp_path, protocols, base):
    db, _u = S.fresh(base, tmp_path, protocols)
    db.conn.execute("DROP TABLE lab_he_controls")
    db.conn.execute("DELETE FROM settings WHERE key LIKE 'start_ok:%'")   # SU2: an older program left no mark
    db.conn.commit()
    path = db.path
    db.conn.close()
    from sinoptik.db import CaseDB
    again = CaseDB(path, protocols)
    try:
        assert again.conn.execute("SELECT COUNT(*) FROM lab_he_controls").fetchone()[0] == 0
    finally:
        again.conn.close()


# ---------------------------------------------------------------- the window, the board, „Analize…”, the strip
def _dialog(db, user, lab_=None):
    from PySide6.QtCore import QDate
    from sinoptik.ui.ihc_runs import ControlsDialog
    d = ControlsDialog(db, user, lab=lab_)
    d.date_from.setDate(QDate(2026, 12, 1))
    d.date_to.setDate(QDate(2026, 12, 31))
    return d


def test_window_for_histolab(lab, quiet, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    db, u = lab
    s1 = db.lab.add_device("Leica ST5020", "stainer", user=u["his"])
    a = _stain(db, u, "PAS")
    d = _dialog(db, u["his"])
    try:
        assert d.lab == "histo" and not d.lab_box.isVisibleTo(d)
        assert d.tabs.isTabVisible(3) and not d.tabs.isTabVisible(2)               # HE, no lots
        assert d.tabs.tabText(3) == "HE kontrola (1 čeka)"
        assert [b.run["lab"] for b in d.boxes] == ["histo"]
        c, pos, neg, tissue, _comment = d.boxes[0].rows[0]
        assert c["antibody"] == "PAS"
        pos.setCurrentIndex(2)
        neg.setCurrentIndex(1)
        tissue.setText("jetra")
        d.boxes[0].save()
        assert R.line_state(db.conn, a, 0) == R.FAILED
        assert d.tabs.tabText(1) == "Ponoviti (1)"
        d.tura.setCurrentText("2")
        d.repeat()
        assert R.line_state(db.conn, a, 0) == R.REPEATING
        x, tick, comment = d.he_rows[0]
        assert x["stainer_id"] == s1
        comment.setText("u redu, ali bledo")
        d.he_all_ok()
        assert R.he_today(db.conn)[0]["ok"] == 1 and d.tabs.tabText(3) == "HE kontrola"
        assert d.he_table.rowCount() == 1 and d.he_table.item(0, 3).text() == "u redu, ali bledo"
        d.he_rows[0][1].setCurrentIndex(2)
        d.he_store()
        assert R.he_today(db.conn)[0]["ok"] == 0
        path = tmp_path / "k.xlsx"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))
        d.export()
        assert path.exists() and quiet[-1].startswith("Sačuvano")
    finally:
        d.close()
    both = _dialog(db, u["oba"], lab_="imuno")
    try:
        assert both.lab_box.isVisibleTo(both) and both.lab == "imuno" and both.boxes == []
        assert both.tabs.isTabVisible(2) and not both.tabs.isTabVisible(3)
        both.lab_box.setCurrentIndex(both.lab_box.findData("histo"))
        assert both.lab == "histo" and [b.run["tura"] for b in both.boxes] == ["2", "1"]
        assert both.tabs.isTabVisible(3) and not both.tabs.isTabVisible(2)
    finally:
        both.close()


def _close(w):
    from PySide6.QtWidgets import QApplication
    w.close()
    f = getattr(w, "_activity", None)
    if f is not None:
        QApplication.instance().removeEventFilter(f)


def test_histolab_board_has_the_window_and_the_card_says_ponoviti(lab, qapp, monkeypatch):
    from PySide6.QtCore import QDate, Qt
    from PySide6.QtWidgets import QLabel, QMessageBox
    from sinoptik.ui.lab_window import LabWindow
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.Ok)
    db, u = lab
    a = _stain(db, u, "PAS")
    w = LabWindow(db, u["his"], standalone=True)
    try:
        assert w.a_controls.isVisible()
        R.judge(db.conn, R.runs(db.conn, lab="histo")[0]["id"], "PAS", u["his"], pos_ok=True, neg_ok=False)
        w.done_day.setDate(QDate.fromString(NOW[:10], Qt.ISODate))   # the finished column on the clock's day
        w.reload(force=True)
        card = next(c for col in w.columns.values() for c in col.cards if c.order["id"] == a)
        assert any("Ponoviti: PAS (kontrola nije prošla)" in lb.text() for lb in card.findChildren(QLabel))
    finally:
        _close(w)


def test_administrator_switches_a_stain_in_analize(lab, quiet):
    from sinoptik.ui.lab_window import ServicesDialog
    db, u = lab
    d = ServicesDialog(db, u["admin"])
    try:
        row = next(i for i, s in enumerate(d._rows) if s["name"] == "PAS")
        assert d.table.item(row, 4).text() == "da"
        seeded = next(i for i, s in enumerate(d._rows) if s["name"] == "Prekalupljivanje")
        assert d.table.item(seeded, 4).text() == ""
        d.table.selectRow(seeded)
        assert not d.control_btn.isEnabled()
        d.table.selectRow(row)
        assert d.control_btn.isEnabled() and d.control_btn.text() == "Isključi kontrolu bojenja"
        d.toggle_control()
        assert d.table.item(row, 4).text() == "ne" and d.control_btn.text() == "Uključi kontrolu bojenja"
        assert R.stains_off(db.conn) == {_sid(db, "PAS")}
    finally:
        d.close()
    his = ServicesDialog(db, u["his"])
    try:
        assert not his.control_btn.isVisibleTo(his)
    finally:
        his.close()
    assert quiet == []


def test_pathologists_strip_says_the_control_failed(lab, qapp, quiet, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QLabel
    from sinoptik.ui.lab_orders import LabOrderPanel
    db, u = lab
    a = _stain(db, u, "PAS")
    case_id = db.lab.get(a)["case_id"]
    w = S.fake_window(db, u["pat"], tmp_path, None)
    p = LabOrderPanel(w)
    w.setCentralWidget(p)
    try:
        p.set_case(case_id)

        def texts():
            return " ".join(lb.text() for lb in p.findChildren(QLabel))
        assert "Kontrola bojenja: kontrola bojenja još nije upisana" in texts()
        R.judge(db.conn, R.runs(db.conn, lab="histo")[0]["id"], "PAS", u["his"], pos_ok=False, neg_ok=True)
        p.reload(force=True)
        assert "Kontrola bojenja: kontrola nije prošla – ponoviti" in texts()
        R.repeat(db.conn, [x["id"] for x in R.to_repeat(db.conn, "histo")], u["his"], tura="2", lab="histo")
        p.reload(force=True)
        assert "kontrola nije prošla – ponavlja se" in texts()
        new = next(r for r in R.runs(db.conn, lab="histo") if r["tura"] == "2")
        R.judge(db.conn, new["id"], "PAS", u["his"], pos_ok=True, neg_ok=True)
        p.reload(force=True)
        assert "Kontrola bojenja" not in texts()
    finally:
        p._timer.stop()
        w.close()
