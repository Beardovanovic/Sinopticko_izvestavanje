"""P12 „Raniji nalazi”: the patient's earlier signed cases in a strip, and the values that disagree with them listed
once at sign-out (never blocking), „Provereno” with a note, rules as data switched by the Administrator, his list
with Excel export."""
import os
from datetime import date, timedelta
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import case_sections as CS  # noqa: E402
from sinoptik import frozen as F  # noqa: E402
from sinoptik import live  # noqa: E402
from sinoptik import raniji_nalazi as R  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import CHOICE, MULTI, load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
BX, RES = "breast_invasive_bx", "breast_invasive_res"
PID = "H-1001"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def _users(db):
    mk = lambda n, full, role: db.users.create(n, full, role, "lozinka-1234", title="dr", must_change=False)
    return {"admin": mk("admin", "Ana Admin", "admin"), "pat": mk("pat", "Petar Patolog", "pathologist"),
            "rez": mk("rez", "Rade Rezident", "resident")}


@pytest.fixture()
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "r.db", protocols)
    return db, _users(db)


def _ihc(*rows):
    return {"v": 2, "rows": [dict(r) for r in rows], "orders": []}


def bx_answers(side="left", type_="invasive_carcinoma_of_no_speci", grade="grade_2", ihc=None):
    a = {"specimen_laterality": side, "histologic_type": type_, "histologic_grade": "nottingham_score",
         "overall_grade": grade}
    a[CS.IHC_KEY] = ihc if ihc is not None else _ihc(
        {"antibody": "ER", "result": "pozitivan", "percent": 90, "intensity": "jak"},
        {"antibody": "PR", "result": "negativan"},
        {"antibody": "Ki-67", "result": "pozitivan", "percent": 40, "intensity": "jak"})
    return a


def res_answers(side="left", type_="ilc_classic", grade="g2", er="0", pr="50", ki67="10", her2="3plus"):
    return {"laterality": side, "histologic_type": type_, "overall_grade": grade,
            "biomarkers_done": ["er", "pr", "her2_ihc", "ki67"], "er_percent": er, "pr_percent": pr,
            "ki67": "exact", "ki67:exact": ki67, "her2_ihc": her2}


def _save(db, protocols, pid, answers, number, status="final", patient=PID, user=None, case_id=None):
    meta = {"case_number": number, "patient_id": patient, "pathologist": ""}
    return db.save(case_id, meta, protocols[pid], answers, "tekst", status, user=user)


def _find(db, protocols, case_id, pid, answers, patient=PID, **kw):
    return R.find(db.conn, protocols, case_id, pid, answers, patient, **kw)


# ---------------------------------------------------------------- the rules file
def test_rules_file_matches_the_protocols(protocols):
    """Every protocol, item, option id and prefix of the rules exists (a typo would silently compare nothing)."""
    data = R.rules_data()
    fields = data["fields"]
    assert data["side_field"] in fields
    for name, field in fields.items():
        classes = set(field["classes"])
        for src in field["sources"]:
            if "ihc" in src:
                for key in ("negative", "positive"):
                    assert set(src.get(key) or []) <= classes, (name, key)
                assert {c for _u, c in src.get("bands", [])} <= classes
                continue
            assert src["protocols"], name
            for pid in src["protocols"]:
                assert pid in protocols, (name, pid)
                if "fixed" in src:
                    assert src["fixed"] in classes
                    continue
                items = {it.id: it for s in protocols[pid].sections for it in s.items}
                if src["item"] not in items:
                    assert pid == "thyroid" and src["item"] == "specimen_site", (name, pid, src["item"])
                    continue
                it = items[src["item"]]
                opts = {o.id for o in it.options}
                for code, cls in (src.get("map") or {}).items():
                    assert code in opts, (name, pid, code)
                    assert set(cls if isinstance(cls, list) else [cls]) <= classes
                for prefix, cls in (src.get("prefix") or {}).items():
                    assert any(o.startswith(prefix) for o in opts), (name, pid, prefix)
                    assert cls in classes
                if src.get("bands"):
                    assert {c for _u, c in src["bands"]} <= classes
                    assert it.type not in (CHOICE, MULTI) or any(o.input == "number" for o in it.options)
    ids = [r["id"] for r in data["rules"]]
    assert len(ids) == len(set(ids))
    for r in data["rules"]:
        assert r["field"] in fields and r["a"] and int(r["days"]) > 0
        for pid in r["a"] + r.get("b", []):
            assert pid in protocols, (r["id"], pid)
    on = {r["id"] for r in R.rules(data) if r["on"]}
    assert {"dojka_tip", "dojka_gradus", "dojka_er", "dojka_pr", "dojka_her2", "dojka_ki67", "dcis_gradus",
            "stitasta_citologija", "kolon_malignitet", "prostata_malignitet"} <= on
    assert not on & {"koza_malignitet", "zeludac_malignitet", "zucna_kesa_malignitet", "apendiks_malignitet"}


def test_table_without_a_new_schema_number(env):
    db, _ = env
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 22
    names = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master")}
    assert "prior_checks" in names and "live_prior_checks_insert" in names


# ---------------------------------------------------------------- classes and disagreements
def test_classes_of_report_addendum_and_ihc_rows(protocols):
    data = R.rules_data()
    got = R.case_classes(data, protocols, BX, bx_answers())
    assert got == {"strana": {"L"}, "dojka_tip": {"nst"}, "dojka_gradus": {"2"}, "er": {"pos"}, "pr": {"neg"},
                   "ki67": {"high"}}
    got = R.case_classes(data, protocols, RES, res_answers(er="5", pr="0.5", ki67="30", her2="0plus"))
    assert got["er"] == {"low"} and got["pr"] == {"neg"} and got["ki67"] == {"high"} and got["her2"] == {"0+"}
    # a row „pozitivan” without a percent is low or pos; a biomarker addendum counts like the report
    rows = bx_answers(ihc=_ihc({"antibody": "Estrogen receptor", "result": "pozitivan", "intensity": "jak"}))
    addendum = ("breast_bmk", {"test_performed": ["progesterone_receptor_status", "her2_by_immunohistochemistry_s"],
                               "her2_by_immunohistochemistry_status": "equivocal_weak_to_moderate_com",
                               "progesterone_receptor_status": "positive"})
    got = R.case_classes(data, protocols, BX, rows, [addendum])
    assert got["er"] == {"low", "pos"} and got["her2"] == {"low"} and got["pr"] == {"low", "pos"}
    assert R.class_text(data, "er", got["er"]) == "nisko pozitivan (1–10%) ili pozitivan (>10%)"
    # what is not in a map is not compared
    assert "dojka_gradus" not in R.case_classes(data, protocols, RES, res_answers(grade="cnd"))
    assert R.case_classes(data, protocols, "cy_thyroid", {"category": "iv"}) == {}


def test_biopsy_against_resection_of_the_breast(env, protocols):
    db, u = env
    bx = _save(db, protocols, BX, bx_answers(), "100/26", user=u["pat"])
    found = _find(db, protocols, None, RES, res_answers())
    by_rule = {d["rule_id"]: d for d in found}
    assert set(by_rule) == {"dojka_tip", "dojka_er", "dojka_pr", "dojka_ki67"}       # grade 2 = 2, HER2 not on bx
    er = by_rule["dojka_er"]
    assert er["prior_id"] == bx and er["prior_number"] == "100/26" and er["now_key"] == "neg"
    assert er["prior_key"] == "pos" and er["check"] is None
    assert R.line_text(er) == ("Dojka – ER (biopsija i resekcija): sada negativan (<1%); 100/26 ("
                               f"{date.today():%d.%m.%Y.}): pozitivan (>10%)")
    # the same pair the other way round (the resection signed first)
    res = _save(db, protocols, RES, res_answers(), "200/26", patient="H-2", user=u["pat"])
    assert {d["rule_id"] for d in _find(db, protocols, None, BX, bx_answers(), patient="H-2")} == set(by_rule)
    assert _find(db, protocols, res, RES, res_answers(), patient="H-2") == []        # itself never
    # agreement: nothing listed
    same = res_answers(type_="nst", er="95", pr="0", ki67="45")
    assert _find(db, protocols, None, RES, same) == []


def test_other_side_drafts_old_cases_and_other_patients_are_not_compared(env, protocols):
    db, u = env
    _save(db, protocols, BX, bx_answers(side="right"), "110/26", user=u["pat"])
    assert _find(db, protocols, None, RES, res_answers(side="left")) == []           # the other breast
    _save(db, protocols, BX, bx_answers(), "111/26", status="draft", user=u["pat"])
    _save(db, protocols, BX, bx_answers(), "112/26", patient="H-9", user=u["pat"])
    assert _find(db, protocols, None, RES, res_answers()) == []                      # a draft, another patient
    old = _save(db, protocols, BX, bx_answers(), "113/26", user=u["pat"])
    db.conn.execute("UPDATE cases SET finalized_at=? WHERE id=?",
                    ((date.today() - timedelta(days=400)).isoformat() + "T10:00:00", old))
    db.conn.commit()
    assert _find(db, protocols, None, RES, res_answers()) == []                      # past the 365 days
    assert _find(db, protocols, None, RES, res_answers(), today=date.today() - timedelta(days=300))


def test_benign_and_malignant_at_the_same_site(env, protocols):
    db, u = env
    _save(db, protocols, "nt_colon_bx", {"diagnosis": "hronicni_nespecificni_kolitis"}, "120/26", user=u["pat"])
    found = _find(db, protocols, None, "colorectal_res", {})
    assert [(d["rule_id"], d["now_text"], d["prior_text"]) for d in found] == [
        ("kolon_malignitet", "maligno", "bez maligniteta")]
    assert _find(db, protocols, None, "nt_colon_bx", {}) == []                        # benign after benign
    R.set_rule_choices(db.conn, {"kolon_malignitet": False})
    assert _find(db, protocols, None, "colorectal_res", {}) == []                     # the Administrator's switch
    R.set_rule_choices(db.conn, {"kolon_malignitet": True, "koza_malignitet": True})
    assert _find(db, protocols, None, "colorectal_res", {})
    _save(db, protocols, "nt_skin", {}, "121/26", user=u["pat"])
    assert [d["rule_id"] for d in _find(db, protocols, None, "skin_merkel", {})] == ["koza_malignitet"]
    R.set_rule_choices(db.conn, {})
    assert _find(db, protocols, None, "skin_merkel", {}) == []                        # off by default


def test_thyroid_cytology_against_histology(env, protocols):
    db, u = env
    cy = _save(db, protocols, "cy_thyroid", {"category": "ii", "specimen_site": "right_lobe"}, "C-5/26", user=u["pat"])
    histo = {"histologic_tumor_types_and_subtypes": "malignant_follicular_cell_deri_12", "tumor_site": ["right_lobe"]}
    found = _find(db, protocols, None, "thyroid", histo)
    assert [(d["rule_id"], d["prior_id"]) for d in found] == [("stitasta_citologija", cy)]
    assert _find(db, protocols, None, "thyroid", {**histo, "tumor_site": ["left_lobe"]}) == []     # other lobe
    low_risk = {"histologic_tumor_types_and_subtypes": "low_risk_follicular_cell_deriv"}
    assert _find(db, protocols, None, "thyroid", low_risk) == []                                   # not compared
    db.conn.execute("UPDATE cases SET answers=? WHERE id=?", ('{"category": "iv"}', cy))
    db.conn.commit()
    assert _find(db, protocols, None, "thyroid", histo) == []                                      # Betezda IV


def test_never_against_its_own_ex_tempore(env, protocols):
    db, u = env
    meta = {"case_number": "130/26", "patient_id": PID, "pathologist": "", "et_stage": F.STAGE_FINDING}
    et = db.save(None, meta, protocols[BX], {**bx_answers(), CS.FROZEN_KEY: {"active": True, "text": "Karcinom."}},
                 "tekst", "final", user=u["pat"])
    rest = db.create_linked_case(et, F.second_number("130/26"), protocols[RES], u["pat"])
    assert _find(db, protocols, rest, RES, res_answers()) == []                       # 1b judges that pair
    assert _find(db, protocols, None, RES, res_answers())                             # another case: listed


def test_checked_with_a_note_and_listed_again_when_a_value_changes(env, protocols, tmp_path):
    db, u = env
    _save(db, protocols, BX, bx_answers(), "140/26", user=u["pat"])
    res = _save(db, protocols, RES, res_answers(), "141/26", status="draft", user=u["pat"])
    found = _find(db, protocols, res, RES, res_answers())
    er = next(d for d in found if d["rule_id"] == "dojka_er")
    before = live.counters(db.conn)[live.CASES]
    R.mark(db.conn, res, er, "  ponovljeno bojenje,   isti rezultat ", u["pat"])
    R.mark(db.conn, res, er, "drugi put", u["pat"])                                  # kept once, the first
    assert live.counters(db.conn)[live.CASES] > before
    rec = db.conn.execute("SELECT * FROM prior_checks").fetchall()
    assert len(rec) == 1 and rec[0]["note"] == "ponovljeno bojenje, isti rezultat"
    assert rec[0]["by_name"] == "dr Petar Patolog" and rec[0]["now_text"] == "negativan (<1%)"
    again = _find(db, protocols, res, RES, res_answers())
    assert next(d for d in again if d["rule_id"] == "dojka_er")["check"]["note"] == "ponovljeno bojenje, isti rezultat"
    assert {d["rule_id"] for d in R.open_lines(again)} == {"dojka_tip", "dojka_pr", "dojka_ki67"}
    assert db.conn.execute("SELECT COUNT(*) FROM audit WHERE case_id=? AND action='raniji nalazi provereno'",
                           (res,)).fetchone()[0] == 2
    changed = _find(db, protocols, res, RES, res_answers(er="5"))                     # ER now low: a new line
    assert "dojka_er" in {d["rule_id"] for d in R.open_lines(changed)}
    with pytest.raises(ValueError):
        R.mark(db.conn, None, er)
    # the Administrator's list and Excel
    recs = R.period(db.conn, "2026-01-01", date.today().isoformat())
    rows = R.table_rows(recs)
    assert rows == [[f"{date.today():%d.%m.%Y.}", "141/26", "140/26", PID, "Dojka – ER (biopsija i resekcija)",
                     "negativan (<1%)", "pozitivan (>10%)", "ponovljeno bojenje, isti rezultat", "dr Petar Patolog"]]
    path = tmp_path / "r.xlsx"
    R.to_xlsx(path, recs)
    from openpyxl import load_workbook
    ws = load_workbook(path).worksheets[0]
    assert ws.max_row == 2 and ws.cell(1, 3).value == "Raniji PH broj"


def test_strip_rows_signed_only_with_the_diagnosis_line(env, protocols):
    db, u = env
    bx = _save(db, protocols, BX, bx_answers(), "150/26", user=u["pat"])
    _save(db, protocols, "nt_colon_bx", {}, "151/26", status="draft", user=u["pat"])
    _save(db, protocols, BX, bx_answers(), "152/26", patient="H-7", user=u["pat"])
    rows = R.strip_rows(db.conn, protocols, R.rules_data(), f"  {PID} ")
    assert [r["id"] for r in rows] == [bx]
    assert rows[0]["protocol"] == protocols[BX].title and rows[0]["date"] == f"{date.today():%d.%m.%Y.}"
    assert rows[0]["diagnosis"] == "Invazivni karcinom bez specijalnog tipa (duktalni); Gradus 2 (zbir skorova 6 ili 7)"
    assert R.strip_rows(db.conn, protocols, R.rules_data(), PID, exclude=bx) == []
    assert R.strip_rows(db.conn, protocols, R.rules_data(), "") == []


# ---------------------------------------------------------------- the window (Qt)
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def window(qapp, protocols, monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMessageBox
    import sinoptik.ui.main_window as MW
    from sinoptik.ui import communications as comm_ui
    from sinoptik.ui import raniji_nalazi as UI
    asked, plan = [], []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: asked.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(MW, "confirm_password", lambda *a, **k: True)

    def exec_(d):                         # the disagreement dialog: ticks what the test planned, then a button
        exec_.seen.append([x["rule_id"] for x in d.lines])
        go, ticks = plan.pop(0) if plan else (False, {})
        for i, x in enumerate(d.lines):
            if x["rule_id"] in ticks:
                d.checks[i].setChecked(True)
                d.notes[i].setText(ticks[x["rule_id"]])
        return 1 if go else 0
    exec_.seen = []
    monkeypatch.setattr(UI.CheckDialog, "exec", exec_)
    made = []

    def make(db, user):
        w = MW.MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"w{len(made)}.ini"), QSettings.IniFormat)
        w.asked, w.plan, w.exec_ = asked, plan, exec_
        made.append(w)
        return w
    yield make
    for w in made:
        comm_ui.close_offer(w)
        w.dirty = False
        w.close()
        for f in w.findChildren(MW._ActivityFilter):
            QApplication.instance().removeEventFilter(f)


def test_strip_and_sign_out_never_blocking(window, env, protocols):
    db, u = env
    bx = _save(db, protocols, BX, bx_answers(), "160/26", user=u["pat"])
    res = _save(db, protocols, RES, res_answers(), "161/26", status="draft", user=u["pat"])
    w = window(db, u["pat"])
    w.open_case(res)
    assert not w.l_prior.isHidden()
    assert f'href="case:{bx}"' in w.l_prior.text() and "160/26" in w.l_prior.text()
    w.l_prior.linkActivated.emit(f"case:{bx}")                       # shown read only in „Pacijent”
    assert w.right_tabs.currentIndex() == w.right_tabs.indexOf(w.patient_list.parentWidget())
    assert w.patient_list.currentItem().data(0x0100) == bx
    w.finalize()                                                     # „Nazad na izveštaj”: nothing signed
    assert w.exec_.seen[-1] == ["dojka_tip", "dojka_er", "dojka_pr", "dojka_ki67"]
    assert db.get(res)["status"] == "draft"
    w.plan.append((False, {"dojka_tip": "lobularni po E-kadherinu"}))   # a tick is kept even when going back
    w.finalize()
    assert db.get(res)["status"] == "draft"
    w.plan.append((True, {}))                                        # the rest is not ticked: still signs
    w.finalize()
    assert w.exec_.seen[-1] == ["dojka_er", "dojka_pr", "dojka_ki67"]
    assert db.get(res)["status"] == "final"
    rec = db.conn.execute("SELECT rule_id, note, case_id FROM prior_checks").fetchall()
    assert [tuple(r) for r in rec] == [("dojka_tip", "lobularni po E-kadherinu", res)]


def test_new_case_marks_written_after_signing_and_hidden_for_a_technician(window, env, protocols):
    db, u = env
    _save(db, protocols, "nt_prostate_bx", {}, "170/26", user=u["pat"])
    w = window(db, u["pat"])
    w.new_case(ask=False)
    w.f_case.setText("171/26")
    w.f_pid.setText(PID)
    w.f_protocol.setCurrentIndex(w.f_protocol.findData("prostate_needle_case_bx"))
    w.refresh_patient_cases()
    assert not w.l_prior.isHidden() and "170/26" in w.l_prior.text()
    w.plan.append((True, {"prostata_malignitet": ""}))
    w.finalize()
    cid = db.conn.execute("SELECT id FROM cases WHERE case_number='171/26'").fetchone()[0]
    assert db.get(cid)["status"] == "final"
    assert [tuple(r) for r in db.conn.execute("SELECT case_id, rule_id, note FROM prior_checks")] == [
        (cid, "prostata_malignitet", None)]
    tech = db.users.create("teh", "Tea Tehničar", "technician", "lozinka-1234", must_change=False, lab="histo")
    from sinoptik.ui import raniji_nalazi as UI

    class Win:
        user, grossing = tech, False
    assert not UI.allowed(Win())


def test_administrator_window(window, env, protocols, monkeypatch, tmp_path):
    db, u = env
    _save(db, protocols, BX, bx_answers(), "180/26", user=u["pat"])
    res = _save(db, protocols, RES, res_answers(), "181/26", status="draft", user=u["pat"])
    R.mark(db.conn, res, _find(db, protocols, res, RES, res_answers())[0], "", u["pat"])
    w = window(db, u["admin"])
    from sinoptik.ui import raniji_nalazi as UI
    d = UI.PriorAdminDialog(db, w)
    assert d.table.rowCount() == 1 and d.table.item(0, 1).text() == "181/26" and d.count.text() == "Ukupno: 1"
    d.rule_boxes["dojka_er"].setChecked(False)
    d.rule_boxes["koza_malignitet"].setChecked(True)
    d.save_rules()
    on = {r["id"] for r in R.active_rules(db.conn, R.rules_data())}
    assert "dojka_er" not in on and "koza_malignitet" in on
    path = tmp_path / "a.xlsx"
    monkeypatch.setattr(UI.QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))
    d.export()
    assert path.exists()
    d.close()
