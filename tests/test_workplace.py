"""v0.52: the workplace role of each PC (Bojan, 27 Nov 2026). The Administrator gives every PC one role, stored in
the shared database by machine name; a user sees an option only when both his level and the PC's role allow it; a
PC without a role behaves as before; the Administrator is never limited. Every running program writes its row
(version, who is signed in, last seen)."""
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import gross, live, workplace as W  # noqa: E402
from sinoptik.auth import PERMISSIONS, UI_OPTIONS, AuthError, ui_visible  # noqa: E402
from sinoptik.db import SCHEMA_VERSION, CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
LEVELS = ("admin", "pathologist", "resident", "technician")


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _users(db):
    def mk(name, role, **kw):
        return db.users.create(name, name.title(), role, "lozinka-1234", must_change=False, **kw)
    return {"admin": mk("admin", "admin"), "pathologist": mk("pat", "pathologist"),
            "resident": mk("rez", "resident"), "technician": mk("teh", "technician", lab="histo")}


@pytest.fixture
def db(tmp_path):
    return CaseDB(tmp_path / "w.db")


# ---------------------------------------------------------------- the table of roles
def _admin_only(option):
    return all(PERMISSIONS[p] <= {"admin"} for p in UI_OPTIONS[option])


def test_every_option_is_classified_for_the_workplaces():
    """A new option must be placed in workplace.ROLE_OPTIONS (or NOWHERE) – unless only the Administrator has it."""
    listed = set().union(*W.ROLE_OPTIONS.values()) | W.NOWHERE
    assert listed <= set(UI_OPTIONS), listed - set(UI_OPTIONS)
    missing = {o for o in UI_OPTIONS if o not in listed and not _admin_only(o)}
    assert not missing, f"Razvrstajte u workplace.ROLE_OPTIONS: {sorted(missing)}"
    assert set(W.ROLE_OPTIONS) == set(W.ROLES) == set(W.ROLE_HINTS)


def test_no_role_shows_exactly_what_the_level_allows(db):
    users = _users(db)
    assert W.current_role() is None
    for u in users.values():
        for o, perms in UI_OPTIONS.items():
            assert ui_visible(u, o) == any(u.can(p) for p in perms), (u.role, o)


def test_administrator_is_never_limited_by_the_role(db):
    admin = _users(db)["admin"]
    for role in W.ROLES:
        W.set_current(role)
        assert all(ui_visible(admin, o) for o in UI_OPTIONS), role
        assert W.refusal(admin) is None
        assert not W.gross_view_only(admin)


def test_role_and_level_together(db):
    u = _users(db)
    W.set_current(W.GROSSING)
    pat = u["pathologist"]
    assert ui_visible(pat, "new_case") and ui_visible(pat, "dictation") and ui_visible(pat, "photos")
    assert not ui_visible(pat, "finalize") and not ui_visible(pat, "slides") and not ui_visible(pat, "lab")
    assert not ui_visible(pat, "labels")              # the level never prints labels, the role does not change that
    assert ui_visible(u["technician"], "labels") and W.gross_view_only(pat) and W.opens_grossing(u["technician"])
    W.set_current(W.PATHOLOGIST)
    assert ui_visible(pat, "finalize") and ui_visible(pat, "slides") and ui_visible(pat, "lab")
    assert not ui_visible(pat, "dictation")           # no model on a pathologist's PC
    assert not ui_visible(u["resident"], "finalize")  # the level still decides
    W.set_current(W.MAKROSKOP)
    teh = u["technician"]
    assert ui_visible(teh, "lab_board") and ui_visible(teh, "labels") and ui_visible(teh, "lab_grossing")
    assert not ui_visible(teh, "dictation") and not ui_visible(teh, "save")
    W.set_current(W.LAB)
    assert ui_visible(teh, "lab_board") and not ui_visible(teh, "lab_grossing") and not ui_visible(teh, "labels")


def test_sign_in_is_refused_only_where_the_pc_offers_the_level_nothing(db):
    u = _users(db)
    works = {W.GROSSING: {"pathologist", "resident", "technician"}, W.MAKROSKOP: {"technician"},
             W.PATHOLOGIST: {"pathologist", "resident"}, W.LAB: {"technician"}, W.STORAGE: set(), W.STRONG: set()}
    for role, ok in works.items():
        W.set_current(role)
        for level in LEVELS:
            why = W.refusal(u[level])
            assert (why is None) == (level == "admin" or level in ok), (role, level)
            if why:
                assert W.ROLES[role] in why and "administrator" in why
    W.set_current(None)
    assert all(W.refusal(x) is None for x in u.values())


def test_predicates_of_this_pc():
    expect = {None: (True, True, True, False, False), W.GROSSING: (True, False, True, False, False),
              W.STORAGE: (False, True, False, False, False), W.STRONG: (False, False, False, True, True),
              W.PATHOLOGIST: (False, False, False, False, False), W.MAKROSKOP: (False, False, False, False, False),
              W.LAB: (False, False, False, False, False)}
    for role, values in expect.items():
        W.set_current(role)
        assert (W.indexes_photos(), W.indexes_slides(), W.has_dictation(), W.is_training_pc(),
                W.serves_model()) == values, role


# ---------------------------------------------------------------- stored in the shared database
def test_role_is_stored_by_machine_name_and_survives_a_reopen(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "PAT-GROSS")
    path = tmp_path / "shared.db"
    db = CaseDB(path)
    admin = _users(db)["admin"]
    W.set_role(db.conn, "pat-gross", W.GROSSING, admin)          # case does not matter (Windows names)
    W.set_role(db.conn, "PAT-STORE", W.STORAGE, admin)
    assert W.current_role() == W.GROSSING                         # this PC: at once
    db.conn.close()
    W.set_current(None)
    db2 = CaseDB(path)                                            # e.g. after a reinstall
    assert W.load(db2.conn) == W.GROSSING == W.current_role()
    assert W.role_of(db2.conn, "Pat-Store") == W.STORAGE
    assert W.photo_indexer(db2.conn).lower() == "pat-gross" and W.slide_indexer(db2.conn) == "PAT-STORE"
    assert W.training_pc(db2.conn) is None
    W.set_role(db2.conn, "PAT-GROSS", None, admin)
    assert W.load(db2.conn) is None


def test_only_the_administrator_sets_roles(db):
    u = _users(db)
    with pytest.raises(AuthError):
        W.set_role(db.conn, "PC1", W.LAB, u["pathologist"])
    with pytest.raises(ValueError):
        W.set_role(db.conn, "PC1", "server", u["admin"])
    with pytest.raises(AuthError):
        live.set_interval(db, 30, u["technician"])
    assert live.set_interval(db, 2, u["admin"]) == live.MIN_SECONDS
    assert live.set_interval(db, 30, u["admin"]) == 30 == live.interval_seconds(db)
    db.set_setting(live.INTERVAL_KEY, "nonsense")
    assert live.interval_seconds(db) == live.DEFAULT_SECONDS == 15


def test_running_pcs_report_version_user_and_last_seen(db):
    u = _users(db)
    W.set_role(db.conn, "PC-A", W.PATHOLOGIST, u["admin"])
    W.seen(db.conn, "0.52.0", SCHEMA_VERSION, u["pathologist"], host="PC-A")
    W.seen(db.conn, "0.51.0", 14, None, host="PC-B")
    W.set_state(db.conn, "ažurira na 0.54.0", host="PC-B")
    rows = {r["host"]: r for r in W.pcs(db.conn)}
    assert rows["PC-A"]["role"] == W.PATHOLOGIST                  # the row of a running PC keeps the role
    assert (rows["PC-A"]["version"], rows["PC-A"]["schema_version"], rows["PC-A"]["username"]) == (
        "0.52.0", SCHEMA_VERSION, "pat")
    assert rows["PC-A"]["online"] and rows["PC-B"]["online"] and rows["PC-B"]["state"] == "ažurira na 0.54.0"
    later = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(seconds=W.ONLINE_SECONDS + 5)
    assert not any(r["online"] for r in W.pcs(db.conn, now=later))
    first = rows["PC-A"]["started_at"]
    W.seen(db.conn, "0.52.0", SCHEMA_VERSION, u["pathologist"], host="PC-A", started=first)
    assert {r["host"]: r for r in W.pcs(db.conn)}["PC-A"]["started_at"] == first
    W.gone(db.conn, host="PC-A")
    a = {r["host"]: r for r in W.pcs(db.conn)}["PC-A"]
    assert not a["online"] and a["role"] == W.PATHOLOGIST
    W.forget(db.conn, "PC-A")
    assert "PC-A" not in {r["host"] for r in W.pcs(db.conn)}


def test_upgrade_from_schema_14_adds_the_tables(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    db = CaseDB(path)
    db.conn.execute("DROP TABLE workplaces")
    db.conn.execute("DROP TABLE changes")
    for (name,) in db.conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall():
        db.conn.execute(f"DROP TRIGGER {name}")
    db.conn.execute("PRAGMA user_version = 14")
    db.conn.commit()
    db.conn.close()
    db = CaseDB(path)
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 20
    names = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master")}
    assert {"workplaces", "changes", "live_cases_insert", "live_case_locks_update", "live_lab_log_insert"} <= names
    assert set(live.counters(db.conn)) == set(live.AREAS)
    assert isinstance(db.conn, (sqlite3.Connection, type(db.conn)))


# ---------------------------------------------------------------- the windows
@pytest.fixture
def window(qapp, protocols, tmp_path):
    from PySide6.QtCore import QSettings
    from sinoptik.ui.main_window import MainWindow, _ActivityFilter
    made = []

    def make(db, user):
        w = MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"w{len(made)}.ini"), QSettings.IniFormat)
        made.append(w)
        return w
    yield make
    for w in made:
        w.dirty = False
        w.close()
        for f in w.findChildren(_ActivityFilter):
            qapp.removeEventFilter(f)


def _gross_protocol(w):
    i = next(i for i in range(w.f_protocol.count()) if w.f_protocol.itemData(i, 0x0100) is not None and
             gross.applies(w.protocols[w.f_protocol.itemData(i, 0x0100)]))
    w.f_protocol.setCurrentIndex(i)
    w._protocol_changed(i)


def _dictation_shown(w):
    bars = w.form.dictation_bars()
    return bool(bars) and not bars[0].button.isHidden()


def test_pathologist_at_the_grossing_pc(protocols, tmp_path, window):
    db = CaseDB(tmp_path / "g.db", protocols)
    pat = _users(db)["pathologist"]
    W.set_current(W.GROSSING)
    w = window(db, pat)
    _gross_protocol(w)
    assert w.a_new.isVisible() and w.a_save.isVisible()
    for a in (w.a_final, w.a_reopen, w.a_addendum, w.a_export, w.a_lab, w.a_copy, w.a_delete):
        assert not a.isVisible()
    assert w.f_view.isHidden() and w.form.filter == gross.gross_ids(w.protocol)    # Makroskopski opis only
    assert not w.photo_box.isHidden() and w.slide_box.isHidden()
    if w.form.dictation_bars():
        assert _dictation_shown(w)


def test_pathologist_at_the_pathologist_pc_has_no_dictation(protocols, tmp_path, window):
    db = CaseDB(tmp_path / "p.db", protocols)
    pat = _users(db)["pathologist"]
    W.set_current(W.PATHOLOGIST)
    w = window(db, pat)
    _gross_protocol(w)
    assert w.a_final.isVisible() and w.a_lab.isVisible() and not w.f_view.isHidden()
    assert not w.slide_box.isHidden() and not w.photo_box.isHidden()
    bars = w.form.dictation_bars()
    assert bars and all(b.button.isHidden() and b.play_btn.isHidden() for b in bars)
    W.set_current(None)                                # the same window on a PC without a role: as before
    w2 = window(db, pat)
    _gross_protocol(w2)
    assert _dictation_shown(w2)


def test_admin_dialog_sets_roles_and_interval(protocols, tmp_path, qapp, monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "PAT-ADMIN")
    from sinoptik.ui.workplace import WorkplacesDialog
    db = CaseDB(tmp_path / "d.db", protocols)
    admin = _users(db)["admin"]
    W.seen(db.conn, "0.52.0", SCHEMA_VERSION, None, host="PAT-GROSS")
    d = WorkplacesDialog(db, admin)
    assert set(d._combos) == {"PAT-ADMIN", "PAT-GROSS"}            # this PC is listed before it ran
    monkeypatch.setattr("sinoptik.ui.workplace.QInputDialog.getText", lambda *a, **k: ("PAT-STORE", True))
    d.add_pc()
    cb = d._combos["PAT-GROSS"]
    cb.setCurrentIndex(cb.findData(W.GROSSING))
    cb2 = d._combos["PAT-STORE"]
    cb2.setCurrentIndex(cb2.findData(W.GROSSING))
    assert "PAT-GROSS" in d.hint.text() and "PAT-STORE" in d.hint.text()     # two Grossing PCs: a hint
    cb2.setCurrentIndex(cb2.findData(W.STORAGE))
    assert d.hint.text() == ""
    d.interval.setValue(20)
    d.save()
    assert W.role_of(db.conn, "PAT-GROSS") == W.GROSSING and W.role_of(db.conn, "PAT-STORE") == W.STORAGE
    assert W.role_of(db.conn, "PAT-ADMIN") is None and live.interval_seconds(db) == 20


def test_technician_board_by_workplace(protocols, tmp_path, qapp, monkeypatch):
    from sinoptik.ui import lab_window
    from sinoptik.ui.lab_window import LabWindow
    db = CaseDB(tmp_path / "l.db", protocols)
    u = _users(db)
    teh = u["technician"]
    W.set_current(W.MAKROSKOP)
    board = LabWindow(db, teh, standalone=True)
    assert board.a_gross.isVisible()                  # „Makroskopija…” for labels and the case code
    W.set_current(W.LAB)
    board._set_user(teh)
    assert not board.a_gross.isVisible()              # the other lab PCs: the board only
    told = []
    monkeypatch.setattr(lab_window.QMessageBox, "information", staticmethod(lambda *a, **k: told.append(a[2])))

    class _Login:
        def __init__(self, *a, **k):
            self.user = u["pathologist"]

        def exec(self):
            return True
    monkeypatch.setattr(lab_window, "LoginDialog", _Login)
    board.sign_in()                                          # a pathologist at a lab PC: refused, with the reason
    assert told and W.ROLES[W.LAB] in told[0] and board.user is teh
    board.close()
