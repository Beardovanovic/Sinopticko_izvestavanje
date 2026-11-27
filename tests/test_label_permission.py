"""v0.44: cassette labels, slide labels and the case code are printed only by the laboratory technician and the
administrator (Bojan, 27 Nov 2026). Pathologists and residents do not see the actions, and the print dialogs refuse
them too; their A4 gross sheet is printed without the code."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik.auth import PERMISSIONS, may_print_labels  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ALLOWED = {"admin", "technician"}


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


def test_permission_is_technician_and_admin_only(protocols, tmp_path):
    assert PERMISSIONS["print_labels"] == ALLOWED
    users = _users(CaseDB(tmp_path / "p.db", protocols))
    for role, u in users.items():
        assert may_print_labels(u) is (role in ALLOWED), role
    assert may_print_labels(None)                       # no users at all: allowed, as every action


@pytest.fixture
def window(qapp, protocols, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui.main_window import MainWindow, _ActivityFilter
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    made = []

    def make(db, user):
        w = MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"w{len(made)}.ini"), QSettings.IniFormat)
        w.warned = warned
        made.append(w)
        return w
    yield make
    for w in made:
        w.dirty = False
        w.close()
        for f in w.findChildren(_ActivityFilter):
            qapp.removeEventFilter(f)


def test_actions_shown_only_to_technician_and_admin(window, protocols, tmp_path):
    db = CaseDB(tmp_path / "w.db", protocols)
    for role, u in _users(db).items():
        w = window(db, u)
        w.show()
        assert w.a_labels.isVisible() is (role in ALLOWED), role
        assert w.a_slip.isVisible() is (role in ALLOWED), role
        assert w.grossing is (role == "technician")      # the technician's window is the Makroskopija one


@pytest.mark.parametrize("role", ["pathologist", "resident"])
def test_dialogs_refuse_other_levels(window, protocols, tmp_path, monkeypatch, role):
    from sinoptik.ui import casecode as U
    from sinoptik.ui import labels as UL
    db = CaseDB(tmp_path / "r.db", protocols)
    users = _users(db)
    w = window(db, users[role])
    w.f_case.setText("1234/26")
    printed = []
    monkeypatch.setattr(U, "print_slips", lambda *a, **k: printed.append(a) or 1)
    monkeypatch.setattr(U, "SlipDialog", lambda *a, **k: pytest.fail("the slip dialog must not open"))
    U.print_slip_dialog(w)
    assert not printed and "laboratorijski tehničar" in w.warned[-1]
    assert UL.open_label_dialog(w, "1234/26") is None            # the user comes from the parent window
    assert UL.open_label_dialog(None, "1234/26", user=users[role]) is None
    # the dialog itself refuses printing and saving the PDF for such a user
    from PySide6.QtCore import QSettings
    d = UL.LabelDialog(None, "1234/26", cassettes=["1"], settings=QSettings(str(tmp_path / "d.ini"),
                       QSettings.IniFormat), user=users[role])
    d.driver.setCurrentIndex(d.driver.findData("pdf"))
    d.path.setText(str(tmp_path / "x.pdf"))
    d.print_labels()
    assert not (tmp_path / "x.pdf").exists() and "laboratorijski tehničar" in d.status.text()
    d.close()


@pytest.mark.parametrize("role", ["admin", "technician"])
def test_allowed_levels_print(window, protocols, tmp_path, monkeypatch, role):
    from sinoptik.ui import casecode as U
    from sinoptik.ui import labels as UL
    db = CaseDB(tmp_path / "a.db", protocols)
    users = _users(db)
    w = window(db, users[role])
    w.f_case.setText("1234/26")
    printed = []

    class Ok:
        def __init__(self, *a, **k):
            from PySide6.QtWidgets import QSpinBox
            self.copies = QSpinBox(minimum=1, maximum=5, value=2)

        def exec(self):
            return True
    monkeypatch.setattr(U, "SlipDialog", Ok)
    monkeypatch.setattr(U, "_printer", lambda *a: object())
    monkeypatch.setattr(U, "print_slips", lambda dev, n, c, *a: printed.append((n, c)) or 1)
    U.print_slip_dialog(w)
    assert printed == [("1234/26", 2)]
    d = UL.open_label_dialog(w, "1234/26", cassettes=["1-2"])
    assert d is not None and d.user is users[role]
    from PySide6.QtCore import QSettings
    d.settings = QSettings(str(tmp_path / "d.ini"), QSettings.IniFormat)
    d.driver.setCurrentIndex(d.driver.findData("pdf"))
    d.path.setText(str(tmp_path / "ok.pdf"))
    d.print_labels()
    assert (tmp_path / "ok.pdf").exists()
    d.close()


@pytest.mark.parametrize("role,with_code", [("pathologist", False), ("technician", True),   # resident: v0.46.1 no print
                                            ("admin", True)])
def test_gross_sheet_carries_the_code_only_for_technician_and_admin(window, protocols, tmp_path, monkeypatch,
                                                                    role, with_code):
    from sinoptik.ui import casecode as U
    db = CaseDB(tmp_path / "g.db", protocols)
    w = window(db, _users(db)[role])
    w.f_case.setText("1234/26")
    got = []
    monkeypatch.setattr(U, "_printer", lambda *a: object())
    monkeypatch.setattr(U, "print_gross", lambda *a, **k: got.append(k.get("with_code", True)) or 1)
    U.print_gross_dialog(w)
    assert got == [with_code]


def test_gross_sheet_without_code_paints_no_code(qapp, tmp_path, monkeypatch):
    from PySide6.QtGui import QPageSize, QPdfWriter
    from sinoptik.ui import casecode as U
    painted = []
    real = U.paint_at_cell
    monkeypatch.setattr(U, "paint_at_cell", lambda *a, **k: painted.append(1) or real(*a, **k))

    def writer(name):
        wr = QPdfWriter(str(tmp_path / name))
        wr.setPageSize(QPageSize(QPageSize.A4))
        wr.setResolution(300)
        return wr
    assert U.print_gross(writer("c.pdf"), "1234/26", [("Broj slučaja", "1234/26")], "Opis") == 1
    assert painted == [1]
    assert U.print_gross(writer("n.pdf"), "1234/26", [("Broj slučaja", "1234/26")], "Opis", with_code=False) == 1
    assert painted == [1] and (tmp_path / "n.pdf").read_bytes().startswith(b"%PDF")
