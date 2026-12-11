"""v0.33: account levels – administrator, pathologist, resident (lekar na specijalizaciji).

A pathologist creates, signs and exports, sees only his own cases and may change a report he signed for
three days; a resident additionally cannot sign or export; the administrator does everything."""
import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import auth  # noqa: E402
from sinoptik.auth import (PERMISSIONS, REOPEN_DAYS, RETIRED_ROLES, ROLES, AuthError, may_reopen,  # noqa: E402
                           prepared_line, reopen_deadline, sees_case)
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def _users(db):
    def mk(name, full, role):
        return db.users.create(name, full, role, "lozinka-1234", title="dr", must_change=False)
    return (mk("admin", "Ana Admin", "admin"), mk("pat", "Petar Patolog", "pathologist"),
            mk("pat2", "Vera Druga", "pathologist"), mk("rez", "Rade Rezident", "resident"))


def _retired(db, name="citac"):
    """An account from before v0.33 that still has the level that is no longer offered."""
    u = db.users.create(name, "Cica Citac", "resident", "lozinka-1234", must_change=False)
    db.conn.execute("UPDATE users SET role='readonly' WHERE id=?", (u.id,))
    db.conn.commit()
    return db.users.by_id(u.id)


# ---------------------------------------------------------------- rules (no Qt)
def test_levels_and_permissions(protocols, tmp_path):
    assert ROLES == {"admin": "Administrator", "pathologist": "Patolog", "resident": "Lekar na specijalizaciji",
                     "technician": "Laboratorijski tehničar",                   # the fourth level: v0.34
                     "radiologist": "Radiolog",                                 # Centar za imidžing dijagnostiku
                     "nuclear": "Lekar nuklearne medicine",                     # Nuklearna medicina (NM-2)
                     "gynecologist": "Ginekolog"}                               # O-RADS ultrazvuk (orads.py)
    db = CaseDB(tmp_path / "r.db", protocols)
    admin, pat, _pat2, rez = _users(db)
    # the administrator: everything (he orders from the laboratory directly, so he has nothing to propose)
    # (v0.43: the technician's limits and the cases he leaves without a pathologist are not the administrator's
    # – he sees every case anyway)
    assert all(admin.can(a) for a in PERMISSIONS
               if a not in ("reopen_own", "lab_propose", "gross_only", "gross_any_case", "see_unassigned",
                            "imaging_reopen_own", "nm_reopen_own", "lirads_reopen_own",
                            "orads_reopen_own"))
    can = {a for a in PERMISSIONS if pat.can(a)}
    assert can == {"read", "edit", "finalize", "reopen_own", "delete", "export", "lab_order", "gross",
                   "see_unassigned", "print", "slide_assign", "scanner_work", "imaging_view",
                   "positivity",      # „Stope pozitivnosti…” (positivity.py)
                   "archive_view",    # „Arhiva kalupa i pločica…”: looks up (archive.py)
                   "konzilijum", "konzilijum_edit",      # Konzilijum (konzilijum.py)
                   "second_look",     # „Drugo mišljenje” (second_look.py)
                   "research_export",      # „Izvoz za istraživanje…”: only when the Administrator named him
                   "teaching", "teaching_add",           # Nastavna zbirka (teaching.py)
                   "logbook", "logbook_all"}             # Dnevnik specijalizanta (logbook.py)
    # no signing, no export, no delete; to the laboratory he only proposes
    assert {a for a in PERMISSIONS if rez.can(a)} == {"read", "edit", "lab_propose", "gross", "see_unassigned",
                                                      "slide_assign", "scanner_work", "imaging_view",   # v0.62: slides
                                                      "nm_report",      # NM-2: drafts at Nuklearna medicina
                                                      "archive_view",   # „Arhiva kalupa i pločica…”: looks up
                                                      "konzilijum",     # Konzilijum: looks, changes nothing
                                                      "teaching",       # Nastavna zbirka: looks only
                                                      "logbook"}        # Dnevnik specijalizanta: their own
    assert prepared_line(rez) == "Pripremio: dr Rade Rezident (lekar na specijalizaciji)"
    assert [u.username for u in db.users.signers()] == ["admin", "pat", "pat2"]


def test_retired_level_is_not_offered(protocols, tmp_path):
    db = CaseDB(tmp_path / "r.db", protocols)
    _users(db)
    assert "readonly" not in ROLES and "readonly" in RETIRED_ROLES
    with pytest.raises(AuthError):
        db.users.create("novi", "Novi Citac", "readonly", "lozinka-1234")
    old = _retired(db)
    assert old.role_label == "Samo čitanje (ukinuto)" and not old.can("edit") and not old.can("see_all")
    db.users.update(old.id, full_name="Cica Čitač", role="readonly")             # stays as it is while unchanged
    db.users.update(old.id, role="resident")
    with pytest.raises(AuthError):
        db.users.update(old.id, role="readonly")                                 # ... but there is no way back


def test_reopen_only_three_days_after_own_signature(protocols, tmp_path):
    db = CaseDB(tmp_path / "r.db", protocols)
    admin, pat, pat2, rez = _users(db)
    signed = "2026-11-20T10:00:00"
    assert REOPEN_DAYS == 3 and reopen_deadline(signed) == datetime(2026, 11, 23, 10, 0)
    assert may_reopen(pat, "pat", signed, now=datetime(2026, 11, 20, 10, 5))
    assert may_reopen(pat, "pat", signed, now=datetime(2026, 11, 23, 10, 0))
    assert not may_reopen(pat, "pat", signed, now=datetime(2026, 11, 23, 10, 0, 1))
    assert not may_reopen(pat2, "pat", signed, now=datetime(2026, 11, 20, 11, 0))    # not his signature
    assert not may_reopen(rez, "pat", signed, now=datetime(2026, 11, 20, 11, 0))
    assert may_reopen(admin, "pat", signed, now=datetime(2030, 1, 1))                # the administrator: always
    assert may_reopen(None, "pat", signed, now=datetime(2030, 1, 1))                 # no users: as before
    assert not may_reopen(pat, None, signed) and not may_reopen(pat, "pat", None)
    assert reopen_deadline("nije datum") is None and not may_reopen(pat, "pat", "nije datum")
    # the limit counts from the last signature: an amended report that is signed again gets three new days
    p = protocols["anus"]
    cid = db.save(None, {"case_number": "1/26"}, p, {}, "v1", "final", user=pat)
    db.conn.execute("UPDATE cases SET finalized_at=? WHERE id=?",
                    ((datetime.now() - timedelta(days=5)).isoformat(timespec="seconds"), cid))
    db.conn.commit()
    row = db.get(cid)
    assert not may_reopen(pat, row["finalized_by"], row["finalized_at"])
    db.amend(cid, admin, "Ispravka pT")                                              # the administrator opens it
    db.save(cid, {"case_number": "1/26"}, p, {}, "v2", "final", user=pat, expected_rev=db.rev(cid))
    row = db.get(cid)
    assert row["version"] == 2 and may_reopen(pat, row["finalized_by"], row["finalized_at"])


def test_own_cases_only(protocols, tmp_path):
    db = CaseDB(tmp_path / "r.db", protocols)
    admin, pat, pat2, rez = _users(db)
    breast, stomach = protocols["breast_invasive_res"], protocols["stomach"]

    def new(number, user, assigned=None, pid="", p=breast, status="draft"):
        return db.save(None, {"case_number": number, "patient_id": pid, "assigned_to": assigned}, p, {}, "tekst",
                       status, user=user)
    c1 = new("1/26", pat, "pat", pid="HID-1")
    c2 = new("2/26", pat2, "pat2", p=stomach)
    c3 = new("3/26", rez)                               # the resident has not picked a pathologist yet
    c4 = new("4/26", rez, "pat", p=stomach)
    c5 = new("5/26", pat2, "pat2", pid="HID-1", status="final")
    ids = lambda user, text="": {c["id"] for c in db.quick_search(text, user=user)}
    assert ids(pat) == {c1, c4} and ids(pat2) == {c2, c5} and ids(rez) == {c3, c4}
    assert ids(admin) == ids(None) == {c1, c2, c3, c4, c5}
    assert ids(pat, "HID-1") == {c1} and ids(admin, "HID-1") == {c1, c5}            # the filter also holds with text
    assert ids(pat, "zeludac") == {c4} and ids(pat2, "zeludac") == {c2} and ids(pat, "2/26") == set()
    assert sees_case(pat, db.get(c1)) and sees_case(pat, db.get(c4)) and not sees_case(pat, db.get(c2))
    assert not sees_case(pat, db.get(c3)) and sees_case(admin, db.get(c3)) and sees_case(None, db.get(c3))
    # earlier reports of the same patient: a colleague's SIGNED report is listed, marked as not his own
    c6 = new("6/26", pat2, "pat2", pid="HID-1")                                     # the colleague's draft: never
    seen = lambda user: sorted((r["id"], r["own"]) for r in db.patient_cases("HID-1", c1, user=user))
    assert seen(pat) == [(c5, 0)]
    assert seen(admin) == seen(None) == [(c5, 1), (c6, 1)]
    assert [(r["id"], r["own"]) for r in db.patient_cases("HID-1", c5, user=pat2)] == [(c6, 1)]   # not pat's draft
    assert ids(pat, "HID-1") == {c1}                                                # the list on the left: own only
    db.conn.execute("DELETE FROM cases WHERE id=?", (c6,))
    db.conn.commit()
    # the number is with a colleague: the window can say with whom
    assert db.same_case_number("2/26")[0]["assigned_to"] == "pat2"
    # whoever signs becomes the pathologist of the case; an unassigned save keeps the assignment
    db.save(c3, {"case_number": "3/26", "assigned_to": "pat2"}, breast, {}, "t", user=rez, expected_rev=db.rev(c3))
    assert ids(pat2) == {c2, c3, c5}
    db.save(c3, {"case_number": "3/26"}, breast, {}, "t", user=rez, expected_rev=db.rev(c3))    # no key: unchanged
    assert db.get(c3)["assigned_to"] == "pat2"
    db.save(c3, {"case_number": "3/26", "assigned_to": "pat2"}, breast, {}, "t", "final", user=pat2,
            expected_rev=db.rev(c3))
    row = db.get(c3)
    assert (row["prepared_by"], row["finalized_by"], row["assigned_to"]) == ("rez", "pat2", "pat2")
    assert ids(rez) == {c3, c4}                         # the resident still sees what he prepared


def _as_v032(db):
    """Puts the open database back into the layout of v0.32 (schema 5: no assigned_to, no indexes by user)."""
    for col in ("created_by", "prepared_by", "finalized_by", "assigned_to"):
        db.conn.execute(f"DROP INDEX IF EXISTS idx_cases_{col}")
    try:
        db.conn.execute("ALTER TABLE cases DROP COLUMN assigned_to")
    except Exception:  # noqa: BLE001 - SQLite older than 3.35: an empty column is the same for the upgrade
        db.conn.execute("UPDATE cases SET assigned_to = NULL")
    db.conn.execute("PRAGMA user_version = 5")
    db.conn.commit()


def test_database_from_v032_gets_assignments(protocols, tmp_path):
    path = tmp_path / "old.db"
    db = CaseDB(path, protocols)
    admin, pat, pat2, rez = _users(db)
    p = protocols["anus"]
    a = db.save(None, {"case_number": "1/26"}, p, {}, "t", user=pat)                      # pathologist's draft
    b = db.save(None, {"case_number": "2/26"}, p, {}, "t", user=rez)                      # resident's draft
    c = db.save(None, {"case_number": "3/26"}, p, {}, "t", user=rez)
    db.save(c, {"case_number": "3/26"}, p, {}, "t", "final", user=pat2, expected_rev=db.rev(c))
    d = db.save(None, {"case_number": "4/26"}, p, {}, "t", user=admin)
    e = db.save(None, {"case_number": "5/26"}, p, {}, "t")                                # from before users
    f = db.save(None, {"case_number": "6/26"}, p, {}, "t", user=rez)                      # resident's draft that
    db.save(f, {"case_number": "6/26"}, p, {}, "t2", user=pat2, expected_rev=db.rev(f))   # a pathologist worked on
    _as_v032(db)
    db.conn.close()
    db = CaseDB(path, protocols)
    assert SCHEMA_VERSION >= 8 and db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert list(path.parent.glob(f"old_pre-v{SCHEMA_VERSION}_*.db"))   # a copy is made before the upgrade
    got = {r["id"]: r["assigned_to"] for r in db.conn.execute("SELECT id, assigned_to FROM cases")}
    assert got == {a: "pat", b: None, c: "pat2", d: "admin", e: None, f: "pat2"}
    assert {x["id"] for x in db.quick_search("", user=db.users.get("pat2"))} == {c, f}
    assert {x["id"] for x in db.quick_search("", user=db.users.get("rez"))} == {b, c, f}
    plan = " ".join(r[3] for r in db.conn.execute(
        "EXPLAIN QUERY PLAN SELECT id FROM cases WHERE " + db._own(db.users.get("pat"))[0], db._own(db.users.get("pat"))[1]))
    assert "idx_cases_assigned_to" in plan and "SCAN" not in plan   # own cases are found without reading all


def test_restoring_a_copy_from_v032_upgrades_it(protocols, tmp_path):
    from sinoptik.backup import BackupManager
    path = tmp_path / "db" / "sinoptik.db"
    db = CaseDB(path, protocols)
    _admin, pat, _pat2, rez = _users(db)
    p = protocols["anus"]
    old = db.save(None, {"case_number": "1/26"}, p, {}, "t", user=pat)
    _as_v032(db)
    copy = BackupManager(db, tmp_path / "bak").run("manual")["file"]         # a nightly copy from before v0.33
    db.conn.close()
    db = CaseDB(path, protocols)                                             # v0.33 starts and upgrades the base
    db.save(None, {"case_number": "2/26", "assigned_to": "pat"}, p, {}, "t", user=rez)
    assert BackupManager(db, tmp_path / "bak").restore(copy) == 1
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION     # ... without a restart
    assert [c["id"] for c in db.quick_search("", user=db.users.get("pat"))] == [old]
    new = db.save(None, {"case_number": "3/26", "assigned_to": "pat"}, p, {}, "t", user=db.users.get("rez"))
    assert db.get(new)["assigned_to"] == "pat"


# ---------------------------------------------------------------- the window (Qt)
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def windows(qapp, protocols, tmp_path):
    """window(db, user) -> MainWindow that never touches the real settings; all are closed at the end."""
    from PySide6.QtCore import QSettings
    from sinoptik.ui.main_window import MainWindow
    made = []

    def window(db, user=None):
        w = MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"sinoptik_test_{len(made)}.ini"), QSettings.IniFormat)
        made.append(w)
        return w
    yield window
    for w in made:
        _close(w)


@pytest.fixture
def answers(monkeypatch):
    """Message boxes answer by themselves: asked[] collects the texts, reply['question'] is the answer."""
    from PySide6.QtWidgets import QInputDialog, QMessageBox
    import sinoptik.ui.main_window as MW
    asked, reply = [], {"question": QMessageBox.Yes}
    monkeypatch.setattr(QInputDialog, "getMultiLineText", lambda *a, **k: ("Ispravka pT", True))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or reply["question"])
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: asked.append(a[2]))
    monkeypatch.setattr(MW, "confirm_password", lambda *a, **k: True)
    return asked, reply


def _close(w):
    """Closes the window (which releases its edit lock) and takes its activity filter off the application,
    so that windows of earlier tests do not slow down the later ones."""
    from PySide6.QtWidgets import QApplication
    from sinoptik.ui.main_window import _ActivityFilter
    w.dirty = False
    w.close()
    for f in w.findChildren(_ActivityFilter):
        QApplication.instance().removeEventFilter(f)


def _list_numbers(w):
    return {w.case_list.item(i).text().split()[1] for i in range(w.case_list.count())}


def test_toolbar_by_level(windows, protocols, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    import sinoptik.ui.registry as R
    db = CaseDB(tmp_path / "w.db", protocols)
    admin, pat, _pat2, rez = _users(db)
    opened = []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: opened.append("save") or ("", ""))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: opened.append("dir") or "")

    class _Registry:
        def __init__(self, *a, **k):
            opened.append("registry")

        def exec(self):
            return 0
    monkeypatch.setattr(R, "RegistryDialog", _Registry)

    def shown(w):
        return {name for name in ("a_export", "a_registry", "a_settings", "sep_settings", "a_search", "a_users",
                                  "a_database") if getattr(w, name).isVisible()}
    w = windows(db, admin)
    assert shown(w) == {"a_export", "a_registry", "a_settings", "sep_settings", "a_search", "a_users", "a_database"}
    assert not w.photo_panel.folder_btn.isHidden() and not w.slide_panel.folder_btn.isHidden()
    w.export_json(), w.show_registry(), w.choose_cap_folder()
    assert opened == ["save", "registry", "dir"]

    w = windows(db, pat)                                  # pathologist: Izvoz yes; settings, registry, search no
    assert shown(w) == {"a_export"}
    assert w.photo_panel.folder_btn.isHidden() and w.slide_panel.folder_btn.isHidden()
    assert "podešava ga administrator" in w.photo_panel.head.text() and "Podešavanja →" not in w.photo_panel.head.text()
    assert w.a_final.isEnabled() and w.a_new.isEnabled() and w.a_copy.isVisible()
    del opened[:]
    w.export_json(), w.export_hl7()
    assert opened == ["save", "save"]
    w.show_registry(), w.choose_cap_folder(), w.choose_photo_folder(), w.choose_slide_folder(), w.choose_slide_viewer()
    w.show_backups(), w.show_diagnostics(), w.show_dictation_compare(), w.show_search(), w.show_users()
    assert opened == ["save", "save"] and "administrator" in w.statusBar().currentMessage()

    w = windows(db, rez)                                  # resident: no Izvoz, no signing, no delete
    assert shown(w) == set() and not w.a_final.isEnabled() and w.a_new.isEnabled() and w.a_save.isEnabled()
    del opened[:]
    w.export_json(), w.export_hl7(), w.export_naaccr(), w.show_registry()
    assert opened == []

    w = windows(db)                                       # no users at all: everything as before
    assert shown(w) >= {"a_export", "a_registry", "a_settings", "sep_settings", "a_search"}
    assert w.f_assign.isHidden() and not w.f_path.isHidden() and "assigned_to" not in w.meta()


def test_window_lists_only_own_cases(windows, protocols, tmp_path, qapp):
    db = CaseDB(tmp_path / "w.db", protocols)
    admin, pat, pat2, rez = _users(db)
    p = protocols["breast_invasive_res"]
    mine = db.save(None, {"case_number": "10/26", "patient_id": "HID-1", "assigned_to": "pat"}, p, {}, "t", user=pat)
    other = db.save(None, {"case_number": "20/26", "patient_id": "HID-1", "assigned_to": "pat2"}, p, {}, "RANIJI NALAZ",
                    "final", user=pat2)
    db.save(None, {"case_number": "30/26", "assigned_to": "pat"}, p, {}, "t", user=rez)
    w = windows(db, pat)
    assert _list_numbers(w) == {"10/26", "30/26"}
    assert w.f_assign.currentData() == "pat" and w.f_path.text() == "dr Petar Patolog" and w.f_path.isHidden()
    assert [w.f_assign.itemData(i) for i in range(w.f_assign.count())] == [None, "admin", "pat", "pat2"]
    w.open_case(other)                                    # not his: stays closed
    assert w.case_id is None and "drugom korisniku" in w.statusBar().currentMessage()
    qapp.processEvents()
    w.open_case(mine)
    # the colleague's signed report of the same patient: listed and readable, but it does not open
    assert w.case_id == mine and w.patient_list.count() == 1
    li = w.patient_list.item(0)
    assert "20/26" in li.text() and "dr Vera Druga – samo čitanje" in li.text() and "ne otvara" in li.toolTip()
    assert w.right_tabs.tabText(2) == "Pacijent (1)"
    w.patient_list.setCurrentItem(li)
    assert "RANIJI NALAZ" in w.patient_view.toPlainText()
    w._patient_open(li)
    assert w.case_id == mine and "samo za čitanje" in w.statusBar().currentMessage()
    _close(w)
    w = windows(db, rez)                                  # the resident reads it the same way on a case of his
    own = db.save(None, {"case_number": "40/26", "patient_id": "HID-1"}, p, {}, "t", user=rez)
    w.open_case(own)
    assert [w.patient_list.item(i).text().split()[0] for i in range(w.patient_list.count())] == ["20/26"]
    _close(w)
    db.conn.execute("DELETE FROM cases WHERE id=?", (own,))
    db.conn.commit()
    w = windows(db, admin)
    assert _list_numbers(w) == {"10/26", "20/26", "30/26"}
    w.open_case(mine)
    assert w.patient_list.count() == 1 and "samo čitanje" not in w.patient_list.item(0).text()
    w._patient_open(w.patient_list.item(0))               # the administrator opens it as before
    assert w.case_id == other
    _close(w)
    assert _list_numbers(windows(db, pat2)) == {"20/26"} and _list_numbers(windows(db, rez)) == {"30/26"}


def test_resident_picks_the_pathologist_who_signs(windows, protocols, tmp_path, answers, monkeypatch):
    asked, _reply = answers
    db = CaseDB(tmp_path / "w.db", protocols)
    admin, pat, pat2, rez = _users(db)
    w = windows(db, rez)
    assert w.f_assign.currentData() is None and w.f_path.text() == "" and w.f_assign.isEnabled()
    w.f_case.setText("77/26")
    assert w.save("draft") and "nije dodeljen patologu" in w.statusBar().currentMessage()
    cid = w.case_id
    assert db.get(cid)["assigned_to"] is None and db.quick_search("", user=pat) == []
    w.dirty = False
    w.f_assign.setCurrentIndex(w.f_assign.findData("pat"))
    w._assign_picked()
    assert w.dirty and w.f_path.text() == "dr Petar Patolog" and w.meta()["assigned_to"] == "pat"
    assert w.save("draft") and w.statusBar().currentMessage() == "Sačuvano."
    row = db.get(cid)
    assert (row["assigned_to"], row["prepared_by"], row["pathologist"]) == ("pat", "rez", "dr Petar Patolog")
    w.finalize()                                          # a resident does not sign
    assert db.get(cid)["status"] == "draft" and any("potpisuje" in t for t in asked)
    _close(w)                                             # releases his edit lock

    w = windows(db, pat)
    assert _list_numbers(w) == {"77/26"}
    w.open_case(cid)
    assert w.f_assign.currentData() == "pat" and w.a_final.isEnabled() and w.a_delete.isEnabled()
    w.finalize()
    row = db.get(cid)
    assert (row["status"], row["finalized_by"], row["assigned_to"]) == ("final", "pat", "pat")
    assert "Pripremio: dr Rade Rezident (lekar na specijalizaciji)" in row["report_text"]
    # signed: the pathologist may change it himself for three days, and no longer deletes it
    assert w.a_reopen.isEnabled() and "možete do" in w.banner.text() and not w.f_assign.isEnabled()
    assert not w.a_delete.isEnabled() and "administrator" in w.a_delete.toolTip() and w.a_addendum.isEnabled()
    later = datetime.now() + timedelta(days=REOPEN_DAYS, minutes=1)
    monkeypatch.setattr(auth, "_now", lambda: later)      # three days and a minute later
    assert w.a_reopen.isEnabled()                         # the window stayed open while the limit passed ...
    del asked[:]
    w.reopen()                                            # ... the click is still refused
    assert db.get(cid)["status"] == "final" and any("3 dana" in t for t in asked) and not w.a_reopen.isEnabled()
    w.open_case(cid)
    assert not w.a_reopen.isEnabled() and "Rok od 3 dana" in w.banner.text() and w.a_addendum.isEnabled()
    _close(w)

    w = windows(db, rez)                                  # the resident still sees what he prepared, read-only
    w.open_case(cid)
    assert w.case_id == cid and not w.a_reopen.isEnabled() and not w.a_addendum.isEnabled() and not w.a_delete.isEnabled()
    _close(w)
    assert db.quick_search("", user=pat2) == []

    w = windows(db, admin)                                # the administrator changes it at any time
    w.open_case(cid)
    assert w.a_reopen.isEnabled() and w.a_delete.isEnabled() and "možete do" not in w.banner.text()


def test_pathologist_deletes_only_a_case_that_was_never_signed(windows, protocols, tmp_path, answers):
    db = CaseDB(tmp_path / "w.db", protocols)
    admin, pat, _pat2, rez = _users(db)
    w = windows(db, pat)
    w.f_case.setText("81/26")
    assert w.save("draft") and w.a_delete.isEnabled() and w.statusBar().currentMessage() == "Sačuvano."
    cid = w.case_id
    assert db.get(cid)["assigned_to"] == "pat"
    w.delete_case()
    assert db.get(cid) is None and w.case_id is None
    w.f_case.setText("82/26")
    w.finalize()
    cid = w.case_id
    assert db.get(cid)["status"] == "final" and not w.a_delete.isEnabled()
    w.delete_case()                                       # also refused when called directly
    assert db.get(cid) is not None
    assert w.a_reopen.isEnabled()
    w.reopen()                                            # within three days he changes it himself (with a reason)
    row = db.get(cid)
    assert (row["status"], row["version"], row["amend_reason"]) == ("draft", 2, "Ispravka pT")
    assert w.status == "draft" and w.a_save.isEnabled() and not w.a_delete.isEnabled()    # still a signed report
    _close(w)
    w = windows(db, rez)
    w.f_case.setText("83/26")
    assert w.save("draft") and not w.a_delete.isEnabled() and "patolog" in w.a_delete.toolTip()
    w.delete_case()
    assert db.get(w.case_id) is not None
    _close(w)
    w = windows(db, admin)
    w.open_case(cid)
    assert w.a_delete.isEnabled()
    w.delete_case()
    assert db.get(cid) is None


def test_handing_a_case_to_a_colleague(windows, protocols, tmp_path, answers):
    from PySide6.QtWidgets import QMessageBox
    asked, reply = answers
    db = CaseDB(tmp_path / "w.db", protocols)
    _admin, pat, pat2, rez = _users(db)
    p = protocols["breast_invasive_res"]
    cid = db.save(None, {"case_number": "90/26", "assigned_to": "pat"}, p, {}, "t", user=rez)
    w = windows(db, pat)
    w.open_case(cid)
    w.f_assign.setCurrentIndex(w.f_assign.findData("pat2"))
    w._assign_picked()
    reply["question"] = QMessageBox.No                    # asked first: he would no longer see the case
    assert not w.save("draft") and any("više nećete" in t and "Vera Druga" in t for t in asked)
    assert db.get(cid)["assigned_to"] == "pat" and w.case_id == cid
    reply["question"] = QMessageBox.Yes
    assert w.save("draft")
    assert db.get(cid)["assigned_to"] == "pat2" and w.case_id is None and _list_numbers(w) == set()
    assert "Vera Druga" in w.statusBar().currentMessage() and not db.locks()
    assert {c["id"] for c in db.quick_search("", user=pat2)} == {cid}
    # his own new case given to a colleague stays in his list (he entered it): no question
    del asked[:]
    w.f_case.setText("91/26")
    w.f_assign.setCurrentIndex(w.f_assign.findData("pat2"))
    w._assign_picked()
    assert w.save("draft") and asked == [] and _list_numbers(w) == {"91/26"}
    assert {c["case_number"] for c in db.quick_search("", user=pat2)} == {"90/26", "91/26"}


def test_number_held_by_a_colleague(windows, protocols, tmp_path, answers):
    from PySide6.QtWidgets import QMessageBox
    asked, reply = answers
    db = CaseDB(tmp_path / "w.db", protocols)
    _admin, pat, pat2, _rez = _users(db)
    p = protocols["stomach"]
    db.save(None, {"case_number": "55/26", "assigned_to": "pat2"}, p, {}, "t", user=pat2)
    w = windows(db, pat)
    w.f_case.setText("55/26")
    reply["question"] = QMessageBox.No
    assert not w.save("draft") and w.case_id is None
    assert "kod drugog korisnika (dr Vera Druga)" in asked[-1] and "Želudac" not in asked[-1]
    own = db.save(None, {"case_number": "56/26", "assigned_to": "pat"}, p, {}, "t", user=pat)
    w.f_case.setText("56/26")
    assert not w.save("draft") and "Želudac" in asked[-1] and "drugog korisnika" not in asked[-1]
    assert db.get(own) is not None


def test_account_with_a_retired_level(windows, protocols, tmp_path, qapp):
    from sinoptik.ui.auth_dialogs import UserEditDialog
    db = CaseDB(tmp_path / "w.db", protocols)
    _admin, pat, _pat2, _rez = _users(db)
    old = _retired(db)
    db.save(None, {"case_number": "1/26", "assigned_to": "pat"}, protocols["anus"], {}, "t", user=pat)
    w = windows(db, old)
    assert w.case_list.count() == 0 and not w.a_new.isEnabled() and not w.a_save.isEnabled()
    assert "ukinut" in w.banner.text()
    d = UserEditDialog(db.users, old)
    assert d.role.count() == 8 and d.role.currentData() == "readonly"       # the seven levels and his retired one
    assert UserEditDialog(db.users, pat).role.count() == 7 and UserEditDialog(db.users).role.count() == 7
    assert auth.RETIRED_ROLES["readonly"] in d.role.currentText()
