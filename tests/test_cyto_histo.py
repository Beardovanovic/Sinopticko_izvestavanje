"""Cytology versus histology (coordinator's design of 5 Dec 2026): a signed cytology case of the same patient (hospital
patient ID only) and organ, signed at most 12 months before the histology case was opened, is judged in the sign-out
of the histology case – nothing preselected, „Kasnije” signs and leaves the pair „Čeka”, offered again at the next
signature and answerable from the line on the case – shown on both cases, the Administrator's list with Excel."""
import json
import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import cyto_histo as X  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
HISTO = "breast_invasive_bx"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def _users(db):
    mk = lambda n, full, role: db.users.create(n, full, role, "lozinka-1234", title="dr", must_change=False)
    return {"admin": mk("admin", "Ana Admin", "admin"), "pat": mk("pat", "Petar Patolog", "pathologist"),
            "rez": mk("rez", "Rade Rezident", "resident")}


@pytest.fixture()
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "ch.db", protocols)
    return db, _users(db)


def _cyto(db, protocols, number="500/26", pid="P-7", category="malignant", status="final", user=None,
          protocol="cy_breast"):
    meta = {"case_number": number, "patient_id": pid, "pathologist": ""}
    return db.save(None, meta, protocols[protocol], {"category": category}, "tekst", status, user=user)


def _histo(db, protocols, number="600/26", pid="P-7", status="draft", user=None, protocol=HISTO, case_id=None):
    meta = {"case_number": number, "patient_id": pid, "pathologist": ""}
    return db.save(case_id, meta, protocols[protocol], {}, "tekst", status, user=user)


# ---------------------------------------------------------------- the core (no Qt)
def test_table_without_a_new_schema_number_and_the_map(env, protocols):
    db, _ = env
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 22
    names = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master")}
    assert "cyto_histo" in names and "live_cyto_histo_insert" in names
    m = X.organ_map()
    assert "cy_serous" not in m and "cy_other_fluid" not in m                 # fluids never paired by themselves
    for cy, histo in m.items():
        assert cy in protocols, cy
        for pid in histo:
            assert pid in protocols and not pid.startswith("cy_"), pid
    assert X.templates_for("breast_invasive_res") == ["cy_breast"] and X.templates_for("cy_breast") == []
    assert X.templates_for("thyroid") == ["cy_thyroid"] and X.templates_for("stomach") == []


def test_pairing_same_patient_same_organ_within_twelve_months(env, protocols):
    db, u = env
    c = _cyto(db, protocols, user=u["pat"])
    _cyto(db, protocols, "501/26", pid="P-8", user=u["pat"])                  # another patient
    _cyto(db, protocols, "502/26", category="benign", status="draft", user=u["pat"])   # not signed
    _cyto(db, protocols, "503/26", protocol="cy_thyroid", category="vi", user=u["pat"])  # another organ
    h = _histo(db, protocols, user=u["pat"])
    assert [p["id"] for p in X.candidates(db.conn, h)] == [c]
    assert X.category_text(X.candidates(db.conn, h)[0], protocols) == "Maligno"
    old = (datetime.now() - timedelta(days=400)).isoformat(timespec="seconds")
    with db.conn:
        db.conn.execute("UPDATE cases SET finalized_at=? WHERE id=?", (old, c))
    assert X.candidates(db.conn, h) == []                                     # signed more than 12 months before
    with db.conn:
        db.conn.execute("UPDATE cases SET finalized_at=? WHERE id=?", (datetime.now().isoformat(), c))
    assert X.candidates(db.conn, None, protocol_id=HISTO, patient_id=" P-7 ")  # an unsaved case: what the window has


def test_no_patient_id_no_pairing(env, protocols):
    db, u = env
    _cyto(db, protocols, pid="", user=u["pat"])
    h = _histo(db, protocols, pid="", user=u["pat"])
    assert X.candidates(db.conn, h) == [] and not X.needs_answer(db.conn, h)


def test_record_later_and_judged_once(env, protocols):
    db, u = env
    c1 = _cyto(db, protocols, user=u["pat"])
    c2 = _cyto(db, protocols, "504/26", category="benign", user=u["pat"])
    h = _histo(db, protocols, status="final", user=u["pat"])
    with pytest.raises(ValueError, match="razlog"):
        X.record(db.conn, h, {c1: ("veca", " ")}, u["pat"])
    with pytest.raises(ValueError, match="ocenu"):
        X.record(db.conn, h, {c1: ("ceka", "")}, u["pat"])
    assert X.later(db.conn, h, u["pat"]) == 2                                  # „Kasnije”: both wait
    assert {r["category"] for r in X.for_case(db.conn, h)} == {"ceka"}
    assert len(X.candidates(db.conn, h)) == 2                                  # offered again
    assert X.record(db.conn, h, {c1: ("manja", "uzorkovanje")}, u["pat"]) == 1
    assert X.get(db.conn, h, c1)["category"] == "manja" and X.get(db.conn, h, c2)["category"] == "ceka"
    assert [p["id"] for p in X.candidates(db.conn, h)] == [c2]
    with pytest.raises(ValueError, match="nije otvoren par"):
        X.record(db.conn, h, {c1: ("saglasno", "")}, u["pat"])
    h2 = _histo(db, protocols, "601/26", user=u["pat"])                        # a later resection: c1 is judged
    assert [p["id"] for p in X.candidates(db.conn, h2)] == [c2]
    line = X.line(db.conn, h)
    assert line.startswith("Korelacija sa citologijom: 500/26 · Manja razlika (uzorkovanje) · dr Petar Patolog")
    assert "504/26 · Čeka" in line
    assert X.line(db.conn, c1).startswith("Korelacija sa histologijom: 600/26 · Manja razlika")
    audit = [r[0] for r in db.conn.execute("SELECT action FROM audit WHERE case_id=?", (c1,))]
    assert "korelacija citologija-histologija" in audit


def test_administrator_list_and_excel(env, protocols, tmp_path):
    db, u = env
    c = _cyto(db, protocols, user=u["pat"])
    h = _histo(db, protocols, status="final", user=u["pat"])
    X.record(db.conn, h, {c: ("saglasno", "")}, u["pat"])
    today = datetime.now().date().isoformat()
    recs = X.period(db.conn, today, today)
    assert X.table_rows(recs) == [[datetime.now().strftime("%d.%m.%Y."), "500/26", "600/26", "P-7", "Saglasno", "",
                                   "dr Petar Patolog"]]
    X.to_xlsx(tmp_path / "ch.xlsx", recs)
    assert (tmp_path / "ch.xlsx").exists()


# ---------------------------------------------------------------- the windows
@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def window(qapp, protocols, monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMessageBox
    import sinoptik.ui.main_window as MW
    from sinoptik.ui import communications as comm_ui
    from sinoptik.ui import cyto_histo as UI
    asked, picks = [], []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: asked.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(MW, "confirm_password", lambda *a, **k: True)

    def exec_(d):                    # the dialog: "later", "cancel", or {cyto_case: (category, reason)}
        exec_.seen = d
        exec_.preselected = any(b.isChecked() for bs in d.buttons.values() for b in bs.values())
        if not picks:
            return 0
        pick = picks.pop(0)
        if pick == "later":
            d.later_btn.click()
            return 1
        for cid, (cat, reason) in pick.items():
            d.buttons[cid][cat].setChecked(True)
            d.reasons[cid].setText(reason)
        d.accept()
        return 1 if d.result_value else 0
    monkeypatch.setattr(UI.CorrelationDialog, "exec", exec_)
    made = []

    def make(db, user):
        w = MW.MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"w{len(made)}.ini"), QSettings.IniFormat)
        w.asked, w.picks, w.exec_ = asked, picks, exec_
        made.append(w)
        return w
    yield make
    for w in made:
        comm_ui.close_offer(w)
        w.dirty = False
        w.close()
        for f in w.findChildren(MW._ActivityFilter):
            QApplication.instance().removeEventFilter(f)


def test_sign_out_asks_nothing_preselected_and_later_never_blocks(window, env, protocols):
    db, u = env
    c = _cyto(db, protocols, user=u["pat"])
    h = _histo(db, protocols, user=u["pat"])
    w = window(db, u["pat"])
    w.open_case(h)
    assert w.ch_row.isHidden()
    w.finalize()                                                     # „Odustani od potpisa”: nothing signed
    assert db.get(h)["status"] == "draft" and X.for_case(db.conn, h) == []
    assert w.exec_.preselected is False                              # a deliberate click
    w.picks.append("later")                                          # „Kasnije”: signed, the pair waits
    w.finalize()
    assert db.get(h)["status"] == "final" and X.get(db.conn, h, c)["category"] == "ceka"
    assert not w.ch_row.isHidden() and not w.ch_answer_btn.isHidden() and "Čeka" in w.l_cyto_histo.text()
    w.picks.append({c: ("saglasno", "")})                            # answered from the line on the case
    w.ch_answer_btn.click()
    assert X.get(db.conn, h, c)["category"] == "saglasno" and w.ch_answer_btn.isHidden()
    assert "Saglasno · dr Petar Patolog" in w.l_cyto_histo.text()
    w.open_case(c)                                                   # shown on the cytology case too
    assert w.l_cyto_histo.text().startswith("Korelacija sa histologijom: 600/26 · Saglasno")


def test_judged_in_the_sign_out(window, env, protocols):
    db, u = env
    c = _cyto(db, protocols, user=u["pat"])
    h = _histo(db, protocols, user=u["pat"])
    w = window(db, u["pat"])
    w.open_case(h)
    w.picks.append({c: ("veca", "")})                                # a difference needs a reason
    w.finalize()
    assert any("razlog" in a for a in w.asked) and db.get(h)["status"] == "draft"
    w.picks.append({c: ("veca", "tumačenje")})
    w.finalize()
    assert db.get(h)["status"] == "final" and X.get(db.conn, h, c)["category"] == "veca"
    assert not w.ch_row.isHidden() and w.ch_answer_btn.isHidden()      # judged: the line, no button
    assert "Veća razlika (tumačenje)" in w.l_cyto_histo.text()


def test_a_case_without_pairs_signs_as_before(window, env, protocols):
    db, u = env
    h = _histo(db, protocols, protocol="stomach", user=u["pat"])
    w = window(db, u["pat"])
    w.open_case(h)
    w.finalize()
    assert db.get(h)["status"] == "final" and not hasattr(w.exec_, "seen") and w.ch_row.isHidden()


def test_administrator_window(window, env, protocols, monkeypatch, tmp_path):
    db, u = env
    c = _cyto(db, protocols, user=u["pat"])
    h = _histo(db, protocols, status="final", user=u["pat"])
    X.later(db.conn, h, u["pat"])
    w = window(db, u["admin"])
    from sinoptik.ui import cyto_histo as UI
    d = UI.CorrelationAdminDialog(db, w)
    assert d.table.rowCount() == 1 and d.table.item(0, 4).text() == "Čeka" and d.count.text() == "Ukupno: 1"
    path = tmp_path / "a.xlsx"
    monkeypatch.setattr(UI.QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))
    d.export()
    assert path.exists() and json.dumps(X.table_rows(d.recs))
    d.close()
