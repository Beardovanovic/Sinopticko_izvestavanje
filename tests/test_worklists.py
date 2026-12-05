"""„Radne liste” (saved filters over the case list, built-in lists with counts) and „Na čekanju” (hold with a reason,
released by hand or automatically by signing) – worklists.py and ui/worklists.py."""
import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import live  # noqa: E402
from sinoptik import worklists as W  # noqa: E402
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
            "pat2": mk("pat2", "Mira Patolog", "pathologist"), "rez": mk("rez", "Rade Rezident", "resident"),
            "teh": db.users.create("teh", "Tina Tehničar", "technician", "lozinka-1234", must_change=False,
                                   lab="histo")}


@pytest.fixture()
def env(protocols, tmp_path):
    db = CaseDB(tmp_path / "c.db", protocols)
    return db, _users(db)


def _case(db, protocols, number="900/26", status="draft", user=None, assigned=None):
    meta = {"case_number": number, "patient_id": "P-12", "pathologist": ""}
    if assigned is not None:
        meta["assigned_to"] = assigned
    return db.save(None, meta, protocols[PROTO], {}, "Tekst izveštaja.", status, user=user)


def _sign(db, protocols, cid, user):
    c = db.get(cid)
    meta = {"case_number": c["case_number"], "patient_id": c["patient_id"], "pathologist": ""}
    return db.save(cid, meta, protocols[PROTO], {}, "Tekst.", "final", user=user)


def _order(db, cid, kind="plain", status="ordered", hitno=0, lab="histo"):
    number = db.get(cid)["case_number"]
    db.conn.execute("INSERT INTO lab_orders (case_id, case_number, service, kind, lab, status, hitno)"
                    " VALUES (?,?,?,?,?,?,?)", (cid, number, "Analiza", kind, lab, status, hitno))
    db.conn.commit()


def _age(db, cid, days):
    at = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    db.conn.execute("UPDATE cases SET created_at=? WHERE id=?", (at, cid))
    db.conn.commit()


def _numbers(rows):
    return sorted(r["case_number"] for r in rows)


# ---------------------------------------------------------------- tables, triggers
def test_tables_and_triggers_without_a_new_schema_number(env):
    db, _ = env
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 22
    tables = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"case_holds", "user_worklists"} <= tables
    triggers = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert {"case_holds_release_on_sign", "case_holds_case_deleted", "live_case_holds_insert",
            "live_case_holds_update", "live_case_holds_delete"} <= triggers


def test_reopening_the_database_keeps_everything(env, protocols, tmp_path):
    db, u = env
    cid = _case(db, protocols, user=u["pat"])
    W.hold(db, cid, "čeka IHC", "", u["pat"])
    W.save_list(db.conn, u["pat"], "Moje dojke", {"base": "held", "text": "dojka"})
    db.conn.close()
    db2 = CaseDB(tmp_path / "c.db", protocols)
    assert W.open_hold(db2.conn, cid)["reason"] == "čeka IHC"
    assert [s["name"] for s in W.saved(db2.conn, u["pat"])] == ["Moje dojke"]


# ---------------------------------------------------------------- hold
def test_hold_and_release_keep_the_history(env, protocols):
    db, u = env
    cid = _case(db, protocols, user=u["pat"])
    hid = W.hold(db, cid, "čeka kliničke podatke", "Zvati odeljenje", u["pat"])
    h = W.open_hold(db.conn, cid)
    assert h["id"] == hid and h["held_by"] == "pat" and h["held_name"] == "dr Petar Patolog"
    assert W.hold_text(h) == "čeka kliničke podatke – Zvati odeljenje"
    with pytest.raises(W.WorklistError, match="je već na čekanju"):
        W.hold(db, cid, "čeka IHC", "", u["pat"])
    assert W.release(db, cid, u["pat"], "Stigli podaci") is True
    assert W.open_hold(db.conn, cid) is None
    assert W.release(db, cid, u["pat"]) is False                   # nothing open any more
    W.hold(db, cid, "čeka IHC", "", u["pat"])
    hist = W.history(db.conn, cid)
    assert [h["reason"] for h in hist] == ["čeka IHC", "čeka kliničke podatke"]
    assert hist[1]["released_by"] == "pat" and hist[1]["release_note"] == "Stigli podaci"
    assert hist[1]["released_display"] == "dr Petar Patolog"


def test_hold_rules(env, protocols):
    db, u = env
    cid = _case(db, protocols, user=u["pat"])
    with pytest.raises(W.WorklistError, match="drugo"):
        W.hold(db, cid, "drugo", "  ", u["pat"])
    with pytest.raises(W.WorklistError, match="razlog"):
        W.hold(db, cid, " ", "", u["pat"])
    with pytest.raises(W.WorklistError, match="najviše"):
        W.hold(db, cid, "čeka IHC", "x" * (W.MAX_NOTE + 1), u["pat"])
    with pytest.raises(W.WorklistError, match="sačuvajte"):
        W.hold(db, None, "čeka IHC", "", u["pat"])
    with pytest.raises(W.WorklistError, match="patolog, lekar"):
        W.hold(db, cid, "čeka IHC", "", u["teh"])                   # the technician does not hold cases
    with pytest.raises(W.WorklistError, match="drugom korisniku"):
        W.hold(db, cid, "čeka IHC", "", u["pat2"])                   # not her case
    W.hold(db, cid, "drugo", "Čeka se mišljenje hirurga", u["admin"])
    assert W.open_hold(db.conn, cid)["note"] == "Čeka se mišljenje hirurga"
    signed = _case(db, protocols, "901/26", status="final", user=u["pat"])
    with pytest.raises(W.WorklistError, match="Potpisan"):
        W.hold(db, signed, "čeka IHC", "", u["pat"])


def test_resident_holds_a_case_he_prepared(env, protocols):
    db, u = env
    cid = _case(db, protocols, user=u["rez"], assigned="pat")
    W.hold(db, cid, "čeka konsultaciju", "", u["rez"])
    assert W.open_hold(db.conn, cid)["held_by"] == "rez"


def test_signing_releases_the_hold_automatically(env, protocols):
    db, u = env
    cid = _case(db, protocols, user=u["pat"])
    W.hold(db, cid, "čeka IHC", "", u["pat"])
    before = live.counters(db.conn)[live.CASES]
    _sign(db, protocols, cid, u["pat"])
    assert W.open_hold(db.conn, cid) is None
    h = W.history(db.conn, cid)[0]
    assert h["release_note"] == W.RELEASE_ON_SIGN == "automatski pri potpisivanju"
    assert h["released_by"] == "pat" and h["released_display"] == "dr Petar Patolog" and h["released_at"]
    assert live.counters(db.conn)[live.CASES] > before


def test_reopened_and_signed_again_without_a_hold(env, protocols):
    db, u = env
    cid = _case(db, protocols, user=u["pat"])
    _sign(db, protocols, cid, u["pat"])                              # no hold at all: signing works
    db.reopen(cid, u["admin"], "Ispravka")
    assert db.get(cid)["status"] != "final"
    _sign(db, protocols, cid, u["pat"])                              # again, still no hold: no error
    assert W.history(db.conn, cid) == []
    db.reopen(cid, u["admin"], "Ispravka 2")
    W.hold(db, cid, "čeka dodatni materijal", "", u["pat"])
    _sign(db, protocols, cid, u["pat"])
    assert W.open_hold(db.conn, cid) is None and W.history(db.conn, cid)[0]["release_note"] == W.RELEASE_ON_SIGN


def test_a_draft_save_keeps_the_hold(env, protocols):
    db, u = env
    cid = _case(db, protocols, user=u["pat"])
    W.hold(db, cid, "čeka IHC", "", u["pat"])
    c = db.get(cid)
    db.save(cid, {"case_number": c["case_number"], "patient_id": "P-13", "pathologist": ""}, protocols[PROTO], {},
            "Tekst 2.", "draft", user=u["pat"])
    assert W.open_hold(db.conn, cid) is not None


def test_deleting_a_case_deletes_its_holds(env, protocols):
    db, u = env
    cid = _case(db, protocols, user=u["pat"])
    W.hold(db, cid, "čeka IHC", "", u["pat"])
    db.delete(cid, u["pat"])
    assert db.conn.execute("SELECT COUNT(*) FROM case_holds").fetchone()[0] == 0


def test_hold_bumps_the_live_counter_of_cases(env, protocols):
    db, u = env
    cid = _case(db, protocols, user=u["pat"])
    n = live.counters(db.conn)[live.CASES]
    W.hold(db, cid, "čeka IHC", "", u["pat"])
    n2 = live.counters(db.conn)[live.CASES]
    W.release(db, cid, u["pat"])
    assert n2 > n and live.counters(db.conn)[live.CASES] > n2


def test_reasons_pick_list(env):
    db, u = env
    assert W.reasons(db) == list(W.DEFAULT_REASONS) and W.reasons(db)[-1] == "drugo"
    with pytest.raises(W.WorklistError, match="administrator"):
        W.set_reasons(db, ["čeka IHC"], u["pat"])
    got = W.set_reasons(db, "čeka IHC\n\n drugo \nčeka   FISH\nčeka ihc\n", u["admin"])
    assert got == ["čeka IHC", "čeka FISH", "drugo"]                 # duplicates out, „drugo” last
    assert W.set_reasons(db, "", u["admin"]) == list(W.DEFAULT_REASONS)   # empty = the defaults


# ---------------------------------------------------------------- built-in lists
def test_visible_lists_by_level(env):
    _, u = env
    keys = list(W.BUILTINS)
    assert W.visible(u["pat"]) == keys and W.visible(u["rez"]) == keys and W.visible(u["admin"]) == keys
    assert W.visible(u["teh"]) == []
    assert "mine" not in W.visible(None)


def test_lists_and_counts(env, protocols):
    db, u = env
    ihc = _case(db, protocols, "1/26", user=u["pat"])
    _order(db, ihc, kind="antibodies", status="working", lab="imuno")
    ihc_done = _case(db, protocols, "2/26", user=u["pat"])
    _order(db, ihc_done, kind="antibodies", status="done", lab="imuno")
    urgent = _case(db, protocols, "3/26", user=u["pat"])
    _order(db, urgent, kind="levels", status="ordered", hitno=1)
    urgent_done = _case(db, protocols, "4/26", user=u["pat"])
    _order(db, urgent_done, kind="levels", status="done", hitno=1)
    sent = _case(db, protocols, "5/26", user=u["pat"])
    _order(db, sent, kind="sendout", status="working")
    old = _case(db, protocols, "6/26", user=u["pat"])
    _age(db, old, 10)
    old_signed = _case(db, protocols, "7/26", status="final", user=u["pat"])
    _age(db, old_signed, 10)
    held = _case(db, protocols, "8/26", user=u["pat"])
    W.hold(db, held, "čeka IHC", "", u["pat"])
    signed_ihc = _case(db, protocols, "9/26", status="final", user=u["pat"])
    _order(db, signed_ihc, kind="antibodies", status="ordered", lab="imuno")      # e.g. for an addendum
    other = _case(db, protocols, "10/26", user=u["pat2"])                       # not Petar's case
    _order(db, other, kind="antibodies", status="ordered", lab="imuno")
    W.hold(db, other, "čeka IHC", "", u["pat2"])

    c = W.counts(db, u["pat"])
    assert c == {"ihc": 2, "old_drafts": 1, "hitno": 1, "sendout": 1, "held": 1, "mine": 7}
    assert _numbers(W.rows(db, u["pat"], {"base": "ihc"})) == ["1/26", "9/26"]
    assert _numbers(W.rows(db, u["pat"], {"base": "hitno"})) == ["3/26"]
    assert _numbers(W.rows(db, u["pat"], {"base": "sendout"})) == ["5/26"]
    assert _numbers(W.rows(db, u["pat"], {"base": "old_drafts"})) == ["6/26"]
    assert _numbers(W.rows(db, u["pat"], {"base": "held"})) == ["8/26"]
    assert len(W.rows(db, u["pat"], {"base": ""})) == 9                          # the whole own list as before
    ca = W.counts(db, u["admin"])                                                # the administrator: every case
    assert ca["ihc"] == 3 and ca["held"] == 2 and ca["mine"] == 0
    assert W.counts(db, u["teh"]) == {}
    # the search text narrows a list, with the search's own rules
    assert _numbers(W.rows(db, u["pat"], {"base": "ihc", "text": "9/26"})) == ["9/26"]
    assert W.rows(db, u["pat"], {"base": "ihc", "text": "3/26"}) == []
    assert W.count_of(db, u["pat"], {"base": "ihc", "text": "1/26"}) == 1
    assert W.count_of(db, u["pat"], {"base": "ihc", "text": ""}, c) == 2
    assert W.rows(db, u["pat"], {"base": "nonsense"}) == db.quick_search("", user=u["pat"])


def test_draft_days_per_user(env, protocols):
    db, u = env
    cid = _case(db, protocols, user=u["pat"])
    _age(db, cid, 4)
    assert W.draft_days(db, u["pat"]) == 7 and W.counts(db, u["pat"])["old_drafts"] == 0
    assert W.set_draft_days(db, u["pat"], 3) == 3
    assert W.counts(db, u["pat"])["old_drafts"] == 1 and W.label("old_drafts", db, u["pat"]) == "Nacrti stariji od 3 dana"
    assert W.draft_days(db, u["admin"]) == 7                                      # each user his own N
    assert W.set_draft_days(db, u["pat"], 0) == 1 and W.set_draft_days(db, u["pat"], 9999) == 365
    assert W.set_draft_days(db, u["pat"], "x") == 7


def test_my_cases(env, protocols):
    db, u = env
    mine = _case(db, protocols, "20/26", user=u["pat"])
    by_resident = _case(db, protocols, "21/26", user=u["rez"], assigned="pat")
    _case(db, protocols, "22/26", status="final", user=u["pat"])
    _case(db, protocols, "23/26", user=u["pat2"])
    assert _numbers(W.rows(db, u["pat"], {"base": "mine"})) == ["20/26", "21/26"]
    assert _numbers(W.rows(db, u["rez"], {"base": "mine"})) == ["21/26"]
    assert mine and by_resident


# ---------------------------------------------------------------- saved lists
def test_saved_lists_are_private_and_named(env):
    db, u = env
    a = W.save_list(db.conn, u["pat"], "  Dojke   na čekanju ", {"base": "held", "text": "dojka"})
    assert W.saved(db.conn, u["pat"]) == [{"id": a, "name": "Dojke na čekanju",
                                           "criteria": {"base": "held", "text": "dojka"}}]
    assert W.saved(db.conn, u["pat2"]) == []
    with pytest.raises(W.WorklistError, match="Već imate"):
        W.save_list(db.conn, u["pat"], "dojke NA čekanju", {})
    with pytest.raises(W.WorklistError, match="Ugrađena"):
        W.save_list(db.conn, u["pat"], "Hitno", {})
    with pytest.raises(W.WorklistError, match="naziv"):
        W.save_list(db.conn, u["pat"], "  ", {})
    with pytest.raises(W.WorklistError, match="prijavljeni"):
        W.save_list(db.conn, None, "X", {})
    with pytest.raises(W.WorklistError, match="patolog, lekar"):
        W.save_list(db.conn, u["teh"], "X", {})
    b = W.save_list(db.conn, u["pat"], "Sve moje", {"base": "nepostoji", "text": ""})
    assert W.saved(db.conn, u["pat"])[1]["criteria"] == {"base": "", "text": ""}
    with pytest.raises(W.WorklistError, match="nije vaša"):
        W.rename_list(db.conn, u["pat2"], a, "Tuđa")
    with pytest.raises(W.WorklistError, match="Već imate"):
        W.rename_list(db.conn, u["pat"], b, "Dojke na čekanju")
    W.rename_list(db.conn, u["pat"], b, "Sve")
    with pytest.raises(W.WorklistError, match="nije vaša"):
        W.delete_list(db.conn, u["pat2"], b)
    W.delete_list(db.conn, u["pat"], a)
    assert [s["name"] for s in W.saved(db.conn, u["pat"])] == ["Sve"]


def test_saved_list_limit(env):
    db, u = env
    for i in range(W.MAX_LISTS):
        W.save_list(db.conn, u["pat"], f"Lista {i}", {})
    with pytest.raises(W.WorklistError, match="najviše"):
        W.save_list(db.conn, u["pat"], "Još jedna", {})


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
    from sinoptik.ui import worklists as UI
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]) or QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: warned.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(MW, "confirm_password", lambda *a, **k: True)
    fills = []

    def exec_(d):
        fill = fills.pop(0) if fills else {}
        if fill.get("reason"):
            d.reason.setCurrentText(fill["reason"])
        d.note.setPlainText(fill.get("note", ""))
        exec_.last = d
        d.accept()
        return 1 if d.result() else 0
    monkeypatch.setattr(UI.HoldDialog, "exec", exec_)
    made = []

    def make(db, user):
        w = MW.MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"w{len(made)}.ini"), QSettings.IniFormat)
        w.warned, w.fills = warned, fills
        made.append(w)
        return w
    yield make
    for w in made:
        w.dirty = False
        w.close()
        for f in w.findChildren(MW._ActivityFilter):
            QApplication.instance().removeEventFilter(f)


def _items(w):
    return [w.wl_combo.itemText(i) for i in range(w.wl_combo.count())]


def _pick(w, data):
    for i in range(w.wl_combo.count()):
        if tuple(w.wl_combo.itemData(i)) == tuple(data):
            w.wl_combo.setCurrentIndex(i)
            return
    raise AssertionError(f"no item {data}")


def _listed(w):
    return [w.case_list.item(i).text() for i in range(w.case_list.count())]


def test_window_strip_lists_and_hold(window, env, protocols):
    db, u = env
    a = _case(db, protocols, "30/26", user=u["pat"])
    b = _case(db, protocols, "31/26", user=u["pat"])
    _order(db, b, kind="antibodies", lab="imuno")
    w = window(db, u["pat"])
    assert not w.wl_box.isHidden()
    assert _items(w) == ["Svi slučajevi", "Čeka imunohistohemiju (1)", "Nacrti stariji od 7 dana (0)", "Hitno (0)",
                         "Čeka spoljašnju konsultaciju (0)", "Na čekanju (0)", "Moji slučajevi (2)"]
    assert len(_listed(w)) == 2
    _pick(w, ("builtin", "ihc"))
    assert len(_listed(w)) == 1 and "31/26" in _listed(w)[0]
    assert w.settings.value("worklist/pat") == "builtin:ihc"
    # the hold of the open case
    w.open_case(a)
    assert w.a_hold.isVisible() and w.a_hold.isEnabled() and w.hold_badge.isHidden()
    w.fills.append({"reason": "čeka kliničke podatke", "note": "Zvati hirurgiju"})
    w.a_hold.trigger()
    assert W.open_hold(db.conn, a)["note"] == "Zvati hirurgiju"
    assert not w.hold_badge.isHidden() and w.hold_badge.text() == "NA ČEKANJU: čeka kliničke podatke"
    assert w.hold_badge.objectName() == "holdBadge" and w.a_hold.text() == "Skini sa čekanja…"
    _pick(w, ("builtin", "held"))
    assert len(_listed(w)) == 1 and "30/26" in _listed(w)[0] and "⏸ na čekanju: čeka kliničke podatke" in _listed(w)[0]
    assert "Na čekanju (1)" in _items(w)
    # „drugo” without a note: refused, nothing written
    w.fills.append({})
    w.a_hold.trigger()                                                 # releases (the case is held)
    assert W.open_hold(db.conn, a) is None and w.hold_badge.isHidden() and _listed(w) == []
    w.fills.append({"reason": "drugo", "note": ""})
    w.a_hold.trigger()
    assert W.open_hold(db.conn, a) is None and any("drugo" in t for t in w.warned)
    # signing releases the hold, the badge goes
    W.hold(db, a, "čeka IHC", "", u["pat"])
    w.open_case(a)
    assert not w.hold_badge.isHidden()
    _sign(db, protocols, a, u["pat"])
    w.open_case(a)
    assert w.hold_badge.isHidden() and not w.a_hold.isEnabled()


def test_window_saved_lists(window, env, protocols):
    db, u = env
    _case(db, protocols, "40/26", user=u["pat"])
    b = _case(db, protocols, "41/26", user=u["pat"])
    W.hold(db, b, "čeka IHC", "", u["pat"])
    w = window(db, u["pat"])
    _pick(w, ("builtin", "held"))
    w.search.setText("41/26")
    assert not w.wl_a_rename.isEnabled()
    lid = UI_save(w, "Moj spisak")
    assert w.wl_combo.currentData() == ["saved", lid] and "★ Moj spisak (1)" in _items(w)
    assert w.wl_a_rename.isEnabled() and w.wl_a_delete.isEnabled()
    _pick(w, ("builtin", ""))
    w.search.setText("")
    assert len(_listed(w)) == 2
    _pick(w, ("saved", lid))                                           # brings its search text along
    assert w.search.text() == "41/26" and len(_listed(w)) == 1
    from sinoptik.ui import worklists as UI
    assert UI.save_current(w, "Moj spisak") is None and any("Već imate" in t for t in w.warned)
    assert UI.rename_current(w, "Drugi naziv") and "★ Drugi naziv (1)" in _items(w)
    assert UI.delete_current(w) and W.saved(db.conn, u["pat"]) == [] and w.wl_combo.currentIndex() == 0
    assert UI.ask_days(w, 30) == 30 and "Nacrti stariji od 30 dana (0)" in _items(w)


def UI_save(w, name):
    from sinoptik.ui import worklists as UI
    return UI.save_current(w, name)


def test_window_remembers_the_list_per_user(window, env, protocols):
    db, u = env
    _case(db, protocols, "50/26", user=u["pat"])
    w = window(db, u["pat"])
    w.settings.setValue("worklist/pat", "builtin:hitno")
    w._wl_user = "neko drugi"                                           # as after a change of the user
    w.refresh_case_list()
    assert w.wl_combo.currentData() == ["builtin", "hitno"] and _listed(w) == []


def test_technician_grossing_window_has_no_worklists(window, env, protocols):
    db, u = env
    w = window(db, u["teh"])
    assert w.wl_box.isHidden() and not w.a_hold.isVisible()


def test_admin_reasons_dialog(window, env, monkeypatch):
    db, u = env
    from sinoptik.ui import worklists as UI
    d = UI.ReasonsDialog(db, u["admin"])
    d.text.setPlainText("čeka IHC\nčeka FISH")
    d.accept()
    assert W.reasons(db) == ["čeka IHC", "čeka FISH", "drugo"]
    w = window(db, u["pat"])
    from sinoptik.ui import worklists as UI2
    h = UI2.HoldDialog(db, _case(db, w.protocols, "60/26", user=u["pat"]), u["pat"])
    assert [h.reason.itemText(i) for i in range(h.reason.count())] == ["čeka IHC", "čeka FISH", "drugo"]


def test_lab_change_refreshes_counts(window, env, protocols):
    db, u = env
    cid = _case(db, protocols, "70/26", user=u["pat"])
    w = window(db, u["pat"])
    assert "Čeka imunohistohemiju (0)" in _items(w)
    _order(db, cid, kind="antibodies", lab="imuno")
    from sinoptik.ui import live as live_ui
    w.show()
    live_ui.on_changed(w, {live.LAB})
    assert "Čeka imunohistohemiju (1)" in _items(w)


def test_hold_from_another_pc_shows_on_the_open_case(window, env, protocols):
    db, u = env
    cid = _case(db, protocols, "80/26", user=u["pat"])
    w = window(db, u["pat"])
    w.open_case(cid)
    assert w.hold_badge.isHidden()
    W.hold(db, cid, "čeka konsultaciju", "", u["admin"])             # e.g. the Administrator on his PC
    from sinoptik.ui import live as live_ui
    w.show()
    live_ui.on_changed(w, {live.CASES})
    assert not w.hold_badge.isHidden() and "čeka konsultaciju" in w.hold_badge.text()


def _scanner_order(db, folder, readings, hitno=1, state="open", number=None):
    import json
    from sinoptik import scanner_orders as SO
    SO.ensure(db.conn)
    db.conn.execute("INSERT INTO scanner_orders (folder, created_at, reason, readings, state, hitno, case_number)"
                    " VALUES (?,?,?,?,?,?,?)", (folder, "2026-12-04T10:00:00Z", SO.DISAGREE, json.dumps(readings),
                                                state, hitno, number))
    db.conn.commit()


def test_hitno_counts_urgent_scanner_orders_by_the_label_reading(env, protocols):
    """Bojan, 4 Dec 2026: slides carry the protocol number of their cassettes, so an urgent scanner order belongs to
    the case whose number its label reads as."""
    db, u = env
    one = _case(db, protocols, "1234/26", user=u["pat"])
    rng = _case(db, protocols, "110-114/26", user=u["pat"])
    a = _case(db, protocols, "300/26", user=u["pat"])
    b = _case(db, protocols, "301/26", user=u["pat"])
    _case(db, protocols, "500/26", user=u["pat"])
    _case(db, protocols, "600/26", user=u["pat"])
    assert W.scanner_hitno_pairs(db.conn) == []                     # no scanner table yet: nothing, no error
    _scanner_order(db, "1:s1", {"a": "1234 _ 26", "b": None, "c": None})          # OCR spelling, tidied
    _scanner_order(db, "1:s2", {"a": None, "b": "112/26", "c": None})             # a number inside a range
    _scanner_order(db, "1:s3", {"a": "300/26", "b": "301/26", "c": None})         # readings disagree: both
    _scanner_order(db, "1:s4", {"a": "500/26", "b": None, "c": None}, hitno=0)    # not urgent
    _scanner_order(db, "1:s5", {"a": "600/26", "b": None, "c": None}, state="done", number="600/26")   # finished
    _scanner_order(db, "1:s6", {"a": None, "b": None, "c": None})                 # nobody read it: no case
    _scanner_order(db, "1:s7", {"a": "nečitko", "b": "99999999/26", "c": None})   # no PH number in it
    assert (2026, 112) in W.scanner_hitno_pairs(db.conn)
    assert _numbers(W.rows(db, u["pat"], {"base": "hitno"})) == ["110-114/26", "1234/26", "300/26", "301/26"]
    assert W.counts(db, u["pat"])["hitno"] == 4
    assert W.counts(db, u["pat2"])["hitno"] == 0                    # still only the user's own cases
    lab = _case(db, protocols, "700/26", user=u["pat"])
    _order(db, lab, kind="levels", hitno=1)                         # together with the lab's urgent orders
    assert W.counts(db, u["pat"])["hitno"] == 5
    assert one and rng and a and b


def test_scanner_change_refreshes_counts(window, env, protocols):
    db, u = env
    _case(db, protocols, "800/26", user=u["pat"])
    w = window(db, u["pat"])
    assert "Hitno (0)" in _items(w)
    _scanner_order(db, "1:s9", {"a": "800/26", "b": None, "c": None})
    from sinoptik.ui import live as live_ui
    w.show()
    live_ui.on_changed(w, {live.SCANNER})
    assert "Hitno (1)" in _items(w)
