"""IHC runs and controls (3a).

Covers which antibodies get a control (ER, PR, HER2, PD-L1; never ERG), runs made from „Na bojenju…” (day,
stainer, tura; klon and lot copied at the tick; taking the tick off or giving the card back takes the line out while
nothing is judged), the controls (one per antibody, „Sve kontrole u redu”, only Imunolab), a failed control
(„Ponoviti”, „Na bojenju ponovo” linked to the old line, the states the pathologist sees), the lot search, the Excel
export, an older database, the window and the warnings on the card and in the report."""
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
    yield db, u
    db.conn.close()


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _stainer(db, u, name="Bond III-1"):
    return db.lab.add_device(name, "stainer", user=u["imu"])


def _ihc(db, u, names=("ER", "Ki-67"), block="A1", number="1234/26", stainer=None, tura=None, tick=True):
    ab = S.add_antibodies(db, u["imu"], list(S.ANTIBODIES) + ["PD-L1 22C3", "ERG"])
    case = S.new_case(db, u["pat"], number=number) if not db.conn.execute(
        "SELECT 1 FROM cases WHERE case_number=?", (number,)).fetchone() else {
        "case_id": db.conn.execute("SELECT id FROM cases WHERE case_number=?", (number,)).fetchone()[0],
        "case_number": number, "patient_id": "0012345", "organ": "Dojka", "pathologist": "Petar Petrović",
        "pathologist_user": "pat"}
    oid = S.order(db, u["pat"], case=case, block=block, antibodies=[ab[n] for n in names])
    db.lab.take(oid, u["imu"])
    if stainer:
        db.lab.set_stainer(oid, u["imu"], stainer_id=stainer)
    if tura:
        db.lab.set_eta(oid, u["imu"], round_=tura, day=NOW[:10])
    if tick:
        db.lab.set_staining(oid, u["imu"], {n: True for n in range(1, len(names) + 1)})
    return oid


# ---------------------------------------------------------------- which antibodies
def test_controls_only_for_er_pr_her2_pdl1():
    for name in ("ER", "er", "PR", "HER2", "HER-2", "HER2 Ventana", "PD-L1", "PD-L1 22C3", "pd l1 SP263"):
        assert R.controlled(name), name
    for name in ("ERG", "PRAME", "Ki-67", "CD3", "", None, "p40", "ERCC1"):
        assert not R.controlled(name), name


def test_tura_of():
    assert R.tura_of({"eta_kind": "round", "eta_round": "2", "eta_date": "2026-12-03"}, "2026-12-03") == "2"
    assert R.tura_of({"eta_kind": "round", "eta_round": "2", "eta_date": "2026-12-04"}, "2026-12-03") == "1"
    assert R.tura_of({}, "2026-12-03") == "1"


# ---------------------------------------------------------------- runs from „Na bojenju…”
def test_ticks_make_runs_by_stainer_and_tura_with_klon_and_lot(lab):
    db, u = lab
    s1, s2 = _stainer(db, u), _stainer(db, u, "Bond III-2")
    S.add_antibodies(db, u["imu"])
    db.lab.set_antibody_details(S.antibodies(db)["ER"], u["imu"], clone="SP1", lot="L-77", expires="31.12.2027.")
    a = _ihc(db, u, stainer=s1)
    b = _ihc(db, u, names=("ER",), block="B1", stainer=s1)
    c = _ihc(db, u, names=("PR",), block="C1", stainer=s2, tura="2")
    runs = R.runs(db.conn)
    assert [(r["day"], r["tura"], r["stainer"]) for r in runs] == [("2026-12-03", "2", "Bond III-2"),
                                                                  ("2026-12-03", "1", "Bond III-1")]
    first = runs[1]
    assert [(x["order_id"], x["name"]) for x in first["lines"]] == [(a, "ER"), (a, "Ki-67"), (b, "ER")]
    assert first["lines"][0]["clone"] == "SP1" and first["lines"][0]["lot"] == "L-77"
    assert [(c_["antibody"], c_["slides"], c_["state"]) for c_ in first["controls"]] == [("ER", 2, R.PENDING)]
    assert first["state"] == R.PENDING
    assert [x["order_id"] for x in runs[0]["lines"]] == [c]


def test_run_without_controlled_antibodies_needs_none(lab):
    db, u = lab
    _ihc(db, u, names=("Ki-67", "CD3", "ERG"))
    (run,) = R.runs(db.conn)
    assert run["controls"] == [] and run["state"] is None and run["stainer"] == R.NO_STAINER


def test_untick_and_give_back_take_lines_out_while_not_judged(lab):
    db, u = lab
    oid = _ihc(db, u)
    db.lab.set_staining(oid, u["imu"], {2: False})
    assert [x["name"] for x in R.runs(db.conn)[0]["lines"]] == ["ER"]
    db.lab.give_back(oid, u["imu"])
    assert R.runs(db.conn) == []                             # the empty run goes too
    oid = _ihc(db, u, names=("ER",), block="B2")
    run = R.runs(db.conn)[0]
    R.judge(db.conn, run["id"], "ER", u["imu"], pos_ok=True, neg_ok=True)
    db.lab.set_staining(oid, u["imu"], {1: False})          # judged: the line stays, as history
    assert len(R.runs(db.conn)[0]["lines"]) == 1


# ---------------------------------------------------------------- controls
def test_judge_and_all_ok(lab):
    db, u = lab
    a = _ihc(db, u, names=("ER", "PR", "HER2", "PD-L1 22C3", "Ki-67"))
    run = R.runs(db.conn)[0]
    assert [c["antibody"] for c in run["controls"]] == ["ER", "PR", "HER2", "PD-L1 22C3"]
    R.judge(db.conn, run["id"], "PR", u["imu"], pos_ok=True, neg_ok=False, tissue="tonzila", comment="slaba")
    assert R.all_ok(db.conn, run["id"], u["imu"], tissue="K-12") == 3       # PR keeps its own judgement
    run = R.runs(db.conn)[0]
    assert {c["antibody"]: c["state"] for c in run["controls"]} == {"ER": R.OK, "PR": R.FAILED, "HER2": R.OK,
                                                                     "PD-L1 22C3": R.OK}
    pr = next(c for c in run["controls"] if c["antibody"] == "PR")
    assert (pr["tissue"], pr["comment"], pr["by_name"], pr["at"]) == ("tonzila", "slaba", u["imu"].display, NOW)
    assert run["state"] == R.FAILED
    assert R.states(db.conn, [a]) == {(a, 1): R.OK, (a, 2): R.FAILED, (a, 3): R.OK, (a, 4): R.OK}
    logged = db.conn.execute("SELECT COUNT(*) FROM lab_log WHERE action=?", (R.RUN_ACTION,)).fetchone()[0]
    assert logged == 4


def test_only_imunolab_judges_and_only_controlled_antibodies(lab):
    db, u = lab
    _ihc(db, u)
    run = R.runs(db.conn)[0]
    for who in ("pat", "his", "rez"):
        with pytest.raises(R.RunError, match="Imunolab"):
            R.judge(db.conn, run["id"], "ER", u[who], pos_ok=True, neg_ok=True)
    with pytest.raises(R.RunError, match="samo za ER, PR, HER2 i PD-L1"):
        R.judge(db.conn, run["id"], "Ki-67", u["imu"], pos_ok=True, neg_ok=True)
    with pytest.raises(R.RunError, match="nije bojeno"):
        R.judge(db.conn, run["id"], "PR", u["imu"], pos_ok=True, neg_ok=True)
    R.judge(db.conn, run["id"], "ER", u["admin"], pos_ok=True, neg_ok=True)


def test_failed_control_repeat_and_the_states(lab):
    db, u = lab
    s1 = _stainer(db, u)
    a = _ihc(db, u, names=("ER",), stainer=s1)
    b = _ihc(db, u, names=("ER", "Ki-67"), block="B1", stainer=s1)
    run = R.runs(db.conn)[0]
    assert R.line_state(db.conn, a, 1) == R.PENDING and R.line_state(db.conn, b, 2) is None
    R.judge(db.conn, run["id"], "ER", u["imu"], pos_ok=False, neg_ok=True)
    waiting = R.to_repeat(db.conn)
    assert [(x["order_id"], x["name"]) for x in waiting] == [(a, "ER"), (b, "ER")]
    assert R.line_state(db.conn, a, 1) == R.FAILED
    with pytest.raises(R.RunError, match="drugu turu"):
        R.repeat(db.conn, [waiting[0]["id"]], u["imu"], stainer_id=s1, tura="1")
    with pytest.raises(R.RunError, match="Imunolab"):
        R.repeat(db.conn, [waiting[0]["id"]], u["pat"], stainer_id=s1, tura="2")
    assert R.repeat(db.conn, [x["id"] for x in waiting], u["imu"], stainer_id=s1, tura="2") == 2
    assert R.to_repeat(db.conn) == []
    assert R.line_state(db.conn, a, 1) == R.REPEATING
    new = next(r for r in R.runs(db.conn) if r["tura"] == "2")
    assert all(x["repeat_of"] for x in new["lines"])
    R.judge(db.conn, new["id"], "ER", u["imu"], pos_ok=True, neg_ok=True)
    assert R.states(db.conn, [a, b]) == {(a, 1): R.OK, (b, 1): R.OK}


def test_by_lot_and_export(lab, tmp_path):
    db, u = lab
    S.add_antibodies(db, u["imu"])
    db.lab.set_antibody_details(S.antibodies(db)["HER2"], u["imu"], lot="H-1")
    oid = _ihc(db, u, names=("HER2", "Ki-67"))
    found = R.by_lot(db.conn, " h-1 ")
    assert [(x["order_id"], x["name"], x["case_number"]) for x in found] == [(oid, "HER2", "1234/26")]
    assert R.by_lot(db.conn, "") == [] and R.by_lot(db.conn, "X") == []
    run = R.runs(db.conn)[0]
    R.all_ok(db.conn, run["id"], u["imu"], tissue="K-1")
    controls, slides = R.export_rows(db.conn, "2026-12-01", "2026-12-31")
    assert [r[3:8] for r in controls] == [["HER2", 1, "u redu", "u redu", "K-1"]]
    assert [r[6:] for r in slides] == [["HER2", "", "H-1", "", "kontrola u redu"],
                                       ["Ki-67", "", "", "", "bez kontrole"]]
    path = tmp_path / "kontrole.xlsx"
    R.export_xlsx(db.conn, path, "2026-12-01", "2026-12-31")
    from openpyxl import load_workbook
    wb = load_workbook(path)
    assert wb.sheetnames == ["Kontrole bojenja", "Pločice po lotu"]
    assert wb["Kontrole bojenja"]["D2"].value == "HER2" and wb["Pločice po lotu"]["I2"].value == "H-1"
    assert R.export_rows(db.conn, "2026-11-01", "2026-11-30") == ([], [])


def test_older_database_gets_the_tables(tmp_path, protocols):
    from sinoptik.db import CaseDB
    db = CaseDB(tmp_path / "o.db", protocols)
    for t in ("lab_run_controls", "lab_run_lines", "lab_runs"):
        db.conn.execute(f"DROP TABLE {t}")
    db.conn.execute("DELETE FROM settings WHERE key LIKE 'start_ok:%'")   # SU2: an older program left no mark
    db.conn.commit()
    db.conn.close()
    db = CaseDB(tmp_path / "o.db", protocols)
    try:
        names = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'trigger')")}
        assert {"lab_runs", "lab_run_lines", "lab_run_controls", "live_lab_run_controls_insert"} <= names
    finally:
        db.conn.close()


# ---------------------------------------------------------------- the window, the card, the report
@pytest.fixture
def quiet(qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    texts = []
    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, lambda *a, **k: texts.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: texts.append(a[2]) or QMessageBox.Yes)
    return texts


def _dialog(db, u):
    from PySide6.QtCore import QDate
    from sinoptik.ui.ihc_runs import ControlsDialog
    d = ControlsDialog(db, u["imu"])
    d.date_from.setDate(QDate(2026, 12, 1))
    d.date_to.setDate(QDate(2026, 12, 31))
    return d


def test_window_judges_runs_repeats_and_finds_a_lot(lab, quiet, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    db, u = lab
    s1 = _stainer(db, u)
    S.add_antibodies(db, u["imu"])
    db.lab.set_antibody_details(S.antibodies(db)["ER"], u["imu"], lot="E-5")
    a = _ihc(db, u, names=("ER", "PR"), stainer=s1)
    _ihc(db, u, names=("Ki-67",), block="B1", stainer=s1, tura="3")
    d = _dialog(db, u)
    assert [b.run["tura"] for b in d.boxes] == ["1"]               # the run without ER/PR/HER2/PD-L1 is only counted
    assert d.tabs.tabText(0) == "Ture bojenja (1 čeka)"
    box = d.boxes[0]
    c, pos, neg, tissue, comment = box.rows[1]                     # PR
    assert c["antibody"] == "PR"
    pos.setCurrentIndex(2)                                         # positive control not in order
    neg.setCurrentIndex(1)
    tissue.setText("tonzila")
    box.save()
    d.boxes[0].all_ok()                                            # ER: in order; PR keeps „nije u redu”
    assert R.states(db.conn, [a]) == {(a, 1): R.OK, (a, 2): R.FAILED}
    assert d.tabs.tabText(1) == "Ponoviti (1)" and d.repeat_table.rowCount() == 1
    assert d.repeat_table.item(0, 2).text() == "PR"
    d.stainer.setCurrentIndex(d.stainer.findData(s1))
    d.tura.setCurrentText("2")
    d.repeat()
    assert R.line_state(db.conn, a, 2) == R.REPEATING and d.repeat_table.rowCount() == 0
    assert quiet == []
    d.lot.setText("E-5")
    d.find_lot()
    assert d.lot_table.rowCount() == 1 and d.lot_table.item(0, 4).text() == "ER"
    assert "obojeno je 1 pločica" in d.lot_note.text()
    path = tmp_path / "k.xlsx"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))
    d.export()
    assert path.exists() and quiet[-1].startswith("Sačuvano")
    d.repeat()                                                     # nothing left to repeat: told why
    assert quiet[-1] == "Izaberite pločice koje se ponavljaju."
    d.close()


def test_board_has_the_window_for_imunolab_and_the_card_says_ponoviti(lab, qapp, monkeypatch):
    from PySide6.QtWidgets import QApplication, QLabel, QMessageBox
    from sinoptik.ui.lab_window import LabWindow
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.Ok)
    db, u = lab
    a = _ihc(db, u, names=("ER", "Ki-67"))
    w = LabWindow(db, u["imu"], standalone=True)
    try:
        assert w.a_controls.isVisible()
        R.judge(db.conn, R.runs(db.conn)[0]["id"], "ER", u["imu"], pos_ok=True, neg_ok=False)
        w.reload(force=True)
        card = next(c for col in w.columns.values() for c in col.cards if c.order["id"] == a)
        texts = [lb.text() for lb in card.findChildren(QLabel)]
        assert any("Ponoviti: ER (kontrola nije prošla)" in t for t in texts)
    finally:
        w.close()
        f = getattr(w, "_activity", None)
        if f is not None:
            QApplication.instance().removeEventFilter(f)
    his = LabWindow(db, u["his"], standalone=True)
    try:
        assert his.a_controls.isVisible()                           # 3b/3c: Histolab has its own controls
    finally:
        his.close()
        f = getattr(his, "_activity", None)
        if f is not None:
            QApplication.instance().removeEventFilter(f)


def test_report_rows_show_the_control_state(lab, qapp):
    from PySide6.QtWidgets import QMainWindow
    from sinoptik import ihc as I
    from sinoptik.ui.lab_results import IhcSection
    db, u = lab
    a = _ihc(db, u, names=("ER", "Ki-67"))
    db.lab.finish(a, u["imu"])
    order = db.lab.get(a)
    w = QMainWindow()
    w.db = db
    section = IhcSection()
    w.setCentralWidget(section)
    rows = I.order_lines(order)
    states = I.states([order])

    def notes():
        section.set_rows(rows, states, True)
        return [x.qc_label.text() if x.qc_label.isVisibleTo(x) else "" for x in section.list.widgets]
    assert notes() == ["Kontrola bojenja: kontrola bojenja još nije upisana", ""]
    run = R.runs(db.conn)[0]["id"]
    R.judge(db.conn, run, "ER", u["imu"], pos_ok=False, neg_ok=True)
    assert notes() == ["Kontrola bojenja: kontrola nije prošla – ponoviti", ""]
    R.judge(db.conn, run, "ER", u["imu"], pos_ok=True, neg_ok=True)
    assert notes() == ["", ""]
    w.close()
