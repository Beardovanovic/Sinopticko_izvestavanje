"""Konzilijum (tumour board list): the Administrator's boards, cases put on a meeting with a question, the order of a
meeting, „Zaključak konzilijuma” per case and meeting (never part of the report), the list with diagnosis, pTNM and
key markers taken only from what is saved, its print, who may look and who may change, the live refresh area and
the windows."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import auth  # noqa: E402
from sinoptik import dbmerge  # noqa: E402
from sinoptik import konzilijum as K  # noqa: E402
from sinoptik import live  # noqa: E402
from sinoptik import workplace as W  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
BX, RES = "breast_invasive_bx", "breast_invasive_res"
DAY, DAY2 = "2026-12-12", "2026-12-19"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def _users(db):
    mk = lambda n, full, role: db.users.create(n, full, role, "lozinka-1234", title="dr", must_change=False)
    return {"admin": mk("admin", "Ana Admin", "admin"), "pat": mk("pat", "Petar Patolog", "pathologist"),
            "pat2": mk("pat2", "Pera Drugi", "pathologist"), "rez": mk("rez", "Rade Rezident", "resident"),
            "teh": db.users.create("teh", "Tea Tehnicar", "technician", "lozinka-1234", must_change=False,
                                   lab="histo")}


@pytest.fixture()
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "k.db", protocols)
    return db, _users(db)


def _ihc(*rows):
    return {"v": 2, "rows": [dict(r) for r in rows], "orders": []}


def res_answers(**kw):
    a = {"laterality": "left", "histologic_type": "ilc_classic", "overall_grade": "g2",
         "biomarkers_done": ["er", "pr", "her2_ihc", "ki67"], "er_percent": "90", "pr_percent": "50",
         "ki67": "exact", "ki67:exact": "10", "her2_ihc": "3plus", "pt": "pT1c", "pn": "pN0"}
    a.update(kw)
    return a


def bx_answers():
    return {"histologic_type": "invasive_carcinoma_of_no_speci",
            "_ihc": _ihc({"antibody": "ER", "result": "pozitivan", "percent": 90, "intensity": "jak"},
                         {"antibody": "CK7", "result": "pozitivan", "intensity": "jak"},
                         {"antibody": "ALK (D5F3)", "result": "negativan"},
                         {"antibody": "PD-L1 22C3", "result": "pozitivan", "percent": 60, "intensity": "jak"},
                         {"antibody": "Ki-67", "result": "fokalno"})}           # incomplete: says nothing


def _save(db, protocols, pid, answers, number, status="final", patient="H-1", user=None):
    meta = {"case_number": number, "patient_id": patient, "pathologist": ""}
    return db.save(None, meta, protocols[pid], answers, "tekst", status, user=user)


# ---------------------------------------------------------------- tables, permissions, live area
def test_tables_without_a_schema_number_live_area_and_local_import_label(env):
    db, u = env
    tables = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"konz_boards", "konz_entries"} <= tables
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    before = live.counters(db.conn)[live.CASES]
    K.add_board(db.conn, "Dojka", u["admin"])
    assert live.counters(db.conn)[live.CASES] == before + 1           # the other PCs redraw
    assert dbmerge.LABELS["konz_boards"] == dbmerge.LABELS["konz_entries"] == "konzilijumi"


def test_who_may_look_and_who_may_change():
    assert auth.PERMISSIONS[K.VIEW_PERM] == {"admin", "pathologist", "resident"}
    assert auth.PERMISSIONS[K.EDIT_PERM] == {"admin", "pathologist"}
    assert auth.UI_OPTIONS["konzilijum"] == (K.VIEW_PERM,)
    assert auth.UI_OPTIONS["konz_edit"] == (K.EDIT_PERM,)
    assert auth.UI_OPTIONS["konz_boards"] == ("manage",)
    assert {"konzilijum", "konz_edit"} <= W.ROLE_OPTIONS[W.PATHOLOGIST]
    assert not any("konz" in o for role, opts in W.ROLE_OPTIONS.items() if role != W.PATHOLOGIST for o in opts)


# ---------------------------------------------------------------- boards
def test_boards_added_renamed_and_retired_by_the_administrator_only(env, protocols):
    db, u = env
    with pytest.raises(K.KonzError, match="administrator"):
        K.add_board(db.conn, "Dojka", u["pat"])
    d = K.add_board(db.conn, "  Dojka  ", u["admin"])
    g = K.add_board(db.conn, "Digestivni", u["admin"])
    assert [b["name"] for b in K.boards(db.conn)] == ["Digestivni", "Dojka"]
    with pytest.raises(K.KonzError, match="već postoji"):
        K.add_board(db.conn, "dojka", u["admin"])
    with pytest.raises(K.KonzError, match="naziv"):
        K.add_board(db.conn, "   ", u["admin"])
    with pytest.raises(K.KonzError, match="najviše"):
        K.add_board(db.conn, "x" * (K.MAX_NAME + 1), u["admin"])
    K.rename_board(db.conn, g, "Gastrointestinalni", u["admin"])
    with pytest.raises(K.KonzError, match="već postoji"):
        K.rename_board(db.conn, g, "DOJKA", u["admin"])
    case = _save(db, protocols, RES, res_answers(), "100/26", user=u["pat"])
    K.add_case(db.conn, case, d, DAY, "", u["pat"])
    K.set_retired(db.conn, d, True, u["admin"])
    assert [b["name"] for b in K.boards(db.conn)] == ["Gastrointestinalni"]
    assert len(K.boards(db.conn, include_retired=True)) == 2
    with pytest.raises(K.KonzError, match="ukinut"):
        K.add_case(db.conn, case, d, DAY2, "", u["pat"])
    assert len(K.meeting(db.conn, d, DAY)) == 1                         # its old meeting stays, with its name
    assert K.case_entries(db.conn, case)[0]["board_name"] == "Dojka"
    K.set_retired(db.conn, d, False, u["admin"])
    K.add_case(db.conn, case, d, DAY2, "", u["pat"])


# ---------------------------------------------------------------- cases on a meeting
def test_case_on_several_boards_and_meetings_order_and_audit(env, protocols):
    db, u = env
    d = K.add_board(db.conn, "Dojka", u["admin"])
    g = K.add_board(db.conn, "Ginekološki", u["admin"])
    a = _save(db, protocols, RES, res_answers(), "101/26", user=u["pat"])
    b = _save(db, protocols, BX, bx_answers(), "102/26", status="draft", user=u["pat2"])
    c = _save(db, protocols, BX, bx_answers(), "103/26", user=u["pat"])
    with pytest.raises(K.KonzError, match="patolog ili administrator"):
        K.add_case(db.conn, a, d, DAY, "", u["rez"])
    with pytest.raises(K.KonzError, match="ne postoji"):
        K.add_case(db.conn, 9999, d, DAY, "", u["pat"])
    with pytest.raises(K.KonzError, match="Izaberite"):
        K.add_case(db.conn, a, None, DAY, "", u["pat"])
    with pytest.raises(K.KonzError, match="Datum"):
        K.add_case(db.conn, a, d, "12.12.2026", "", u["pat"])
    e1 = K.add_case(db.conn, a, d, DAY, "  Neoadjuvantna terapija?  ", u["pat"])
    e2 = K.add_case(db.conn, b, d, DAY, "", u["pat"])                   # a colleague's case: the board is shared
    e3 = K.add_case(db.conn, c, d, DAY, "", u["admin"])
    K.add_case(db.conn, a, g, DAY, "", u["pat"])                        # another board, same day
    K.add_case(db.conn, a, d, DAY2, "", u["pat"])                       # the same board, the next meeting
    with pytest.raises(K.KonzError, match="već na konzilijumu"):
        K.add_case(db.conn, a, d, DAY, "", u["pat"])
    assert [r["id"] for r in K.meeting(db.conn, d, DAY)] == [e1, e2, e3]
    assert K.meeting(db.conn, d, DAY)[0]["question"] == "Neoadjuvantna terapija?"
    assert K.meetings(db.conn, d) == [(DAY2, 1), (DAY, 3)]
    assert [e["board_name"] for e in K.case_entries(db.conn, a)] == ["Dojka", "Ginekološki", "Dojka"]
    assert K.move(db.conn, e3, -1, u["pat"]) is True
    assert K.move(db.conn, e1, -1, u["pat"]) is False                   # already at the top
    assert [r["id"] for r in K.meeting(db.conn, d, DAY)] == [e1, e3, e2]
    with pytest.raises(K.KonzError):
        K.move(db.conn, e1, 1, u["rez"])
    K.remove(db.conn, e3, u["pat"])
    assert [(r["id"], r["position"]) for r in K.meeting(db.conn, d, DAY)] == [(e1, 1), (e2, 2)]
    assert K.set_question(db.conn, e2, "Ponoviti HER2?", u["pat"]) is True
    assert K.set_question(db.conn, e2, "Ponoviti HER2?", u["pat"]) is False
    actions = [r[0] for r in db.conn.execute("SELECT action FROM audit WHERE case_id IN (?,?) AND action LIKE"
                                             " 'konzilijum%' ORDER BY id", (b, c))]
    assert actions == ["konzilijum: prijavljen", "konzilijum: prijavljen", "konzilijum: uklonjen",
                       "konzilijum: pitanje"]


def test_conclusion_per_case_and_meeting_never_changes_the_report(env, protocols):
    db, u = env
    d = K.add_board(db.conn, "Dojka", u["admin"])
    case = _save(db, protocols, RES, res_answers(), "110/26", user=u["pat"])
    before = dict(db.conn.execute("SELECT * FROM cases WHERE id=?", (case,)).fetchone())
    e = K.add_case(db.conn, case, d, DAY, "Terapija?", u["pat"])
    e2 = K.add_case(db.conn, case, d, DAY2, "", u["pat"])
    with pytest.raises(K.KonzError, match="patolog ili administrator"):
        K.set_conclusion(db.conn, e, "Hirurgija", u["rez"])
    assert K.set_conclusion(db.conn, e, "Neoadjuvantna hemioterapija,\nzatim operacija.  ", u["pat"]) is True
    assert K.set_conclusion(db.conn, e, "Neoadjuvantna hemioterapija,\nzatim operacija.", u["pat"]) is False
    row = K.entry(db.conn, e)
    assert row["conclusion"] == "Neoadjuvantna hemioterapija,\nzatim operacija."
    assert row["concluded_by"] == "pat" and row["concluded_name"] == u["pat"].display and row["concluded_at"]
    assert K.entry(db.conn, e2)["conclusion"] is None                   # per meeting
    after = dict(db.conn.execute("SELECT * FROM cases WHERE id=?", (case,)).fetchone())
    assert after == before                                              # report, status, rev, times: untouched
    assert "Neoadjuvantna" not in db.full_report(case)
    line = K.entry_line(K.case_entries(db.conn, case)[0])
    assert line == "Dojka, 12.12.2026. – pitanje: Terapija? – zaključak: Neoadjuvantna hemioterapija, zatim operacija."
    with pytest.raises(K.KonzError, match="zaključak"):
        K.remove(db.conn, e, u["pat"])                                  # the record stays on its meeting
    K.set_conclusion(db.conn, e, "  ", u["admin"])                       # cleared ...
    assert K.entry(db.conn, e)["concluded_by"] is None
    K.remove(db.conn, e, u["pat"])                                      # ... then it may go
    snaps = [r[0] for r in db.conn.execute("SELECT action FROM audit WHERE case_id=? AND action LIKE 'zaklj%'"
                                           " ORDER BY id", (case,))]
    assert snaps == ["zaključak konzilijuma", "zaključak konzilijuma obrisan"]


def test_a_deleted_case_leaves_the_meeting(env, protocols):
    db, u = env
    d = K.add_board(db.conn, "Dojka", u["admin"])
    keep = _save(db, protocols, BX, bx_answers(), "120/26", status="draft", user=u["pat"])
    gone = _save(db, protocols, BX, bx_answers(), "121/26", status="draft", user=u["pat"])
    K.add_case(db.conn, keep, d, DAY, "", u["pat"])
    K.add_case(db.conn, gone, d, DAY, "", u["pat"])
    db.delete(gone, u["pat"])
    assert [r["case_id"] for r in K.meeting(db.conn, d, DAY)] == [keep]
    assert K.meetings(db.conn, d) == [(DAY, 1)]


# ---------------------------------------------------------------- what the list shows
def test_summary_only_from_what_is_saved(env, protocols):
    db, u = env
    d = K.add_board(db.conn, "Dojka", u["admin"])
    a = _save(db, protocols, RES, res_answers(), "130/26", status="draft", user=u["pat"])
    b = _save(db, protocols, BX, bx_answers(), "131/26", user=u["pat"])
    empty = _save(db, protocols, "nt_colon_bx", {}, "132/26", user=u["pat"])
    for c in (a, b, empty):
        K.add_case(db.conn, c, d, DAY, "", u["pat"])
    rows = {r["case_number"]: r["s"] for r in K.meeting_rows(db.conn, protocols, d, DAY)}
    assert rows["130/26"] == {"organ": "Dojka",
                              "diagnosis": "Invazivni lobularni karcinom, klasični; Gradus 2 (zbir skorova 6 ili 7)",
                              "stage": "pT1cN0",
                              "markers": ["ER: 90 %", "PR: 50 %", "HER2: Pozitivan (skor 3+)", "Ki-67: 10 %"],
                              "signed": False}
    s = rows["131/26"]
    assert s["signed"] and s["stage"] == ""                             # a biopsy has no pTNM: empty
    assert s["diagnosis"] == "Invazivni karcinom bez specijalnog tipa (duktalni)"
    # fixed markers from the IHC rows; CK7 is not a key marker; ALK and PD-L1 follow „Stope pozitivnosti”;
    # an incomplete Ki-67 row says nothing
    assert s["markers"] == ["ER pozitivan (jak, 90%)", "PD-L1 22C3 pozitivan (jak, 60%)", "ALK (D5F3) negativan"]
    assert rows["132/26"]["diagnosis"] == "" and rows["132/26"]["markers"] == []


def test_a_synoptic_marker_wins_over_an_ihc_row_and_an_alias_of_positivity_counts(env, protocols):
    db, u = env
    from sinoptik import positivity
    d = K.add_board(db.conn, "Dojka", u["admin"])
    ans = res_answers(_ihc=_ihc({"antibody": "ER", "result": "negativan"},
                                {"antibody": "Klon-X", "result": "pozitivan", "intensity": "jak"}))
    case = _save(db, protocols, RES, ans, "140/26", user=u["pat"])
    K.add_case(db.conn, case, d, DAY, "", u["pat"])
    s = K.meeting_rows(db.conn, protocols, d, DAY)[0]["s"]
    assert s["markers"][0] == "ER: 90 %" and "Klon-X pozitivan (jak)" not in s["markers"]
    conf = positivity.settings(db.conn)
    conf["alk"]["aliases"] = "Klon-X"
    positivity.save_settings(db.conn, conf, u["admin"])
    assert "Klon-X pozitivan (jak)" in K.meeting_rows(db.conn, protocols, d, DAY)[0]["s"]["markers"]


def test_print_lists_the_cases_in_order_without_names_or_colours(env, protocols):
    db, u = env
    d = K.add_board(db.conn, "Dojka <A&B>", u["admin"])
    a = _save(db, protocols, RES, res_answers(), "150/26", status="draft", user=u["pat"], patient="H-77")
    b = _save(db, protocols, BX, bx_answers(), "151/26", user=u["pat"], patient="H-78")
    K.add_case(db.conn, b, d, DAY, "Pitanje <1>", u["pat"])
    e = K.add_case(db.conn, a, d, DAY, "", u["pat"])
    K.set_conclusion(db.conn, e, "Operacija", u["pat"])
    html = K.print_html("Dojka <A&B>", DAY, K.meeting_rows(db.conn, protocols, d, DAY), "dr Petar Patolog")
    assert "Lista za konzilijum: Dojka &lt;A&amp;B&gt;" in html and "12.12.2026." in html
    assert html.index("151/26") < html.index("150/26")
    assert "H-77" in html and "H-78" in html and "Pitanje &lt;1&gt;" in html
    assert html.count(K.UNSIGNED) == 1 and "pT1cN0" in html and "Operacija" in html
    assert "color" not in html.lower() and "#" not in html
    assert "nema prijavljenih" in K.print_html("Dojka", DAY, [])
    assert K.export_name("Dojka <A&B>", DAY) == "Konzilijum_Dojka_A_B_2026-12-12.pdf"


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
        konz = getattr(w, "_konz_window", None)
        if konz is not None:
            konz.close()
        w.close()
        for f in w.findChildren(MW._ActivityFilter):
            QApplication.instance().removeEventFilter(f)


def test_for_case_strip_and_conclusion_in_the_reporting_window(window, env, protocols, monkeypatch):
    from sinoptik.ui import konzilijum as UI
    db, u = env
    case = _save(db, protocols, RES, res_answers(), "160/26", status="draft", user=u["pat"])
    w = window(db, u["pat"])
    assert w.shows("konzilijum") and w.shows("konz_edit") and not w.shows("konz_boards")
    assert w.a_konz_for.isVisible() and w.a_konz_window.isVisible() and not w.a_konz_boards.isVisible()
    assert not w.a_konz_for.isEnabled()                                 # no case open yet
    UI.for_case(w)
    assert w.told[-1] == "Sačuvajte slučaj pre prijave za konzilijum."  # nothing happens without a case ...
    w.open_case(case)
    assert w.a_konz_for.isEnabled() and w.l_konz.isHidden()
    UI.for_case(w)
    assert w.told[-1] == UI.NO_BOARDS                                   # ... or without boards
    d = K.add_board(db.conn, "Dojka", u["admin"])

    def exec_(dlg):
        dlg.date.setDate(UI._qdate(DAY))
        dlg.question.setPlainText("Terapija?")
        return 1
    monkeypatch.setattr(UI.ForCaseDialog, "exec", exec_)
    UI.for_case(w)
    assert [(e["board_id"], e["meeting_date"], e["question"]) for e in K.case_entries(db.conn, case)] == \
        [(d, DAY, "Terapija?")]
    assert not w.l_konz.isHidden() and "Dojka, 12.12.2026. – pitanje: Terapija?" in w.l_konz.text()
    eid = K.case_entries(db.conn, case)[0]["id"]
    assert f'href="konz:{eid}"' in w.l_konz.text()

    def text_exec(dlg):
        dlg.edit.setPlainText("Operacija")
        return 1
    monkeypatch.setattr(UI.TextDialog, "exec", text_exec)
    w.l_konz.linkActivated.emit(f"konz:{eid}")
    assert K.entry(db.conn, eid)["conclusion"] == "Operacija" and "zaključak: Operacija" in w.l_konz.text()
    assert db.get(case)["status"] == "draft"


def test_resident_looks_technician_sees_nothing(window, env, protocols):
    db, u = env
    d = K.add_board(db.conn, "Dojka", u["admin"])
    case = _save(db, protocols, RES, res_answers(), "170/26", status="draft", user=u["rez"])
    K.add_case(db.conn, case, d, DAY, "", u["pat"])
    w = window(db, u["rez"])
    assert w.a_konz_window.isVisible() and not w.a_konz_for.isVisible()
    w.open_case(case)
    assert not w.l_konz.isHidden() and "href" not in w.l_konz.text()   # no „Zaključak…” for a resident
    kw = w._konz_window = __import__("sinoptik.ui.konzilijum", fromlist=["x"]).show_window(w)
    assert kw is not None and kw.b_add.isHidden() and kw.b_print.isHidden() and kw.b_boards.isHidden()
    t = window(db, u["teh"])
    assert not t.shows("konzilijum") and not t.a_konz_window.isVisible()


def test_meeting_window_add_order_remove_open_pdf_and_boards(window, env, protocols, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QInputDialog
    from sinoptik.ui import konzilijum as UI
    db, u = env
    d = K.add_board(db.conn, "Dojka", u["admin"])
    a = _save(db, protocols, RES, res_answers(), "180/26", status="draft", user=u["pat"])
    b = _save(db, protocols, BX, bx_answers(), "181/26", user=u["pat2"])
    K.add_case(db.conn, a, d, DAY, "", u["pat"])
    w = window(db, u["admin"])
    kw = UI.show_window(w)
    kw.date.setDate(UI._qdate(DAY))
    assert kw.board.currentData() == d and [r["case_id"] for r in kw.rows] == [a]
    assert kw.table.item(0, 4).text().endswith(f"({K.UNSIGNED})") and kw.table.item(0, 5).text() == "pT1cN0"
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("181/26", True))
    monkeypatch.setattr(UI.TextDialog, "exec", lambda dlg: (dlg.edit.setPlainText("HER2?"), 1)[1])
    kw.add_case()
    assert [r["case_id"] for r in kw.rows] == [a, b] and kw.rows[1]["question"] == "HER2?"
    assert kw.meetings.currentData() == DAY
    kw.table.selectRow(1)
    kw.move(-1)
    assert [r["case_id"] for r in kw.rows] == [b, a]
    opened = []
    kw.open_case = opened.append
    kw.open_row(1)
    assert opened == [a]
    pdf = tmp_path / "lista.pdf"
    kw.save_pdf(str(pdf))
    assert pdf.read_bytes().startswith(b"%PDF")
    kw.table.selectRow(0)
    kw.remove()
    assert [r["case_id"] for r in kw.rows] == [a]
    assert not kw.b_boards.isHidden()
    dlg = UI.BoardsDialog(db, u["admin"], kw)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Digestivni", True))
    dlg.add()
    assert sorted(b["name"] for b in K.boards(db.conn)) == ["Digestivni", "Dojka"]
    dlg.list.setCurrentRow(1)
    dlg.toggle()
    assert [b["name"] for b in K.boards(db.conn)] == ["Digestivni"]
    dlg.close()


# ---------------------------------------------------------------- TE3 (code review of v0.152.1)
def test_long_texts_are_refused_not_cut(env, protocols):
    db, u = env
    d = K.add_board(db.conn, "Dojka", u["admin"])
    case = _save(db, protocols, RES, res_answers(), "300/26", user=u["pat"])
    with pytest.raises(K.KonzError, match=f"najviše {K.MAX_QUESTION} znakova"):
        K.add_case(db.conn, case, d, DAY, "q" * (K.MAX_QUESTION + 1), u["pat"])
    assert K.case_entries(db.conn, case) == []                          # nothing written
    e = K.add_case(db.conn, case, d, DAY, "q" * K.MAX_QUESTION, u["pat"])   # exactly the limit is fine
    with pytest.raises(K.KonzError, match="Pitanje za konzilijum"):
        K.set_question(db.conn, e, "q" * (K.MAX_QUESTION + 1), u["pat"])
    long = "z" * (K.MAX_CONCLUSION + 1)
    with pytest.raises(K.KonzError, match=f"sada {K.MAX_CONCLUSION + 1}"):
        K.set_conclusion(db.conn, e, long, u["pat"])
    assert K.entry(db.conn, e)["conclusion"] is None and len(K.entry(db.conn, e)["question"]) == K.MAX_QUESTION
    assert K.set_conclusion(db.conn, e, "z" * K.MAX_CONCLUSION, u["pat"]) is True


def test_two_pathologists_never_overwrite_each_other(env, protocols):
    db, u = env
    d = K.add_board(db.conn, "Dojka", u["admin"])
    case = _save(db, protocols, RES, res_answers(), "301/26", user=u["pat"])
    e = K.add_case(db.conn, case, d, DAY, "", u["pat"])
    # both open the empty conclusion; the first saves
    assert K.set_conclusion(db.conn, e, "Operacija.", u["pat"], expected="") is True
    with pytest.raises(K.KonzConflict) as err:
        K.set_conclusion(db.conn, e, "Hemioterapija.", u["pat2"], expected="")
    assert err.value.fresh == "Operacija." and err.value.by == u["pat"].display
    assert "drugi korisnik" in str(err.value) and "nije sačuvan" in str(err.value)
    assert K.entry(db.conn, e)["conclusion"] == "Operacija."             # the first one's text stays
    # the second saw the fresh text and adds to it: it is saved
    assert K.set_conclusion(db.conn, e, "Operacija.\nZatim hemioterapija.", u["pat2"], expected="Operacija.") is True
    with pytest.raises(K.KonzConflict):                                  # clearing an old view is refused too
        K.set_conclusion(db.conn, e, "", u["pat"], expected="Operacija.")
    assert K.entry(db.conn, e)["concluded_by"] == "pat2"
    # without `expected` (older callers) the write is as before
    assert K.set_conclusion(db.conn, e, "Kraj.", u["admin"]) is True


def test_conclusion_dialog_counts_refuses_and_shows_the_fresh_text(window, env, protocols, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui import konzilijum as UI
    db, u = env
    d = K.add_board(db.conn, "Dojka", u["admin"])
    case = _save(db, protocols, RES, res_answers(), "302/26", user=u["pat"])
    e = K.add_case(db.conn, case, d, DAY, "", u["pat"])
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    dlg = UI.TextDialog(K.CONCLUSION, "", "", K.MAX_CONCLUSION, what="Zaključak konzilijuma")
    assert dlg.counter.text() == f"0 / {K.MAX_CONCLUSION} znakova"
    dlg.edit.setPlainText("x" * (K.MAX_CONCLUSION + 5))
    assert "5 više od dozvoljenog" in dlg.counter.text() and dlg.counter.property("tone") == "alarm"
    dlg.accept()                                                         # refused: stays open, text kept
    assert dlg.result() == 0 and "najviše" in warned[-1] and len(dlg.text()) == K.MAX_CONCLUSION + 5
    dlg.edit.setPlainText("Kratko.")
    assert dlg.counter.property("tone") == "muted"
    # a colleague saves while this user has the dialog open: told, shown the fresh text, then saves on top of it
    shown, boxes = [], []

    def exec_(dlg):
        shown.append(dlg.edit.toPlainText())
        if len(shown) == 1:
            K.set_conclusion(db.conn, e, "Operacija (kolega).", u["pat2"])     # meanwhile on another PC
            dlg.edit.setPlainText("Moj zaključak.")
        else:
            dlg.edit.setPlainText(dlg.edit.toPlainText() + "\nDopuna.")
        return 1
    monkeypatch.setattr(UI.TextDialog, "exec", exec_)
    monkeypatch.setattr(QMessageBox, "exec", lambda box: boxes.append((box.text(), box.detailedText())) or 0)
    assert UI.edit_conclusion(None, db, u["pat"], e) is True
    assert shown == ["", "Operacija (kolega)."]
    assert "drugi korisnik" in boxes[0][0] and "Moj zaključak." in boxes[0][1]
    assert K.entry(db.conn, e)["conclusion"] == "Operacija (kolega).\nDopuna."


def test_question_dialog_refuses_too_long(env, monkeypatch, qapp):
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui import konzilijum as UI
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    dlg = UI.ForCaseDialog([{"id": 1, "name": "Dojka"}], "303/26")
    dlg.question.setPlainText("q" * (K.MAX_QUESTION + 1))
    dlg.accept()
    assert dlg.result() == 0 and "najviše 500" in warned[-1]
    dlg.question.setPlainText("Terapija?")
    dlg.accept()
    assert dlg.result() == 1


def test_meeting_window_date_and_board_name(window, env, protocols, monkeypatch):
    from sinoptik.ui import konzilijum as UI
    db, u = env
    d = K.add_board(db.conn, "Dojka (ukinut)", u["admin"])               # a name that looks like the screen's mark
    w = window(db, u["admin"])
    kw = UI.show_window(w)
    assert not kw.date.keyboardTracking()                               # typed digits do not reload each time
    loads = []
    monkeypatch.setattr(kw, "reload", lambda keep=False: loads.append(1))
    kw.date.setDate(UI._qdate(DAY))                                     # a finished change reloads once
    assert loads == [1]
    assert kw.board_id() == d and kw.board_name() == "Dojka (ukinut)"   # from the data, not the combo's text
    assert "Dojka (ukinut)" in K.print_html(kw.board_name(), DAY, [], "") and "Dojka (ukinut)" in kw.html()
