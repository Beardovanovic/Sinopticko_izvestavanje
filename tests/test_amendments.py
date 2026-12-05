"""P4: an amended report prints the kind of change and, for a changed diagnosis, „Prethodno izvešteno kao” with the
diagnosis of the previous signed version (read from the stored version, never typed); the other kinds list the
changed sections. The kind is a required choice in the sign-out of the amended version; the centres see the same
block; the Administrator lists a period with counts per kind and Excel export."""
import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import amendments as A  # noqa: E402
from sinoptik import case_sections as CS  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402
from tests.test_engine import BREAST  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PROTO = "breast_invasive_res"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def _users(db):
    mk = lambda n, full, role: db.users.create(n, full, role, "lozinka-1234", title="dr", must_change=False)
    return {"admin": mk("admin", "Ana Admin", "admin"), "pat": mk("pat", "Petar Patolog", "pathologist")}


@pytest.fixture()
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "a.db", protocols)
    return db, _users(db)


# ---------------------------------------------------------------- the core (no Qt)
def test_table_without_a_new_schema_number(env):
    db, _ = env
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 22
    assert "report_amendments" in {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master")}


def test_diagnosis_lines_of_the_three_kinds_of_protocol(protocols):
    lines = A.diagnosis_lines(protocols[PROTO], BREAST)              # CAP: type, grade, pTNM summary
    assert lines[0].startswith("Histološki tip: Invazivni karcinom bez specijalnog tipa")
    assert lines[1].startswith("Histološki gradus") and lines[-1] == "pTNM (AJCC 8): pT1cN1a(sn)"
    assert len(lines) == 3
    skin = A.diagnosis_lines(protocols["nt_skin"], {"diagnosis": ["nevus"], "nevus_type": "compound",
                                                   "gross_description": "Isečak kože."})
    assert skin == ["Dijagnoza: Melanocitni nevus", "Tip nevusa: Složeni"]          # its own section „Dijagnoza”
    frozen = {CS.FROZEN_KEY: {"active": True, "text": "Benigna\nlezija."}}
    assert A.diagnosis_lines(protocols[PROTO], frozen) == ["Benigna lezija."]        # ex tempore: its finding
    assert A.diagnosis_lines(protocols[PROTO], {"procedure": "excision"}) == []      # nothing found
    assert A.diagnosis_lines(None, BREAST) == []


def test_changed_sections(protocols):
    p = protocols[PROTO]
    old_text = "DOJKA\nPrema: CAP\nBroj slučaja: 1/26\nID pacijenta: P-1\n"
    meta = {"case_number": "1/26", "patient_id": "P-1"}
    assert A.changed_sections(p, BREAST, old_text, p, dict(BREAST), meta) == []
    new = dict(BREAST, pt="pT2", margin_invasive="within2")
    got = A.changed_sections(p, BREAST, old_text, p, new, meta)
    assert got == ["Margine", "pTNM klasifikacija (AJCC 8. izdanje)"]
    assert A.changed_sections(p, BREAST, old_text, p, BREAST, dict(meta, patient_id="P-2")) == [A.DATA_SECTION]
    ihc = dict(BREAST, **{CS.SENDOUT_KEY: "KRAS divlji tip."})
    assert A.changed_sections(p, BREAST, old_text, p, ihc, meta) == [CS.SENDOUT_TITLE]
    other = A.changed_sections(p, BREAST, old_text, protocols["nt_skin"], {"diagnosis": ["nevus"]}, meta)
    assert other[0] == A.PROTOCOL_SECTION and "Dijagnoza" in other


def test_block_lines_and_the_setting(env):
    db, _ = env
    rec = {"kind": "dijagnoza", "at": "2026-12-04T10:00:00", "by_name": "dr Petar Patolog",
           "previous": json.dumps(["Histološki tip: X"]), "sections": json.dumps(["Tumor"])}
    assert A.block_lines(rec) == ["Vrsta izmene: Izmena dijagnoze · 04.12.2026. · dr Petar Patolog",
                                  "Prethodno izvešteno kao: Histološki tip: X"]
    assert A.block_lines(rec, show_previous=False)[1] == "Izmenjeni delovi: Tumor"
    two = dict(rec, previous=["a", "b"])
    assert A.block_lines(two)[1:] == ["Prethodno izvešteno kao:", "    a", "    b"]
    none = dict(rec, previous=[])                    # nothing found: no „Prethodno izvešteno kao” line at all
    assert A.block_lines(none)[1:] == ["Izmenjeni delovi: Tumor"]
    assert A.block_lines(dict(rec, kind="tekst"))[1:] == ["Izmenjeni delovi: Tumor"]
    assert A.block_lines({"kind": "?"}) == [] and A.block_lines(None) == []
    line = "IZMENJENI IZVEŠTAJ – verzija 2. Razlog izmene: staro. Zamenjuje verziju 1."
    out = A.amended_line(line, dict(rec, reason="novo"), "staro").splitlines()
    assert out[0] == "IZMENJENI IZVEŠTAJ – verzija 2. Razlog izmene: novo. Zamenjuje verziju 1."
    assert out[1].startswith("Vrsta izmene: Izmena dijagnoze")
    assert A.amended_line(line, None, "staro") == line
    assert A.print_previous(db)
    A.set_print_previous(db, False)
    assert not A.print_previous(db)


def test_reason_required_for_diagnosis_and_data(env, protocols):
    db, u = env
    with pytest.raises(ValueError):
        A.check("dijagnoza", "  ")
    with pytest.raises(ValueError):
        A.check("podaci", "")
    with pytest.raises(ValueError):
        A.check("nesto", "x")
    assert A.check("dopuna", "") == "" and A.check("tekst", " a   b ") == "a b"


def _signed(db, protocols, u, number="10/26", answers=None):
    cid = db.save(None, {"case_number": number, "patient_id": "P-1"}, protocols[PROTO], answers or BREAST,
                  "DOJKA v1\n", "final", user=u["pat"])
    db.amend(cid, u["pat"], "revizija")
    return cid


def test_record_period_counts_and_excel(env, protocols, tmp_path):
    db, u = env
    c1 = _signed(db, protocols, u, "11/26")
    c2 = _signed(db, protocols, u, "12/26")
    A.record(db.conn, c1, 2, "dijagnoza", "revizija preseka", ["Tumor"], ["Histološki tip: X"], u["pat"])
    assert db.get(c1)["amend_reason"] == "revizija preseka"          # the reason confirmed at signing
    A.record(db.conn, c2, 2, "tekst", "", ["Komentari"], [], u["pat"])
    assert db.get(c2)["amend_reason"] == "revizija"                  # no reason: the reopen reason stays
    rec = A.for_version(db.conn, c1, 2)
    assert rec["from_version"] == 1 and rec["kind"] == "dijagnoza" and json.loads(rec["previous"]) == ["Histološki tip: X"]
    assert A.for_version(db.conn, c1, 1) is None
    assert db.conn.execute("SELECT COUNT(*) FROM audit WHERE case_id=? AND action='vrsta izmene'",
                           (c1,)).fetchone()[0] == 1
    from datetime import date
    recs = A.period(db.conn, "2026-01-01", date.today().isoformat())
    assert {r["case_number"] for r in recs} == {"11/26", "12/26"}
    assert A.counts(recs) == {"dijagnoza": 1, "podaci": 0, "dopuna": 0, "tekst": 1}
    row = next(r for r in A.table_rows(recs) if r[1] == "11/26")
    assert row[2:] == ["P-1", "1 → 2", "Izmena dijagnoze", "revizija preseka", "Tumor", "Histološki tip: X",
                       "dr Petar Patolog"]
    path = tmp_path / "izmene.xlsx"
    A.to_xlsx(path, recs)
    from openpyxl import load_workbook
    wb = load_workbook(path)
    assert wb.worksheets[0].max_row == 3 and wb.worksheets[0].cell(1, 5).value == "Vrsta izmene"
    zbir = {r[0]: r[1] for r in wb["Zbir"].iter_rows(min_row=2, values_only=True)}
    assert zbir["Izmena dijagnoze"] == 1 and zbir["Ispravka teksta"] == 1 and zbir["Ukupno"] == 2
    db.delete(c2, u["admin"])                                         # a deleted case leaves the list
    assert [r["case_number"] for r in A.period(db.conn, "2026-01-01", date.today().isoformat())] == ["11/26"]


# ---------------------------------------------------------------- the window (Qt)
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def window(qapp, protocols, monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox
    import sinoptik.ui.main_window as MW
    from sinoptik.ui import amendments as UI
    from sinoptik.ui import communications as comm_ui
    asked, picks = [], []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: asked.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QInputDialog, "getMultiLineText", lambda *a, **k: ("Revizija preparata", True))
    monkeypatch.setattr(MW, "confirm_password", lambda *a, **k: True)

    def exec_(d):                         # the dialog of the kind of change: picks what the test gave, presses OK
        exec_.seen = d
        exec_.count += 1
        if not picks:
            return 0
        kind, reason = picks.pop(0)
        if kind:
            d.buttons[kind].setChecked(True)
        if reason is not None:
            d.reason.setText(reason)
        d.accept()
        return 1 if d.result_value else 0
    exec_.count = 0
    monkeypatch.setattr(UI.AmendmentDialog, "exec", exec_)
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


def _signed_in_window(w, db, protocols, u, number):
    cid = db.save(None, {"case_number": number, "patient_id": "P-9"}, protocols[PROTO], dict(BREAST), "v1\n", "final",
                  user=u["pat"])
    w.open_case(cid)
    w.reopen()
    assert db.get(cid)["version"] == 2 and w.status == "draft"
    return cid


def test_changed_diagnosis_prints_what_was_reported_before(window, env, protocols):
    db, u = env
    w = window(db, u["pat"])
    cid = _signed_in_window(w, db, protocols, u, "20/26")
    w.answers["histologic_type"] = "ilc_classic"
    w.finalize()                                                     # „Odustani od potpisa”: nothing signed
    assert db.get(cid)["status"] == "draft" and w.exec_.count == 1
    seen = w.exec_.seen
    assert not any(b.isChecked() for b in seen.buttons.values())    # a required choice, nothing pre-picked
    assert seen.reason.text() == "Revizija preparata"                # the reopen reason, ready to confirm
    w.picks.append(("dijagnoza", ""))                                # a changed diagnosis needs a reason
    w.finalize()
    assert any("razlog" in a for a in w.asked) and db.get(cid)["status"] == "draft"
    w.picks.append(("dijagnoza", "Revizija: lobularni karcinom"))
    w.finalize()
    c = db.get(cid)
    assert c["status"] == "final" and c["amend_reason"] == "Revizija: lobularni karcinom"
    text = c["report_text"]
    lines = text.splitlines()
    i = next(n for n, ln in enumerate(lines) if ln.startswith("IZMENJENI IZVEŠTAJ"))
    assert "Razlog izmene: Revizija: lobularni karcinom." in lines[i]
    assert lines[i + 1].startswith("Vrsta izmene: Izmena dijagnoze · ") and lines[i + 1].endswith("dr Petar Patolog")
    assert lines[i + 2] == "Prethodno izvešteno kao:"
    assert lines[i + 3].startswith("    Histološki tip: Invazivni karcinom bez specijalnog tipa")
    assert "    pTNM (AJCC 8): pT1cN1a(sn)" in lines
    assert A.for_version(db.conn, cid, 2)["kind"] == "dijagnoza"
    assert "Prethodno izvešteno kao:" in w.preview.toPlainText()     # the signed case shows the stored record
    # the centres see the same block (order_links.signed_report reads cases.report_text)
    assert "Prethodno izvešteno kao:" in db.full_report(cid)


def test_other_kinds_list_the_changed_sections_and_the_setting_hides_previous(window, env, protocols):
    db, u = env
    A.set_print_previous(db, False)
    w = window(db, u["pat"])
    cid = _signed_in_window(w, db, protocols, u, "21/26")
    w.answers["pt"] = "pT2"
    w.picks.append(("dijagnoza", "pT ispravljen"))
    w.finalize()
    text = db.get(cid)["report_text"]
    assert "Prethodno izvešteno kao" not in text and "Izmenjeni delovi: pTNM klasifikacija (AJCC 8. izdanje)" in text
    A.set_print_previous(db, True)
    cid = _signed_in_window(w, db, protocols, u, "22/26")
    w.answers["margin_invasive"] = "within2"
    w.picks.append(("dopuna", None))                                 # „Dopuna” needs no new reason
    w.finalize()
    text = db.get(cid)["report_text"]
    assert "Vrsta izmene: Dopuna · " in text and "Izmenjeni delovi: Margine" in text
    assert "Prethodno izvešteno kao" not in text


def test_the_same_report_signed_again_asks_nothing(window, env, protocols):
    db, u = env
    w = window(db, u["pat"])
    cid = _signed_in_window(w, db, protocols, u, "23/26")
    w.finalize()
    c = db.get(cid)
    assert c["status"] == "final" and w.exec_.count == 0 and A.for_version(db.conn, cid, 2) is None
    assert "IZMENJENI IZVEŠTAJ – verzija 2" in c["report_text"] and "Vrsta izmene" not in c["report_text"]


def test_a_first_signature_asks_nothing(window, env, protocols):
    db, u = env
    w = window(db, u["pat"])
    cid = db.save(None, {"case_number": "24/26", "patient_id": "P-9"}, protocols[PROTO], dict(BREAST), "x\n",
                  user=u["pat"])
    w.open_case(cid)
    w.finalize()
    assert db.get(cid)["status"] == "final" and w.exec_.count == 0


def test_administrator_window(window, env, protocols, monkeypatch, tmp_path):
    db, u = env
    cid = _signed(db, protocols, u, "30/26")
    A.record(db.conn, cid, 2, "podaci", "strana ispravljena", [A.DATA_SECTION], [], u["pat"])
    w = window(db, u["admin"])
    from sinoptik.ui import amendments as UI
    d = UI.AmendmentAdminDialog(db, w)
    assert d.table.rowCount() == 1 and d.table.item(0, 4).text() == "Ispravka podataka"
    assert "Ispravka podataka: 1" in d.count.text() and d.previous_box.isChecked()
    d.previous_box.setChecked(False)
    assert not A.print_previous(db)
    path = tmp_path / "a.xlsx"
    monkeypatch.setattr(UI.QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))
    d.export()
    assert path.exists()
    d.close()
