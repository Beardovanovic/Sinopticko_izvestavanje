"""v0.60: the third reading of slide labels (GLM-OCR) and the two-of-three filing rule."""
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import ocr3
from sinoptik import slides as S
from test_label_safety import UPSIDE_DOWN


def _a(lines):
    return lambda jpeg, upside_down=False: lines


def _b(answers):
    return lambda line: answers[str(line)]


# ---------------------------------------------------------------- two of three

def test_decide_pair_agrees():
    assert S.decide(("1/26", "000001"), ("1/26", "000001")) == ("1/26", "000001", False, False)
    # GLM agrees: nothing changes
    assert S.decide(("1/26", "000001"), ("1/26", "000001"), ("1/26", "000001")) == ("1/26", "000001", False, False)
    # GLM reads another number: stays on the case, za proveru
    assert S.decide(("1/26", "000001"), ("1/26", "000001"), ("7/26", "000001")) == ("1/26", "000001", False, True)
    # GLM read no number: no mark
    assert S.decide(("1/26", "000001"), ("1/26", "000001"), (None, None)) == ("1/26", "000001", False, False)


def test_decide_cassette_two_of_three():
    # the pair disagrees on the cassette, GLM settles it
    assert S.decide(("1/26", "000001"), ("1/26", "000007"), ("1/26", "000007")) == ("1/26", "000007", False, False)
    assert S.decide(("1/26", "000001"), ("1/26", "000007"), ("1/26", "000001")) == ("1/26", "000001", False, False)
    # all three differ: RapidOCR's, unsure
    assert S.decide(("1/26", "000001"), ("1/26", "000007"), ("1/26", "000009")) == ("1/26", "000001", True, False)
    # as before v0.60 without GLM
    assert S.decide(("1/26", "000001"), ("1/26", None)) == ("1/26", "000001", True, False)
    assert S.decide(("1/26", None), ("1/26", None)) == ("1/26", None, False, False)


def test_decide_glm_files_only_with_a_or_b():
    assert S.decide(("29/25", "12624"), ("12624/25", None), ("12624/25", "000029")) == \
        ("12624/25", "000029", True, False)
    assert S.decide(("10926/26", "000002"), None, ("10926/26", "000002")) == ("10926/26", "000002", False, False)
    assert S.decide((None, None), ("5/26", "000040"), ("5/26", "000040")) == ("5/26", "000040", False, False)
    # GLM alone never files
    assert S.decide((None, None), (None, None), ("5/26", "000040")) == (None, None, False, False)
    assert S.decide(("6/26", None), ("8/26", None), ("5/26", "000040")) == (None, None, False, False)
    assert S.decide(("6/26", None), None, ("5/26", None)) == (None, None, False, False)
    assert S.decide(("6/26", None), None, None) == (None, None, False, False)


@pytest.mark.parametrize("lines_a, lines_b, truth", UPSIDE_DOWN)
def test_upside_down_filed_by_tesseract_and_glm(lines_a, lines_b, truth):
    r = S.read_label(b"x", _a(lines_a), _b(dict(zip(lines_a, lines_b))))
    case_c, code_c, _ = S.parse_label_text([truth])
    r.third, r.case_c, r.code_c = True, case_c, code_c
    assert r.verdict()[0] == truth


# ---------------------------------------------------------------- the index and the queue

NAMES = [f"slide-2026-11-26T08-0{i}-00-R1-S{i}" for i in range(1, 6)]


def _index(tmp_path):
    shared = sqlite3.connect(str(tmp_path / "baza.db"))
    shared.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    from numcases import add_cases
    add_cases(shared, "555/26", "556/26", "565/26")   # SB2 (v0.154.0): a number given by hand must exist
    return S.SlideIndex(sqlite3.connect(str(tmp_path / "preparati.db")), shared=shared), shared


def _read(idx, folder, a, b=None):
    second = _b(dict(zip(a, b))) if b is not None else None
    idx.record_read(folder, S.SlideRead(S.read_label(b"x", _a(a), second), mtime=1.0))


def test_every_read_label_waits_for_the_third_reading(tmp_path):
    idx, shared = _index(tmp_path)
    _read(idx, NAMES[0], ["10926/26", "000002"], ["10926/26", "000002"])
    _read(idx, NAMES[1], ["000029", "/25 12624"], ["620000", "12624/25"])
    idx.assign(NAMES[2], "10/26", "000001", "admin")                   # by hand: no third reading
    assert idx.third_counts() == {"waiting": 2, "done": 0, "check": 0, "unoriented": 0}
    assert idx.sync_third() == {"taken": 0, "queued": 2}
    assert idx.sync_third() == {"taken": 0, "queued": 0}               # queued once
    pri = dict(shared.execute("SELECT item, priority FROM ocr3_queue"))
    assert pri == {NAMES[0]: 1, NAMES[1]: 0}                            # the unread one first
    assert ocr3.claim(shared, "STRONG-PC", 1) == [("slide", NAMES[1])]


def test_readings_come_back_through_the_queue(tmp_path):
    idx, shared = _index(tmp_path)
    _read(idx, NAMES[0], ["10926/26", "000002"], ["10926/26", "000002"])
    _read(idx, NAMES[1], ["000029", "/25 12624"], ["620000", "12624/25"])
    _read(idx, NAMES[2], ["555/26", "000001"], ["555/26", "000001"])
    idx.sync_third()
    got = ocr3.claim(shared, "STORAGE-PC", 10)
    assert sorted(i for _, i in got) == sorted(NAMES[:3])
    ocr3.finish(shared, NAMES[0], "STORAGE-PC", "CPU", "10926/26", "000002", "10926/26\n000002")
    ocr3.finish(shared, NAMES[1], "STORAGE-PC", "CPU", "12624/25", "000029", "12624/25\n000029")
    ocr3.finish(shared, NAMES[2], "STORAGE-PC", "CPU", "565/26", "000001", "565/26\n000001")
    assert idx.sync_third()["taken"] == 3
    assert shared.execute("SELECT COUNT(*) FROM ocr3_queue").fetchone()[0] == 0     # taken off the queue
    assert [s.code for s in idx.for_case("12624/25")] == ["000029"]                 # Tesseract + GLM
    assert [s.folder for s in idx.for_case("10926/26")] == [NAMES[0]]
    checked = idx.for_check()
    assert [s.folder for s in checked] == [NAMES[2]] and checked[0].case_number == "555/26"
    assert checked[0].check and "ZA PROVERU" in checked[0].caption and "GLM-OCR: 565/26" in checked[0].readings
    assert idx.third_counts() == {"waiting": 0, "done": 3, "check": 1, "unoriented": 0}
    idx.assign(NAMES[2], "555/26", "000001", "patolog")                 # a person confirms: mark cleared
    assert idx.for_check() == [] and idx.third_counts()["check"] == 0


def test_a_new_reading_of_the_label_forgets_the_old_third_reading(tmp_path):
    idx, shared = _index(tmp_path)
    _read(idx, NAMES[0], ["555/26", "000001"], ["555/26", "000001"])
    idx.sync_third()
    assert ocr3.claim(shared, "PC", 1) == [("slide", NAMES[0])]
    _read(idx, NAMES[0], ["555/26", "000001"], ["555/26", "000001"])  # the slide was scanned again
    ocr3.finish(shared, NAMES[0], "PC", "CPU", "565/26", None, "565/26")    # a reading of the old picture
    idx.sync_third()
    assert idx.third_counts()["check"] == 0                             # not taken
    assert shared.execute("SELECT read_at FROM ocr3_queue").fetchone()[0] is None   # waits again


def test_glm_never_changes_a_manual_assignment(tmp_path):
    idx, shared = _index(tmp_path)
    _read(idx, NAMES[0], ["555/26", "000001"], ["555/26", "000001"])
    idx.sync_third()
    ocr3.claim(shared, "PC", 1)
    idx.assign(NAMES[0], "556/26", "000001", "patolog")
    ocr3.finish(shared, NAMES[0], "PC", "CPU", "565/26", None, "565/26")
    idx.sync_third()
    assert [s.source for s in idx.for_case("556/26")] == ["manual"] and idx.for_check() == []


def test_slides_read_before_v058_wait_for_the_third_reading(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "old.db"))
    conn.executescript(S.SCHEMA)
    conn.execute("INSERT INTO slide_index (folder, case_number, source, ocr_text, updated_at) "
                 "VALUES ('a', '1/26', 'ocr', '1/26', 'x'), ('b', '2/26', 'manual', NULL, 'x')")
    conn.commit()
    idx = S.SlideIndex(conn)
    assert idx.third_counts()["waiting"] == 1
    assert idx.record_third("a", "1/26", None, "1/26") == ("1/26", None, False, False)   # RapidOCR + GLM


def test_claims_expire_and_each_reading_is_written_once(tmp_path):
    shared = sqlite3.connect(":memory:")
    ocr3.enqueue(shared, [("a", 1), ("b", 0), ("c", 1)], "2026-11-29T10:00:00Z")
    now = datetime(2026, 11, 29, 11, 0, tzinfo=timezone.utc)
    assert ocr3.claim(shared, "ONE", 2, now) == [("slide", "b"), ("slide", "a")]               # the unread one first
    assert ocr3.claim(shared, "TWO", 5, now) == [("slide", "c")]                   # the rest, not ONE's
    ocr3.finish(shared, "c", "ONE", "GPU", "1/26", None, "1/26")        # not ONE's claim: not written
    assert ocr3.counts(shared) == {"waiting": 3, "reading": 3}
    later = now + timedelta(minutes=ocr3.CLAIM_MINUTES + 1)
    assert sorted(i for _, i in ocr3.claim(shared, "TWO", 5, later)) == ["a", "b", "c"]   # ONE went away
    ocr3.finish(shared, "a", "TWO", "GPU", "1/26", None, "1/26")
    assert ocr3.counts(shared) == {"waiting": 2, "reading": 2}
    assert [r[0] for r in ocr3.readings_since(shared)] == ["a"]


# ---------------------------------------------------------------- who reads

def test_enabled_by_workplace_unless_the_administrator_chose():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    assert ocr3.enabled_here(conn, "SKLADISTE", role="storage")
    assert ocr3.enabled_here(conn, "JAK", role="strong")
    assert not ocr3.enabled_here(conn, "PATOLOG1", role="pathologist")
    assert not ocr3.enabled_here(conn, "NEKI", role=None)
    ocr3.set_enabled(conn, "Patolog1", True)
    ocr3.set_enabled(conn, "SKLADISTE", False)
    assert ocr3.enabled_here(conn, "PATOLOG1", role="pathologist")
    assert not ocr3.enabled_here(conn, "skladiste", role="storage")
    ocr3.set_enabled(conn, "SKLADISTE", None)
    assert ocr3.enabled_here(conn, "SKLADISTE", role="storage")


def test_workers_are_shown_while_they_are_heard_of():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    ocr3.beat(conn, "JAK", "GPU", 12, "GLM-OCR-Q8_0.gguf")
    w = ocr3.workers(conn)
    assert [(d["host"], d["device"], d["done"]) for d in w] == [("JAK", "GPU", 12)]
    assert ocr3.workers(conn, datetime.now(timezone.utc) + timedelta(minutes=ocr3.ACTIVE_MINUTES + 1)) == []


# ---------------------------------------------------------------- the model folder and the worker

def test_installed_needs_server_model_and_projector(tmp_path):
    ok, why = ocr3.installed(tmp_path)
    assert not ok and "llama-server" in why and "mmproj" in why
    (tmp_path / ocr3.SERVER_EXE).write_bytes(b"x")
    (tmp_path / "GLM-OCR-Q8_0.gguf").write_bytes(b"x" * 10)
    (tmp_path / "mmproj-GLM-OCR-Q8_0.gguf").write_bytes(b"x")
    ok, why = ocr3.installed(tmp_path)
    assert ok and "GLM-OCR-Q8_0.gguf" in why and "CPU" in why
    (tmp_path / "ggml-cuda.dll").write_bytes(b"x")
    assert ocr3.device(tmp_path) == "GPU"


def test_model_text_is_cleaned():
    assert ocr3.clean_lines("```\n**10926/26**\n\n000002\n```") == ["10926/26", "000002"]


def test_worker_reads_queue_with_the_model(tmp_path, monkeypatch):
    shared = sqlite3.connect(str(tmp_path / "baza.db"), check_same_thread=False)
    shared.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    root = tmp_path / "skenovi"
    for n in NAMES[:2]:
        (root / n).mkdir(parents=True)
    ocr3.enqueue(shared, [(NAMES[0], 1), (NAMES[1], 0)])
    labels = {str(root / NAMES[0]): b"A", str(root / NAMES[1]): None}
    monkeypatch.setattr(S, "read_image", lambda p, kind="LABEL": labels[str(p)])
    seen = []
    w = ocr3.Worker(lambda: shared, lambda kind: str(root), host="JAK", server=ocr3.LocalServer(tmp_path),
                    read_lines=lambda jpeg, upside_down=False: seen.append(jpeg) or ["10926/26", "000002"])
    assert w.step(shared) == 1 and seen == [b"A"]
    rows = {r[0]: r for r in ocr3.readings_since(shared)}
    assert rows[NAMES[0]][5:7] == ("10926/26", "000002") and rows[NAMES[0]][3] == "JAK"
    assert rows[NAMES[1]][8] == "preparat nema sliku nalepnice"
    assert [d["host"] for d in ocr3.workers(shared)] == ["JAK"]


def test_worker_gives_labels_back_when_the_model_fails(tmp_path, monkeypatch):
    shared = sqlite3.connect(":memory:")
    shared.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    root = tmp_path / "skenovi"
    (root / NAMES[0]).mkdir(parents=True)
    ocr3.enqueue(shared, [(NAMES[0], 1)])
    monkeypatch.setattr(S, "read_image", lambda p, kind="LABEL": b"A")

    def broken(jpeg, upside_down=False):
        raise ocr3.ModelError("nema modela")
    w = ocr3.Worker(lambda: shared, lambda kind: str(root), host="JAK", server=ocr3.LocalServer(tmp_path),
                    read_lines=broken)
    with pytest.raises(ocr3.ModelError):
        w.step(shared)
    assert ocr3.counts(shared) == {"waiting": 1, "reading": 0}


def test_any_kind_of_image_can_use_the_queue(tmp_path):
    """v0.63 will read label text in tiles of grossing photos through the same queue and model."""
    shared = sqlite3.connect(":memory:")
    shared.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    ocr3.register(ocr3.Kind("test_tile", lambda root, item: item.encode(), lambda lines: (lines[0], None),
                            lambda conn: str(tmp_path)))
    try:
        ocr3.enqueue(shared, [("foto.jpg#0,0,100,100", 0)], kind="test_tile")
        ocr3.enqueue(shared, [(NAMES[0], 1)])
        w = ocr3.Worker(lambda: shared, host="JAK", server=ocr3.LocalServer(tmp_path),
                        read_lines=lambda jpeg, upside_down=False: [jpeg.decode()])
        w.roots = lambda kind: str(tmp_path) if kind == "test_tile" else None
        assert w.step(shared) == 1                              # the slide folder is not set here: given back
        assert ocr3.readings_since(shared, kind="test_tile")[0][5] == "foto.jpg#0,0,100,100"
        assert ocr3.counts(shared, "slide") == {"waiting": 1, "reading": 0}
    finally:
        ocr3.KINDS.pop("test_tile")


# ---------------------------------------------------------------- the windows

def test_check_shown_on_the_case_and_confirmed_in_the_list(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox
    QApplication.instance() or QApplication([])
    from test_slides import _slide
    from sinoptik.ui.slides import CheckDialog, SlidePanel
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    root = tmp_path / "skener"
    for n in NAMES[:3]:
        _slide(root, n, "x")
    idx, shared = _index(tmp_path)
    for n in NAMES[:3]:
        _read(idx, n, ["555/26", "000001"], ["555/26", "000001"])
    idx.sync_third()
    ocr3.claim(shared, "JAK", 5)
    for n, c in zip(NAMES[:3], ("565/26", "555/26", "556/26")):
        ocr3.finish(shared, n, "JAK", "GPU", c, "000001", c)
    idx.sync_third()
    panel = SlidePanel(cache_dir=tmp_path / "cache")
    panel.set_source(idx, str(root))
    panel.set_case("555/26")
    texts = [panel.view.item(i).text() for i in range(panel.view.count())]
    assert len(texts) == 3 and sum("ZA PROVERU" in t for t in texts) == 2
    assert not panel.check_btn.isHidden() and "(2)" in panel.check_btn.text()
    dlg = CheckDialog(idx, str(root), None, "dr", cache_dir=tmp_path / "cache")
    assert dlg.view.count() == 2 and "565/26" in dlg.view.item(0).text() + dlg.view.item(1).text()
    dlg.view.item(0).setSelected(True)
    assert dlg.confirm_selected() == 1 and dlg.view.count() == 1
    dlg.view.selectAll()
    dlg.case.setText("556/26")
    assert dlg.assign_selected() == 1 and dlg.view.count() == 0
    assert idx.third_counts()["check"] == 0
    panel.reload()
    assert panel.check_btn.isHidden()


def test_indexing_window_shows_the_third_reading(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from sinoptik.db import CaseDB
    from sinoptik.ui.indexing import IndexingDialog
    db = CaseDB(tmp_path / "server" / "sinoptik.db")
    idx = S.SlideIndex(sqlite3.connect(str(tmp_path / "preparati.db")), shared=db.conn)
    _read(idx, NAMES[0], ["555/26", "000001"], ["555/26", "000001"])
    idx.sync_third()
    dlg = IndexingDialog(None, None, idx, lambda: None, db=db, tab=1, can_admin=True)
    text = dlg.t_info.text()
    assert "Čeka treće čitanje: <b>1</b>" in text and "Nijedan računar sada ne čita" in text
    assert not dlg.t_choice.isHidden()
    dlg.t_choice.setCurrentIndex(1)
    dlg._third_choice(1)
    assert ocr3.enabled_here(db.conn) and "model nije instaliran" in dlg.t_info.text()
    ocr3.beat(db.conn, "JAK", "GPU", 3)
    dlg.refresh_third()
    assert "Čita: <b>JAK</b> (GPU" in dlg.t_info.text()
    dlg.done(0)
    plain = IndexingDialog(None, None, idx, lambda: None, db=db, tab=1, can_admin=False)
    assert plain.t_choice.isHidden()
    plain.done(0)


def test_download_tool_picks_model_projector_and_llama_build():
    import sys
    tools = Path(__file__).resolve().parents[1] / "tools" / "portable"
    sys.path.insert(0, str(tools))
    try:
        import preuzmi_model_nalepnica as pm
    finally:
        sys.path.remove(str(tools))
    files = ["README.md", "GLM-OCR-F16.gguf", "GLM-OCR-Q8_0.gguf", "mmproj-GLM-OCR-F16.gguf",
             "mmproj-GLM-OCR-Q8_0.gguf"]
    assert pm.pick_files(files) == ("GLM-OCR-Q8_0.gguf", "mmproj-GLM-OCR-Q8_0.gguf")
    assets = [{"name": n} for n in ("llama-b8000-bin-win-cpu-x64.zip", "llama-b8000-bin-win-cuda-12.4-x64.zip",
                                    "cudart-llama-bin-win-cuda-12.4-x64.zip", "llama-b8000-bin-win-vulkan-x64.zip",
                                    "llama-b8000-bin-ubuntu-x64.zip")]
    assert [a["name"] for a in pm.pick_assets(assets, False)] == ["llama-b8000-bin-win-cpu-x64.zip"]
    assert [a["name"] for a in pm.pick_assets(assets, True)] == ["llama-b8000-bin-win-cuda-12.4-x64.zip",
                                                                 "cudart-llama-bin-win-cuda-12.4-x64.zip"]


def test_unoriented_list_turns_and_reads_again(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox
    QApplication.instance() or QApplication([])
    from test_slides import _slide
    from sinoptik.ui.slides import OrientDialog, UnassignedDialog
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    root = tmp_path / "skener"
    _slide(root, NAMES[0], "x")
    _slide(root, NAMES[1], "y")
    idx, shared = _index(tmp_path)
    for n in NAMES[:2]:
        idx.record_read(n, S.SlideRead(S.read_label(b"x", lambda jpeg, upside_down=False: ["hut"], str), mtime=1.0))
    nd = UnassignedDialog(idx, str(root), None, "dr", cache_dir=tmp_path / "cache")
    assert not nd.orient_btn.isHidden() and "(2)" in nd.orient_btn.text()
    assert "NIJE ORIJENTISANA" in nd.view.item(0).text()
    seen = []

    def read(jpeg, angle):
        seen.append(angle)
        return S.read_label(jpeg, lambda j, upside_down=False: ["555/26", "000001"] if angle == 90 else ["hut"],
                            str, angle=angle)
    dlg = OrientDialog(idx, str(root), None, "dr", cache_dir=tmp_path / "cache", read=read)
    assert dlg.view.count() == 2 and dlg.picture.pixmap() is not None
    assert dlg.read_selected() is None and seen == [0]           # as it is: still nothing
    assert dlg.view.count() == 1                                  # it now waits in Nerazvrstani, oriented by a person
    dlg.turn_selected()
    assert dlg.read_selected() == "555/26" and seen == [0, 90]
    assert dlg.view.count() == 0 and [s.angle for s in idx.for_case("555/26")] == [90]
    filed = idx.for_case("555/26")[0]
    assert filed.source == "manual"                                # a person's reading reaches every computer
    assert shared.execute("SELECT case_number, updated_by FROM slide_index WHERE folder = ?",
                          (filed.folder,)).fetchone() == ("555/26", "dr")
    assert idx.sync_third()["queued"] == 1                         # the other one, now oriented by a person
    assert list(shared.execute("SELECT angle FROM ocr3_queue")) == [(0,)]
