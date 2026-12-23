"""Dnevnik specijalizanta (logbook.py): counts of the cases a resident prepared by organ system and type, the
specialist's changes computed from the audit snapshots (plain old rows and compressed new ones), the comparison rule
(resident's last save before the sign-out against the first signing after it), the period, who sees whose logbook,
the index made on demand (never at start-up), Excel and the booklet page, and the windows."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import audit_store  # noqa: E402
from sinoptik import logbook as LB  # noqa: E402
from sinoptik import workplace as W  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
BX, RES, CY, BMK = "breast_invasive_bx", "breast_invasive_res", "cy_breast", "breast_bmk"
ALL = ("2000-01-01", "2100-12-31")


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def _users(db):
    mk = lambda n, full, role: db.users.create(n, full, role, "lozinka-1234", title="dr", must_change=False)
    return {"admin": mk("admin", "Ana Admin", "admin"), "pat": mk("pat", "Petar Patolog", "pathologist"),
            "pat2": mk("pat2", "Pera Drugi", "pathologist"), "rez": mk("rez", "Rade Rezident", "resident"),
            "rez2": mk("rez2", "Zora Rezident", "resident"),
            "teh": db.users.create("teh", "Tea Tehnicar", "technician", "lozinka-1234", must_change=False,
                                   lab="histo")}


@pytest.fixture()
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "l.db", protocols)
    return db, _users(db)


def res_answers(**kw):
    a = {"laterality": "left", "histologic_type": "ilc_classic", "overall_grade": "g2", "pt": "pT1c", "pn": "pN0"}
    a.update(kw)
    return a


def _meta(number):
    return {"case_number": number, "patient_id": "H-77", "pathologist": ""}


def _draft(db, protocols, pid, answers, number, user):
    return db.save(None, _meta(number), protocols[pid], answers, "tekst", "draft", user=user)


def _sign(db, protocols, cid, pid, answers, number, user):
    return db.save(cid, _meta(number), protocols[pid], answers, "tekst", "final", user=user)


def _book(db, protocols, who="rez", period=ALL, user=None):
    return LB.build(db.conn, protocols, who, *period, user=user)


def _by_number(book):
    return {c["case_number"]: c for c in book["cases"]}


# ---------------------------------------------------------------- counts
def test_counts_by_organ_and_type_only_the_residents_own_cases(env, protocols):
    db, u = env
    _draft(db, protocols, RES, res_answers(), "100/26", u["rez"])
    _draft(db, protocols, BX, {"histologic_type": "invasive_carcinoma_of_no_speci"}, "101/26", u["rez"])
    _draft(db, protocols, CY, {}, "102/26", u["rez"])
    _draft(db, protocols, BMK, {}, "103/26", u["rez"])
    _draft(db, protocols, BX, {"_ex_tempore": {"active": True, "text": "benigno"}}, "104/26", u["rez"])
    g = _draft(db, protocols, RES, {}, "105/26", u["pat"])                      # the pathologist's case ...
    db.save(g, _meta("105/26"), protocols[RES], {"gross_description": "Isečak dojke 50 mm."}, "tekst", "draft",
            user=u["rez"])                                                      # ... the resident writes the gross
    _draft(db, protocols, RES, res_answers(), "106/26", u["pat"])               # not prepared by a resident
    _draft(db, protocols, RES, res_answers(), "107/26", u["rez2"])              # another resident's
    book = _book(db, protocols)
    cases = _by_number(book)
    assert set(cases) == {"100/26", "101/26", "102/26", "103/26", "104/26", "105/26"}
    assert {n: c["type"] for n, c in cases.items()} == {
        "100/26": "resekcija", "101/26": "biopsija", "102/26": "citologija", "103/26": "biomarkeri",
        "104/26": "ex_tempore", "105/26": "resekcija"}
    assert {n for n, c in cases.items() if c["gross"]} == {"105/26"}
    rows = dict(book["counts"]["rows"])
    assert list(rows) == ["Dojka", "Citologija"]                               # the protocol picker's order
    assert rows["Dojka"]["total"] == 5 and rows["Dojka"]["resekcija"] == 2 and rows["Dojka"]["gross"] == 1
    assert rows["Citologija"] == {**{k: 0 for k, _ in LB.TYPES}, "citologija": 1, "gross": 0, "total": 1}
    tot = book["counts"]["total"]
    assert tot["total"] == 6 and tot["gross"] == 1 and sum(tot[k] for k, _ in LB.TYPES) == 6   # gross not added
    assert LB.count_rows(book["counts"])[-1] == ["Ukupno", 2, 1, 1, 0, 1, 1, 6, 1]
    assert [c["case_number"] for c in LB.cases_of(book["cases"], "Dojka", "resekcija")] == ["100/26", "105/26"]
    assert [c["case_number"] for c in LB.cases_of(book["cases"], None, "gross")] == ["105/26"]
    assert len(LB.cases_of(book["cases"], "Dojka", "total")) == 5
    assert book["summary"]["cases"] == 6 and book["summary"]["unsigned"] == 6 and book["summary"]["compared"] == 0


def test_gross_needs_a_change_by_the_resident(env, protocols):
    """A resident who saves a case whose Makroskopski opis someone else wrote does not get the gross count."""
    db, u = env
    c = _draft(db, protocols, RES, {"gross_description": "Isečak."}, "110/26", u["pat"])
    db.save(c, _meta("110/26"), protocols[RES], {"gross_description": "Isečak.", "pt": "pT2"}, "tekst", "draft",
            user=u["rez"])
    assert _by_number(_book(db, protocols))["110/26"]["gross"] is False


# ---------------------------------------------------------------- the specialist's changes
def test_changes_items_and_diagnosis_from_the_audit(env, protocols):
    db, u = env
    a = _draft(db, protocols, RES, res_answers(), "200/26", u["rez"])
    _sign(db, protocols, a, RES, res_answers(histologic_type="idc", pt="pT2"), "200/26", u["pat"])
    b = _draft(db, protocols, RES, res_answers(), "201/26", u["rez"])
    _sign(db, protocols, b, RES, res_answers(), "201/26", u["pat2"])
    c = _draft(db, protocols, RES, res_answers(), "202/26", u["rez"])
    _sign(db, protocols, c, RES, res_answers(overall_grade="g3", pn="pN1a", pt="pT2"), "202/26", u["pat"])
    cases = _by_number(_book(db, protocols))
    da = cases["200/26"]["diff"]
    assert cases["200/26"]["cmp"] == LB.CMP_DONE and da["changed"] == 2 and da["answered"] >= 5
    changed = {i["label"]: (i["before"], i["after"]) for i in da["items"] if i["changed"]}
    assert len(changed) == 2 and any("pT2" in after for _b, after in changed.values())
    assert da["dx_changed"] and 0 < da["dx_share"] <= 100 and da["dx_before"] != da["dx_after"]
    assert cases["201/26"]["diff"]["changed"] == 0 and not cases["201/26"]["diff"]["dx_changed"]
    assert LB.change_text(cases["201/26"]).endswith("bez izmena")
    assert cases["202/26"]["diff"]["changed"] == 3
    s = _book(db, protocols)["summary"]
    assert (s["cases"], s["compared"], s["median_changed"], s["unchanged"], s["unchanged_pct"]) == (3, 3, 2, 1, 33)
    assert "medijana): 2" in LB.summary_lines(s)[1] and "potpisano bez izmena: 1 (33 %)" in LB.summary_lines(s)[1]


def test_gross_section_is_not_counted_among_the_items(env, protocols):
    db, u = env
    a = _draft(db, protocols, RES, res_answers(gross_description="Isečak 40 mm."), "210/26", u["rez"])
    _sign(db, protocols, a, RES, res_answers(gross_description="Isečak dojke 40 x 30 mm."), "210/26", u["pat"])
    d = _by_number(_book(db, protocols))["210/26"]["diff"]
    assert d["changed"] == 0 and all("Isečak" not in i["before"] for i in d["items"])


def test_plain_old_rows_and_compressed_new_rows_give_the_same_logbook(env, protocols):
    db, u = env
    pad = {"_note": "dugačak tekst " * 40}                     # long enough to be stored compressed
    a = _draft(db, protocols, RES, res_answers(**pad), "220/26", u["rez"])
    _sign(db, protocols, a, RES, res_answers(histologic_type="idc", **pad), "220/26", u["pat"])
    rows = db.conn.execute("SELECT id, snapshot FROM audit WHERE case_id=? AND action IN ('save','finalize')",
                           (a,)).fetchall()
    assert rows and all(audit_store.is_packed(r["snapshot"]) for r in rows)     # stored compressed (v0.122.7)
    new = _book(db, protocols)
    with db.conn:                                         # as a database written before v0.122.7 has them
        for r in rows:
            db.conn.execute("UPDATE audit SET snapshot=? WHERE id=?", (audit_store.unpack(r["snapshot"]), r["id"]))
    assert all(isinstance(r[0], str) for r in db.conn.execute("SELECT snapshot FROM audit WHERE case_id=?", (a,)))
    old = _book(db, protocols)
    assert _by_number(old)["220/26"]["diff"] == _by_number(new)["220/26"]["diff"]
    assert _by_number(old)["220/26"]["diff"]["changed"] == 1


def test_a_damaged_snapshot_is_skipped_not_fatal(env, protocols):
    db, u = env
    a = _draft(db, protocols, RES, res_answers(), "230/26", u["rez"])
    _sign(db, protocols, a, RES, res_answers(), "230/26", u["pat"])
    with db.conn:
        db.conn.execute("UPDATE audit SET snapshot=? WHERE case_id=? AND action='save'", (audit_store.MAGIC + b"x", a))
    assert _by_number(_book(db, protocols))["230/26"]["cmp"] == LB.CMP_NO_RECORD


def test_reopened_case_compares_with_the_first_signing_after_the_residents_save(env, protocols):
    db, u = env
    a = _draft(db, protocols, RES, res_answers(), "240/26", u["rez"])
    _sign(db, protocols, a, RES, res_answers(pt="pT2"), "240/26", u["pat"])
    db.reopen(a, u["pat"], "dopuna")
    _sign(db, protocols, a, RES, res_answers(pt="pT2", pn="pN1a", overall_grade="g3"), "240/26", u["pat"])
    d = _by_number(_book(db, protocols))["240/26"]["diff"]
    assert d["changed"] == 1                                    # the specialist's sign-out of the resident's work
    db.reopen(a, u["pat"], "dopuna")                            # the resident works on it again ...
    db.save(a, _meta("240/26"), protocols[RES], res_answers(pt="pT2", pn="pN1a", overall_grade="g3",
                                                             histologic_type="idc"), "tekst", "draft", user=u["rez"])
    _sign(db, protocols, a, RES, res_answers(pt="pT2", pn="pN1a", overall_grade="g3", histologic_type="idc"),
          "240/26", u["pat"])
    assert _by_number(_book(db, protocols))["240/26"]["diff"]["changed"] == 0    # ... and that version is compared


def test_no_resident_version_and_unsigned(env, protocols):
    db, u = env
    a = _draft(db, protocols, RES, res_answers(), "250/26", u["pat"])
    _sign(db, protocols, a, RES, res_answers(), "250/26", u["pat"])
    with db.conn:                                               # e.g. prepared before the audit kept the user
        db.conn.execute("UPDATE cases SET prepared_by='rez' WHERE id=?", (a,))
    _draft(db, protocols, RES, res_answers(), "251/26", u["rez"])
    cases = _by_number(_book(db, protocols))
    assert cases["250/26"]["cmp"] == LB.CMP_NO_RECORD and "diff" not in cases["250/26"]
    assert cases["251/26"]["cmp"] == LB.CMP_UNSIGNED and LB.change_text(cases["251/26"]) == "nije potpisan"
    s = _book(db, protocols)["summary"]
    assert (s["compared"], s["no_record"], s["unsigned"], s["median_changed"], s["unchanged_pct"]) == (0, 1, 1, None,
                                                                                                         None)
    assert "Nema potpisanih" in LB.summary_lines(s)[1] and "nije potpisano: 1" in LB.summary_lines(s)[2]


def test_period_by_signing_day_unsigned_by_entry_day(env, protocols):
    db, u = env
    a = _draft(db, protocols, RES, res_answers(), "260/26", u["rez"])
    _sign(db, protocols, a, RES, res_answers(), "260/26", u["pat"])
    b = _draft(db, protocols, RES, res_answers(), "261/26", u["rez"])
    with db.conn:
        db.conn.execute("UPDATE cases SET created_at='2026-01-10T09:00:00', finalized_at='2026-03-05T10:00:00'"
                        " WHERE id=?", (a,))
        db.conn.execute("UPDATE cases SET created_at='2026-02-01T09:00:00' WHERE id=?", (b,))
    assert set(_by_number(_book(db, protocols, period=("2026-03-01", "2026-03-31")))) == {"260/26"}
    assert set(_by_number(_book(db, protocols, period=("2026-01-01", "2026-02-28")))) == {"261/26"}
    assert _by_number(_book(db, protocols, period=("2026-03-05", "2026-03-05")))["260/26"]["day"] == "2026-03-05"


# ---------------------------------------------------------------- who sees what
def test_who_sees_whose_logbook(env, protocols):
    db, u = env
    _draft(db, protocols, RES, res_answers(), "300/26", u["rez"])
    old = db.users.create("bivsi", "Bora Bivsi", "resident", "lozinka-1234", title="dr", must_change=False)
    _draft(db, protocols, RES, res_answers(), "301/26", old)
    db.users.update(old.id, role="pathologist")                 # a former resident keeps the logbook
    assert LB.may_view(u["rez"]) and LB.may_view(u["pat"]) and LB.may_view(u["admin"])
    assert not LB.may_view(u["teh"]) and LB.may_pick(u["pat"]) and not LB.may_pick(u["rez"])
    assert LB.may_print(u["pat"]) and not LB.may_print(u["rez"])
    names = [n for n, _ in LB.residents(db.conn, u["pat"])]
    assert set(names) == {"rez", "rez2", "bivsi"} and "pat" not in names
    assert dict(LB.residents(db.conn, u["admin"]))["bivsi"] == "dr Bora Bivsi"
    assert LB.residents(db.conn, u["rez"]) == [("rez", "dr Rade Rezident")]
    assert LB.residents(db.conn, u["teh"]) == []
    assert _book(db, protocols, "bivsi", user=u["pat"])["cases"][0]["case_number"] == "301/26"
    assert _book(db, protocols, "rez", user=u["rez"])["name"] == "dr Rade Rezident"
    with pytest.raises(LB.LogbookError):
        _book(db, protocols, "rez2", user=u["rez"])
    with pytest.raises(LB.LogbookError):
        _book(db, protocols, "rez", user=u["teh"])


def test_options_and_workplace(env):
    from sinoptik import auth
    assert auth.UI_OPTIONS["logbook"] == ("logbook",)
    assert "logbook" in W.ROLE_OPTIONS[W.PATHOLOGIST]
    assert not any(o == "logbook" for role, opts in W.ROLE_OPTIONS.items() if role != W.PATHOLOGIST for o in opts)


def test_index_made_on_demand_never_at_start(env, protocols, tmp_path):
    db, u = env
    has = lambda: db.conn.execute("SELECT 1 FROM sqlite_master WHERE name='idx_audit_case'").fetchone() is not None
    assert not has()                                            # opening the database does not build it
    CaseDB(tmp_path / "l.db", protocols).conn.close()
    assert not has()
    _book(db, protocols)
    assert has() and LB.ensure_index(db.conn)
    plan = " ".join(str(tuple(r)) for r in db.conn.execute(
        "EXPLAIN QUERY PLAN SELECT id FROM audit WHERE case_id IN (1,2) AND action IN ('save') ORDER BY case_id, id"))
    assert "idx_audit_case" in plan

    class Busy:
        def execute(self, *a):
            import sqlite3
            raise sqlite3.OperationalError("database is locked")
    assert LB.ensure_index(Busy()) is False


# ---------------------------------------------------------------- Excel and the booklet page
def test_excel_and_booklet_page(env, protocols, tmp_path):
    from openpyxl import load_workbook
    db, u = env
    a = _draft(db, protocols, RES, res_answers(), "400/26", u["rez"])
    _sign(db, protocols, a, RES, res_answers(histologic_type="idc"), "400/26", u["pat"])
    _draft(db, protocols, CY, {}, "401/26", u["rez"])
    book = _book(db, protocols, period=("2026-01-01", "2100-12-31"))
    path = tmp_path / LB.export_name(book, "xlsx")
    assert path.name == "Dnevnik_specijalizanta_dr_Rade_Rezident_2026-01-01_2100-12-31.xlsx"
    LB.to_xlsx(path, book)
    wb = load_workbook(path)
    assert wb.sheetnames == ["Sažetak", "Po organu i vrsti", "Slučajevi", "Izmene"]
    assert wb["Sažetak"]["B1"].value == "dr Rade Rezident" and wb["Sažetak"]["B3"].value == 2
    assert [c.value for c in wb["Po organu i vrsti"][1]] == LB.COUNT_HEADER
    assert [c.value for c in wb["Slučajevi"][1]] == LB.CASE_HEADER
    numbers = [r[1].value for r in wb["Slučajevi"].iter_rows(min_row=2)]
    assert numbers == ["400/26", "401/26"] or numbers == ["401/26", "400/26"]
    izm = [[c.value for c in r] for r in wb["Izmene"].iter_rows(min_row=2)]
    assert izm and all(r[0] == "400/26" for r in izm) and izm[-1][1] == "Dijagnoza"
    text = " ".join(str(c.value) for ws in wb for r in ws.iter_rows() for c in r if c.value is not None)
    assert "H-77" not in text and "Petar" not in text            # no patient ID, no specialist named
    html = LB.print_html(book, "dr Petar Patolog")
    assert "dr Rade Rezident" in html and "Mentor" in html and "Potpis mentora" in html
    assert "Dojka" in html and "Citologija" in html and "H-77" not in html and "400/26" not in html
    assert "color" not in html.lower()
    empty = _book(db, protocols, period=("1990-01-01", "1990-12-31"))
    assert "nema slučajeva" in LB.print_html(empty)


# ---------------------------------------------------------------- the windows (Qt)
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
    told = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: told.append(a[2]) or QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: told.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    made = []

    def make(db, user):
        w = MW.MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"w{len(made)}.ini"), QSettings.IniFormat)
        w.told = told
        made.append(w)
        return w
    yield make
    for w in made:
        comm_ui.close_offer(w)
        w.dirty = False
        lw = getattr(w, "_logbook_window", None)
        if lw is not None:
            lw.close()
        w.close()
        for f in w.findChildren(MW._ActivityFilter):
            QApplication.instance().removeEventFilter(f)


def test_user_menu_shows_it_to_resident_pathologist_admin_not_technician(window, env):
    db, u = env
    for who, shown in (("rez", True), ("pat", True), ("admin", True), ("teh", False)):
        w = window(db, u[who])
        assert w.a_logbook in w.user_menu.actions()
        assert w.a_logbook.isVisible() is shown and w.shows("logbook") is shown
    seps = [i for i, a in enumerate(w.user_menu.actions()) if a.isSeparator()]
    assert w.user_menu.actions().index(w.a_logbook) < seps[-1]   # above the version line


def test_resident_window_own_logbook_excel_no_print(window, env, protocols, tmp_path):
    from sinoptik.ui import logbook as UI
    db, u = env
    a = _draft(db, protocols, RES, res_answers(), "500/26", u["rez"])
    _sign(db, protocols, a, RES, res_answers(histologic_type="idc"), "500/26", u["pat"])
    _draft(db, protocols, RES, res_answers(), "501/26", u["rez2"])
    w = window(db, u["rez"])
    lw = UI.show_window(w)
    assert lw is not None and lw.who.count() == 1 and lw.who.currentData() == "rez" and not lw.who.isEnabled()
    assert lw.b_print.isHidden() and lw.b_pdf.isHidden() and not lw.b_excel.isHidden()
    lw.date_from.setDate(lw.date_from.date().addYears(-1))
    lw._dates.flush()                                           # SU1: read once the date stops changing
    assert [c["case_number"] for c in lw.shown] == ["500/26"]
    assert "Slučajeva: 1" in lw.summary.text()
    lw.save_excel(str(tmp_path / "moj.xlsx"))
    assert (tmp_path / "moj.xlsx").exists()
    lw.save_pdf(str(tmp_path / "ne.pdf"))
    assert not (tmp_path / "ne.pdf").exists()                   # a resident prints nothing
    t = window(db, u["teh"])
    assert UI.show_window(t) is None


def test_pathologist_window_picks_counts_diff_open_and_pdf(window, env, protocols, tmp_path, monkeypatch):
    from sinoptik.ui import logbook as UI
    db, u = env
    a = _draft(db, protocols, RES, res_answers(), "600/26", u["rez"])
    _sign(db, protocols, a, RES, res_answers(histologic_type="idc", pt="pT2"), "600/26", u["pat"])
    _draft(db, protocols, CY, {}, "601/26", u["rez"])
    _draft(db, protocols, BX, {}, "602/26", u["rez2"])
    w = window(db, u["pat"])
    lw = UI.show_window(w)
    assert lw.who.isEnabled() and {lw.who.itemData(i) for i in range(lw.who.count())} == {"rez", "rez2"}
    lw.who.setCurrentIndex(lw.who.findData("rez"))
    assert lw.counts.rowCount() == 3                            # Dojka, Citologija, Ukupno
    assert lw.counts.item(0, 0).text() == "Dojka" and lw.counts.item(2, 0).text() == "Ukupno"
    assert lw.counts.item(2, 0).font().bold()
    lw.counts.setCurrentCell(1, LB.COUNT_HEADER.index("Citologija"))
    assert [c["case_number"] for c in lw.shown] == ["601/26"]
    lw.counts.setCurrentCell(0, LB.COUNT_HEADER.index("Ukupno"))
    assert [c["case_number"] for c in lw.shown] == ["600/26"]
    lw.cases.selectRow(0)
    assert lw.b_diff.isEnabled() and "2 / " in lw.cases.item(0, 5).text()
    shown = []
    monkeypatch.setattr(UI.DiffDialog, "exec", lambda dlg: shown.append(dlg.rows()) or 1)
    lw.show_diff()
    rows = shown[0]
    assert len(rows) == 3 and all(changed for _v, changed in rows) and rows[-1][0][0] == "Dijagnoza"
    dlg = UI.DiffDialog(lw.shown[0], lw)
    dlg.only.setChecked(False)
    assert dlg.table.rowCount() > 3 and dlg.table.item(0, 0).text()
    dlg.close()
    lw.open_row(0)
    assert w.case_id == a
    lw.save_pdf(str(tmp_path / "dnevnik.pdf"))
    assert (tmp_path / "dnevnik.pdf").read_bytes()[:4] == b"%PDF"
    lw.who.setCurrentIndex(lw.who.findData("rez2"))
    assert [c["case_number"] for c in lw.shown] == ["602/26"] and not lw.b_diff.isEnabled()


def test_rows_of_cases_reads_many_cases_like_rows(env, protocols):
    db, u = env
    a = _draft(db, protocols, RES, res_answers(_note="tekst " * 80), "700/26", u["rez"])
    b = _draft(db, protocols, BX, {}, "701/26", u["rez"])
    many = audit_store.rows_of_cases(db.conn, [a, b, 999999], chunk=1)
    assert set(many) == {a, b} and many[a] == audit_store.rows(db.conn, a) and many[b] == audit_store.rows(db.conn, b)
    only = audit_store.rows_of_cases(db.conn, [a], ("finalize",))
    assert only == {}
