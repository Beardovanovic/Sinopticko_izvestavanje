"""Code review of v0.152.1 (22 Dec 2026), fix group 1, third B: background jobs and the error hook.

C61 an error in a background job reached the error box from the job's thread and could close the program;
C53 one half-written slide file stopped slide indexing and index publishing for everybody;
C55 one unreadable label picture blocked the third-reading queue; transport errors of the model ended its thread;
C7  the modes without a window (nightly backup, indexing, training) could fail without a line in the log;
C15 the weekly readable export could stop every backup of an encrypted database;
C8  a failing timer opened one error box per tick.
The checks are the review's test programs (pregled-koda/skripte: thread_hook.py, poison_slide.py, misc_checks2.py)
turned into tests. All data is made up."""
import http.server
import io
import json
import os
import shutil
import sqlite3
import threading
import time
import warnings
import zipfile
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import errorhook, ocr3, storage  # noqa: E402
from sinoptik import mrxs as M  # noqa: E402
from sinoptik import slides as S  # noqa: E402
from sinoptik.backup import BackupManager, read_report_export  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OLD = time.time() - 3600                  # a slide the scanner finished an hour ago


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


@pytest.fixture
def hook(monkeypatch):
    """errorhook with a log in a list and boxes counted (with the thread each was opened in); the real hooks of
    the interpreter are restored afterwards."""
    import sys
    saved = (sys.excepthook, threading.excepthook)
    errorhook._reset_for_tests()
    lines, boxes = [], []
    errorhook._S.show_box = lambda text: boxes.append((text, threading.current_thread() is threading.main_thread()))
    yield lines, boxes
    sys.excepthook, threading.excepthook = saved
    errorhook._reset_for_tests()


def _pump(qapp, until, timeout=10.0):
    end = time.monotonic() + timeout
    while not until():
        if time.monotonic() > end:
            raise AssertionError("isteklo vreme")
        qapp.processEvents()
        time.sleep(0.01)


# ================================================================ C61, C8: the error hook
def test_an_error_in_a_pool_job_is_logged_and_shown_from_the_windows_thread(qapp, hook):
    from PySide6.QtCore import QRunnable, QThreadPool
    lines, boxes = hook
    errorhook.install(qapp, log=lines.append)

    class Job(QRunnable):
        def run(self):
            raise AttributeError("'FileDataset' object has no attribute 'PixelData'")
    pool = QThreadPool()
    pool.start(Job())
    assert pool.waitForDone(5000)
    assert lines and "AttributeError" in lines[0] and "Traceback" in lines[0]     # logged in the job's thread
    assert boxes == []                                                           # never a box in the pool
    _pump(qapp, lambda: boxes)
    assert len(boxes) == 1 and boxes[0][1] is True and "PixelData" in boxes[0][0]  # the window's thread


def test_threading_errors_go_through_the_same_hook(qapp, hook):
    lines, boxes = hook
    errorhook.install(qapp, log=lines.append)
    t = threading.Thread(target=lambda: 1 / 0, name="probna-nit")
    t.start()
    t.join()
    assert any("ZeroDivisionError" in x and "probna-nit" in x for x in lines)
    _pump(qapp, lambda: boxes)
    assert len(boxes) == 1 and boxes[0][1] is True


def test_a_failing_timer_shows_one_box_and_logs_the_traceback_once(qapp, hook):
    from PySide6.QtCore import QTimer
    lines, boxes = hook
    errorhook.install(qapp, log=lines.append)
    ticks = []

    def tick():
        ticks.append(1)
        raise sqlite3.OperationalError(f"database is locked ({len(ticks)})")   # message changes, place does not
    timer = QTimer()
    timer.timeout.connect(tick)
    timer.start(5)
    _pump(qapp, lambda: len(ticks) >= 8)
    timer.stop()
    assert len(boxes) == 1                                                       # C8: not one box per tick
    assert sum("Traceback" in x for x in lines) == 1 and len(lines) <= 2


def test_a_second_error_while_the_box_is_open_opens_no_box_inside_it(qapp, hook):
    lines, boxes = hook
    errorhook.install(qapp, log=lines.append)

    def box(text):
        boxes.append(text)
        try:                                     # the box's own event loop: another error meanwhile
            raise KeyError("drugi")
        except KeyError as e:
            errorhook.handle(type(e), e, e.__traceback__)
    errorhook._S.show_box = box
    try:
        raise ValueError("prvi")
    except ValueError as e:
        errorhook.handle(type(e), e, e.__traceback__)
    assert len(boxes) == 1 and any("KeyError" in x for x in lines)


def test_repeats_are_counted_and_logged_short_now_and_then(hook, monkeypatch):
    lines, _ = hook
    errorhook._S.log = lines.append
    clock = [1000.0]
    monkeypatch.setattr(errorhook.time, "monotonic", lambda: clock[0])

    def fail():
        try:
            raise OSError("share away")
        except OSError as e:
            return errorhook.record(type(e), e, e.__traceback__, "test")
    assert fail() is True and fail() is False and len(lines) == 1
    clock[0] += errorhook.REPEAT_LOG_SECONDS + 1
    assert fail() is False and len(lines) == 2 and "ponovljena 2" in lines[1] and "Traceback" not in lines[1]


# ================================================================ C61: the jobs themselves
def test_slide_index_job_always_says_done_even_when_something_breaks(qapp, hook, monkeypatch, tmp_path):
    from sinoptik.ui import slides as US
    lines, _ = hook
    errorhook._S.log = lines.append
    monkeypatch.setattr(S, "list_slides", lambda root: ([(tmp_path / "a", 1.0)], True))
    monkeypatch.setattr(S, "plan", lambda known, listing, root: ([(tmp_path / "a", 1.0)], [], []))

    def boom(p, engine, second=None):
        raise RuntimeError("neočekivano")
    monkeypatch.setattr(S, "read_slide", boom)
    sig = US._IndexSignals()
    done = []
    sig.done.connect(lambda n, err: done.append((n, err)))
    US.IndexJob(str(tmp_path), {}, sig).run()                 # nothing raised into the pool's thread
    qapp.processEvents()
    assert done == [(0, "RuntimeError: neočekivano")] and any("RuntimeError" in x for x in lines)


def test_thumbnail_job_skips_a_slide_that_breaks_and_shows_the_others(qapp, hook, monkeypatch, tmp_path):
    from sinoptik.ui import slides as US
    from PySide6.QtGui import QImage
    lines, _ = hook
    errorhook._S.log = lines.append
    slides = [S.Slide(f"slide-{i}", tmp_path / f"s{i}", None, None, None, "ocr", False) for i in range(3)]

    def thumb(path, cache, turned, size):
        if path.name == "s1":
            raise AttributeError("oštećen")
        img = QImage(4, 4, QImage.Format_RGB888)
        img.fill(0)
        return img
    monkeypatch.setattr(US, "slide_thumbnail", thumb)
    sig = US._ThumbSignals()
    got = []
    sig.thumb.connect(lambda token, i, img: got.append(i))
    US._ThumbJob(1, slides, None, sig).run()
    qapp.processEvents()
    assert got == [0, 2] and any("AttributeError" in x for x in lines)


def test_preview_job_sends_every_picture_slot_whatever_breaks(qapp, hook, monkeypatch, tmp_path):
    from sinoptik.ui import slides as US
    _lines, _ = hook

    def broken(*a, **kw):
        raise IndexError("pločica")
    monkeypatch.setattr(US, "scan_image", broken)
    monkeypatch.setattr(S, "read_image", broken)
    sig = US._PreviewSignals()
    kinds, details = [], []
    sig.image.connect(lambda token, kind, img: kinds.append(kind))
    sig.details.connect(lambda token, rows: details.append(rows))
    (tmp_path / "s").mkdir()
    US._PreviewJob(1, tmp_path / "s", sig).run()
    qapp.processEvents()
    assert kinds == [k for k, _ in US.PREVIEW_IMAGES] and details


def test_photo_job_failure_is_shown_in_the_panel_not_raised(qapp, hook, monkeypatch, tmp_path):
    from sinoptik.ui import photos as UP
    lines, _ = hook
    errorhook._S.log = lines.append

    def broken(*a, **kw):
        raise PermissionError("pristup odbijen")
    monkeypatch.setattr(UP.P, "find_photos", broken)
    monkeypatch.setattr(UP.P, "find_all", broken)
    panel = UP.PhotoPanel(cache_dir=tmp_path / "keš")
    panel.root = str(tmp_path)
    panel.case_number = "10926/26"
    job = UP._Job(panel._token, str(tmp_path), "10926/26", panel._sig, cache=tmp_path / "keš")
    job.run()
    qapp.processEvents()
    assert "ne mogu da se pročitaju" in panel.head.text() and "pristup odbijen" in panel.head.text()
    assert any("PermissionError" in x for x in lines)
    panel.deleteLater()


# ================================================================ C53: damaged slide files
def _jpeg() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (200, 100), "white").save(buf, "JPEG", quality=90)
    return buf.getvalue()


def _dicom_label(path: Path) -> None:
    from pydicom.dataset import Dataset, FileMetaDataset
    from pydicom.encaps import encapsulate
    from pydicom.uid import JPEGBaseline8Bit, generate_uid
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = "1.2.840.10008.5.1.4.1.1.77.1.6"
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = JPEGBaseline8Bit
    ds = Dataset()
    ds.file_meta = meta
    ds.SOPClassUID, ds.SOPInstanceUID = meta.MediaStorageSOPClassUID, meta.MediaStorageSOPInstanceUID
    ds.ImageType = ["ORIGINAL", "PRIMARY", "LABEL", "NONE"]
    ds.Rows, ds.Columns, ds.SamplesPerPixel = 100, 200, 3
    ds.BitsAllocated = ds.BitsStored = 8
    ds.HighBit, ds.PixelRepresentation = 7, 0
    ds.PhotometricInterpretation = "YBR_FULL_422"
    ds.NumberOfFrames = "1"
    ds.PixelData = encapsulate([_jpeg()])
    ds["PixelData"].is_undefined_length = True
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ds.save_as(str(path), enforce_file_format=True, implicit_vr=False, little_endian=True)


def _age(folder: Path, when: float = OLD) -> None:
    for p in [folder, *folder.rglob("*")]:
        os.utime(p, (when, when))


def _cut_variants(tmp_path) -> list[Path]:
    """Label files as a scanner leaves them while it writes, and broken ones (the review's poison_slide.py)."""
    good = tmp_path / "good.dcm"
    _dicom_label(good)
    raw = good.read_bytes()
    pix = raw.find(b"\xe0\x7f\x10\x00")
    out = []
    for i, data in enumerate((raw[:pix + 12 + (len(raw) - pix) // 2], raw[:pix + 12], raw[:len(raw) - 10],
                              raw[:pix + 12] + b"\0" * (len(raw) - pix - 12))):
        d = tmp_path / "pokvareni" / f"slide-2026-12-0{i + 1}T10-00-00-R1-S1"
        d.mkdir(parents=True)
        (d / "2").write_bytes(data)
        out.append(d)
    for i, text in enumerate(("[GENERAL]\nSLIDE_ID = abc\n[HIERARCHICAL]\nNONHIER_COUNT = x\n",
                              "[GENERAL]\nSLIDE_ID = abc\n[HIERARCHICAL]\nNONHIER_COUNT = 1\n"
                              "NONHIER_0_NAME = Scan data layer\nNONHIER_0_COUNT = tri\n")):
        d = tmp_path / "pokvareni" / f"mrxs{i}"
        d.mkdir(parents=True)
        (d / "Slidedat.ini").write_text(text)
        out.append(d)
    return out


def ocr_(jpeg, upside_down=False):
    return ["10926/26", "000002"]


def test_a_cut_or_broken_slide_file_is_a_reason_never_an_exception(tmp_path):
    for d in _cut_variants(tmp_path):
        r = S.read_slide(d, ocr_)
        assert r.reason and r.reason.startswith("nalepnica ne može da se pročita") and r.damaged, d.name
        assert S.slide_details(d)                              # the preview window's rows: never raises
        assert S.scan_tiles(d) is None


def test_mrxs_readers_turn_broken_values_into_slide_format_errors(tmp_path):
    d = _cut_variants(tmp_path)[-2]
    for call in (lambda: M.read_associated(d, M.LABEL), lambda: M.scan_levels(d), lambda: M.scan_tiles(d)):
        with pytest.raises(M.SlideFormatError):
            call()


def test_one_broken_slide_does_not_stop_the_pass_and_is_listed(tmp_path):
    root = tmp_path / "skener"
    names = ["slide-2026-12-03T10-00-00-R1-S3", "slide-2026-12-02T10-00-00-R1-S2", "slide-2026-12-01T10-00-00-R1-S1"]
    for n in names:
        (root / n).mkdir(parents=True)
        _dicom_label(root / n / "2")
    middle = root / names[1] / "2"
    middle.write_bytes(middle.read_bytes()[:-10])               # still being written … but an hour ago
    _age(root)
    idx = S.SlideIndex(sqlite3.connect(tmp_path / "idx.db"))
    assert S.index_new(idx, root, ocr_) == 3                    # the older slide behind it is read as well
    known = idx.known()
    assert [known[n][1] for n in names] == ["ok", "failed", "ok"]
    failed = idx.failed_list()
    assert [f for f, _ in failed] == [names[1]] and "ne može da se pročita" in failed[0][1]
    assert S.index_new(idx, root, ocr_) == 1                    # tried again at the next pass, the rest is done
    _dicom_label(middle)                                        # the scanner finished it
    _age(root)
    assert S.index_new(idx, root, ocr_) == 1 and idx.known()[names[1]][1] == "ok" and idx.failed_list() == []


def test_a_slide_still_being_written_is_left_for_the_next_pass_without_a_mark(tmp_path):
    root = tmp_path / "skener"
    d = root / "slide-2026-12-02T10-00-00-R1-S2"
    d.mkdir(parents=True)
    _dicom_label(d / "2")
    (d / "2").write_bytes((d / "2").read_bytes()[:-10])         # written just now
    idx = S.SlideIndex(sqlite3.connect(tmp_path / "idx.db"))
    assert S.recently_changed(d)
    assert S.index_new(idx, root, ocr_) == 0 and d.name not in idx.known()
    _age(root)
    assert not S.recently_changed(d) and S.index_new(idx, root, ocr_) == 1 and idx.known()[d.name][1] == "failed"


def test_a_damaged_slide_is_logged_once_however_many_passes(tmp_path, hook):
    lines, _ = hook
    errorhook._S.log = lines.append
    d = _cut_variants(tmp_path)[0]
    for _ in range(3):
        S.read_slide(d, ocr_)
    assert len([x for x in lines if d.name in x]) == 1


def test_headless_pass_goes_on_to_third_reading_orders_and_publishing_after_an_error(tmp_path, hook):
    from sinoptik import indexshare as X
    lines, _ = hook
    errorhook._S.log = lines.append
    calls = []

    class Index:
        def sync_manual(self):
            calls.append("manual")

        def sync_third(self):
            calls.append("third")
            return {"taken": 1}

        def sync_orders(self, root):
            calls.append("orders")
            return {"created": 2}

        def counts(self):
            return {"indexed": 2, "ocr": 2, "manual": 0, "unread": 0}

        def third_counts(self):
            return {"waiting": 0, "check": 0}
    ix = X.Indexer.__new__(X.Indexer)
    said = []
    ix.log, ix.who, ix.last, ix.said = said.append, "bez prozora", {}, {}
    ix._engines_ready, ix._engine, ix._second = True, None, None
    ix._slide_index = lambda kind=None: Index()
    real = S.index_new
    try:
        S.index_new = lambda *a, **kw: (_ for _ in ()).throw(sqlite3.OperationalError("database is locked"))
        info = ix.slide_pass(str(tmp_path))
    finally:
        S.index_new = real
    assert calls == ["manual", "third", "orders"] and info["third_taken"] == 1 and info["orders_new"] == 2
    assert any("database is locked" in x for x in said) and any("Traceback" in x for x in lines)


# ================================================================ C55: the third reading
NAMES = [f"slide-2026-12-0{i}T10-00-00-R1-S{i}" for i in range(1, 5)]


def _queue(tmp_path, monkeypatch, broken: str):
    shared = sqlite3.connect(":memory:", check_same_thread=False)
    shared.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    root = tmp_path / "skenovi"
    for n in NAMES:
        (root / n).mkdir(parents=True)
    ocr3.enqueue(shared, [(n, 1) for n in NAMES])
    good = _jpeg()
    monkeypatch.setattr(S, "read_image", lambda p, kind="LABEL": b"\xff\xd8 nije slika" if p.name == broken else good)
    return shared, root


def test_an_unreadable_label_picture_is_finished_with_the_error_and_the_queue_goes_on(tmp_path, monkeypatch):
    shared, root = _queue(tmp_path, monkeypatch, NAMES[1])

    def read(jpeg, upside_down=False):                    # what LocalServer.read_lines does first
        ocr3._small_jpeg(jpeg, upside_down)
        return ["10926/26", "000002"]
    w = ocr3.Worker(lambda: shared, lambda kind: str(root), host="JAK", server=ocr3.LocalServer(tmp_path),
                    read_lines=read)
    assert w.step(shared) == 3                            # the other three are read in the same batch
    rows = {r[0]: r for r in ocr3.readings_since(shared)}
    assert set(rows) == set(NAMES) and "slika ne može da se pročita" in rows[NAMES[1]][8]
    assert ocr3.counts(shared) == {"waiting": 0, "reading": 0}


def test_an_item_the_model_keeps_failing_on_is_finished_after_three_tries(tmp_path, monkeypatch):
    shared, root = _queue(tmp_path, monkeypatch, "")
    ocr3.taken(shared, [])
    shared.execute("DELETE FROM ocr3_queue WHERE item <> ?", (NAMES[0],))

    def broken(jpeg, upside_down=False):
        raise ocr3.ModelError("model je pao")
    w = ocr3.Worker(lambda: shared, lambda kind: str(root), host="JAK", server=ocr3.LocalServer(tmp_path),
                    read_lines=broken, log=lambda s: None)
    for _ in range(ocr3.MAX_ITEM_FAILURES - 1):
        with pytest.raises(ocr3.ModelError):
            w.step(shared)
        assert ocr3.counts(shared)["waiting"] == 1        # given back, tried again
    assert w.step(shared) == 0
    rows = ocr3.readings_since(shared)
    assert len(rows) == 1 and "model nije uspeo" in rows[0][8] and ocr3.counts(shared)["waiting"] == 0


class _Bad(http.server.BaseHTTPRequestHandler):
    mode = "json"

    def do_POST(self):
        if _Bad.mode == "drop":
            self.connection.close()
            return
        if _Bad.mode == "slow":
            time.sleep(1.0)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{ovo nije json")

    def log_message(self, *a):
        pass


@pytest.mark.parametrize("mode", ["json", "drop", "slow"])
def test_broken_answer_dropped_connection_and_timeout_of_the_model_are_model_errors(mode):
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Bad)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    _Bad.mode = mode
    try:
        with pytest.raises(ocr3.ModelError):
            ocr3._post(f"http://127.0.0.1:{srv.server_address[1]}/v1/chat/completions", {}, timeout=0.3)
    finally:
        srv.shutdown()
        srv.server_close()


def test_an_unexpected_error_does_not_end_the_reading_thread_silently(tmp_path, hook):
    lines, _ = hook
    errorhook._S.log = lines.append
    said, steps = [], []
    w = ocr3.Worker(lambda: sqlite3.connect(":memory:"), host="JAK", server=ocr3.LocalServer(tmp_path),
                    log=said.append)

    def step(conn):
        steps.append(1)
        if len(steps) >= 3:
            w.stop()
        raise RuntimeError("neočekivano")
    w.step = step
    w.run(idle=0.01)
    assert len(steps) == 3 and w.last_error == "RuntimeError: neočekivano"
    assert len([x for x in said if "neočekivana greška" in x]) == 1 and any("Traceback" in x for x in lines)


# ================================================================ C7: modes without a window
def test_a_mode_without_a_window_logs_any_error_and_ends_with_a_non_zero_code(hook):
    import sys
    lines, _ = hook

    def backup():
        raise MemoryError("disk pun")
    assert errorhook.run_windowless(backup, "rezervna kopija", log=lines.append) == 4
    assert "rezervna kopija" in lines[0] and "MemoryError" in lines[0] and "Traceback" in lines[0]
    t = threading.Thread(target=lambda: [][1], name="pozadina")       # a thread of that mode
    t.start()
    t.join()
    assert any("IndexError" in x and "pozadina" in x for x in lines)
    assert errorhook.run_windowless(lambda: 3, "x", log=lines.append) == 3
    assert sys.excepthook is not sys.__excepthook__


def test_every_mode_without_a_window_goes_through_the_wrapper():
    import ast
    tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
    flags = {"--backup", "--provera", "--obuka-diktata", "--obuka-organa", "--indeksiranje"}
    seen = set()
    for node in main.body:                       # every `if "--x" in sys.argv:` returns windowless(...)
        if isinstance(node, ast.If) and isinstance(node.test, ast.Compare) and \
                isinstance(node.test.left, ast.Constant) and str(node.test.left.value).startswith("--"):
            ret = node.body[-1]
            assert isinstance(ret, ast.Return) and ast.unparse(ret.value).startswith("windowless("), \
                node.test.left.value
            seen.add(node.test.left.value)
    assert seen == flags and "errorhook.run_windowless" in ast.unparse(main)


# ================================================================ C15: the weekly export never stops a backup
def _final_db(tmp_path, protocols, key=None):
    db = CaseDB(tmp_path / "baza" / "s.db", protocols, key=key)
    p = protocols["anus"]
    for i in range(3):
        db.save(None, {"case_number": f"{i + 1}/26", "patient_id": f"P{i}"}, p, {}, "t")
    with db.conn:
        db.conn.execute("UPDATE cases SET status='final', finalized_at='2026-12-01T10:00:00'")
    return db


@pytest.mark.skipif(not storage.cipher_available(), reason="sqlcipher3")
def test_a_failing_export_of_an_encrypted_database_never_stops_the_backup(tmp_path, protocols, monkeypatch):
    db = _final_db(tmp_path, protocols, key=storage.new_key())
    bm = BackupManager(db, tmp_path / "bak")

    def boom():
        raise MemoryError("premalo memorije")
    monkeypatch.setattr(bm, "_encrypted_reports", boom)
    rec = bm.run("scheduled")
    assert rec["ok"] == 1 and Path(rec["file"]).is_file() and "izvoz izveštaja nije napravljen" in rec["message"]
    assert zipfile.ZipFile(rec["file"]).namelist() == ["sinoptik.db"]
    assert db.setting("last_report_export") is None            # tried again next time
    monkeypatch.undo()
    monkeypatch.setattr(storage, "machine_dir", lambda: tmp_path / "programdata")
    rec2 = bm.run("scheduled")
    assert "izvestaji.sifrovano" in zipfile.ZipFile(rec2["file"]).namelist()


@pytest.mark.skipif(not storage.cipher_available(), reason="sqlcipher3")
def test_one_bad_row_does_not_stop_the_weekly_export(tmp_path, protocols):
    key = storage.new_key()
    db = _final_db(tmp_path, protocols, key=key)
    with db.conn:
        db.conn.execute("UPDATE cases SET answers='{pokvareno' WHERE case_number='2/26'")
    rec = BackupManager(db, tmp_path / "bak").run("scheduled")
    inner = zipfile.ZipFile(io.BytesIO(read_report_export(rec["file"], key)))
    data = json.loads(inner.read(next(n for n in inner.namelist() if n.endswith(".json"))))
    assert len(data) == 3 and {d["case_number"] for d in data} == {"1/26", "2/26", "3/26"}
    assert len([n for n in inner.namelist() if n.endswith(".txt")]) == 3


def test_background_backup_stays_good_when_the_plain_export_fails(tmp_path, protocols, monkeypatch):
    db = _final_db(tmp_path, protocols)
    bm = BackupManager(db, tmp_path / "bak")
    monkeypatch.setattr(BackupManager, "export_reports",
                        lambda self, force=False: (_ for _ in ()).throw(OSError("disk pun")))
    got = []
    bm.start_background("auto", on_done=got.append)
    assert bm.wait(60)
    assert isinstance(got[0], dict) and got[0]["ok"] == 1 and "disk pun" in got[0]["message"]
    shutil.rmtree(tmp_path / "bak")
