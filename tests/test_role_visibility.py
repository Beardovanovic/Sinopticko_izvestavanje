"""v0.45: every level sees only the options it may use (Bojan, 27 Nov 2026). The visibility comes from one table,
auth.UI_OPTIONS, built on the same permissions the functions and the database check. What the level may use but not
in the present state stays visible and disabled."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik.auth import PERMISSIONS, UI_OPTIONS, ui_visible  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ROLES = ("admin", "pathologist", "resident", "technician")

# option -> attribute of the reporting window
TOOLBAR = {"new_case": "a_new", "save": "a_save", "finalize": "a_final", "reopen": "a_reopen",
           "addendum": "a_addendum", "history": "a_history", "search": "a_search", "suggest": "a_suggest",
           "report_view": "a_report_btn", "copy": "a_copy", "export": "a_export", "registry": "a_registry",
           "delete": "a_delete", "labels": "a_labels", "case_code": "a_slip", "print": "a_print", "lab": "a_lab",
           "lab_board": "a_lab_board", "lab_registry": "a_lab_registry", "settings": "a_settings",
           "users": "a_users", "database": "a_database"}
# shown in the reporting window of each level (the technician's is the Makroskopija window, v0.43)
EXPECTED = {
    "admin": set(TOOLBAR),
    "pathologist": {"new_case", "save", "finalize", "reopen", "addendum", "history", "suggest", "report_view",
                    "copy", "export", "delete", "lab"},      # 5 Dec 2026: „Štampa ▾” had only the grossing sheet
    "resident": {"new_case", "save", "history", "suggest", "report_view", "copy", "lab"},
    "technician": {"new_case", "save", "labels", "case_code", "print"},
}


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


def test_options_use_existing_permissions_only():
    for option, perms in UI_OPTIONS.items():
        assert perms and all(p in PERMISSIONS for p in perms), option
    assert ui_visible(None, "settings")             # no users at all: everything, as every action


def _shown(w):
    """Options a user can reach: the entries of the Laboratorija menu only while its button is there."""
    shown = {o for o, attr in TOOLBAR.items() if getattr(w, attr).isVisible()}
    return shown if "lab" in shown else shown - {"lab_board", "lab_registry"}


@pytest.mark.parametrize("role", ROLES)
def test_each_level_sees_what_it_may_use(window, protocols, tmp_path, role):
    db = CaseDB(tmp_path / "v.db", protocols)
    w = window(db, _users(db)[role])
    assert _shown(w) == EXPECTED[role]
    if role != "technician":                         # the Makroskopija window has its own layout (v0.43)
        for option in TOOLBAR:
            want = ui_visible(w.user, option)
            if option == "print":                    # 5 Dec 2026: „Štampa ▾” holds only the case code entries now
                want = want and ui_visible(w.user, "case_code")
            assert getattr(w, TOOLBAR[option]).isVisible() is want, option
    assert w.photo_panel.folder_btn.isVisibleTo(w.photo_panel) is (role == "admin")
    assert w.slide_panel.folder_btn.isVisibleTo(w.slide_panel) is (role == "admin")


@pytest.mark.parametrize("role", ROLES)
def test_no_stray_separators(window, protocols, tmp_path, role):
    db = CaseDB(tmp_path / "s.db", protocols)
    w = window(db, _users(db)[role])
    for actions in (w.toolbar.actions(), w.export_menu.actions(), w.settings_menu.actions()):
        seen = [a for a in actions if a.isVisible()]
        if not seen:
            continue
        assert not seen[0].isSeparator() and not seen[-1].isSeparator()
        assert not any(a.isSeparator() and b.isSeparator() for a, b in zip(seen, seen[1:]))


def test_lab_button_is_a_menu_only_with_more_than_one_choice(window, protocols, tmp_path):
    db = CaseDB(tmp_path / "l.db", protocols)
    users = _users(db)
    assert window(db, users["admin"]).lab_btn.menu() is not None          # orders, board, register
    assert window(db, users["pathologist"]).lab_btn.menu() is None        # orders only: a plain button


def test_state_keeps_option_visible_but_disabled(window, protocols, tmp_path):
    """A pathologist may delete and sign, only not now (no case open / nothing signed): visible, disabled."""
    db = CaseDB(tmp_path / "d.db", protocols)
    w = window(db, _users(db)["pathologist"])
    assert w.case_id is None
    assert w.a_delete.isVisible() and not w.a_delete.isEnabled()
    assert w.a_reopen.isVisible() and not w.a_reopen.isEnabled()
    assert w.a_addendum.isVisible() and not w.a_addendum.isEnabled()


def test_apply_role_follows_a_new_user(window, protocols, tmp_path):
    """Applied again for another user without a new window."""
    db = CaseDB(tmp_path / "u.db", protocols)
    users = _users(db)
    w = window(db, users["resident"])
    assert _shown(w) == EXPECTED["resident"]
    w.apply_role(users["admin"])
    assert _shown(w) == EXPECTED["admin"]
    w.apply_role(users["pathologist"])
    assert _shown(w) == EXPECTED["pathologist"]
    assert w.a_search.isEnabled() is False          # the shortcut of the hidden search goes too


def test_dialog_buttons(window, protocols, tmp_path, qapp):
    from sinoptik.ui.indexing import IndexingDialog
    from sinoptik.ui.lab_orders import LabOverviewDialog
    db = CaseDB(tmp_path / "o.db", protocols)
    users = _users(db)
    for role, sees in (("resident", False), ("pathologist", True), ("admin", True)):
        w = window(db, users[role])
        d = LabOverviewDialog(w)
        assert d.b_confirm.isVisibleTo(d) is sees and d.b_reject.isVisibleTo(d) is sees, role
        assert d.b_cancel.isVisibleTo(d)
        d.close()
        i = IndexingDialog(None, None, w.slide_index, lambda: None, db=db, tab=1, parent=w,
                           can_reread=w.shows("reread_labels"))
        assert i.s_again.isVisibleTo(i) is (role == "admin"), role
        i.close()


def test_resident_prints_nothing(window, protocols, tmp_path, monkeypatch):
    """v0.46.1 (Bojan, 27 Nov 2026): no Štampa button for the resident, and the print functions refuse him too."""
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.auth import PERMISSIONS, may_print
    from sinoptik.ui import casecode as U
    from sinoptik.ui.lab_orders import LabDesk
    assert PERMISSIONS["print"] == {"admin", "pathologist", "technician"}
    db = CaseDB(tmp_path / "p.db", protocols)
    users = _users(db)
    for role, u in users.items():
        assert may_print(u) is (role != "resident"), role
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(U, "_printer", lambda *a: pytest.fail("no printer for the resident"))
    w = window(db, users["resident"])
    assert not w.a_print.isVisible()
    w.f_case.setText("1234/26")
    monkeypatch.setattr(LabDesk, "warn", lambda self, text, title="": warned.append(text))
    monkeypatch.setattr(db.lab, "get", lambda *a: pytest.fail("the order is not even read"))
    assert LabDesk(w).print(1) is False and "specijalizaciji" in warned[-1]
