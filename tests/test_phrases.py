"""Biblioteka fraza (research item P18): own and shared phrases in Makroskopski / Mikroskopski opis.

Coordinator's design, 4 Dec 2026: a phrase is „Moje” (private), „Grupa organa” or „Odeljenje”; pathologists and
residents save their own and propose them; only the Administrator approves, edits, retires (never deletes) and
orders the shared ones and imports/exports them as Excel; phrases appear on the tab „Fraze” of the existing
„Predlog…” dialog and go in at the cursor without overwriting anything."""
import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import live  # noqa: E402
from sinoptik import phrases as P  # noqa: E402
from sinoptik.auth import AuthError, ui_visible  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def _users(db):
    def mk(name, full, role, **kw):
        return db.users.create(name, full, role, "lozinka-1234", title="dr", must_change=False, **kw)
    return (mk("admin", "Ana Admin", "admin"), mk("pat", "Petar Patolog", "pathologist"),
            mk("pat2", "Vera Druga", "pathologist"), mk("rez", "Rade Rezident", "resident"),
            db.users.create("teh", "Tina Tehničar", "technician", "lozinka-1234", must_change=False, lab="histo"))


@pytest.fixture
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "f.db", protocols)
    return db, _users(db)


# ---------------------------------------------------------------- organ groups
def test_organ_groups_cover_biopsies_and_cytology(protocols):
    extra = json.loads(P.EXTRA_FILE.read_text(encoding="utf-8"))
    g = P.groups()
    for pid, key in extra["protocols"].items():
        assert pid in protocols, pid                       # no typo in the extra map
        assert key in g.labels and g.of(pid) == key
    assert g.of("nt_colon_bx") == "kolon" and g.of("breast_invasive_bx") == "dojka"
    assert g.of("cy_thyroid") == g.of("cy_serous") == "citologija" == g.key_for("Citologija")
    assert g.of("breast_invasive_res") == "dojka"            # from organ_groups.json, unchanged
    assert g.of("adrenal") is None and g.of("autopsy_adult") is None and g.of(None) is None   # „ostalo”, left out
    assert "ostalo" not in g.order and g.key_for("debelo crevo i rektum") == "kolon"


def test_live_trigger_columns_match():
    assert tuple(live._PHRASE_COLUMNS) == P.LIVE_COLUMNS and "uses" not in P.LIVE_COLUMNS
    assert live.PHRASES in live.AREAS


# ---------------------------------------------------------------- own phrases, proposals, approval
def test_own_phrases_are_private_and_only_doctors_save_them(env):
    db, (admin, pat, pat2, rez, teh) = env
    c = db.conn
    a = P.add_own(c, pat, "  Uredna   sluznica ", "Sluznica kolona uobičajene građe.", "micro", "nt_colon_bx")
    b = P.add_own(c, rez, "Tri fragmenta", "Primljena su tri fragmenta sivobelog tkiva.", "gross")
    assert P.get(c, a).name == "Uredna sluznica" and P.get(c, a).owner == "pat"
    with pytest.raises(AuthError):
        P.add_own(c, teh, "x", "y")
    with pytest.raises(ValueError):
        P.add_own(c, pat, "", "tekst")
    with pytest.raises(ValueError):
        P.add_own(c, pat, "naziv", "   ")
    # nobody else sees or changes them
    assert [p.id for p in P.available(c, pat, "micro", "nt_colon_bx")[P.OWN]] == [a]
    assert P.available(c, pat2, "micro", "nt_colon_bx")[P.OWN] == []
    assert P.available(c, teh, "gross", "nt_colon_bx")[P.OWN] == []           # technicians: shared only
    with pytest.raises(AuthError):
        P.update_own(c, pat2, a, "n", "t")
    with pytest.raises(AuthError):
        P.delete_own(c, rez, a)
    # field and protocol limit where it is offered
    assert P.available(c, pat, "gross", "nt_colon_bx")[P.OWN] == []
    assert P.available(c, pat, "micro", "nt_stomach_bx")[P.OWN] == []
    assert [p.id for p in P.available(c, rez, "gross", "adrenal")[P.OWN]] == [b]
    P.update_own(c, rez, b, "Tri fragmenta", "Tri fragmenta.", None)
    assert [p.id for p in P.available(c, rez, "micro", "adrenal")[P.OWN]] == [b]   # both fields now
    P.delete_own(c, rez, b)
    assert P.get(c, b) is None


def test_proposal_approval_in_place_and_rejection(env):
    db, (admin, pat, pat2, rez, teh) = env
    c = db.conn
    a = P.add_own(c, pat, "Uredna sluznica", "Sluznica kolona uobičajene građe.", "micro", "nt_colon_bx")
    b = P.add_own(c, rez, "Bez displazije", "Bez displazije.", "micro")
    with pytest.raises(ValueError):                          # no protocol, no case protocol: no organ group
        P.propose(c, rez, b, P.ORGAN)
    with pytest.raises(AuthError):
        P.propose(c, pat2, a, P.DEPT)                         # only the author
    P.propose(c, pat, a, P.ORGAN)                             # group of its protocol: kolon
    P.propose(c, rez, b, P.DEPT)
    assert [p.id for p in P.proposals(c)] == [a, b]
    assert P.get(c, a).organ_group == "kolon" and P.get(c, a).status == "predloženo za grupa organa"
    assert P.available(c, pat2, "micro", "nt_colon_bx")[P.ORGAN] == []        # still private
    with pytest.raises(AuthError):
        P.approve(c, pat, a)
    P.approve(c, admin, a)
    p = P.get(c, a)
    assert (p.scope, p.organ_group, p.owner, p.approved_by, p.proposed_scope) == (P.ORGAN, "kolon", "pat",
                                                                                  "admin", None)
    assert P.get(c, a).status == "odobrena"
    # offered to everyone in the kolon group, for its protocol and field only; to its author once (not in Moje)
    assert [x.id for x in P.available(c, pat2, "micro", "nt_colon_bx")[P.ORGAN]] == [a]
    assert [x.id for x in P.available(c, teh, "micro", "nt_colon_bx")[P.ORGAN]] == [a]
    assert P.available(c, pat, "micro", "nt_colon_bx")[P.OWN] == []
    assert P.available(c, pat2, "micro", "nt_stomach_bx")[P.ORGAN] == []
    with pytest.raises(AuthError):
        P.update_own(c, pat, a, "n", "t")                     # shared now: only the Administrator changes it
    P.reject(c, admin, b)
    p = P.get(c, b)
    assert p.scope == P.OWN and p.proposed_scope is None and p.status == "odbijeno"
    with pytest.raises(ValueError):
        P.approve(c, admin, b)
    P.propose(c, rez, b, P.DEPT)                              # proposing again clears „odbijeno”
    assert P.get(c, b).rejected_at is None
    P.approve(c, admin, b, text="Bez znakova displazije.", scope=P.DEPT)
    assert P.get(c, b).text == "Bez znakova displazije."
    assert [x.id for x in P.available(c, teh, "micro", "adrenal")[P.DEPT]] == [b]   # Odeljenje: everywhere


def test_administrator_edits_retires_orders_never_deletes(env):
    db, (admin, pat, pat2, rez, teh) = env
    c = db.conn
    x = P.add_shared(c, admin, P.DEPT, "Prva", "Prvi tekst.")
    y = P.add_shared(c, admin, P.DEPT, "Druga", "Drugi tekst.", field="gross")
    z = P.add_shared(c, admin, P.ORGAN, "Dojka", "Tkivo dojke.", protocol_id="breast_invasive_bx")
    assert P.get(c, z).organ_group == "dojka"
    with pytest.raises(AuthError):
        P.add_shared(c, pat, P.DEPT, "n", "t")
    with pytest.raises(ValueError):
        P.add_shared(c, admin, P.ORGAN, "n", "t")             # organ needs a group
    assert [p.id for p in P.shared(c)] == [x, y, z]
    assert P.move(c, admin, y, -1) and [p.id for p in P.shared(c)] == [y, x, z]
    assert not P.move(c, admin, y, -1)
    P.edit_shared(c, admin, x, scope=P.ORGAN, name="Prva", text="Prvi.", organ_group="kolon")
    assert P.get(c, x).organ_group == "kolon"
    P.retire(c, admin, y)
    assert P.get(c, y) is not None and P.get(c, y).retired
    assert P.available(c, pat, "gross", "nt_colon_bx")[P.DEPT] == []
    assert [p.id for p in P.shared(c, include_retired=False)] == [z, x]     # dojka before kolon
    with pytest.raises(AuthError):
        P.retire(c, pat, x)
    P.retire(c, admin, y, False)
    assert [p.id for p in P.available(c, pat, "gross", "nt_colon_bx")[P.DEPT]] == [y]


def test_search_ignores_case_and_diacritics(env):
    db, (admin, pat, *_rest) = env
    c = db.conn
    P.add_shared(c, admin, P.DEPT, "Žučna kesa", "Zid žučne kese zadebljan.")
    P.add_shared(c, admin, P.DEPT, "Đubre", "Nečistoća.")
    found = P.available(c, pat, "gross", "nt_gallbladder", "zucn")[P.DEPT]
    assert [p.name for p in found] == ["Žučna kesa"]
    assert [p.name for p in P.available(c, pat, "gross", None, "DJUB")[P.DEPT]] == ["Đubre"]
    assert P.available(c, pat, "gross", None, "zid kese")[P.DEPT][0].name == "Žučna kesa"   # every word


def test_patient_data_warnings_and_insert_at_cursor():
    assert P.patient_warnings("Sluznica uobičajene građe.") == []
    w = P.patient_warnings("Pacijent 1234567890123, broj 1234/26 od 12.3.2026.")
    assert any("13 cifara" in x for x in w) and any("protokola" in x for x in w) and "datum" in w
    assert P.patient_warnings("istorija 4455667") == ["dug broj (broj istorije bolesti?)"]
    assert P.insert_text("Prvo.Drugo.", 5, "Umetnuto.") == ("Prvo. Umetnuto. Drugo.", 15)
    assert P.insert_text("", 0, "Fraza.") == ("Fraza.", 6)
    assert P.insert_text("Tekst ", 6, "kraj") == ("Tekst kraj", 10)
    assert P.insert_text("abc", 99, "x")[0] == "abc x"


def test_uses_do_not_bump_the_live_counter_but_changes_do(env):
    db, (admin, pat, *_rest) = env
    c = db.conn
    n0 = live.counters(c)[live.PHRASES]
    a = P.add_own(c, pat, "n", "tekst")
    n1 = live.counters(c)[live.PHRASES]
    assert n1 > n0
    P.note_use(c, a)
    P.note_use(c, a)
    assert live.counters(c)[live.PHRASES] == n1 and P.get(c, a).uses == 2
    P.propose(c, pat, a, P.DEPT)
    P.approve(c, admin, a)
    assert live.counters(c)[live.PHRASES] > n1


def test_excel_export_and_import(env, tmp_path):
    from openpyxl import load_workbook
    db, (admin, pat, *_rest) = env
    c = db.conn
    x = P.add_shared(c, admin, P.DEPT, "Prva", "Prvi tekst.", field="micro")
    P.add_shared(c, admin, P.ORGAN, "Kolon", "Sluznica kolona.", organ_group="kolon")
    P.add_own(c, pat, "Privatna", "Ne izvozi se.")
    path = tmp_path / "fraze.xlsx"
    with pytest.raises(AuthError):
        P.export_xlsx(c, path, pat)
    assert P.export_xlsx(c, path, admin) == 2
    wb = load_workbook(path)
    ws = wb.active
    assert [cell.value for cell in ws[1]] == list(P.HEADER)
    assert ws["B2"].value == "Odeljenje" and ws["E2"].value == "Mikroskopski opis" and ws["C3"].value == \
        "debelo crevo i rektum"
    ws["G2"] = "Prvi tekst, ispravljen."
    ws["I3"] = "da"
    ws.append([None, "Grupa organa", "dojka", "breast_invasive_bx", "", "Nova", "Tkivo dojke.", None, None])
    ws.append([None, "Svi", "", "", "", "Loša", "x", None, None])
    ws.append([None, "Odeljenje", "", "nepostojeci", "", "Loša", "x", None, None])
    ws.append([None, "Grupa organa", "Mars", "", "", "Loša", "x", None, None])
    wb.save(path)
    r = P.import_xlsx(c, path, admin, protocol_ids=set(db.protocols))
    assert (r["added"], r["updated"]) == (1, 2) and [n for n, _ in r["errors"]] == [5, 6, 7]
    assert P.get(c, x).text == "Prvi tekst, ispravljen."
    rows = {p.name: p for p in P.shared(c)}
    assert rows["Kolon"].retired and rows["Nova"].organ_group == "dojka" and rows["Nova"].field is None
    bad = tmp_path / "bad.xlsx"
    from openpyxl import Workbook
    wb2 = Workbook()
    wb2.active.append(["Naziv", "Tekst"])
    wb2.save(bad)
    with pytest.raises(ValueError):
        P.import_xlsx(c, bad, admin)


def test_ui_options_and_workplaces():
    from sinoptik import workplace as W
    assert "phrases" in W.ROLE_OPTIONS[W.PATHOLOGIST] and "phrases" in W.ROLE_OPTIONS[W.GROSSING]
    assert "phrases_admin" not in set().union(*W.ROLE_OPTIONS.values())


# ---------------------------------------------------------------- the windows
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_fraze_tab_inserts_at_the_cursor(qapp, protocols, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtWidgets import QDialog, QMenu, QMessageBox
    from sinoptik.ui import phrases as pui
    from sinoptik.ui import wording as wui
    from sinoptik.ui.main_window import MainWindow, _ActivityFilter
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    db = CaseDB(tmp_path / "w.db", protocols)
    admin, pat, pat2, rez, teh = _users(db)
    c = db.conn
    mine = P.add_own(c, pat, "Moja", "Moja fraza.", "gross")
    dept = P.add_shared(c, admin, P.DEPT, "Zajednička", "Zajednička fraza.")
    P.add_shared(c, admin, P.ORGAN, "Kolon", "Fraza kolona.", organ_group="kolon")
    P.add_shared(c, admin, P.ORGAN, "Dojka", "Fraza dojke.", organ_group="dojka")
    p = protocols["nt_colon_bx"]
    w = MainWindow(protocols, db, pat)
    w.settings = QSettings(str(tmp_path / "t.ini"), QSettings.IniFormat)
    try:
        w.f_protocol.setCurrentIndex(w.f_protocol.findData(p.id, Qt.UserRole))
        w._protocol_changed(0)
        dlg = wui.SuggestDialog(db, p, w.answers, "gross", pat, None, "")
        tab = dlg.phrases
        assert tab is not None and dlg.tabs.currentWidget() is tab        # nothing signed yet, phrases exist
        tops = [tab.tree.topLevelItem(i).text(0) for i in range(tab.tree.topLevelItemCount())]
        assert tops == ["Moje (1)", "Grupa organa: debelo crevo i rektum (1)", "Odeljenje (1)"]
        assert dlg.b_replace.isHidden() and dlg.b_append.isHidden()
        tab.f_search.setText("zajedn")
        assert tab.count() == 1
        dlg.tabs.setCurrentIndex(0)
        assert not dlg.b_replace.isHidden()
        # through the window: the shared phrase goes in at the cursor, the text around it stays
        edit = w.form.widgets["gross_description"].edit
        edit.setPlainText("Početak. Kraj.")
        cur = edit.textCursor()
        cur.setPosition(9)
        edit.setTextCursor(cur)
        monkeypatch.setattr(wui.SuggestDialog, "exec",
                            lambda self: (self._insert_phrase(dept, "Zajednička fraza."), QDialog.Accepted)[1])
        wui.open_for(w, "gross_description")
        assert w.answers["gross_description"] == "Početak. Zajednička fraza. Kraj."
        assert edit.textCursor().position() == len("Početak. Zajednička fraza.")
        assert P.get(c, dept).uses == 1 and P.get(c, mine).uses == 0
        # right click: „Sačuvaj kao frazu…” for the pathologist, with the selected text
        item = w.form.widgets["gross_description"]
        menu = QMenu()
        act = pui.save_action(item, menu)
        assert act is not None and act.text() == "Sačuvaj kao frazu…"
        cur = edit.textCursor()
        cur.setPosition(0)
        cur.setPosition(8, cur.MoveMode.KeepAnchor)
        edit.setTextCursor(cur)
        seen = {}

        def fake_exec(self):
            seen["text"] = self.f_text.toPlainText()
            self.f_share.setCurrentIndex(self.f_share.findData(P.ORGAN))
            self._save()
            return QDialog.Accepted
        monkeypatch.setattr(pui.SaveDialog, "exec", fake_exec)
        act.trigger()
        assert seen["text"] == "Početak."
        new = [x for x in P.own(c, pat) if x.text == "Početak."][0]
        assert new.proposed_scope == P.ORGAN and new.organ_group == "kolon" and new.field == "gross"
    finally:
        w.dirty = False
        w.close()
        for f in w.findChildren(_ActivityFilter):
            qapp.removeEventFilter(f)
    # a technician: shared phrases only, no saving
    dlg = wui.SuggestDialog(db, p, {}, "gross", teh, None, "")
    tops = [dlg.phrases.tree.topLevelItem(i).text(0) for i in range(dlg.phrases.tree.topLevelItemCount())]
    assert tops[0].startswith("Grupa organa") and dlg.phrases.b_new.isHidden()
    assert ui_visible(teh, "phrases") and not P.may_save(teh)
    # a protocol in „ostalo”: no organ group heading
    dlg = wui.SuggestDialog(db, protocols["adrenal"], {}, "gross", pat, None, "")
    tops = [dlg.phrases.tree.topLevelItem(i).text(0) for i in range(dlg.phrases.tree.topLevelItemCount())]
    assert [t.split(" (")[0] for t in tops] == ["Moje", "Odeljenje"]


def test_save_dialog_warns_and_edits_own(qapp, env):
    from sinoptik.ui import phrases as pui
    db, (admin, pat, *_rest) = env
    proto = db.protocols["nt_colon_bx"]
    dlg = pui.SaveDialog(db, pat, proto, "micro", "Broj 123/26 od 1.2.2026.")
    assert not dlg.warn.isHidden() and "datum" in dlg.warn.text()
    dlg.f_text.setPlainText("Sluznica uobičajene građe.")
    assert dlg.warn.isHidden()
    dlg.f_proto.setChecked(True)
    dlg._save()
    p = P.get(db.conn, dlg.saved_id)
    assert (p.field, p.protocol_id, p.proposed_scope) == ("micro", "nt_colon_bx", None)
    P.propose(db.conn, pat, p.id, P.DEPT)
    dlg = pui.SaveDialog(db, pat, proto, "micro", phrase=P.get(db.conn, p.id))
    assert dlg.f_share.currentData() == P.DEPT
    dlg.f_share.setCurrentIndex(0)                         # „Samo za mene”: the proposal is withdrawn
    dlg._save()
    assert P.get(db.conn, p.id).proposed_scope is None


def test_library_window(qapp, env, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui import phrases as pui
    db, (admin, pat, *_rest) = env
    c = db.conn
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    a = P.add_own(c, pat, "Predlog A", "Tekst A.", "micro", "nt_colon_bx")
    b = P.add_own(c, pat, "Predlog B", "Tekst B.")
    P.propose(c, pat, a, P.ORGAN)
    P.propose(c, pat, b, P.DEPT)
    win = pui.LibraryWindow(db, admin)
    try:
        assert win.tabs.tabText(0) == "Predlozi (2)" and win.t_prop.rowCount() == 2
        assert win.t_prop.item(0, 0).text() == "dr Petar Patolog"
        assert not win.b_approve.isEnabled()
        win.t_prop.selectRow(0)
        win._approve()
        assert P.get(c, a).scope == P.ORGAN and win.t_prop.rowCount() == 1 and win.t_shared.rowCount() == 1
        win.t_prop.selectRow(0)
        win._reject()
        assert P.get(c, b).status == "odbijeno" and win.tabs.tabText(0) == "Predlozi (0)"
        win.t_shared.selectRow(0)
        assert win.b_retire.text() == "Povuci"
        win._retire()
        assert win.t_shared.rowCount() == 0
        win.f_retired.setChecked(True)
        win.t_shared.selectRow(0)
        assert win.b_retire.text() == "Vrati"
        # live: a proposal from another PC appears at the next tick
        d = P.add_own(c, pat, "Predlog D", "Tekst D.")
        P.propose(c, pat, d, P.DEPT)
        win._tick()
        assert win.t_prop.rowCount() == 1
        # Excel through the window
        out = tmp_path / "izvoz.xlsx"
        monkeypatch.setattr(pui.QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
        win._export()
        assert out.exists()
        monkeypatch.setattr(pui.QFileDialog, "getOpenFileName", lambda *a, **k: (str(out), ""))
        win._import()
        assert len(P.shared(c)) == 1                       # same IDs: updated, not doubled
    finally:
        win.timer.stop()
        win.close()


def test_library_is_the_administrators(qapp, env, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui import phrases as pui
    db, (admin, pat, *_rest) = env
    told = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: told.append(a[2]))

    class Win:
        pass
    w = Win()
    w.db, w.user = db, pat
    pui.show_library(w)
    assert told == [P.ADMIN_ONLY]
    assert not ui_visible(pat, "phrases_admin") and ui_visible(admin, "phrases_admin")
