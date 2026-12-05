"""1b: ex tempore versus the final diagnosis – judged in the sign-out of the linked regular case (a required choice,
„Saglasno” one click), „Bez daljeg materijala” for an ex tempore without a regular case, shown on both cases, the
Administrator's list with counts per category and Excel export."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import case_sections as CS  # noqa: E402
from sinoptik import et_agreement as A  # noqa: E402
from sinoptik import frozen as F  # noqa: E402
from sinoptik import live  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PROTO = "breast_invasive_res"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def _users(db):
    mk = lambda n, full, role: db.users.create(n, full, role, "lozinka-1234", title="dr", must_change=False)
    return {"admin": mk("admin", "Ana Admin", "admin"), "pat": mk("pat", "Petar Patolog", "pathologist"),
            "rez": mk("rez", "Rade Rezident", "resident")}


@pytest.fixture()
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "e.db", protocols)
    return db, _users(db)


def _et(db, protocols, number="800/26", status="final", user=None, finding="Benigno."):
    a = {CS.FROZEN_KEY: {"active": True, "text": finding}, "gross_description": "Isečak 2 cm."}
    meta = {"case_number": number, "patient_id": "P-5", "pathologist": "", "et_stage": F.STAGE_FINDING}
    return db.save(None, meta, protocols[PROTO], a, "tekst", status, user=user)


def _pair(db, protocols, number="800/26", user=None):
    et = _et(db, protocols, number, user=user)
    return et, db.create_linked_case(et, F.second_number(number), protocols[PROTO], user)


# ---------------------------------------------------------------- the core (no Qt)
def test_table_without_a_new_schema_number(env):
    db, _ = env
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 22
    names = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master")}
    assert "et_agreement" in names and "live_et_agreement_insert" in names


def test_judged_once_on_the_linked_case(env, protocols):
    db, u = env
    et, rest = _pair(db, protocols, user=u["pat"])
    assert A.needs_answer(db.conn, rest) and not A.needs_answer(db.conn, et) and not A.may_close(db.conn, et)
    assert A.et_finding(A.et_of(db.conn, rest)) == "Benigno."
    with pytest.raises(ValueError, match="razlog"):
        A.record(db.conn, rest, "veca", "  ", u["pat"])
    with pytest.raises(ValueError, match="ocenu"):
        A.record(db.conn, rest, "bez_materijala", "", u["pat"])
    before = live.counters(db.conn)[live.CASES]
    A.record(db.conn, rest, "manja", "  uzorkovanje  ", u["pat"])
    assert live.counters(db.conn)[live.CASES] == before + 1
    rec = A.get(db.conn, et)
    assert rec["linked_case"] == rest and rec["category"] == "manja" and rec["reason"] == "uzorkovanje"
    assert rec["by_name"] == "dr Petar Patolog"
    assert A.for_case(db.conn, et) == A.for_case(db.conn, rest) == rec              # shown on both cases
    assert A.describe(rec).startswith("Manja razlika (uzorkovanje) · dr Petar Patolog · ")
    assert not A.needs_answer(db.conn, rest)
    with pytest.raises(ValueError, match="već upisana"):
        A.record(db.conn, rest, "saglasno", "", u["pat"])
    for cid in (et, rest):
        assert db.conn.execute("SELECT COUNT(*) FROM audit WHERE case_id=? AND action='ex tempore saglasnost'",
                               (cid,)).fetchone()[0] == 1
    other = _et(db, protocols, "820/26", user=u["pat"])
    with pytest.raises(ValueError, match="nije povezan"):
        A.record(db.conn, other, "saglasno", "", u["pat"])


def test_closing_without_material(env, protocols):
    db, u = env
    draft = _et(db, protocols, "830/26", status="draft")
    assert not A.may_close(db.conn, draft)                       # not signed yet
    plain = db.save(None, {"case_number": "835/26", "patient_id": "", "pathologist": ""}, protocols[PROTO], {}, "t",
                    "final")
    assert not A.may_close(db.conn, plain)                       # not an ex tempore
    et = _et(db, protocols, "840/26", user=u["pat"])
    assert A.may_close(db.conn, et)
    A.close_without_material(db.conn, et, u["pat"])
    assert A.get(db.conn, et)["category"] == "bez_materijala" and not A.may_close(db.conn, et)
    with pytest.raises(ValueError, match="Zatvara se samo"):
        A.close_without_material(db.conn, et, u["pat"])
    # the material gets a regular number after all: that case is asked and its answer replaces the closing
    rest = db.create_linked_case(et, "841/26", protocols[PROTO], u["pat"])
    assert A.needs_answer(db.conn, rest)
    A.record(db.conn, rest, "saglasno", "", u["pat"])
    rec = A.get(db.conn, et)
    assert rec["category"] == "saglasno" and rec["linked_case"] == rest
    assert db.conn.execute("SELECT COUNT(*) FROM et_agreement").fetchone()[0] == 1


def test_period_counts_and_excel(env, protocols, tmp_path):
    db, u = env
    e1, r1 = _pair(db, protocols, "850/26", u["pat"])
    e2, r2 = _pair(db, protocols, "860/26", u["pat"])
    e3 = _et(db, protocols, "870/26", user=u["pat"])
    A.record(db.conn, r1, "saglasno", "", u["pat"])
    A.record(db.conn, r2, "veca", "tumačenje", u["pat"])
    A.close_without_material(db.conn, e3, u["pat"])
    db.conn.execute("UPDATE et_agreement SET at='2025-01-05T10:00:00' WHERE et_case=?", (e3,))
    db.conn.commit()
    from datetime import date
    today = date.today().isoformat()
    recs = A.period(db.conn, "2026-01-01", today)
    assert {r["et_number"] for r in recs} == {"850/26", "860/26"}
    c = A.counts(recs)
    assert c == {"saglasno": 1, "odlozeno": 0, "manja": 0, "veca": 1, "bez_materijala": 0}
    rows = A.table_rows(recs)
    big = next(r for r in rows if r[1] == "860/26")
    assert big[2:] == ["861/26", "P-5", "Veća razlika", "tumačenje", "dr Petar Patolog"]
    path = tmp_path / "et.xlsx"
    A.to_xlsx(path, recs)
    from openpyxl import load_workbook
    wb = load_workbook(path)
    assert wb.worksheets[0].max_row == 3 and wb.worksheets[0].cell(1, 2).value == "Ex tempore"
    zbir = {r[0]: r[1] for r in wb["Zbir"].iter_rows(min_row=2, values_only=True)}
    assert zbir["Saglasno"] == 1 and zbir["Veća razlika"] == 1 and zbir["Ukupno"] == 2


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
    from sinoptik.ui import et_agreement as UI
    asked, picks = [], []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: asked.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(MW, "confirm_password", lambda *a, **k: True)

    def exec_(d):                         # the agreement dialog: picks what the test gave and presses OK
        exec_.seen = d
        if not picks:
            return 0
        category, reason = picks.pop(0)
        d.buttons[category].setChecked(True)
        d.reason.setText(reason)
        d.accept()
        return 1 if d.result_value else 0
    monkeypatch.setattr(UI.AgreementDialog, "exec", exec_)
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


def test_sign_out_of_the_linked_case(window, env, protocols):
    db, u = env
    et, rest = _pair(db, protocols, "880/26", u["pat"])
    w = window(db, u["pat"])
    w.open_case(rest)
    assert w.l_et_agree.isHidden() and w.et_close_btn.isHidden()
    w.finalize()                                                     # „Odustani od potpisa”: nothing signed
    assert db.get(rest)["status"] == "draft" and A.get(db.conn, et) is None
    assert "Benigno." in w.exec_.seen.findChildren(type(w.preview))[0].toPlainText()
    assert w.exec_.seen.buttons["saglasno"].isChecked()              # one click for „Saglasno”
    w.picks.append(("veca", ""))                                     # a difference needs a reason
    w.finalize()
    assert any("razlog" in a for a in w.asked) and db.get(rest)["status"] == "draft"
    w.picks.append(("saglasno", ""))
    w.finalize()
    assert db.get(rest)["status"] == "final" and A.get(db.conn, et)["category"] == "saglasno"
    assert not w.l_et_agree.isHidden() and w.l_et_agree.text().startswith(f"{A.TITLE}: Saglasno · dr Petar Patolog")
    w.open_case(et)                                                  # shown on the ex tempore case too
    assert "Saglasno" in w.l_et_agree.text() and w.et_close_btn.isHidden()


def test_close_button_on_a_lone_ex_tempore(window, env, protocols):
    db, u = env
    et = _et(db, protocols, "890/26", user=u["pat"])
    r = window(db, u["rez"])                                         # a resident does not close it
    r.open_case(et)
    assert r.et_close_btn.isHidden()
    w = window(db, u["pat"])
    w.open_case(et)
    assert not w.et_close_btn.isHidden() and not w.et_second_btn.isHidden()
    w.et_close_btn.click()
    assert A.get(db.conn, et)["category"] == "bez_materijala" and w.et_close_btn.isHidden()
    assert "Bez daljeg materijala" in w.l_et_agree.text()


def test_administrator_window(window, env, protocols, monkeypatch, tmp_path):
    db, u = env
    e, rest = _pair(db, protocols, "900/26", u["pat"])
    A.record(db.conn, rest, "odlozeno", "", u["pat"])
    w = window(db, u["admin"])
    from sinoptik.ui import et_agreement as UI
    d = UI.AgreementAdminDialog(db, w)
    assert d.table.rowCount() == 1 and d.table.item(0, 4).text() == "Odloženo" and "Odloženo: 1" in d.count.text()
    path = tmp_path / "a.xlsx"
    monkeypatch.setattr(UI.QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))
    d.export()
    assert path.exists()
    d.close()
