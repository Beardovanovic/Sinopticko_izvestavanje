import faulthandler
import os

import pytest


@pytest.fixture(autouse=True)
def _local_index_dir(tmp_path, monkeypatch):
    """Index files of photos and slides (v0.41) go to a test folder, never to the real one."""
    monkeypatch.setenv("SINOPTIK_INDEX_DIR", str(tmp_path / "_indeks"))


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
    for r in list(live_ui.LiveRefresh.instances):    # v0.57.1: no check of a finished test keeps ticking
        try:
            r.stop()
        except RuntimeError:                          # its Qt object is already gone
            pass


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
        for name in ("_lock_timer", "_idle"):
            t = getattr(w, name, None)
            if t is not None and hasattr(t, "stop"):
                try:
                    t.stop()
                except RuntimeError:          # its C++ object is already gone
                    pass


TEST_TIMEOUT_S = int(os.environ.get("SINOPTIK_TEST_TIMEOUT", "600"))


@pytest.fixture(autouse=True)
def _watchdog():
    """v0.57.1: a test that hangs (e.g. a modal dialog nobody closes on Windows) ends the run within
    TEST_TIMEOUT_S with the stack of every thread printed, instead of holding CI until GitHub's limit."""
    faulthandler.dump_traceback_later(TEST_TIMEOUT_S, exit=True)
    yield
    faulthandler.cancel_dump_traceback_later()
