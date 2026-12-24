"""PR B of the speed review (6 Dec 2026), "background work yields": slide-label OCR on two threads and in background
mode (never paused), Tesseract below normal priority, the time per slide in the log; the dictation models loaded on
first use and unloaded after 20 minutes, the live pass on half the cores; reminders written once per (case, rule);
the start-of-day backup in a worker thread with a stepped copy."""
import os
import sqlite3
import subprocess
import threading
import time
import zipfile
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import background, ocr, storage  # noqa: E402
from sinoptik import dictation as d  # noqa: E402
from sinoptik import reminders as R  # noqa: E402
from sinoptik import slides as S  # noqa: E402
from sinoptik.backup import PART, BackupError, BackupManager, _drop_old_parts  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "machine_dir", lambda: tmp_path / "programdata")


def _wait(pred, timeout=30.0):
    end = time.monotonic() + timeout
    while not pred():
        if time.monotonic() > end:
            raise AssertionError("isteklo vreme")
        time.sleep(0.02)


# ================================================================ finding 4: OCR and indexing
def test_windows_calls_are_harmless_elsewhere():
    with background.thread_background() as on:
        if os.name != "nt":
            assert on is False
    if os.name != "nt":
        assert background.process_background() is False and background.state["process"] is False
    flags = background.low_priority_flags()
    assert isinstance(flags, int)
    if os.name == "nt":
        assert flags & subprocess.BELOW_NORMAL_PRIORITY_CLASS and flags & subprocess.CREATE_NO_WINDOW
    else:
        assert flags == 0


def test_slide_times_line_says_seconds_per_slide():
    line = background.slide_times_line("bez prozora", 4, 10.0, 4.5)
    assert line == "Nalepnice preparata (bez prozora): pročitano 4 za 10.0 s, 2.5 s po preparatu (najduže 4.5 s)"


def test_rapidocr_gets_two_threads_instead_of_every_core(monkeypatch):
    assert ocr.RAPID_PARAMS["EngineConfig.onnxruntime.intra_op_num_threads"] == 2
    assert ocr.RAPID_PARAMS["EngineConfig.onnxruntime.inter_op_num_threads"] == 1
    assert ocr.RAPID_PARAMS["Global.log_level"] == "error"
    got = {}
    import rapidocr

    class Fake:
        def __init__(self, params=None):
            got["params"] = params
    monkeypatch.setattr(rapidocr, "RapidOCR", Fake)
    e = ocr.RapidEngine()
    e._load()
    assert got["params"] == ocr.RAPID_PARAMS and e._kind == "v3"


def test_tesseract_starts_below_normal_priority(monkeypatch):
    seen = {}

    def run(args, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(args, 0, b"", b"")
    monkeypatch.setattr(subprocess, "run", run)
    ocr.TesseractEngine(exe="tesseract")._run(["--version"])
    assert seen["creationflags"] == background.low_priority_flags()


class _FakeIndex:
    def __init__(self, todo):
        self._todo, self.recorded = todo, []

    def todo(self, listing, root):
        return self._todo, [], []

    def record_read(self, key, read):
        self.recorded.append(key)


def test_index_new_notes_the_time_of_each_slide(tmp_path, monkeypatch):
    slides = [(tmp_path / f"s{i}.mrxs", 1.0) for i in range(3)]
    monkeypatch.setattr(S, "list_slides", lambda root: ([], True))
    monkeypatch.setattr(S, "read_slide", lambda p, ocr_, second=None: S.SlideRead(reason="x"))
    idx, times = _FakeIndex(slides), []
    assert S.index_new(idx, tmp_path, object(), times=times) == 3
    assert len(times) == 3 and all(t >= 0 for t in times) and len(idx.recorded) == 4
    assert S.index_new(_FakeIndex(slides), tmp_path, object()) == 3          # without the list: as before


def test_open_programs_slide_pass_runs_in_background_mode_and_logs_the_time(tmp_path, monkeypatch, qapp):
    from sinoptik.ui import slides as US
    state, lines = [], []

    class Mode:
        def __enter__(self):
            state.append("in")
            return False

        def __exit__(self, *a):
            state.append("out")
    monkeypatch.setattr(background, "thread_background", Mode)
    monkeypatch.setattr(US.opening, "log", lines.append)
    monkeypatch.setattr(S, "list_slides", lambda root: ([(tmp_path / "a.mrxs", 1.0)], True))
    monkeypatch.setattr(S, "plan", lambda known, listing, root: ([(tmp_path / "a.mrxs", 1.0)], [], []))

    def read(p, engine, second=None):
        assert state == ["in"]                                    # the label is read in background mode
        return S.SlideRead(reason="x")
    monkeypatch.setattr(S, "read_slide", read)
    sig = US._IndexSignals()
    done = []
    sig.done.connect(lambda n, err: done.append((n, err)))
    US.IndexJob(str(tmp_path), {}, sig).run()
    qapp.processEvents()
    assert state == ["in", "out"] and done == [(1, "")]
    assert len(lines) == 1 and lines[0].startswith("Nalepnice preparata (program): pročitano 1 za ")


def test_headless_indexers_pass_logs_the_time_per_slide(tmp_path, monkeypatch):
    from sinoptik import indexshare as X

    class Index:
        def sync_manual(self):
            pass

        def sync_third(self):
            return {}

        def sync_orders(self, root):
            return {}

        def counts(self):
            return {"indexed": 2, "ocr": 2, "manual": 0, "unread": 0}

        def third_counts(self):
            return {"waiting": 0, "check": 0}

    def index_new(index, root, engine, limit=None, stop=None, second=None, times=None):
        times += [1.0, 3.0]
        return 2
    monkeypatch.setattr(S, "index_new", index_new)
    ix = X.Indexer.__new__(X.Indexer)
    lines = []
    ix.log, ix.who, ix.last = lines.append, "bez prozora", {}
    ix._engines_ready, ix._engine, ix._second = True, None, None
    ix._slide_index = lambda kind=None: Index()
    info = ix.slide_pass(str(tmp_path))
    assert info["read"] == 2
    assert lines == ["Nalepnice preparata (bez prozora): pročitano 2 za 4.0 s, 2.0 s po preparatu (najduže 3.0 s)"]


# ================================================================ finding 8: dictation
def test_live_pass_uses_half_the_cores_and_the_final_pass_all_but_one(monkeypatch):
    monkeypatch.setattr(os, "cpu_count", lambda: 8)
    assert d.cpu_threads(live=True) == 4 and d.cpu_threads() == 7
    monkeypatch.setattr(os, "cpu_count", lambda: 1)
    assert d.cpu_threads(live=True) == 1 and d.cpu_threads() == 1


def _models(tmp_path, monkeypatch, clock):
    for name in (d.FINAL_MODEL, d.LIVE_MODEL):
        (tmp_path / name).mkdir()
        (tmp_path / name / "model.bin").write_bytes(b"x")
        (tmp_path / name / "config.json").write_text("{}")
    loads = []

    def load(path, device=None, threads=None):
        loads.append((Path(path).name, threads))
        return object(), "cpu"
    monkeypatch.setattr(d, "load_whisper", load)
    m = d.Models(tmp_path, final_name=d.FINAL_MODEL, clock=clock, idle_unload=d.IDLE_UNLOAD)
    return m, loads


def test_models_load_on_first_use_and_unload_after_twenty_quiet_minutes(tmp_path, monkeypatch):
    now = [1000.0]
    m, loads = _models(tmp_path, monkeypatch, lambda: now[0])
    monkeypatch.setattr(d, "IDLE_CHECK", 3600.0)                  # the watcher thread stays asleep in this test
    assert not m.loaded and not m.ready.is_set() and loads == []
    m.start()
    assert m.ready.wait(10) and m.loaded and m.error is None
    live_threads = d.cpu_threads(live=True)
    assert (d.LIVE_MODEL, live_threads) in loads and (d.FINAL_MODEL, None) in loads
    now[0] += 19 * 60
    assert not m.unload_if_idle()                                 # 19 minutes: stays
    m.session_started()                                           # a dictation running holds them
    now[0] += 30 * 60
    assert not m.unload_if_idle()
    m.session_ended()
    now[0] += 20 * 60 + 1
    with m._lock:                                                 # a transcription running: never under it
        assert not m.unload_if_idle()
    assert m.unload_if_idle()
    assert not m.loaded and not m.ready.is_set() and not m._started
    m.start()                                                     # the next dictation loads them again
    assert m.ready.wait(10) and m.loaded and len(loads) == 4


def test_watcher_unloads_by_itself(tmp_path, monkeypatch):
    now = [0.0]
    m, _ = _models(tmp_path, monkeypatch, lambda: now[0])
    monkeypatch.setattr(d, "IDLE_CHECK", 0.05)
    m.idle_unload = 4.0                                           # sleeps max(1, 4/4) = 1 s between checks
    m.start()
    assert m.ready.wait(10)
    now[0] += 5.0
    _wait(lambda: not m.loaded, 15)
    assert not m._started


class _FakeModels:
    def __init__(self):
        self.ready = threading.Event()
        self.error = None
        self.starts = 0
        self.sessions = 0

    def start(self):
        self.starts += 1

    def session_started(self):
        self.sessions += 1

    def session_ended(self):
        self.sessions -= 1

    def transcribe(self, audio, final, prompt):
        return "tekst"


class _Stream:
    def __init__(self, callback):
        self.callback = callback

    def start(self):
        self.callback(np.full((d.SAMPLE_RATE, 1), 0.1, dtype="float32"), d.SAMPLE_RATE, None, None)

    def stop(self):
        pass

    def close(self):
        pass


def test_first_dictation_records_while_the_model_loads_and_keeps_the_first_words():
    m, final = _FakeModels(), []
    s = d.Session(m, lambda t: None, final.append, pytest.fail, prompt="p", stream_factory=_Stream)
    s.start()                                                     # the model is not ready yet
    assert m.starts == 1 and m.sessions == 1
    s.stop()
    time.sleep(0.2)
    assert final == [] and m.sessions == 1                        # waits for the model, keeps the session
    m.ready.set()
    _wait(lambda: final)
    assert final == ["tekst"] and len(s.final_audio) == d.SAMPLE_RATE and m.sessions == 0


def test_cancelled_dictation_lets_the_models_go():
    m = _FakeModels()
    s = d.Session(m, lambda t: None, lambda t: None, lambda t: None, prompt="p", stream_factory=_Stream)
    s.start()
    s.cancel()
    s.cancel()
    assert m.sessions == 0


def test_dictation_bar_loads_models_on_focus_or_press_not_when_built(qapp):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QFocusEvent
    from PySide6.QtWidgets import QApplication, QPlainTextEdit
    from sinoptik.ui.dictation import DictationBar

    class Manual:
        def __init__(self, *a):
            pass

        def start(self):
            pass

        def cancel(self):
            pass
    edit = QPlainTextEdit()
    m = _FakeModels()
    bar = DictationBar(edit, models=m, session_factory=Manual, status=d.Status(True, "ok"))
    assert m.starts == 0                                          # building the form loads nothing
    QApplication.sendEvent(edit, QFocusEvent(QEvent.FocusIn))
    assert m.starts == 1
    bar.start()                                                   # pressing „Diktiraj” asks again (no-op if loaded)
    assert m.starts == 2 and bar.state == "recording"
    assert "Učitavam model" in bar.label.text()                   # the existing loading state is shown
    m.ready.set()
    bar._poll_loading()
    assert bar.label.text().startswith("Govorite")


def test_disabled_dictation_never_loads(qapp):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QFocusEvent
    from PySide6.QtWidgets import QApplication, QPlainTextEdit
    from sinoptik.ui.dictation import DictationBar
    edit = QPlainTextEdit()
    m = _FakeModels()
    DictationBar(edit, models=m, status=d.Status(False, "Nema Whisper modela."))
    QApplication.sendEvent(edit, QFocusEvent(QEvent.FocusIn))
    assert m.starts == 0


# ================================================================ finding 10: reminders written once
def test_reminders_are_written_once_per_case_and_rule(tmp_path, protocols):
    db = CaseDB(tmp_path / "r.db", protocols)
    p = protocols["colorectal_res"]
    a = {"histologic_type": "adeno"}
    cid = db.save(None, {"case_number": "500/26", "patient_id": "P-1", "pathologist": ""}, p, a, "t")
    st = R.states(db.conn, cid, "P-1", "colorectal_res", a)
    assert st
    writes = []
    db.conn.set_trace_callback(lambda sql: writes.append(sql) if sql.lstrip().upper().startswith(
        ("INSERT", "UPDATE", "BEGIN")) else None)
    written: set = set()
    R.remember(db.conn, cid, st, written)
    first = len(writes)
    assert first and (cid, st[0]["rule"]["id"]) in written and R.records(db.conn, cid)[0]["shown_at"]
    for _ in range(5):                                            # typing pauses: nothing more is written
        R.remember(db.conn, cid, R.states(db.conn, cid, "P-1", "colorectal_res", a), written)
    assert len(writes) == first
    R.remember(db.conn, cid, R.states(db.conn, cid, "P-1", "colorectal_res", a))   # without the set: as before
    assert len(writes) > first
    db.conn.set_trace_callback(None)


# ================================================================ finding 10: backup in a worker thread
def _db(tmp_path, protocols, n=3):
    db = CaseDB(tmp_path / "baza" / "s.db", protocols)
    p = protocols["anus"]
    for i in range(n):
        db.save(None, {"case_number": f"{i + 1}/26", "patient_id": f"P{i}"}, p, {}, "t")
    return db


def test_stepped_copy_is_complete_and_gives_up_instead_of_one_step(tmp_path):
    """Group 7 (F2/R9): a stepped copy that keeps starting over gives up after its time limit; it is never finished
    in one step (that would hold the database while colleagues save)."""
    src = sqlite3.connect(tmp_path / "a.db", check_same_thread=False)
    src.execute("CREATE TABLE t (x)")
    src.executemany("INSERT INTO t VALUES (randomblob(4000))", [()] * 600)
    src.commit()
    other = sqlite3.connect(tmp_path / "a.db", check_same_thread=False)
    out = sqlite3.connect(tmp_path / "b.db")
    assert storage.backup_into(src, out, pages=50, pause=0) == 0          # nobody writes: no restart
    assert out.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 600
    out.close()
    calls = {"n": 0}
    one_step = []
    real = sqlite3.Connection.backup

    class Busy:                                                   # another computer saves at every step
        def __getattr__(self, name):
            return getattr(src, name)

        def backup(self, target, **kw):
            if not kw.get("pages"):
                one_step.append(1)
            prog = kw.get("progress")
            if prog is not None:
                def p(status, remaining, total):
                    calls["n"] += 1
                    other.execute("INSERT INTO t VALUES (1)")
                    other.commit()
                    prog(status, remaining, total)
                kw["progress"] = p
            return real(src, target, **kw)
    out = sqlite3.connect(tmp_path / "c.db")
    with pytest.raises(storage.CopyGaveUp) as e:
        storage.backup_into(Busy(), out, pages=50, pause=0, give_up_s=0.5)
    assert e.value.restarts > 3 and calls["n"] > 0 and not e.value.stopped and "zauzeta" in str(e.value)
    assert not one_step


def test_background_backup_is_a_checked_complete_copy(tmp_path, protocols):
    db = _db(tmp_path, protocols)
    bm = BackupManager(db, tmp_path / "bak")
    got, threads = [], []
    assert bm.start_background("auto", on_done=lambda r: (got.append(r), threads.append(threading.current_thread())))
    assert not bm.start_background("auto")                        # one at a time
    assert bm.wait(60) and not bm.busy
    rec = got[0]
    assert isinstance(rec, dict) and rec["ok"] == 1 and rec["cases"] == 3 and threads[0] is not threading.main_thread()
    z = Path(rec["file"])
    assert z.is_file() and zipfile.ZipFile(z).testzip() is None and not list(z.parent.glob(f"*{PART}"))
    assert not bm.needed() and bm.last_good() is not None         # recorded in the shared table as before
    assert db.setting("backup_lock") is None


def test_run_while_the_worker_copies_waits_and_makes_no_second_copy(tmp_path, protocols, monkeypatch):
    db = _db(tmp_path, protocols)
    bm = BackupManager(db, tmp_path / "bak")
    gate = threading.Event()
    real = storage.copy_database

    def slow(*a, **kw):
        gate.wait(10)
        return real(*a, **kw)
    monkeypatch.setattr(storage, "copy_database", slow)
    bm.start_background("auto")
    assert bm.busy
    threading.Timer(0.3, gate.set).start()
    rec = bm.run("auto")                                           # closing the window: waits for the worker
    assert rec["ok"] == 1 and len(list((tmp_path / "bak").glob("sinoptik_*.zip"))) == 1


def test_failed_background_backup_is_reported(tmp_path, protocols, monkeypatch):
    db = _db(tmp_path, protocols)
    bm = BackupManager(db, tmp_path / "bak")

    def broken(*a, **kw):
        raise storage.StorageError("disk pun")
    monkeypatch.setattr(storage, "copy_database", broken)
    got = []
    bm.start_background("auto", on_done=got.append)
    bm.wait(30)
    assert isinstance(got[0], BackupError) and "disk pun" in str(got[0]) and bm.needed()
    assert not list((tmp_path / "bak").glob("sinoptik_*.zip*")) and db.setting("backup_lock") is None


def test_cut_short_zip_never_looks_like_a_backup(tmp_path, protocols, monkeypatch):
    db = _db(tmp_path, protocols)
    bm = BackupManager(db, tmp_path / "bak")
    real = zipfile.ZipFile.write

    def cut(self, *a, **kw):
        real(self, *a, **kw)
        raise OSError("računar ugašen")
    monkeypatch.setattr(zipfile.ZipFile, "write", cut)
    with pytest.raises(BackupError, match="računar ugašen"):           # group 7: a message, and the try is recorded
        bm.run("auto")
    assert not list((tmp_path / "bak").glob("sinoptik_*.zip")) and bm.list() == []
    assert bm.last_failure()["message"].startswith("upis u folder nije uspeo")
    old = tmp_path / "bak" / f"sinoptik_2026-01-01_0100.zip{PART}"
    old.write_bytes(b"pola")
    os.utime(old, (time.time() - 3 * 3600,) * 2)
    fresh = tmp_path / "bak" / f"sinoptik_2026-01-02_0100.zip{PART}"
    fresh.write_bytes(b"u toku")
    _drop_old_parts(tmp_path / "bak")
    assert not old.exists() and fresh.exists()


class _Win:
    def __init__(self, backups):
        from PySide6.QtWidgets import QLabel, QStatusBar
        self.backups, self.backup_label, self._bar = backups, QLabel(), QStatusBar()
        self.updates = 0

    def statusBar(self):
        return self._bar

    def _update_backup_label(self):
        self.updates += 1


def test_window_stays_usable_and_hears_the_result(tmp_path, protocols, qapp, monkeypatch):
    from sinoptik.ui import backup_worker as W
    db = _db(tmp_path, protocols)
    gate = threading.Event()
    real = storage.copy_database

    def slow(*a, **kw):
        gate.wait(10)
        return real(*a, **kw)
    monkeypatch.setattr(storage, "copy_database", slow)
    win = _Win(BackupManager(db, tmp_path / "bak"))
    assert W.run_auto(win)
    assert win.backup_label.text() == W.BUSY_TEXT and win.updates == 0     # returned at once: the copy runs on
    gate.set()
    win.backups.wait(60)
    _wait(lambda: (qapp.processEvents(), win.updates)[1] == 1)
    assert win._bar.currentMessage() == "" and not win.backups.needed()
    assert not W.run_auto(win) and win.updates == 2                # not needed any more: only the label


def test_window_shows_a_failed_background_backup(tmp_path, protocols, qapp, monkeypatch):
    from sinoptik.ui import backup_worker as W
    db = _db(tmp_path, protocols)

    def broken(*a, **kw):
        raise storage.StorageError("disk pun")
    monkeypatch.setattr(storage, "copy_database", broken)
    win = _Win(BackupManager(db, tmp_path / "bak"))
    assert W.run_auto(win)
    win.backups.wait(30)
    _wait(lambda: (qapp.processEvents(), win.updates)[1] == 1)
    assert "disk pun" in win._bar.currentMessage()


def test_workstation_makes_no_copy(tmp_path, protocols, qapp):
    from sinoptik.ui import backup_worker as W
    db = _db(tmp_path, protocols)
    win = _Win(BackupManager(db, tmp_path / "bak", active=False))
    assert not W.run_auto(win) and win.updates == 1 and not win.backups.busy


def test_main_window_start_of_day_backup_goes_through_the_worker(monkeypatch):
    from sinoptik.ui import backup_worker as W
    from sinoptik.ui.main_window import MainWindow
    seen = []
    monkeypatch.setattr(W, "run_auto", seen.append)
    win = object()
    MainWindow.auto_backup(win)
    assert seen == [win]
