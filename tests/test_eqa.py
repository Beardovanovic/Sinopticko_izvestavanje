"""L9 „Spoljašnja kontrola kvaliteta (EQA)”: schemes (starter list inserted once, inactive), rounds and their status,
the rule that a borderline or unsatisfactory round is closed only with a cause and a corrective action, the
append-only history of result changes, documents as blobs, the quiet counter of rounds due, rights (Administrator,
the users the Administrator names, read-only technicians), the summary and the Excel export; in the windows: the
board's „EQA…” action and its counter, the register with its filters, the round window, and the non-conformance
button that appears only when the non-conformance log is part of the build."""
import os
import sqlite3
import sys
import types
from datetime import date, timedelta

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as S  # noqa: E402
from sinoptik import eqa as E  # noqa: E402
from sinoptik import live  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402


@pytest.fixture(scope="module")
def protocols():
    return load_all(S.ROOT / "protocols")


@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return S.template(tmp_path_factory.mktemp("eqa") / "base.db", protocols)


@pytest.fixture
def lab(base, protocols, tmp_path):
    db, u = S.fresh(base, tmp_path, protocols)
    yield db, u
    try:
        db.conn.close()
    except Exception:  # noqa: BLE001
        pass


def _day(n: int) -> str:
    return (date.today() + timedelta(days=n)).isoformat()


def _scheme(db, u, name="NordiQC – imunohistohemija"):
    s = next(x for x in E.schemes(db.conn) if x["name"] == name)
    E.update_scheme(db.conn, u["admin"], s["id"], active=True)
    return s["id"]


# ---------------------------------------------------------------- the core (no Qt)
def test_tables_without_a_new_schema_number_and_live_triggers(lab):
    db, _ = lab
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 22
    tables = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"eqa_schemes", "eqa_rounds", "eqa_documents", "eqa_history"} <= tables
    triggers = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert {"live_eqa_rounds_insert", "live_eqa_rounds_update", "live_eqa_schemes_update",
            "live_eqa_documents_insert"} <= triggers


def test_starter_schemes_come_once_and_none_is_active(lab, protocols):
    db, u = lab
    names = [s["name"] for s in E.schemes(db.conn)]
    assert len(names) == len(E.starter()) >= 8
    assert {"NordiQC – imunohistohemija", "UK NEQAS ICC & ISH", "UK NEQAS Cellular Pathology Technique"} <= set(names)
    assert not E.schemes(db.conn, active_only=True)
    assert all(s["area"] in E.AREAS for s in E.schemes(db.conn))
    # renamed by the Administrator: the next start does not bring the old name back
    sid = E.schemes(db.conn)[0]["id"]
    E.update_scheme(db.conn, u["admin"], sid, name="NordiQC (naša)")
    db.conn.close()
    db2 = CaseDB(db.path, protocols)
    try:
        assert len(E.schemes(db2.conn)) == len(names)
        assert "NordiQC (naša)" in [s["name"] for s in E.schemes(db2.conn)]
    finally:
        db2.conn.close()


def test_a_scheme_is_added_and_edited_by_a_manager_only(lab):
    db, u = lab
    sid = E.add_scheme(db.conn, u["admin"], name="Nacionalna šema IHH", provider="Institut", area="ihh")
    assert E.scheme(db.conn, sid)["active"] == 1
    with pytest.raises(E.EqaError, match="već postoji"):
        E.add_scheme(db.conn, u["admin"], name="nacionalna šema ihh", area="ihh")
    with pytest.raises(E.EqaError, match="naziv"):
        E.add_scheme(db.conn, u["admin"], name="  ", area="ihh")
    with pytest.raises(E.EqaError, match="administrator"):
        E.add_scheme(db.conn, u["imu"], name="Druga", area="ihh")
    with pytest.raises(E.EqaError, match="administrator"):
        E.add_scheme(db.conn, u["pat"], name="Druga", area="ihh")
    E.update_scheme(db.conn, u["admin"], sid, active=False, notes="ukinuto")
    s = E.scheme(db.conn, sid)
    assert s["active"] == 0 and s["notes"] == "ukinuto" and s["name"] == "Nacionalna šema IHH"


def test_rights_admin_named_users_and_readers(lab):
    db, u = lab
    assert E.may_read(u["imu"]) and E.may_read(u["his"]) and E.may_read(u["admin"])
    assert not E.may_read(u["pat"]) and not E.may_read(u["rez"])
    assert E.may_manage(db.conn, u["admin"]) and not E.may_manage(db.conn, u["imu"])
    with pytest.raises(E.EqaError):
        E.set_settings(db.conn, u["imu"], manager_names=["imu"])
    E.set_settings(db.conn, u["admin"], days=7, manager_names=["imu", "", "pat"])
    assert E.managers(db.conn) == ["imu", "pat"] and E.warn_days(db.conn) == 7
    assert E.may_manage(db.conn, u["imu"])
    assert not E.may_manage(db.conn, u["pat"])          # named, but not a laboratory user
    assert not E.may_manage(db.conn, u["his"])
    E.set_settings(db.conn, u["admin"], days=500)
    assert E.warn_days(db.conn) == E.MAX_WARN_DAYS


def test_a_round_follows_its_dates_and_logs_result_changes(lab):
    db, u = lab
    sid = _scheme(db, u)
    rid = E.save_round(db.conn, u["admin"], scheme_id=sid, round_code="Run 72", topic="HER2",
                       received="01.12.2026.", deadline="2026-12-20", antibody="HER2", clone="4B5",
                       dilution="RTU", platform="Benchmark Ultra", responsible="Mara Marković")
    r = E.get_round(db.conn, rid)
    assert r["status"] == "primljeno" and r["received"] == "2026-12-01" and r["scheme_name"].startswith("NordiQC")
    E.save_round(db.conn, u["admin"], rid, sent="2026-12-15")
    assert E.get_round(db.conn, rid)["status"] == "poslato"
    E.save_round(db.conn, u["admin"], rid, result_at="2027-01-20", result_text="Good", result_class="dobro",
                 comment="Slabo bojenje 1+ tumora")
    r = E.get_round(db.conn, rid)
    assert r["status"] == "rezultat" and r["result_class"] == "dobro"
    E.save_round(db.conn, u["admin"], rid, result_class="optimalno")
    fields = [(h["field"], h["old"], h["new"]) for h in E.history(db.conn, rid)]
    assert ("status", None, "primljeno") in fields and ("status", "primljeno", "poslato") in fields
    assert ("result_class", None, "dobro") in fields and ("result_class", "dobro", "optimalno") in fields
    assert ("result_text", None, "Good") in fields and ("comment", None, "Slabo bojenje 1+ tumora") in fields
    assert all(h["username"] == "admin" and h["at"] for h in E.history(db.conn, rid))
    # nothing changed: no new row
    n = len(E.history(db.conn, rid))
    E.save_round(db.conn, u["admin"], rid, result_class="optimalno")
    assert len(E.history(db.conn, rid)) == n
    lines = [E.history_line(h) for h in E.history(db.conn, rid)]
    assert any("Ocena: „Dobro” → „Optimalno”" in x for x in lines)


def test_history_is_append_only(lab):
    db, u = lab
    sid = _scheme(db, u)
    rid = E.save_round(db.conn, u["admin"], scheme_id=sid, round_code="R1", result_class="dobro")
    with pytest.raises(sqlite3.DatabaseError):
        db.conn.execute("UPDATE eqa_history SET new='x' WHERE round_id=?", (rid,))
    db.conn.rollback()
    with pytest.raises(sqlite3.DatabaseError):
        db.conn.execute("DELETE FROM eqa_history WHERE round_id=?", (rid,))
    db.conn.rollback()
    assert E.history(db.conn, rid)


def test_round_fields_are_checked(lab):
    db, u = lab
    sid = _scheme(db, u)
    with pytest.raises(E.EqaError, match="šemu"):
        E.save_round(db.conn, u["admin"], round_code="R1")
    with pytest.raises(E.EqaError, match="oznaku kola"):
        E.save_round(db.conn, u["admin"], scheme_id=sid, round_code=" ")
    with pytest.raises(E.EqaError, match="Datum"):
        E.save_round(db.conn, u["admin"], scheme_id=sid, round_code="R1", received="31.02.2026.")
    with pytest.raises(E.EqaError, match="ocenu"):
        E.save_round(db.conn, u["admin"], scheme_id=sid, round_code="R1", result_class="super")
    with pytest.raises(E.EqaError, match="pre datuma prijema"):
        E.save_round(db.conn, u["admin"], scheme_id=sid, round_code="R1", received="2026-12-10", sent="2026-12-01")
    with pytest.raises(E.EqaError, match="administrator"):
        E.save_round(db.conn, u["imu"], scheme_id=sid, round_code="R1")
    with pytest.raises(E.EqaError, match="Nepoznato"):
        E.save_round(db.conn, u["admin"], scheme_id=sid, round_code="R1", patient_id="P-1")


def test_borderline_needs_cause_and_action_before_closing(lab):
    db, u = lab
    sid = _scheme(db, u)
    rid = E.save_round(db.conn, u["admin"], scheme_id=sid, round_code="Run 70", topic="PD-L1", sent="2026-10-01")
    with pytest.raises(E.EqaError, match="ocena rezultata"):
        E.close_round(db.conn, u["admin"], rid)
    E.save_round(db.conn, u["admin"], rid, result_class="nezadovoljavajuce", result_text="Insufficient")
    with pytest.raises(E.EqaError, match="uzrok, korektivna mera"):
        E.close_round(db.conn, u["admin"], rid)
    E.save_round(db.conn, u["admin"], rid, cause="Predugo vreme fiksacije kontrole")
    with pytest.raises(E.EqaError, match="korektivna mera"):
        E.close_round(db.conn, u["admin"], rid)
    E.save_round(db.conn, u["admin"], rid, corrective_action="Novi protokol, ponovljena validacija")
    E.close_round(db.conn, u["admin"], rid)
    assert E.get_round(db.conn, rid)["status"] == "zatvoreno"
    with pytest.raises(E.EqaError, match="zatvoreno"):
        E.save_round(db.conn, u["admin"], rid, comment="kasnije")
    E.reopen_round(db.conn, u["admin"], rid)
    assert E.get_round(db.conn, rid)["status"] == "rezultat"
    statuses = [(h["old"], h["new"]) for h in E.history(db.conn, rid) if h["field"] == "status"]
    assert ("rezultat", "zatvoreno") in statuses and ("zatvoreno", "rezultat") in statuses
    # a good result closes without them
    rid2 = E.save_round(db.conn, u["admin"], scheme_id=sid, round_code="Run 71", result_class="optimalno")
    E.close_round(db.conn, u["admin"], rid2)
    assert E.get_round(db.conn, rid2)["status"] == "zatvoreno"


def test_a_named_technician_manages_and_others_only_read(lab):
    db, u = lab
    sid = _scheme(db, u)
    E.set_settings(db.conn, u["admin"], manager_names=["imu"])
    rid = E.save_round(db.conn, u["imu"], scheme_id=sid, round_code="Run 73", topic="ER")
    assert E.get_round(db.conn, rid)["created_by"] == "imu"
    with pytest.raises(E.EqaError):
        E.save_round(db.conn, u["his"], rid, topic="PR")
    with pytest.raises(E.EqaError, match="administrator"):
        E.delete_round(db.conn, u["imu"], rid)       # deleting is the Administrator's only
    assert E.rounds(db.conn)[0]["id"] == rid         # anyone may read


def test_delete_only_without_a_result(lab):
    db, u = lab
    sid = _scheme(db, u)
    rid = E.save_round(db.conn, u["admin"], scheme_id=sid, round_code="Greška")
    E.add_document(db.conn, u["admin"], rid, "x.pdf", b"%PDF-1.4")
    E.delete_round(db.conn, u["admin"], rid)
    assert E.get_round(db.conn, rid) is None
    assert not db.conn.execute("SELECT COUNT(*) FROM eqa_documents WHERE round_id=?", (rid,)).fetchone()[0]
    assert E.history(db.conn, rid)[-1]["new"] == "obrisano"     # the trace stays
    rid = E.save_round(db.conn, u["admin"], scheme_id=sid, round_code="R2", result_text="Good")
    with pytest.raises(E.EqaError, match="rezultatom"):
        E.delete_round(db.conn, u["admin"], rid)


def test_documents_are_blobs_with_history(lab):
    db, u = lab
    sid = _scheme(db, u)
    rid = E.save_round(db.conn, u["admin"], scheme_id=sid, round_code="R1")
    data = b"%PDF-1.4\n" + bytes(range(256)) * 10      # E1 (v0.155.0): the content must be a PDF
    did = E.add_document(db.conn, u["admin"], rid, r"C:\Users\x\Rezultat Run 72.pdf", data)
    docs = E.documents(db.conn, rid)
    assert [(d["name"], d["size"]) for d in docs] == [("Rezultat Run 72.pdf", len(data))]
    assert E.document_data(db.conn, did)[1] == data
    assert E.get_round(db.conn, rid)["documents"] == 1
    with pytest.raises(E.EqaError, match="MB"):
        E.add_document(db.conn, u["admin"], rid, "big.pdf", b"0" * (E.MAX_DOC_BYTES + 1))
    with pytest.raises(E.EqaError):
        E.add_document(db.conn, u["imu"], rid, "y.pdf", b"1")
    E.remove_document(db.conn, u["admin"], did)
    assert not E.documents(db.conn, rid)
    docs_hist = [(h["old"], h["new"]) for h in E.history(db.conn, rid) if h["field"] == "document"]
    assert len(docs_hist) == 2 and docs_hist[0][0] is None and docs_hist[1][1] is None
    assert "uklonjen" in E.history_line(E.history(db.conn, rid)[-1])


def test_due_counter_counts_unsent_rounds_near_or_past_their_deadline(lab):
    db, u = lab
    sid = _scheme(db, u)
    near = E.save_round(db.conn, u["admin"], scheme_id=sid, round_code="near", deadline=_day(3))
    past = E.save_round(db.conn, u["admin"], scheme_id=sid, round_code="past", deadline=_day(-2))
    E.save_round(db.conn, u["admin"], scheme_id=sid, round_code="far", deadline=_day(40))
    E.save_round(db.conn, u["admin"], scheme_id=sid, round_code="none")
    E.save_round(db.conn, u["admin"], scheme_id=sid, round_code="sent", deadline=_day(1), sent=date.today())
    assert [r["id"] for r in E.due(db.conn)] == [past, near]
    assert E.count_due(db.conn) == 2
    E.set_settings(db.conn, u["admin"], days=60)
    assert E.count_due(db.conn) == 3
    E.set_settings(db.conn, u["admin"], days=0)
    assert [r["id"] for r in E.due(db.conn)] == [past]
    assert E.deadline_text({"deadline": _day(-2)}) == "prošao pre 2 dana"
    assert E.deadline_text({"deadline": _day(1)}) == "za 1 dan"
    assert E.deadline_text({"deadline": _day(0)}) == "danas"
    assert E.due_text(1) == "Rok za slanje: 1 kolo" and E.due_text(3) == "Rok za slanje: 3 kola"


def test_filters_summary_and_export(lab, tmp_path):
    db, u = lab
    nq = _scheme(db, u)
    cpt = _scheme(db, u, "UK NEQAS Cellular Pathology Technique")
    E.save_round(db.conn, u["admin"], scheme_id=nq, round_code="Run 70", topic="HER2", received="2025-03-01",
                 result_class="dobro")
    E.save_round(db.conn, u["admin"], scheme_id=nq, round_code="Run 72", topic="HER2", received="2026-03-01",
                 result_class="granicno", result_text="Borderline")
    E.save_round(db.conn, u["admin"], scheme_id=nq, round_code="Run 73", topic="ER", received="2026-09-01")
    E.save_round(db.conn, u["admin"], scheme_id=cpt, round_code="2026/1", topic="PAS", received="2026-05-01",
                 result_class="optimalno")
    assert len(E.rounds(db.conn)) == 4
    assert [r["round_code"] for r in E.rounds(db.conn, year=2026)] == ["Run 73", "2026/1", "Run 72"]
    assert {r["round_code"] for r in E.rounds(db.conn, area="he")} == {"2026/1"}
    assert {r["round_code"] for r in E.rounds(db.conn, scheme_id=nq, result_class="-")} == {"Run 73"}
    assert {r["round_code"] for r in E.rounds(db.conn, result_class="granicno")} == {"Run 72"}
    assert {r["round_code"] for r in E.rounds(db.conn, status="otvoreno")} == {"Run 70", "Run 72", "Run 73",
                                                                               "2026/1"}
    assert {r["round_code"] for r in E.rounds(db.conn, text="borderline")} == {"Run 72"}
    assert E.years(db.conn) == ["2026", "2025"]
    summ = {(g["year"], g["topic"]): g for g in E.summary(db.conn)}
    assert summ[("2026", "HER2")]["granicno"] == 1 and summ[("2026", "HER2")]["total"] == 1
    assert summ[("2026", "ER")]["none"] == 1 and summ[("2025", "HER2")]["dobro"] == 1
    assert [g["year"] for g in E.summary(db.conn, 2025)] == ["2025"]
    from openpyxl import load_workbook
    path = tmp_path / E.export_name()
    E.export_xlsx(db.conn, path)
    wb = load_workbook(path)
    assert wb.sheetnames == ["Kola EQA", "Pregled po godini", "Šeme"]
    ws = wb["Kola EQA"]
    head = [c.value for c in ws[1]]
    assert head[:5] == ["Šema", "Organizator", "Oblast", "Kolo", "Marker / bojenje / tema"]
    rows = [[c.value for c in r] for r in ws.iter_rows(min_row=2)]
    assert len(rows) == 4
    r72 = next(r for r in rows if r[3] == "Run 72")
    assert r72[head.index("Ocena")] == "Granično" and r72[head.index("Primljeno")] == "01.03.2026."
    # no patient data anywhere in the register
    assert not any("pacijent" in str(h).casefold() or "ime" == str(h).casefold() for h in head)
    assert wb["Šeme"].max_row == len(E.schemes(db.conn)) + 1


def test_nc_text_and_place(lab):
    db, u = lab
    sid = _scheme(db, u)
    rid = E.save_round(db.conn, u["admin"], scheme_id=sid, round_code="Run 72", topic="HER2",
                       result_class="nezadovoljavajuce", result_text="Insufficient", comment="Lažno negativno")
    r = E.get_round(db.conn, rid)
    assert E.nc_place(r) == "imuno"
    assert E.nc_place({"area": "mol"}) == "other"
    text = E.nc_description(r)
    assert "Run 72" in text and "HER2" in text and "Nezadovoljavajuće" in text and "Lažno negativno" in text


def test_antibody_suggestions_from_the_lab_list(lab):
    db, u = lab
    S.add_antibodies(db, u["imu"], ("HER2", "ER"))
    names = [a["name"] for a in E.antibody_suggestions(db.conn)]
    assert names == ["ER", "HER2"]


def test_live_counter_moves_on_a_round(lab):
    db, u = lab
    sid = _scheme(db, u)
    before = live.counters(db.conn)[live.LAB]
    E.save_round(db.conn, u["admin"], scheme_id=sid, round_code="R1")
    assert live.counters(db.conn)[live.LAB] > before


# ---------------------------------------------------------------- the windows
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def ui(qapp, monkeypatch):
    from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox
    said = []
    reply = {"question": QMessageBox.Yes, "save": ("", ""), "open": ("", "")}
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: said.append(("information", a[2])))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: said.append(("warning", a[2])) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a, **k: said.append(("question", a[2])) or reply["question"])
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: reply["save"])
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: reply["open"])
    monkeypatch.setattr(QDialog, "exec", lambda self: QDialog.Rejected)     # no dialog ever waits for a hand
    return said, reply


def test_board_action_and_its_quiet_counter(lab, ui):
    from sinoptik.ui import eqa as EU
    from sinoptik.ui.lab_window import LabWindow
    db, u = lab
    assert EU.nc_open_entry() is not None          # the non-conformance log is in every build since v0.105.0
    sid = _scheme(db, u)
    w = LabWindow(db, u["imu"], standalone=False)
    try:
        assert w.a_eqa.isVisible() and w.a_eqa.text() == "EQA…"
        E.save_round(db.conn, u["admin"], scheme_id=sid, round_code="R1", deadline=_day(2))
        EU.update_board(w)
        assert w.a_eqa.text() == "EQA (1)…" and "Rok za slanje: 1 kolo" in w.a_eqa.toolTip()
        assert w.eqa_timer.isActive()
        w._set_user(u["his"])
        assert w.a_eqa.isVisible()
    finally:
        w.close()


def test_register_lists_filters_and_reads_only_for_a_technician(lab, ui):
    from sinoptik.ui import eqa as EU
    db, u = lab
    nq = _scheme(db, u)
    E.save_round(db.conn, u["admin"], scheme_id=nq, round_code="Run 72", topic="HER2", received="2026-03-01",
                 deadline=_day(-1), result_class="granicno")
    E.save_round(db.conn, u["admin"], scheme_id=nq, round_code="Run 73", topic="ER", received="2026-09-01",
                 deadline=_day(5))
    d = EU.EqaDialog(db, u["admin"])
    assert d.table.rowCount() == 2 and d.b_new.isVisibleTo(d) and d.b_settings.isVisibleTo(d)
    assert d.due_line.text().startswith("Rok za slanje: 1 kolo")    # Run 72 already has its result
    d.f_text.setText("her2")
    d._typed.flush()                                     # H1: read once the typing stops
    assert d.table.rowCount() == 1 and d.table.item(0, 1).text() == "Run 72"
    d.f_text.setText("")
    d.f_class.setCurrentIndex(d.f_class.findData("-"))
    assert d.table.rowCount() == 1 and d.table.item(0, 1).text() == "Run 73"
    d.close()
    t = EU.EqaDialog(db, u["imu"])
    assert not t.b_new.isVisibleTo(t) and not t.b_delete.isVisibleTo(t) and not t.b_settings.isVisibleTo(t)
    assert t.table.rowCount() == 2 and t.b_export.isVisibleTo(t)
    t.close()


def test_export_from_the_register(lab, ui, tmp_path):
    from sinoptik.ui import eqa as EU
    db, u = lab
    nq = _scheme(db, u)
    E.save_round(db.conn, u["admin"], scheme_id=nq, round_code="Run 72", topic="HER2")
    said, reply = ui
    reply["save"] = (str(tmp_path / "eqa"), "")
    d = EU.EqaDialog(db, u["imu"])
    d.export()
    assert (tmp_path / "eqa.xlsx").is_file()
    assert said[-1][0] == "information"


def test_round_window_saves_closes_and_asks_for_cause(lab, ui):
    from sinoptik.ui import eqa as EU
    db, u = lab
    said, _ = ui
    nq = _scheme(db, u)
    rd = EU.RoundDialog(db, u["admin"], None, scheme_id=nq)
    assert rd.scheme.currentData() == nq and rd.received.value() == date.today().isoformat()
    assert rd.responsible.text() == u["admin"].display
    rd.round_code.setText("Run 74")
    rd.topic.setText("PD-L1")
    assert rd.save() and rd.round_id
    rid = rd.round_id
    assert rd.b_close.isVisibleTo(rd) and not rd.b_reopen.isVisibleTo(rd)
    assert not rd.b_nc.isVisibleTo(rd)                 # no non-conformance module in this build
    rd.result_class.setCurrentIndex(rd.result_class.findData("granicno"))
    assert not rd.need_line.isHidden() and "obavezno" in rd.l_cause.text()
    rd.close_round()                                   # saves first, then refuses: cause and action are missing
    assert E.get_round(db.conn, rid)["result_class"] == "granicno"
    assert said[-1][0] == "warning" and "uzrok" in said[-1][1]
    rd.cause.setPlainText("Istekao lot")
    rd.action.setPlainText("Novi lot, verifikacija")
    rd.close_round()
    assert E.get_round(db.conn, rid)["status"] == "zatvoreno"
    assert rd.b_reopen.isVisibleTo(rd) and not rd.b_save.isVisibleTo(rd) and rd.round_code.isReadOnly()
    assert rd.hist.count() >= 4
    rd.reopen_round()
    assert E.get_round(db.conn, rid)["status"] == "rezultat"
    # a reader sees it but cannot change it
    ro = EU.RoundDialog(db, u["his"], rid)
    assert ro.round_code.isReadOnly() and not ro.b_save.isVisibleTo(ro) and not ro.b_close.isVisibleTo(ro)
    assert not ro.b_doc_add.isEnabled() and "samo pregled" in ro.state.text()


def test_round_window_documents(lab, ui, tmp_path, monkeypatch):
    from PySide6.QtGui import QDesktopServices
    from sinoptik.ui import eqa as EU
    db, u = lab
    _said, reply = ui
    nq = _scheme(db, u)
    rid = E.save_round(db.conn, u["admin"], scheme_id=nq, round_code="Run 75")
    src = tmp_path / "Rezultat.pdf"
    src.write_bytes(b"%PDF-1.4 test")
    reply["open"] = (str(src), "")
    rd = EU.RoundDialog(db, u["admin"], rid)
    rd.add_document()
    assert rd.docs.count() == 1
    rd.docs.setCurrentRow(0)
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()) or True)
    rd.open_document()
    assert opened and open(opened[0], "rb").read() == b"%PDF-1.4 test"
    reply["save"] = (str(tmp_path / "kopija.pdf"), "")
    rd.save_document()
    assert (tmp_path / "kopija.pdf").read_bytes() == b"%PDF-1.4 test"
    rd.remove_document()
    assert rd.docs.count() == 0


def test_non_conformance_button_only_when_the_module_is_present(lab, ui, monkeypatch):
    from sinoptik.ui import eqa as EU
    db, u = lab
    calls = []

    def open_entry(parent, db_, user, **prefill):
        calls.append(prefill)
        return 41
    fake = types.ModuleType("sinoptik.ui.nonconformance")
    fake.open_entry = open_entry
    monkeypatch.setitem(sys.modules, "sinoptik.ui.nonconformance", fake)
    import sinoptik.ui as ui_pkg
    monkeypatch.setattr(ui_pkg, "nonconformance", fake, raising=False)
    assert EU.nc_open_entry() is open_entry
    nq = _scheme(db, u)
    rid = E.save_round(db.conn, u["admin"], scheme_id=nq, round_code="Run 76", topic="HER2", result_class="dobro")
    rd = EU.RoundDialog(db, u["admin"], rid)
    assert not rd.b_nc.isVisibleTo(rd)                 # a good result: no button
    E.save_round(db.conn, u["admin"], rid, result_class="nezadovoljavajuce")
    rd = EU.RoundDialog(db, u["admin"], rid)
    assert rd.b_nc.isVisibleTo(rd) and rd.b_nc.isEnabled()
    rd.make_nc()
    assert calls == [{"place": "imuno", "description": E.nc_description(E.get_round(db.conn, rid)),
                      "source": "eqa"}]
    assert E.get_round(db.conn, rid)["nc_id"] == 41 and not rd.b_nc.isEnabled()
    E.set_settings(db.conn, u["admin"], manager_names=[])
    assert not EU.RoundDialog(db, u["his"], rid).b_nc.isVisibleTo(rd)


def test_schemes_and_settings_windows(lab, ui):
    from PySide6.QtCore import Qt
    from sinoptik.ui import eqa as EU
    db, u = lab
    sd = EU.SchemesDialog(db, u["admin"])
    assert sd.table.rowCount() == len(E.schemes(db.conn))
    assert sd.b_add.isVisibleTo(sd) and sd.b_toggle.isVisibleTo(sd)
    sd.table.selectRow(0)
    sid = sd.current_id()
    sd.toggle()
    assert E.scheme(db.conn, sid)["active"] == 1
    ro = EU.SchemesDialog(db, u["imu"])
    assert not ro.b_add.isVisibleTo(ro) and not ro.b_toggle.isVisibleTo(ro)
    st = EU.SettingsDialog(db, u["admin"])
    people = {st.people.item(i).data(Qt.UserRole): st.people.item(i) for i in range(st.people.count())}
    assert set(people) == {"imu", "his", "oba"}               # laboratory users other than the Administrator
    people["oba"].setCheckState(Qt.Checked)
    st.days.setValue(10)
    st.accept()
    assert E.managers(db.conn) == ["oba"] and E.warn_days(db.conn) == 10
    sm = EU.SummaryDialog(db)
    assert sm.table.rowCount() == 0
