"""Toolbar in two rows (Bojan 10 Dec 2026): the buttons that do not fit wrap onto a second row instead of hiding
behind the » popup, which closed on him while he moved through it.

No test counts today's buttons: other features keep adding to the Administrator's row."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings, Qt  # noqa: E402
from PySide6.QtWidgets import QLabel, QMainWindow, QMessageBox, QToolBar, QToolButton  # noqa: E402

from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402
from sinoptik.ui.wrap_toolbar import WrapToolBar, _Separator  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def quiet(monkeypatch):
    for name in ("warning", "information", "critical"):
        monkeypatch.setattr(QMessageBox, name, lambda *a, **k: QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)


def _extension_shown(tb: QToolBar) -> bool:
    return any(b.isVisible() for b in tb.findChildren(QToolButton) if b.objectName() == "qt_toolbar_ext_button")


def _visible_items(tb: WrapToolBar):
    """(action, widget) of every visible option on the toolbar, separators left out."""
    return [(a, tb.item_widget(a)) for a in tb.actions() if a.isVisible() and not a.isSeparator()]


def _assert_everything_reachable(win: QMainWindow, tb: WrapToolBar):
    items = _visible_items(tb)
    assert items
    for a, w in items:
        assert w is not None and w.isVisible(), a.text()
        assert tb.rect().contains(w.geometry()), (a.text(), w.geometry(), tb.rect())
    assert not _extension_shown(tb)
    # the rows push the case list and the form down; nothing sits under the toolbar
    assert win.centralWidget().geometry().top() >= tb.geometry().bottom()


def _assert_reading_order(tb: WrapToolBar):
    """Left to right, then the next row: the order of the buttons is the order of the actions."""
    pos = [(w.geometry().top(), w.geometry().left()) for _a, w in _visible_items(tb)]
    assert pos == sorted(pos)


def _show(qapp, win, width, height=800):
    win.resize(width, height)
    win.show()
    for _ in range(3):
        qapp.processEvents()


# ---------------------------------------------------------------- the toolbar itself
@pytest.fixture
def bar(qapp):
    win = QMainWindow()
    tb = WrapToolBar("Probna")
    tb.setMovable(False)
    tb.setToolButtonStyle(Qt.ToolButtonTextOnly)
    win.addToolBar(tb)
    win.setCentralWidget(QLabel("sredina"))
    yield win, tb
    win.close()
    win.deleteLater()
    qapp.processEvents()


def test_wraps_by_width_and_never_shows_the_extension(qapp, bar):
    win, tb = bar
    acts = []
    for i in range(24):
        acts.append(tb.addAction(f"Opcija broj {i}"))
        if i % 5 == 4:
            tb.addSeparator()
    menu_btn = QToolButton(text="Meni ▾")
    a_menu = tb.addWidget(menu_btn)
    assert isinstance(tb, QToolBar)                        # every install() and _toolbar() check keeps working

    _show(qapp, win, tb.sizeHint().width() + 40)           # wide enough: one row, as before
    assert tb.row_count() == 1
    _assert_everything_reachable(win, tb)
    one_row = tb.height()

    _show(qapp, win, 700)                                  # narrow: more rows, all still there
    assert tb.row_count() >= 2
    assert tb.height() > one_row
    _assert_everything_reachable(win, tb)
    _assert_reading_order(tb)
    assert tb.item_widget(a_menu) is menu_btn and menu_btn.isVisible()
    for row_start in {w.geometry().top() for _a, w in _visible_items(tb)}:
        cells = sorted((w for w in tb.findChildren(_Separator) + [x for _a, x in _visible_items(tb)]
                        if w.isVisible() and w.geometry().top() == row_start), key=lambda w: w.geometry().left())
        assert not isinstance(cells[0], _Separator) and not isinstance(cells[-1], _Separator)

    _show(qapp, win, tb.sizeHint().width() + 40)           # wide again: back to one row
    assert tb.row_count() == 1 and tb.height() == one_row


def test_hidden_inserted_and_removed_options(qapp, bar):
    win, tb = bar
    acts = [tb.addAction(f"Dugme {i}") for i in range(30)]
    _show(qapp, win, 600)
    rows = tb.row_count()
    assert rows >= 2

    for a in acts[5:]:                                     # another level sees fewer options: fewer rows
        a.setVisible(False)
    qapp.processEvents()
    assert tb.row_count() < rows
    assert not tb.item_widget(acts[10]).isVisible()
    _assert_everything_reachable(win, tb)

    new = tb.addAction("Umetnuto")                         # what install() of a feature does
    tb.removeAction(new)
    tb.insertAction(acts[1], new)
    qapp.processEvents()
    assert [a.text() for a, _w in _visible_items(tb)][:3] == ["Dugme 0", "Umetnuto", "Dugme 1"]
    _assert_reading_order(tb)

    tb.removeAction(acts[0])
    qapp.processEvents()
    assert tb.item_widget(acts[0]) is None
    _assert_everything_reachable(win, tb)


def test_buttons_trigger_and_keep_their_tooltips(qapp, bar):
    win, tb = bar
    fired = []
    a = tb.addAction("Sačuvaj")
    a.setToolTip("Sačuvaj (Ctrl+S)")
    a.triggered.connect(lambda: fired.append(1))
    _show(qapp, win, 400)
    btn = tb.item_widget(a)
    assert isinstance(btn, QToolButton) and btn.toolTip() == "Sačuvaj (Ctrl+S)"
    assert btn.focusPolicy() == Qt.NoFocus and btn.autoRaise()
    btn.click()
    assert fired == [1]
    a.setText("Sačuvaj sve")                               # a counter in the text: the row is redone
    qapp.processEvents()
    assert btn.text() == "Sačuvaj sve" and btn.width() >= btn.sizeHint().width()


# ---------------------------------------------------------------- the reporting window and the lab window
@pytest.fixture
def windows(qapp, protocols, tmp_path, quiet):
    from PySide6.QtWidgets import QApplication
    from sinoptik.ui.main_window import MainWindow, _ActivityFilter
    made = []

    def window(db, user):
        w = MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"sinoptik_test_{len(made)}.ini"), QSettings.IniFormat)
        made.append(w)
        return w
    yield window
    for w in made:
        if getattr(w, "lab_panel", None) is not None:
            w.lab_panel._timer.stop()
        w.dirty = False
        w.close()
        for f in w.findChildren(_ActivityFilter):
            QApplication.instance().removeEventFilter(f)
    qapp.processEvents()


def _users(db):
    def mk(name, full, role):
        return db.users.create(name, full, role, "lozinka-1234", title="dr", must_change=False)
    return mk("admin", "Ana Admin", "admin"), mk("pat", "Petar Patolog", "pathologist")


def test_administrator_gets_two_rows_and_every_option(qapp, windows, protocols, tmp_path):
    db = CaseDB(tmp_path / "w.db", protocols)
    admin, _pat = _users(db)
    w = windows(db, admin)
    assert isinstance(w.toolbar, WrapToolBar)
    _show(qapp, w, 1200)
    assert w.toolbar.row_count() >= 2
    _assert_everything_reachable(w, w.toolbar)
    _assert_reading_order(w.toolbar)
    for name in ("a_new", "a_settings", "a_lab", "a_nuclear"):     # first, middle and last options are all there
        act = getattr(w, name)
        assert act.isVisible() and w.toolbar.item_widget(act).isVisible(), name


def test_level_whose_buttons_fit_keeps_one_row(qapp, windows, protocols, tmp_path):
    db = CaseDB(tmp_path / "w.db", protocols)
    admin, pat = _users(db)
    p = windows(db, pat)
    a = windows(db, admin)
    _show(qapp, p, 900)
    width = p.toolbar.sizeHint().width() + 40              # the pathologist's buttons fit in one row …
    _show(qapp, p, width)
    assert p.toolbar.row_count() == 1
    _assert_everything_reachable(p, p.toolbar)
    _show(qapp, a, width)                                  # … the Administrator's do not, at the same width
    assert a.toolbar.row_count() >= 2
    _assert_everything_reachable(a, a.toolbar)


def test_lab_window_toolbar_wraps_too(qapp, protocols, tmp_path, quiet):
    from PySide6.QtWidgets import QApplication
    from sinoptik.ui import lab_window as LW
    db = CaseDB(tmp_path / "w.db", protocols)
    admin, _pat = _users(db)
    w = LW.LabWindow(db, admin, standalone=False)
    try:
        tb = next(t for t in w.findChildren(QToolBar))
        assert isinstance(tb, WrapToolBar)
        _show(qapp, w, 700)
        assert tb.row_count() >= 2
        _assert_everything_reachable(w, tb)
    finally:
        for name in ("_timer", "_idle"):
            t = getattr(w, name, None)
            if t is not None:
                t.stop()
        w.close()
        f = getattr(w, "_activity", None)
        if f is not None:
            QApplication.instance().removeEventFilter(f)
        qapp.processEvents()
