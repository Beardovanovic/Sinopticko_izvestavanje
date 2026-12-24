"""GC1, the test side (second code review of v0.157.0; CI thread, v0.159.1).

Python's cycle collector runs in whichever thread happens to allocate memory. Run in a background thread, it
destroys there the Qt objects of the window's thread that sit in a reference cycle. On GitHub's Windows runner
that crashed a test process with an access violation in the thread "spell-load" while the main thread deleted the
windows the tests had left open (23 Dec 2026). The program collects only on the window's thread
(sinoptik/ui/collector.py); tests/conftest.py does the same for every test process. These tests prove that:
- the automatic collector is off in every test and is off again after a test switched it on;
- a background thread that allocates heavily destroys none of the window thread's Qt objects;
- the main thread's collection after a test (conftest) destroys them, on the main thread;
- the control case: a collection that does run in a background thread really destroys them there, so the tests
  above would see the fault if the collector were left on.
"""
import gc
import os
import threading
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import conftest  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


_PROBES = {}


def _probe_classes():
    """QObject, QAction and a running QTimer whose Python side notes the thread that collects it (__del__ runs in
    the collecting thread; for such objects Qt's destructor runs there too)."""
    if not _PROBES:
        from PySide6.QtCore import QObject, QTimer
        from PySide6.QtGui import QAction

        def make(base):
            class Probe(base):
                def __del__(self):
                    self.where.append((base.__name__, threading.current_thread().name))
            Probe.__name__ = f"{base.__name__}Probe"
            return Probe
        _PROBES.update(QObject=make(QObject), QAction=make(QAction), QTimer=make(QTimer))
    return _PROBES


def _garbage_in_a_cycle(where: list, timer: bool = True):
    """Qt objects without a parent (Python owns them), held only by a reference cycle, as a closed dialog with
    `lambda: self…` is; with `timer`, also a running timer (destroying that one in another thread is the crash)."""
    P = _probe_classes()
    box = {"o": P["QObject"](), "a": P["QAction"]("x")}
    if timer:
        box["t"] = P["QTimer"]()
        box["t"].start(60_000)
    for obj in box.values():
        obj.where = where
    box["me"] = box


@pytest.fixture()
def qt_warnings():
    """Qt's own messages during the test (e.g. "Timers cannot be stopped from another thread")."""
    from PySide6.QtCore import qInstallMessageHandler
    got = []
    old = qInstallMessageHandler(lambda _mode, _ctx, msg: got.append(msg))
    yield got
    qInstallMessageHandler(old)


def _churn():
    """What "spell-load" does: very many small objects (enough to pass every threshold of the collector)."""
    keep = []
    for i in range(300_000):
        keep.append([i, {"x": i}])
    return len(keep)


def _in_worker(fn):
    th = threading.Thread(target=fn, name="radnik")
    th.start()
    th.join(60)
    assert not th.is_alive()


def test_the_automatic_collector_is_off_in_every_test():
    assert not gc.isenabled()


def test_a_test_that_switches_the_collector_on_does_not_leave_it_on():
    gc.enable()                     # the next test (in this order) checks it is off again
    assert gc.isenabled()


def test_the_collector_is_off_again_after_such_a_test():
    assert not gc.isenabled()


def test_a_busy_background_thread_destroys_nothing_of_the_windows_thread(qapp, qt_warnings):
    gc.collect()
    where = []
    _garbage_in_a_cycle(where)
    _in_worker(_churn)
    assert where == [], f"a background thread destroyed Qt objects of the window's thread: {where}"
    conftest._collect_here()        # what the fixture does after every test (young objects) ...
    conftest._collect_here(full=True)   # ... and before the windows left open are deleted
    assert sorted(where) == [("QAction", "MainThread"), ("QObject", "MainThread"), ("QTimer", "MainThread")]
    assert not [m for m in qt_warnings if "another thread" in m], qt_warnings


def test_the_main_threads_collection_after_a_test_takes_the_garbage(qapp):
    """The young collection alone (after every test) takes a cycle made in the test."""
    gc.collect()
    where = []
    _garbage_in_a_cycle(where)
    conftest._collect_here()
    assert sorted(where) == [("QAction", "MainThread"), ("QObject", "MainThread"), ("QTimer", "MainThread")]


def test_control_a_collection_in_a_background_thread_does_destroy_them_there(qapp):
    """Without the rule above the fault is real: whatever thread collects destroys the window thread's Qt
    objects in a cycle. (Objects with no running timer, so destroying them there does no harm here.)"""
    gc.collect()
    where = []
    _garbage_in_a_cycle(where, timer=False)
    _in_worker(gc.collect)
    assert sorted(where) == [("QAction", "radnik"), ("QObject", "radnik")]


def test_windows_left_open_are_collected_on_the_main_thread_before_deletion(qapp, monkeypatch):
    """conftest._delete_windows_left_open collects fully, on the main thread, right before it deletes the windows
    that are WINDOW_AGE_S old."""
    from PySide6.QtWidgets import QWidget
    calls = []
    real = conftest._collect_here
    monkeypatch.setattr(conftest, "_collect_here", lambda full=False: (calls.append(
        (full, threading.current_thread().name)), real(full)))
    w = QWidget()
    w.show()
    # only this window is old enough; the hidden windows of earlier tests keep their own time
    monkeypatch.setattr(conftest, "_left_open", {id(w): (time.monotonic() - conftest.WINDOW_AGE_S - 1, w)})
    gone = []
    w.destroyed.connect(lambda *_a: gone.append(calls[:]))
    conftest._delete_windows_left_open(qapp)
    assert gone == [[(True, "MainThread")]], gone     # collected fully on the main thread, then deleted
