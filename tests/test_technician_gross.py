"""v0.43: the laboratory technician types the PH number and writes the Makroskopski opis.

From the laboratory board the technician opens the reporting window in the grossing mode: on a new case he types
the number, the patient ID, picks the protocol and (optionally) the pathologist; on any case he writes the
Makroskopski opis. Nothing else of a report – and CaseDB.save refuses it, not only the window. A case left without
a pathologist is seen by every pathologist and resident until one takes it."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import gross  # noqa: E402
from sinoptik.auth import (PERMISSIONS, UNASSIGNED, AuthError, gross_change_error, opens_case,  # noqa: E402
                           sees_case)
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PROTO = "colorectal_res"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


def _users(db):
    def mk(name, full, role, **kw):
        return db.users.create(name, full, role, "lozinka-1234", title="dr", must_change=False, **kw)
    return (mk("admin", "Ana Admin", "admin"), mk("pat", "Petar Patolog", "pathologist"),
            mk("pat2", "Vera Druga", "pathologist"), mk("rez", "Rade Rezident", "resident"),
            db.users.create("teh", "Tina Tehničar", "technician", "lozinka-1234", must_change=False, lab="histo"))


def _proto(protocols, prefix=PROTO):
    return next(p for k, p in protocols.items() if k.startswith(prefix) and gross.applies(p))


def _meta(number="501/26", pid="P-1", **kw):
    return {"case_number": number, "patient_id": pid, "pathologist": "", **kw}


def _other_item(p):
    """An answer outside the Makroskopski opis (a diagnostic one)."""
    allowed = gross.gross_ids(p)
    return next(it.id for it in p.items() if it.id not in allowed)


# ---------------------------------------------------------------- the permission matrix (no Qt)
def test_permission_matrix_of_the_technician(protocols, tmp_path):
    db = CaseDB(tmp_path / "t.db", protocols)
    *_, teh = _users(db)
    assert {a for a in PERMISSIONS if teh.can(a)} == {"lab_work", "lab_catalog", "gross", "gross_only",
                                                       "gross_any_case", "print_labels", "print", "lab_paper",   # v0.60.1
                                                       "external", "scanner_work", "lab_usage", "imaging_receive",
                                                       "archive_view", "archive_work"}   # v0.61.0 Spoljašnji materijal; v0.62 Skener; v0.64
    # what the technician may never do in a report
    for a in ("read", "edit", "finalize", "reopen", "reopen_own", "delete", "delete_final", "export", "registry",
              "see_all", "settings", "manage", "search", "lab_order", "lab_propose", "lab_registry"):
        assert not teh.can(a), a
    assert {r for r, s in [(r, PERMISSIONS["gross"]) for r in ("admin", "pathologist", "resident", "technician")]
            if r in s} == {"admin", "pathologist", "resident", "technician"}
    assert PERMISSIONS["see_unassigned"] == {"pathologist", "resident"}


def test_technician_saves_a_new_case_with_only_the_gross_description(protocols, tmp_path):
    db = CaseDB(tmp_path / "t.db", protocols)
    admin, pat, pat2, rez, teh = _users(db)
    p = _proto(protocols)
    gross_answers = {"gross_description": "Segment kolona dužine 25 cm.", "gross_pieces": 1}
    cid = db.save(None, _meta(), p, gross_answers, "", user=teh)
    row = db.get(cid)
    assert (row["created_by"], row["assigned_to"], row["status"]) == ("teh", UNASSIGNED, "draft")
    # no pathologist yet: every pathologist and resident sees it, the technician too (he entered it)
    for u in (admin, pat, pat2, rez, teh):
        assert [c["id"] for c in db.quick_search("", user=u)] == [cid], u.username
        assert sees_case(u, row)
    # anything outside the Makroskopski opis, or a signature, is refused by the database layer
    with pytest.raises(AuthError):
        db.save(None, _meta("502/26"), p, {**gross_answers, _other_item(p): "x"}, "", user=teh)
    with pytest.raises(AuthError):
        db.save(None, _meta("503/26"), p, gross_answers, "", status="final", user=teh)
    autopsy = next(q for q in protocols.values() if not gross.applies(q))
    with pytest.raises(AuthError):
        db.save(None, _meta("504/26"), autopsy, {}, "", user=teh)
    assert db.numbered_cases("502/26") == db.numbered_cases("503/26") == db.numbered_cases("504/26") == []

    # a pathologist takes it: from then on it is his (and the technician's, who entered it) like any case
    db.save(cid, _meta(assigned_to="pat"), p, {**row["answers"], _other_item(p): "x"}, "", user=pat)
    assert db.quick_search("", user=pat2) == [] and db.quick_search("", user=rez) == []
    assert [c["id"] for c in db.quick_search("", user=pat)] == [cid]


def test_technician_changes_only_the_gross_part_of_an_existing_case(protocols, tmp_path):
    db = CaseDB(tmp_path / "t.db", protocols)
    admin, pat, pat2, rez, teh = _users(db)
    p = _proto(protocols)
    other = _other_item(p)
    cid = db.save(None, _meta(assigned_to="pat"), p, {other: "dijagnoza"}, "", user=pat)
    row = db.get(cid)
    assert not sees_case(teh, row) and opens_case(teh, row) and not opens_case(pat2, row)
    assert db.quick_search("", user=teh) == []                 # the list: only his own cases
    ok = {**row["answers"], "gross_description": "Opis."}
    assert gross_change_error(teh, p, row, _meta(assigned_to="pat"), ok, "draft") is None
    for meta, answers, status in (
            (_meta(assigned_to="pat"), {**ok, other: "promenjeno"}, "draft"),     # a diagnostic answer
            (_meta(assigned_to="pat"), {"gross_description": "Opis."}, "draft"),  # ... or one taken away
            (_meta("509/26", assigned_to="pat"), ok, "draft"),                   # the number
            (_meta(pid="P-2", assigned_to="pat"), ok, "draft"),                  # the patient
            (_meta(assigned_to="pat2"), ok, "draft"),                            # the pathologist
            (_meta(assigned_to="pat"), ok, "final")):                            # the signature
        assert gross_change_error(teh, p, row, meta, answers, status), (meta, status)
        with pytest.raises(AuthError):
            db.save(cid, meta, p, answers, "", status=status, user=teh)
    other_p = _proto(protocols, "stomach")
    assert gross_change_error(teh, other_p, row, _meta(assigned_to="pat"), ok, "draft")   # the protocol
    db.save(cid, _meta(assigned_to="pat"), p, ok, "", user=teh)
    row = db.get(cid)
    assert row["answers"]["gross_description"] == "Opis." and row["answers"][other] == "dijagnoza"
    assert row["assigned_to"] == "pat"
    assert db.conn.execute("SELECT user FROM audit WHERE case_id=? ORDER BY id DESC LIMIT 1", (cid,)).fetchone()[0] \
        == "teh"                                               # the trail says who wrote the gross description
    # signed: read-only for the technician too
    db.save(cid, _meta(assigned_to="pat"), p, row["answers"], "", status="final", user=pat)
    with pytest.raises(AuthError):
        db.save(cid, _meta(assigned_to="pat"), p, {**row["answers"], "gross_description": "Kasnije."}, "", user=teh)


def test_protocol_change_keeps_the_shared_gross_description(protocols):
    colon, stomach = _proto(protocols), _proto(protocols, "stomach")
    answers = {"gross_description": "Opis.", "gross_cassettes": "A1 – tumor", "gross_by": "Tina Tehničar",
               "gross_length": 25, next(iter(gross.gross_ids(colon) - set(colon.frozen_ids()))): "x"}
    kept = gross.kept(answers, stomach)
    assert kept == {"gross_description": "Opis.", "gross_cassettes": "A1 – tumor", "gross_by": "Tina Tehničar",
                    **({"gross_length": 25} if "gross_length" in stomach.frozen_ids() else {})}
    assert gross.kept(answers, next(q for q in protocols.values() if not gross.applies(q))) == {}


# ---------------------------------------------------------------- the grossing window (Qt)
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp, protocols, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui.main_window import MainWindow, _ActivityFilter
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: asked.append(a[2]))
    made = []

    def make(db, user):
        w = MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"t{len(made)}.ini"), QSettings.IniFormat)
        w.asked = asked
        made.append(w)
        return w
    yield make
    for w in made:
        w.dirty = False
        w.close()
        for f in w.findChildren(_ActivityFilter):
            qapp.removeEventFilter(f)


def _pick_protocol(w, pid):
    from PySide6.QtCore import Qt
    w.f_protocol.setCurrentIndex(w.f_protocol.findData(pid, Qt.UserRole))
    w._protocol_changed(0)


def test_grossing_window_shows_only_the_gross_step(window, protocols, tmp_path):
    db = CaseDB(tmp_path / "w.db", protocols)
    admin, pat, pat2, rez, teh = _users(db)
    w = window(db, teh)
    assert w.grossing and not window(db, pat).grossing
    for a in (w.a_final, w.a_reopen, w.a_addendum, w.a_history, w.a_suggest, w.a_copy, w.a_delete,
              w.a_search, w.a_export, w.a_lab, w.a_settings):
        assert not a.isVisible(), a.text()
    assert w.right_split.isHidden() and w.f_view.isHidden() and w.lab_panel is None
    assert not w.f_frozen.isHidden() and w.f_frozen.isEnabled()   # v0.48: a new case may be marked ex tempore
    assert not w.photo_panel.isHidden()                       # the grossing photos of the case stay
    assert w.a_new.isEnabled() and w.a_save.isEnabled()
    # a new case: number, patient, protocol and an optional pathologist
    assert w.f_assign.isEnabled() and w.f_assign.currentData() is None and "nedodeljen" in w.f_assign.currentText()
    p = _proto(protocols)
    _pick_protocol(w, p.id)
    shown = {k for k, wd in w.form.widgets.items() if not wd.isHidden()} if hasattr(w.form, "widgets") else set()
    assert shown <= gross.gross_ids(p)
    w.f_case.setText("610/26")
    w.f_pid.setText("P-7")
    w.answers["gross_description"] = "Segment kolona."
    assert w.save("draft")
    cid = w.case_id
    assert db.get(cid)["assigned_to"] == UNASSIGNED and db.get(cid)["created_by"] == "teh"
    # the case is saved: its number, patient, protocol and pathologist are now the pathologist's
    assert w.f_case.isReadOnly() and w.f_pid.isReadOnly() and not w.f_protocol.isEnabled()
    assert not w.f_assign.isEnabled() and "Makroskopija" in w.banner.text()
    w.finalize()                                              # no signing, even by the shortcut
    assert db.get(cid)["status"] == "draft"


def test_technician_opens_a_pathologists_case_by_number(window, protocols, tmp_path):
    db = CaseDB(tmp_path / "w.db", protocols)
    admin, pat, pat2, rez, teh = _users(db)
    p = _proto(protocols)
    other = _other_item(p)
    cid = db.save(None, _meta("620/26", assigned_to="pat"), p, {other: "dijagnoza"}, "", user=pat)
    w = window(db, teh)
    assert w.case_list.count() == 0                           # not his: not in the list ...
    w.open_scanned("620/26")                                  # ... but the scanned code opens it
    assert w.case_id == cid and w.f_case.isReadOnly() and w.a_save.isEnabled()
    w.answers["gross_description"] = "Dopisan opis."
    w.dirty = True
    assert w.save("draft")
    row = db.get(cid)
    assert row["answers"]["gross_description"] == "Dopisan opis." and row["answers"][other] == "dijagnoza"
    assert row["assigned_to"] == "pat"
    w.answers[other] = "tehničar menja dijagnozu"             # what the window would never let him type
    w.dirty = True
    assert not w.save("draft") and db.get(cid)["answers"][other] == "dijagnoza"
    assert any("makroskopski" in t for t in w.asked), w.asked
    w.dirty = False
    w._drop_lock()                                            # he leaves the case; the pathologist signs it
    # signed: read-only
    db.save(cid, _meta("620/26", assigned_to="pat"), p, db.get(cid)["answers"], "", status="final", user=pat)
    w.open_case(cid)
    assert not w.a_save.isEnabled() and not w.a_final.isEnabled() and "finalizovan" in w.banner.text()


def test_pathologist_takes_an_unassigned_case(window, protocols, tmp_path):
    db = CaseDB(tmp_path / "w.db", protocols)
    admin, pat, pat2, rez, teh = _users(db)
    p = _proto(protocols)
    cid = db.save(None, _meta("630/26"), p, {"gross_description": "Opis."}, "", user=teh)
    w = window(db, pat)
    assert w.case_list.count() == 1
    w.open_case(cid)
    assert w.f_assign.currentData() == UNASSIGNED and w.f_path.text() == ""
    w.f_assign.setCurrentIndex(w.f_assign.findData("pat"))
    w._assign_picked()
    assert w.save("draft") and db.get(cid)["assigned_to"] == "pat"
    assert db.quick_search("", user=pat2) == []
    # the pathologist changes the protocol: the shared part of the Makroskopski opis stays
    _pick_protocol(w, _proto(protocols, "stomach").id)
    assert w.answers.get("gross_description") == "Opis."


def test_board_opens_the_grossing_window(qapp, protocols, tmp_path):
    from sinoptik.ui.lab_window import LabWindow
    db = CaseDB(tmp_path / "b.db", protocols)
    admin, pat, pat2, rez, teh = _users(db)
    board = LabWindow(db, teh, standalone=True)
    assert board.a_gross.isVisible()                          # „Makroskopija…” on the technician board
    assert LabWindow(db, admin, standalone=False).a_gross.isVisible() is False   # the administrator's has none
    board.show_grossing()
    win = board._gross_win
    assert win is not None and win.grossing and win.user is teh and win.isVisible()
    board.show_grossing()
    assert board._gross_win is win                            # one window, brought to the front
    win.dirty = False
    board.close()                                             # the board takes the grossing window with it
    from PySide6.QtCore import QCoreApplication, QEvent
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert board._gross_win is None


def test_protocol_without_gross_description_shows_nothing_to_the_technician(window, protocols, tmp_path):
    db = CaseDB(tmp_path / "w.db", protocols)
    *_, teh = _users(db)
    w = window(db, teh)
    autopsy = next(q for q in protocols.values() if not gross.applies(q))
    _pick_protocol(w, autopsy.id)
    assert w.form.filter == set()
    w.f_case.setText("640/26")
    assert not w.save("draft") and db.numbered_cases("640/26") == []
