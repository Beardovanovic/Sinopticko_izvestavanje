import faulthandler
import gc
import os
import sys
import time

import pytest

# GC1 (second code review, v0.159.1): Python's cycle collector runs in whichever thread happens to allocate memory.
# In a background thread (the spelling check loading its dictionaries, dictation, indexing) it destroys there the
# Qt objects of the window's thread that sit in a reference cycle, while the window's thread may be deleting the
# same windows: an access violation with no Python error (GitHub Windows, 23 Dec 2026, thread "spell-load" during
# the deletion of the windows a test left open). The program switches the automatic collector off and collects on
# the window's thread only (sinoptik/ui/collector.py, main.py); the tests do the same: automatic collection is off
# in every test process from the first import on, and the main thread collects after every test and, fully, right
# before the windows the tests left open are deleted (_collect_on_the_main_thread, _delete_windows_left_open).
gc.disable()
FULL_COLLECT_S = 30      # a full collection at least this often (also in processes that never open a window)
_last_full = [time.monotonic()]


def _collect_here(full: bool = False) -> None:
    """GC1: the collection the automatic collector would have made, on the calling (main) thread. The young
    objects every time; everything when `full` or when the last full collection is FULL_COLLECT_S old."""
    now = time.monotonic()
    if full or now - _last_full[0] >= FULL_COLLECT_S:
        gc.collect()
        _last_full[0] = now
    else:
        gc.collect(0)

# Windows: Qt's offscreen platform (QT_QPA_PLATFORM=offscreen, CI) finds no fonts of its own and draws every
# character as the same empty box, so label pictures painted by the tests were all alike and unreadable
# (v0.60.2). It reads fonts from QT_QPA_FONTDIR: the Windows fonts folder. Set before any QApplication exists.
if sys.platform == "win32" and os.environ.get("QT_QPA_PLATFORM", "").startswith("offscreen"):
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))


# TS1 (v0.156.1): a test run never reads or changes the real settings of the PC it runs on (on a PC where BRPIS is
# installed: the user's QSettings, %APPDATA%, %LOCALAPPDATA%, %PROGRAMDATA%\Sinoptik with sinoptik.ini and the key).
# The program keeps its settings in QSettings("IOV", "Sinoptik"), which on Windows is the registry (HKCU\Software\
# IOV\Sinoptik) and cannot be pointed elsewhere; in tests it is the INI format instead (as on Linux, where the
# native format is INI), in a folder of each test (_settings_and_folders_of_the_test below). Set before any module
# of the program imports QSettings.
try:
    from PySide6 import QtCore as _QtCore
except ImportError:                      # no Qt in this environment
    _QtCore = None
if _QtCore is not None and not getattr(_QtCore.QSettings, "_brpis_tests", False):
    _NativeSettings = _QtCore.QSettings

    class _TestSettings(_NativeSettings):
        """QSettings(organization, application[, parent]) and QSettings(scope, organization[, application]) in
        the INI format; every other form (a file path with a format, a format with a scope) is left as it is."""
        _brpis_tests = True

        def __init__(self, *args, **kwargs):
            if args and isinstance(args[0], str) and not (len(args) > 1 and isinstance(args[1], _NativeSettings.Format)) \
                    and "format" not in kwargs:
                org = args[0]
                app = args[1] if len(args) > 1 else kwargs.pop("application", "")
                rest = args[2:]
                super().__init__(_NativeSettings.Format.IniFormat, _NativeSettings.Scope.UserScope, org, app,
                                 *rest, **kwargs)
            elif args and isinstance(args[0], _NativeSettings.Scope) and "format" not in kwargs:
                scope, org = args[0], args[1] if len(args) > 1 else kwargs.pop("organization")
                app = args[2] if len(args) > 2 else kwargs.pop("application", "")
                super().__init__(_NativeSettings.Format.IniFormat, scope, org, app, *args[3:], **kwargs)
            else:
                super().__init__(*args, **kwargs)

    _QtCore.QSettings = _TestSettings
    _NativeSettings.setDefaultFormat(_NativeSettings.Format.IniFormat)       # QSettings() without names
    _QtCore.QStandardPaths.setTestModeEnabled(True)    # AppData, cache …: ~/.qttest/…, never the user's own folders


@pytest.fixture(autouse=True)
def _settings_and_folders_of_the_test(tmp_path_factory, monkeypatch):
    """TS1 (v0.156.1): %APPDATA%, %LOCALAPPDATA% and %PROGRAMDATA% (sinoptik.ini, the key, the logs, local indexes)
    and the QSettings of the program are folders of this test. A test that sets its own (monkeypatch.setenv,
    QSettings(path, IniFormat)) still does so; it starts from these instead of the PC's real ones. The folders are
    beside the test's tmp_path, not in it: many tests check what their tmp_path holds."""
    base = tmp_path_factory.mktemp("racunar")
    for name in ("APPDATA", "LOCALAPPDATA", "PROGRAMDATA"):
        (base / name).mkdir(parents=True)
        monkeypatch.setenv(name, str(base / name))
    if _QtCore is not None:
        for fmt in (_QtCore.QSettings.Format.IniFormat, _QtCore.QSettings.Format.NativeFormat):
            _QtCore.QSettings.setPath(fmt, _QtCore.QSettings.Scope.UserScope, str(base / "QSettings"))
            _QtCore.QSettings.setPath(fmt, _QtCore.QSettings.Scope.SystemScope, str(base / "QSettings-system"))


@pytest.fixture(autouse=True)
def _local_index_dir(tmp_path, monkeypatch):
    """Index files of photos and slides (v0.41) go to a test folder, never to the real one."""
    monkeypatch.setenv("SINOPTIK_INDEX_DIR", str(tmp_path / "_indeks"))


@pytest.fixture(autouse=True)
def _no_source_folders_left_over():
    """v0.66: the lists of photo and slide folders are kept in memory for the whole process (sources.py); every
    test starts with none loaded, and with no cached answer whether a folder can be reached."""
    from sinoptik import sources
    sources.reset()
    yield
    sources.reset()


@pytest.fixture(autouse=True)
def _no_workplace_role():
    """v0.52: the workplace role of "this PC" is process-wide; every test starts on a PC without a role and
    with no live refresh left over from an earlier test."""
    from sinoptik import workplace
    workplace.set_current(None)
    yield
    workplace.set_current(None)
    try:
        from sinoptik.ui import live as live_ui
    except ImportError:                  # no Qt in this environment
        return
    live_ui._shared.pop("refresh", None)
    for r in list(live_ui.LiveRefresh.instances):    # v0.59.1: no check of a finished test keeps ticking
        try:
            r.stop()
        except RuntimeError:                          # its Qt object is already gone
            pass


@pytest.fixture(autouse=True)
def _collect_on_the_main_thread():
    """GC1: the garbage of a test is collected after it, on the main thread (automatic collection is off, see the
    top of this file), so no background thread a test left running ever collects it. Torn down after the windows
    the test left open were hidden (the fixture below), so a cycle holding one of them is gone as well."""
    if gc.isenabled():                   # a test switched it on (or a plugin did): off again for the next one
        gc.disable()
    yield
    _collect_here()
    if gc.isenabled():
        gc.disable()


@pytest.fixture(autouse=True)
def _no_idle_lock_left_over():
    """A window a test leaves open keeps its idle-lock timer: once the whole run is longer than AUTO_LOCK_MINUTES,
    every such window opens its modal sign-in dialog inside the others' and the run hangs (Windows CI, 29 Nov
    2026). After each test the idle timers of the windows still open are stopped (tests of the lock itself call
    _check_idle directly)."""
    yield
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        return
    app = QApplication.instance()
    if app is None:
        return
    for w in app.topLevelWidgets():
        # v0.66: also the indexing of a main window left open, which would otherwise index (and take over the
        # index files of) the next test's folders
        for name in ("_lock_timer", "_idle", "_index_timer", "index_sharing"):
            t = getattr(w, name, None)
            if t is not None and hasattr(t, "stop"):
                try:
                    t.stop()
                except RuntimeError:          # its C++ object is already gone
                    pass
        if hasattr(w, "_reload_sources"):     # nor read its database's folder lists into the next test,
            w._reload_sources = lambda: None  # nor read the next test's slides when its 3 s start-up pass fires
            w._indexing_off = True
        try:                                  # nor let its background jobs write the next test's index files
            from PySide6.QtCore import QThreadPool
            for pool in w.findChildren(QThreadPool):
                pool.waitForDone(10_000)
        except RuntimeError:
            pass
    _delete_windows_left_open(app)


WINDOW_AGE_S = 20        # a window left open is deleted once it is this old (its own short timers have fired)
_left_open: dict = {}    # id -> (when first seen after a test, window)


def _delete_windows_left_open(app):
    """v0.111.1: the windows a test leaves open are deleted a little later. They used to stay for the rest of
    the worker's run (6 Dec 2026: 1,870 to 2,676 windows and up to 173,000 widgets per pytest-xdist worker at
    the end), and every later test paid for them: the loop above walks each one, and a theme change restyles
    them all. The Windows test step grew from 34 to 81 min while the tests grew by 13 %.

    Not at once: a window starts timers of its own without a context object (QTimer.singleShot(3000,
    self.index_slides) and the like, up to 3 s), which would then fire on a deleted window during a later test.
    So a window is hidden at once (a later test never finds an earlier test's window active) and deleted once it
    is WINDOW_AGE_S old, right after the events are processed, which fires those timers on the window while it
    still exists, as it always happened.

    Windows are hidden and deleted, not closed: close() would run closeEvent, which may ask about unsaved
    work in a modal dialog nobody answers. Only parentless windows are deleted; a dialog or popup with a
    parent goes with it. A widget that must outlive its test sets the property "keep_after_test"."""
    import time
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication
    # v0.156.1: the calls a test's windows queued for "right after" (QTimer.singleShot(0, …) without a context
    # object, e.g. the reagent-rotation counter of a new main window) run now, while those windows still exist.
    # Before, they ran only if some window was already WINDOW_AGE_S old; otherwise they waited for the next
    # test, and a test module that deletes all earlier windows at once (test_look_and_order_panels' app fixture)
    # made them fire on a deleted QAction there („Internal C++ object (PySide6.QtGui.QAction) already deleted”).
    app.processEvents()
    now = time.monotonic()
    for w in app.topLevelWidgets():
        try:
            if w.parentWidget() is None and not w.property("keep_after_test"):
                _left_open.setdefault(id(w), (now, w))
                w.hide()                      # at once: no window of an earlier test is the active one
        except RuntimeError:                  # its C++ object is already gone
            pass
    active = app.activeWindow()
    if active is not None and not active.isVisible():
        # hiding the active window hands activation to another one, which the loop then hid as well: no
        # window of an earlier test may stay "active" (a paste into another program is told apart by that);
        # Qt 6 has no other way to clear it than this deprecated call
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            QApplication.setActiveWindow(None)
    old = [k for k, (seen, _w) in _left_open.items() if now - seen >= WINDOW_AGE_S]
    if not old:
        return
    app.processEvents()
    # GC1: every Python wrapper of a Qt object that sits in a reference cycle is destroyed now, on this (the
    # window's) thread, before the windows go; never later by a background thread in the middle of the deletion
    _collect_here(full=True)
    for k in old:
        _seen, w = _left_open.pop(k)
        try:
            w.deleteLater()
        except RuntimeError:
            pass
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


TEST_TIMEOUT_S = int(os.environ.get("SINOPTIK_TEST_TIMEOUT", "600"))
_watchdog_fd = None      # a copy of the real stderr, taken before any test: pytest captures fd 2 during a test


def pytest_configure(config):
    """The watchdog's stack dump must reach the console, also from a pytest-xdist worker (tests run in
    parallel in CI): during a test fd 2 is pytest's capture file, which is lost when the process exits."""
    global _watchdog_fd
    # 30 Nov 2026: a test marked serial measures speed (disk, SQLite) against the program's own limits; CI runs
    # these alone after the parallel run (-m "not serial", then -m serial), so the other workers' load does
    # not count as a slow folder
    config.addinivalue_line("markers", "serial: measures speed; CI runs it alone, after the parallel tests")
    try:
        fd = sys.stderr.fileno()
        if fd == -1:
            raise ValueError
    except (AttributeError, ValueError, OSError):     # xdist replaces sys.stderr with a non-file object
        fd = sys.__stderr__.fileno()
    _watchdog_fd = os.dup(fd)


def pytest_unconfigure(config):
    global _watchdog_fd
    if _watchdog_fd is not None:
        os.close(_watchdog_fd)
        _watchdog_fd = None


@pytest.fixture(autouse=True)
def _watchdog():
    """v0.59.1: a test that hangs (e.g. a modal dialog nobody closes on Windows) ends the run within
    TEST_TIMEOUT_S with the stack of every thread printed, instead of holding CI until GitHub's limit.
    Under pytest-xdist only that worker ends; CI runs with --max-worker-restart=0, so the hung test is not
    started again and the run fails with it."""
    if _watchdog_fd is not None:
        faulthandler.dump_traceback_later(TEST_TIMEOUT_S, exit=True, file=_watchdog_fd)
    else:
        faulthandler.dump_traceback_later(TEST_TIMEOUT_S, exit=True)
    yield
    faulthandler.cancel_dump_traceback_later()
