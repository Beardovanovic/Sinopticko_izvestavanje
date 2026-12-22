"""Drugo mišljenje (second look inside the department): requests to a pathologist colleague, the colleague's list and
read-only view of the case, the answer with agreement, withdrawal, the closing note, the Administrator's rules for a
required second reading at the signature (warning with a reason, or block), the optional line on the report that never
changes a signed report, the Administrator's list with Excel export, who may do what, and the windows."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import auth  # noqa: E402
from sinoptik import dbmerge  # noqa: E402
from sinoptik import live  # noqa: E402
from sinoptik import second_look as SL  # noqa: E402
from sinoptik import workplace as W  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
BX, RES = "breast_invasive_bx", "breast_invasive_res"
LOBULAR = "invasive_lobular_carcinoma_cla"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def _users(db):
    mk = lambda n, full, role: db.users.create(n, full, role, "lozinka-1234", title="dr", must_change=False)
    return {"admin": mk("admin", "Ana Admin", "admin"), "pat": mk("pat", "Petar Patolog", "pathologist"),
            "pat2": mk("pat2", "Pera Drugi", "pathologist"), "pat3": mk("pat3", "Mira Treca", "pathologist"),
            "rez": mk("rez", "Rade Rezident", "resident"),
            "teh": db.users.create("teh", "Tea Tehnicar", "technician", "lozinka-1234", must_change=False,
                                   lab="histo")}


@pytest.fixture()
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "s.db", protocols)
    return db, _users(db)


def _save(db, protocols, pid, answers, number, status="draft", patient="H-1", user=None, assigned=None):
    meta = {"case_number": number, "patient_id": patient, "pathologist": ""}
    if assigned is not None:
        meta["assigned_to"] = assigned
    return db.save(None, meta, protocols[pid], answers, "Tekst izveštaja", status, user=user)


def bx(**kw):
    a = {"histologic_type": "invasive_carcinoma_of_no_speci"}
    a.update(kw)
    return a


# ---------------------------------------------------------------- tables, permissions, live area
def test_tables_without_a_schema_number_live_area_and_local_import_label(env, protocols):
    db, u = env
    tables = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"second_looks", "second_look_rules", "second_look_passes"} <= tables
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    case = _save(db, protocols, BX, bx(), "100/26", user=u["pat"])
    before = live.counters(db.conn)[live.CASES]
    SL.request(db.conn, case, "pat2", SL.CONSULT, "", u["pat"])
    assert live.counters(db.conn)[live.CASES] == before + 1           # the colleague's count redraws
    for t in ("second_looks", "second_look_rules", "second_look_passes"):
        assert dbmerge.LABELS[t] == "druga mišljenja"


def test_who_may_use_it():
    assert auth.PERMISSIONS[SL.PERM] == {"admin", "pathologist"}
    assert auth.UI_OPTIONS["second_look"] == (SL.PERM,)
    assert auth.UI_OPTIONS["second_look_admin"] == ("manage",)
    assert "second_look" in W.ROLE_OPTIONS[W.PATHOLOGIST]
    assert not any("second_look" in o for role, opts in W.ROLE_OPTIONS.items() if role != W.PATHOLOGIST
                   for o in opts)


# ---------------------------------------------------------------- requests
def test_request_answer_and_closing_note(env, protocols):
    db, u = env
    case = _save(db, protocols, BX, bx(), "101/26", user=u["pat"])
    assert [x.username for x in SL.reviewers(db.conn, case, u["pat"])] == ["pat3", "pat2"]   # by name, no resident
    rid = SL.request(db.conn, case, "pat2", SL.REQUIRED, "  Lobularni?  ", u["pat"])
    s = SL.get(db.conn, rid)
    assert (s["status"], s["kind"], s["question"], s["reviewer_name"], s["requested_name"]) == \
        (SL.OPEN, SL.REQUIRED, "Lobularni?", "dr Pera Drugi", "dr Petar Patolog")
    with pytest.raises(SL.SecondLookError, match="već čeka"):
        SL.request(db.conn, case, "pat2", SL.CONSULT, "", u["pat"])
    assert SL.open_count(db.conn, "pat2") == 1 and SL.open_count(db.conn, "pat3") == 0
    assert [r["id"] for r in SL.inbox(db.conn, "pat2")] == [rid]
    with pytest.raises(SL.SecondLookError, match="kolega kome je upućen"):
        SL.answer(db.conn, rid, SL.AGREE, "", u["pat3"])
    with pytest.raises(SL.SecondLookError, match="komentar"):
        SL.answer(db.conn, rid, SL.PARTIAL, "  ", u["pat2"])
    with pytest.raises(SL.SecondLookError, match="posle odgovora"):
        SL.set_closing_note(db.conn, rid, "x", u["pat"])
    SL.answer(db.conn, rid, SL.DISAGREE, "Duktalni, ne lobularni.", u["pat2"])
    s = SL.get(db.conn, rid)
    assert s["status"] == SL.ANSWERED and s["agreement"] == SL.DISAGREE and s["answered_at"]
    with pytest.raises(SL.SecondLookError, match="već odgovoreno"):
        SL.answer(db.conn, rid, SL.AGREE, "", u["pat2"])
    with pytest.raises(SL.SecondLookError, match="ne povlači"):
        SL.withdraw(db.conn, rid, u["pat"])
    assert SL.open_count(db.conn, "pat2") == 0 and len(SL.inbox(db.conn, "pat2")) == 1   # still seen, answered
    with pytest.raises(SL.SecondLookError, match="Završnu napomenu piše"):
        SL.set_closing_note(db.conn, rid, "x", u["pat3"])
    SL.set_closing_note(db.conn, rid, "Dogovoreno: duktalni, E-kadherin pozitivan.", u["pat"])
    line = SL.request_line(SL.get(db.conn, rid))
    assert line.startswith("Obavezno drugo čitanje – dr Pera Drugi, ")
    assert "Nisam saglasan – Duktalni, ne lobularni. · Završna napomena: Dogovoreno" in line
    SL.answer(db.conn, SL.request(db.conn, case, "pat3", SL.CONSULT, "", u["pat"]), SL.AGREE, "", u["pat3"])
    actions = [r[0] for r in db.conn.execute("SELECT action FROM audit WHERE case_id=? AND action LIKE 'drugo%'"
                                             " ORDER BY id", (case,))]
    assert actions == ["drugo mišljenje: zahtev", "drugo mišljenje: odgovor", "drugo mišljenje: završna napomena",
                       "drugo mišljenje: zahtev", "drugo mišljenje: odgovor"]
    assert db.get(case)["status"] == "draft"                          # the case itself is never touched


def test_who_may_ask_and_whom(env, protocols):
    db, u = env
    mine = _save(db, protocols, BX, bx(), "102/26", user=u["pat"])
    signed = _save(db, protocols, BX, bx(), "103/26", status="final", user=u["pat"])
    for who, match in (("rez", "dodeljen"), ("pat2", "dodeljen"), ("teh", "dodeljen")):
        with pytest.raises(SL.SecondLookError, match=match):
            SL.request(db.conn, mine, "pat3", SL.CONSULT, "", u[who])
    with pytest.raises(SL.SecondLookError, match="potpisan"):
        SL.request(db.conn, signed, "pat2", SL.CONSULT, "", u["pat"])
    for reviewer in ("rez", "admin", "teh", "nobody"):
        with pytest.raises(SL.SecondLookError, match="nivoom patologa"):
            SL.request(db.conn, mine, reviewer, SL.CONSULT, "", u["pat"])
    with pytest.raises(SL.SecondLookError, match="drugog patologa"):
        SL.request(db.conn, mine, "pat", SL.CONSULT, "", u["pat"])
    with pytest.raises(SL.SecondLookError, match="vrstu"):
        SL.request(db.conn, mine, "pat2", "other", "", u["pat"])
    with pytest.raises(SL.SecondLookError, match="najviše"):
        SL.request(db.conn, mine, "pat2", SL.CONSULT, "x" * (SL.MAX_QUESTION + 1), u["pat"])
    SL.request(db.conn, mine, "pat2", SL.CONSULT, "", u["admin"])     # the Administrator may ask
    db.users.update(u["pat3"].id, active=False)                     # an inactive colleague is not offered
    assert [x.username for x in SL.reviewers(db.conn, mine, u["admin"])] == ["pat2"]   # not the case's own (pat)


def test_withdraw_only_before_the_answer_and_the_view_closes(env, protocols):
    db, u = env
    case = _save(db, protocols, BX, bx(), "104/26", user=u["pat"])
    rid = SL.request(db.conn, case, "pat2", SL.CONSULT, "", u["pat"])
    assert SL.may_look(db.conn, u["pat2"], rid) and not SL.may_look(db.conn, u["pat3"], rid)
    assert not SL.may_look(db.conn, u["rez"], rid)
    s = SL.look(db.conn, rid, u["pat2"])
    assert s["report_text"] == "Tekst izveštaja" and s["case_number"] == "104/26" and s["patient_id"] == "H-1"
    with pytest.raises(SL.SecondLookError, match="povlači onaj"):
        SL.withdraw(db.conn, rid, u["pat2"])
    SL.withdraw(db.conn, rid, u["pat"])
    assert SL.get(db.conn, rid)["status"] == SL.WITHDRAWN
    assert not SL.may_look(db.conn, u["pat2"], rid) and SL.inbox(db.conn, "pat2") == []
    with pytest.raises(SL.SecondLookError, match="samo kolega"):
        SL.look(db.conn, rid, u["pat2"])
    with pytest.raises(SL.SecondLookError, match="povučen"):
        SL.answer(db.conn, rid, SL.AGREE, "", u["pat2"])
    assert SL.case_requests(db.conn, case) == [] and len(SL.case_requests(db.conn, case, True)) == 1
    SL.request(db.conn, case, "pat2", SL.CONSULT, "", u["pat"])       # asked again after a withdrawal


def test_the_colleague_still_sees_the_case_after_it_is_signed_and_answers(env, protocols):
    db, u = env
    case = _save(db, protocols, BX, bx(), "105/26", user=u["pat"])
    rid = SL.request(db.conn, case, "pat2", SL.CONSULT, "", u["pat"])
    db.conn.execute("UPDATE cases SET status='final' WHERE id=?", (case,))
    db.conn.commit()
    assert SL.may_look(db.conn, u["pat2"], rid)
    SL.answer(db.conn, rid, SL.PARTIAL, "Gradus 2, ne 3.", u["pat2"])
    assert SL.may_look(db.conn, u["pat2"], rid)                      # answered: still open to look at


# ---------------------------------------------------------------- required double sign-out
def test_rules_match_by_group_protocol_and_value(env, protocols):
    db, u = env
    assert SL.rules(db.conn) == []                                   # empty by default, nothing built in
    p = protocols[BX]
    assert SL.sign_need(db.conn, None, p, bx()) == []
    with pytest.raises(SL.SecondLookError, match="administrator"):
        SL.add_rule(db.conn, category="Dojka", user=u["pat"])
    with pytest.raises(SL.SecondLookError, match="grupu protokola ili jedan"):
        SL.add_rule(db.conn, category="Dojka", protocol_id=BX, user=u["admin"])
    with pytest.raises(SL.SecondLookError, match="ne postoji"):
        SL.add_rule(db.conn, protocol_id=BX, item_id="histologic_type", option_id="nope", protocols=protocols,
                    user=u["admin"])
    r1 = SL.add_rule(db.conn, protocol_id=BX, item_id="histologic_type", option_id=LOBULAR, protocols=protocols,
                     user=u["admin"])
    with pytest.raises(SL.SecondLookError, match="već postoji"):
        SL.add_rule(db.conn, protocol_id=BX, item_id="histologic_type", option_id=LOBULAR, protocols=protocols,
                    user=u["admin"])
    label = SL.rule_label(SL.rules(db.conn)[0], protocols)
    assert label.startswith("Dojka – invazivni karcinom (biopsija) – ")
    assert label.endswith(" = Invazivni lobularni karcinom, klasični")
    assert SL.sign_need(db.conn, None, p, bx()) == []
    assert [r["id"] for r in SL.sign_need(db.conn, None, p, bx(histologic_type=LOBULAR))] == [r1]
    assert SL.sign_need(db.conn, None, protocols[RES], bx(histologic_type=LOBULAR)) == []
    r2 = SL.add_rule(db.conn, category="Dojka", protocols=protocols, user=u["admin"])
    assert SL.rule_label(SL.rules(db.conn)[1], protocols) == "Dojka (sve vrste protokola)"
    assert [r["id"] for r in SL.sign_need(db.conn, None, protocols[RES], {})] == [r2]
    assert SL.sign_need(db.conn, None, protocols["skin_merkel"], {}) == []
    # an answered required reading satisfies every rule; a consultation does not
    case = _save(db, protocols, RES, {}, "106/26", user=u["pat"])
    c1 = SL.request(db.conn, case, "pat2", SL.CONSULT, "", u["pat"])
    SL.answer(db.conn, c1, SL.AGREE, "", u["pat2"])
    assert SL.sign_need(db.conn, case, protocols[RES], {}) != []
    r = SL.request(db.conn, case, "pat3", SL.REQUIRED, "", u["pat"])
    assert SL.sign_need(db.conn, case, protocols[RES], {}) != []      # open, not answered yet
    SL.answer(db.conn, r, SL.DISAGREE, "Drugi tip.", u["pat3"])
    assert SL.sign_need(db.conn, case, protocols[RES], {}) == []
    SL.remove_rule(db.conn, r2, u["admin"])
    assert [x["id"] for x in SL.rules(db.conn)] == [r1]


def test_settings_default_and_pass_record(env, protocols):
    db, u = env
    assert SL.mode(db) == SL.WARN and not SL.prints(db)              # warning, nothing printed by default
    with pytest.raises(SL.SecondLookError, match="administrator"):
        SL.set_settings(db.conn, block=True, user=u["pat"])
    SL.set_settings(db.conn, block=True, print_line=True, user=u["admin"])
    assert SL.mode(db) == SL.BLOCK and SL.prints(db.conn)
    SL.set_settings(db.conn, block=False, user=u["admin"])
    assert SL.mode(db) == SL.WARN and SL.prints(db)
    case = _save(db, protocols, BX, bx(), "107/26", user=u["pat"])
    SL.add_rule(db.conn, category="Dojka", user=u["admin"])
    with pytest.raises(SL.SecondLookError, match="razlog"):
        SL.record_pass(db.conn, case, SL.rules(db.conn), " ab ", protocols, u["pat"])
    SL.record_pass(db.conn, case, SL.rules(db.conn), "Kolega na odmoru, hitan nalaz.", protocols, u["pat"])
    recs = SL.passes(db.conn, "2000-01-01", "2100-01-01", u["admin"])
    assert [(r["case_number"], r["rules"], r["reason"], r["by_name"]) for r in recs] == \
        [("107/26", "Dojka (sve vrste protokola)", "Kolega na odmoru, hitan nalaz.", "dr Petar Patolog")]


# ---------------------------------------------------------------- the line on the report
def test_report_line_only_when_set_and_fixed_at_the_signature(env, protocols):
    db, u = env
    case = _save(db, protocols, BX, bx(), "108/26", user=u["pat"])
    rid = SL.request(db.conn, case, "pat2", SL.CONSULT, "", u["pat"])
    assert SL.report_line(db.conn, case, "draft") is None
    SL.set_settings(db.conn, print_line=True, user=u["admin"])
    assert SL.report_line(db.conn, case, "draft") is None            # not answered yet
    SL.answer(db.conn, rid, SL.AGREE, "", u["pat2"])
    assert SL.report_line(db.conn, case, "draft") == "Slučaj je pregledao i drugi patolog: dr Pera Drugi."
    assert SL.report_line(db.conn, case, "final") is None            # signed before marking: never added later
    SL.mark_signed(db.conn, case, True)
    assert SL.report_line(db.conn, case, "final") == "Slučaj je pregledao i drugi patolog: dr Pera Drugi."
    SL.set_settings(db.conn, print_line=False, user=u["admin"])
    assert SL.report_line(db.conn, case, "final") == "Slučaj je pregledao i drugi patolog: dr Pera Drugi."
    SL.mark_signed(db.conn, case, False)
    assert SL.report_line(db.conn, case, "final") is None
    # the engine puts it above the signature lines
    text = protocols[BX].render_text(bx(), {"case_number": "108/26", "second_look": "Slučaj je pregledao i drugi "
                                                                                       "patolog: dr X.",
                                            "signature": "Elektronski potpisao: dr Y",
                                            "status": "final"})
    assert text.index("drugi patolog: dr X.") < text.index("Elektronski potpisao")


# ---------------------------------------------------------------- the Administrator's list
def test_period_list_and_excel(env, protocols, tmp_path):
    from openpyxl import load_workbook
    db, u = env
    case = _save(db, protocols, BX, bx(), "109/26", patient="H-55", user=u["pat"])
    rid = SL.request(db.conn, case, "pat2", SL.REQUIRED, "Pitanje", u["pat"])
    SL.answer(db.conn, rid, SL.PARTIAL, "Delimično", u["pat2"])
    SL.set_closing_note(db.conn, rid, "Usaglašeno", u["pat"])
    SL.withdraw(db.conn, SL.request(db.conn, case, "pat3", SL.CONSULT, "", u["pat"]), u["pat"])
    SL.record_pass(db.conn, case, [{"category": "Dojka"}], "Hitno, kolege odsutne.", protocols, u["pat"])
    with pytest.raises(SL.SecondLookError, match="administrator"):
        SL.period(db.conn, "2000-01-01", "2100-01-01", u["pat"])
    recs = SL.period(db.conn, "2100-01-01", "2000-01-01", u["admin"])   # swapped dates are fine
    rows = SL.table_rows(recs)
    assert len(rows) == 2
    full = next(r for r in rows if r[3] == "Obavezno drugo čitanje")
    assert full[1:3] == ["109/26", "H-55"] and full[4:12][:2] == ["dr Petar Patolog", "dr Pera Drugi"]
    assert full[6:10] == ["Pitanje", "odgovoreno", "Delimično saglasan", "Delimično"] and full[11] == "Usaglašeno"
    assert any(r[7] == "povučeno" for r in rows)
    path = tmp_path / "dm.xlsx"
    SL.to_xlsx(path, recs, SL.passes(db.conn, "2000-01-01", "2100-01-01", u["admin"]))
    wb = load_workbook(path)
    assert wb.sheetnames == ["Druga mišljenja", "Bez obaveznog čitanja"]
    assert [c.value for c in wb["Druga mišljenja"][1]] == SL.HEADER and wb["Druga mišljenja"].max_row == 3
    assert wb["Bez obaveznog čitanja"]["E2"].value == "Hitno, kolege odsutne."
    assert SL.period(db.conn, "2000-01-01", "2000-12-31", u["admin"]) == []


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
    monkeypatch.setattr(MW, "confirm_password", lambda *a, **k: True)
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
        inbox = getattr(w, "_sl_inbox", None)
        if inbox is not None:
            inbox.close()
        w.close()
        for f in w.findChildren(MW._ActivityFilter):
            QApplication.instance().removeEventFilter(f)


def test_ask_strip_withdraw_and_note_in_the_reporting_window(window, env, protocols, monkeypatch):
    from sinoptik.ui import second_look as UI
    db, u = env
    case = _save(db, protocols, BX, bx(), "110/26", user=u["pat"])
    w = window(db, u["pat"])
    assert w.shows("second_look") and not w.shows("second_look_admin")
    assert w.a_sl.isVisible() and not w.a_sl_admin.isVisible()
    assert not w.a_sl_ask.isEnabled()                                # no case open yet
    UI.ask(w)
    assert w.told[-1] == "Sačuvajte slučaj pre zahteva za drugo mišljenje."
    w.open_case(case)
    assert w.a_sl_ask.isEnabled() and w.l_second_look.isHidden()

    def exec_(dlg):
        assert [dlg.who.itemData(i) for i in range(dlg.who.count())] == ["pat3", "pat2"]
        dlg.who.setCurrentIndex(dlg.who.findData("pat3"))
        dlg.kind_buttons[SL.REQUIRED].setChecked(True)
        dlg.question.setPlainText("Gradus?")
        return 1
    monkeypatch.setattr(UI.AskDialog, "exec", exec_)
    rid = UI.ask(w)
    s = SL.get(db.conn, rid)
    assert (s["reviewer"], s["kind"], s["question"]) == ("pat3", SL.REQUIRED, "Gradus?")
    assert not w.l_second_look.isHidden() and "čeka odgovor" in w.l_second_look.text()
    assert f'href="withdraw:{rid}"' in w.l_second_look.text()
    w.l_second_look.linkActivated.emit(f"withdraw:{rid}")
    assert SL.get(db.conn, rid)["status"] == SL.WITHDRAWN and w.l_second_look.isHidden()
    rid = UI.ask(w)
    SL.answer(db.conn, rid, SL.DISAGREE, "Gradus 2.", u["pat3"])
    UI.refresh(w)
    assert "Nisam saglasan – Gradus 2." in w.l_second_look.text() and f'href="note:{rid}"' in w.l_second_look.text()
    monkeypatch.setattr(UI.TextDialog, "exec", lambda dlg: (dlg.edit.setPlainText("Usaglašeno: gradus 2"), 1)[1])
    w.l_second_look.linkActivated.emit(f"note:{rid}")
    assert SL.get(db.conn, rid)["closing_note"] == "Usaglašeno: gradus 2"
    assert "Završna napomena: Usaglašeno" in w.l_second_look.text()
    assert db.get(case)["status"] == "draft"


def test_colleague_list_count_and_read_only_view(window, env, protocols, monkeypatch):
    from sinoptik.ui import second_look as UI
    db, u = env
    case = _save(db, protocols, BX, bx(), "111/26", patient="H-9", user=u["pat"])
    w2 = window(db, u["pat2"])
    assert w2.sl_btn.text() == "Drugo mišljenje ▾"
    rid = SL.request(db.conn, case, "pat2", SL.CONSULT, "Šta mislite?", u["pat"])
    UI.refresh(w2)
    assert w2.sl_btn.text() == "Drugo mišljenje (1) ▾" and w2.a_sl_inbox.text() == "Za drugo mišljenje (1)…"
    w2.open_case(case)                                               # the editing window stays closed to him
    assert w2.case_id is None
    box = UI.show_inbox(w2)
    assert [r["id"] for r in box.rows] == [rid] and box.table.item(0, 1).text() == "111/26"
    assert box.table.item(0, 2).text() == "H-9"
    seen = []

    def look_exec(dlg):
        seen.append(dlg)
        assert dlg.report.isReadOnly() and dlg.report.toPlainText().startswith("Tekst izveštaja")
        assert "Šta mislite?" in dlg.findChildren(__import__("PySide6.QtWidgets", fromlist=["QLabel"]).QLabel)[0].text()
        dlg.agree_buttons[SL.PARTIAL].setChecked(True)
        assert not dlg.send() and SL.get(db.conn, rid)["status"] == SL.OPEN     # comment required
        dlg.comment.setPlainText("Pre bih rekao G2.")
        assert dlg.send()
        assert dlg.answer_btn.isHidden() and dlg.comment.isReadOnly()
        return 1
    monkeypatch.setattr(UI.LookDialog, "exec", look_exec)
    box.open_row(0)
    assert seen and SL.get(db.conn, rid)["agreement"] == SL.PARTIAL
    assert box.count.text() == "Čeka vaš odgovor: 0 · odgovoreno: 1"
    UI.refresh(w2)
    assert w2.sl_btn.text() == "Drugo mišljenje ▾"
    # a colleague who was not asked cannot look
    w3 = window(db, u["pat3"])
    d = UI.LookDialog(db, protocols, rid, u["pat3"], w3)
    assert not d.ok and "samo kolega" in w3.told[-1]


def test_resident_and_technician_see_nothing(window, env, protocols):
    db, u = env
    r = window(db, u["rez"])
    assert not r.shows("second_look") and not r.a_sl.isVisible()
    t = window(db, u["teh"])
    assert not t.shows("second_look")
    case = _save(db, protocols, BX, bx(), "112/26", user=u["rez"], assigned="pat")
    SL.request(db.conn, case, "pat2", SL.CONSULT, "", u["pat"])
    r.open_case(case)
    assert r.l_second_look.isHidden()


def test_signature_warning_with_reason_block_and_report_line(window, env, protocols, monkeypatch):
    from sinoptik.ui import second_look as UI
    db, u = env
    SL.add_rule(db.conn, category="Dojka", user=u["admin"])
    case = _save(db, protocols, BX, bx(), "113/26", user=u["pat"])
    w = window(db, u["pat"])
    w.open_case(case)
    monkeypatch.setattr(UI.PassDialog, "exec", lambda dlg: 0)
    w.finalize()
    assert db.get(case)["status"] == "draft"                         # „Cancel”: nothing signed
    SL.set_settings(db.conn, block=True, user=u["admin"])
    w.finalize()
    assert db.get(case)["status"] == "draft" and "propisano obavezno drugo čitanje" in w.told[-1]
    SL.set_settings(db.conn, block=False, print_line=True, user=u["admin"])
    c1 = SL.request(db.conn, case, "pat2", SL.CONSULT, "", u["pat"])
    SL.answer(db.conn, c1, SL.AGREE, "", u["pat2"])
    w.open_case(case)
    assert "Slučaj je pregledao i drugi patolog: dr Pera Drugi." in w.report_text()
    monkeypatch.setattr(UI.PassDialog, "exec", lambda dlg: (dlg.edit.setPlainText("Hitan nalaz, kolega odsutan."),
                                                            1)[1])
    w.finalize()
    c = db.get(case)
    assert c["status"] == "final" and "Slučaj je pregledao i drugi patolog: dr Pera Drugi." in c["report_text"]
    assert [p["reason"] for p in SL.passes(db.conn, "2000-01-01", "2100-01-01", u["admin"])] == \
        ["Hitan nalaz, kolega odsutan."]
    # later changes never touch the signed report
    SL.set_settings(db.conn, print_line=False, user=u["admin"])
    w.open_case(case)
    assert "Slučaj je pregledao i drugi patolog: dr Pera Drugi." in w.report_text()


def test_required_reading_answered_signs_without_a_question(window, env, protocols, monkeypatch):
    from sinoptik.ui import second_look as UI
    db, u = env
    SL.add_rule(db.conn, protocol_id=BX, item_id="histologic_type", option_id=LOBULAR, protocols=protocols,
                user=u["admin"])
    case = _save(db, protocols, BX, bx(histologic_type=LOBULAR), "114/26", user=u["pat"])
    rid = SL.request(db.conn, case, "pat2", SL.REQUIRED, "", u["pat"])
    SL.answer(db.conn, rid, SL.AGREE, "", u["pat2"])
    w = window(db, u["pat"])
    w.open_case(case)
    monkeypatch.setattr(UI.PassDialog, "exec", lambda dlg: pytest.fail("no question expected"))
    w.finalize()
    c = db.get(case)
    assert c["status"] == "final" and "drugi patolog" not in c["report_text"]     # the line is off by default
    assert SL.passes(db.conn, "2000-01-01", "2100-01-01", u["admin"]) == []


def test_admin_window_list_rules_settings_and_excel(window, env, protocols, monkeypatch, tmp_path):
    from sinoptik.ui import second_look as UI
    db, u = env
    case = _save(db, protocols, BX, bx(), "115/26", user=u["pat"])
    SL.request(db.conn, case, "pat2", SL.REQUIRED, "", u["pat"])
    w = window(db, u["admin"])
    assert w.a_sl_admin.isVisible()
    d = UI.AdminDialog(db, protocols, u["admin"], w)
    assert d.table.rowCount() == 1 and d.table.item(0, 1).text() == "115/26"
    d.kind.setCurrentIndex(d.kind.findData(SL.CONSULT))
    d.load()
    assert d.table.rowCount() == 0
    d.kind.setCurrentIndex(0)
    d.load()
    assert d.export(str(tmp_path / "a.xlsx")) and (tmp_path / "a.xlsx").exists()

    def rule_exec(dlg):
        dlg.by_protocol.setChecked(True)
        dlg.protocol.setCurrentIndex(dlg.protocol.findData(BX))
        dlg.item.setCurrentIndex(dlg.item.findData("histologic_type"))
        dlg.option.setCurrentIndex(dlg.option.findData(LOBULAR))
        return 1
    monkeypatch.setattr(UI.RuleDialog, "exec", rule_exec)
    assert d.add_rule()
    r = SL.rules(db.conn)
    assert [(x["protocol_id"], x["item_id"], x["option_id"]) for x in r] == [(BX, "histologic_type", LOBULAR)]
    assert d.rule_list.count() == 1
    d.rule_list.setCurrentRow(0)
    d.remove_rule()
    assert SL.rules(db.conn) == []
    d.block_box.setChecked(True)
    d.print_box.setChecked(True)
    assert d.save_settings()
    assert SL.mode(db) == SL.BLOCK and SL.prints(db)
    d.close()


def test_read_only_view_lists_slides_and_photos_view_only(window, env, protocols, monkeypatch, tmp_path):
    from types import SimpleNamespace
    from sinoptik.ui import second_look as UI
    from sinoptik.ui import slides as slides_ui
    db, u = env
    case = _save(db, protocols, BX, bx(), "116/26", user=u["pat"])
    rid = SL.request(db.conn, case, "pat2", SL.CONSULT, "", u["pat"])
    asked = []
    index = SimpleNamespace(for_case=lambda n: asked.append(n) or [
        SimpleNamespace(folder="2026/116-26_A1", code="A1", path=None)])
    opened = []
    monkeypatch.setattr(slides_ui, "open_in_viewer", lambda parent, path, viewer: opened.append((path, viewer)))
    photos = tmp_path / "foto"
    photos.mkdir()
    w = window(db, u["pat2"])
    d = UI.LookDialog(db, protocols, rid, u["pat2"], w, photo_root=str(photos), slide_index=index,
                      slide_root=str(tmp_path / "sken"), viewer="SlideViewer.exe")
    assert d.ok and asked == ["116/26"]
    titles = [d.tabs.tabText(i) for i in range(d.tabs.count())]
    assert titles == ["Izveštaj", "Fotografije", "Preparati (1)"]
    assert d.photos.folder_btn.isHidden() and d.photos.add_btn.isHidden()      # nothing to change there
    d.slides.itemActivated.emit(d.slides.item(0))
    assert len(opened) == 1 and opened[0][1] == "SlideViewer.exe" and "116-26_A1" in str(opened[0][0])
    d.close()
    d2 = UI.LookDialog(db, protocols, rid, u["pat2"], w)                        # no folders on this PC
    assert [d2.tabs.tabText(i) for i in range(d2.tabs.count())] == ["Izveštaj", "Preparati"]
    assert not d2.slides.item(0).flags() & __import__("PySide6.QtCore", fromlist=["Qt"]).Qt.ItemIsEnabled
    d2.close()
