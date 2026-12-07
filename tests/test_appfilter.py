"""Optimisation review, finding 5 (v0.122.7): one event filter for the whole program (sinoptik/ui/appfilter.py)
instead of one per feature. The parts are called only for the kinds of events they asked for, newest first, the
first one that returns True stops the event, an error in one is reported and the rest still run, and a part goes
away with its object. The auto-lock activity, the foot pedal, the case code scanner and Ctrl+Shift+G all use it."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _part(log, name, swallow=False, fail=False):
    from PySide6.QtCore import QObject

    class Part(QObject):
        def eventFilter(self, obj, ev):  # noqa: N802
            log.append((name, ev.type()))
            if fail:
                raise RuntimeError(name)
            return swallow
    return Part()


def _key(widget):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication
    return QApplication.sendEvent(widget, QKeyEvent(QEvent.KeyPress, Qt.Key_A, Qt.NoModifier, "a"))


def test_kinds_order_swallow_errors_and_lifetime(qapp, monkeypatch):
    import sys
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtWidgets import QLineEdit
    from sinoptik.ui import appfilter
    log, errors = [], []
    monkeypatch.setattr(sys, "excepthook", lambda *a: errors.append(a[1]))
    edit = QLineEdit()
    older = _part(log, "older", swallow=True)
    shows = _part(log, "shows")
    newer = _part(log, "newer", fail=True)
    owner = QObject()
    child = _part(log, "child")
    child.setParent(owner)
    try:
        appfilter.install(older, (QEvent.KeyPress,))
        appfilter.install(shows, (QEvent.Show,))
        appfilter.install(child, (QEvent.KeyPress,))
        appfilter.install(newer, (QEvent.KeyPress,))
        _key(edit)
        assert [n for n, _t in log] == ["newer", "child", "older"]   # newest first; Show only for "shows"
        assert [str(e) for e in errors] == ["newer"]                 # reported, and the others still ran
        assert edit.text() == ""                                     # "older" swallowed it
        log.clear()
        owner.deleteLater()
        from PySide6.QtCore import QCoreApplication
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        appfilter.uninstall(newer)
        assert not appfilter.installed(newer) and appfilter.installed(older)
        _key(edit)
        assert [n for n, _t in log] == ["older"]                     # the destroyed part's went with it
        appfilter.uninstall(older)
        _key(edit)
        assert edit.text() == "a"                                    # nobody swallows any more
    finally:
        for p in (older, shows, newer):
            appfilter.uninstall(p)


def test_the_program_filters_share_the_one_filter(qapp, tmp_path, monkeypatch):
    from datetime import datetime, timedelta
    from pathlib import Path
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QLineEdit
    from sinoptik.db import CaseDB
    from sinoptik.engine import load_all
    from sinoptik.ui import appfilter, bugreport as bugreport_ui, pedal as pedal_ui
    from sinoptik.ui.main_window import MainWindow
    protocols = load_all(Path(__file__).resolve().parents[1] / "protocols")
    db = CaseDB(tmp_path / "a.db", protocols)
    pat = db.users.create("pat", "Petar Patolog", "pathologist", "lozinka-1234", title="dr", must_change=False)
    w = MainWindow(protocols, db, pat)
    w.settings = QSettings(str(tmp_path / "w.ini"), QSettings.IniFormat)
    try:
        bugreport_ui.install(w, db, pat)
        pedal = pedal_ui.install()
        assert appfilter.installed(w._activity_filter) and appfilter.installed(w.scan_filter)
        assert appfilter.installed(pedal) and appfilter.installed(bugreport_ui._state["filter"])
        w.last_activity = datetime.now() - timedelta(hours=1)
        _key(QLineEdit())
        assert datetime.now() - w.last_activity < timedelta(minutes=1)      # the auto-lock still sees the key
    finally:
        bugreport_ui.uninstall()
        pedal_ui.uninstall()
        appfilter.uninstall(w._activity_filter)
        w.dirty = False
        w.close()
