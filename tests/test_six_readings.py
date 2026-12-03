"""v0.76 (Bojan, 2 Dec 2026): RapidOCR, Tesseract and GLM-OCR each read the original label AND its black-and-white
picture; the six readings decide (slides.consensus), engines counting before readings (coordinator, 3 Dec 2026)."""
import os
import sqlite3

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import ocr3
from sinoptik import slides as S

R, T, G = S.ENGINES
O, B = S.ORIGINAL, S.BW


def _c(*readings):
    return S.consensus(readings)


# ---------------------------------------------------------------- the rule

def test_two_engines_accept_a_number():
    v = _c((R, O, "1/26", "000001"), (T, O, "1/26", "000001"))
    assert v.tuple() == ("1/26", "000001", False, False) and (v.engines, v.count) == (2, 2)
    # read on different pictures counts the same
    assert _c((R, B, "1/26", None), (T, O, "1/26", None)).case == "1/26"


def test_one_engine_on_both_pictures_is_never_enough():
    v = _c((R, O, "1/26", "000001"), (R, B, "1/26", "000001"), (T, O, None, None), (T, B, None, None))
    assert v.case is None and v.best == "1/26" and (v.engines, v.count) == (1, 2)
    v = _c((G, O, "5/26", None), (G, B, "5/26", None))
    assert v.case is None and v.best == "5/26"


def test_nothing_valid_read():
    v = _c((R, O, None, None), (T, O, None, None), (R, B, None, None))
    assert v.case is None and v.best is None and not v.check


def test_engines_count_before_readings():
    # RapidOCR + Tesseract once each against GLM-OCR on both pictures: the pair wins, za proveru (as before v0.76)
    v = _c((R, O, "1/26", None), (T, O, "1/26", None), (G, O, "7/26", None), (G, B, "7/26", None))
    assert v.case == "1/26" and v.check and v.other == "7/26"
    # three engines once each beat two engines with more readings
    v = _c((R, O, "1/26", None), (T, B, "1/26", None), (G, O, "1/26", None),
           (R, B, "9/26", None), (T, O, "9/26", None), (T, B, "9/26", None))
    assert v.case == "1/26"


def test_a_tie_is_nesigurno_with_the_best_candidate_first():
    # equal on engines and readings
    v = _c((R, O, "1/26", None), (T, O, "1/26", None), (R, B, "9/26", None), (T, B, "9/26", None))
    assert v.case is None and v.best == "1/26" and v.other == "9/26"
    # equal readings, more engines: the best candidate is the one read by more engines (and it is accepted)
    v = _c((R, O, "1/26", None), (T, O, "1/26", None), (G, O, "9/26", None), (G, B, "9/26", None))
    assert v.best == "1/26"
    # no number with two engines: the one with more readings first
    v = _c((R, O, "1/26", None), (R, B, "1/26", None), (T, O, "9/26", None))
    assert v.case is None and v.best == "1/26"


def test_a_lone_misread_on_one_picture_is_not_za_proveru():
    v = _c((R, O, "1/26", None), (R, B, "1/26", None), (T, O, "7/26", None), (T, B, "1/26", None),
           (G, O, "1/26", None), (G, B, "1/26", None))
    assert v.case == "1/26" and not v.check
    # nor another number on one picture and nothing on the other
    v = _c((R, O, "1/26", None), (R, B, "1/26", None), (T, O, "1/26", None), (T, B, "1/26", None),
           (G, O, "7/26", None), (G, B, None, None))
    assert v.case == "1/26" and not v.check
    # an engine that read another number on both pictures is
    v = _c((R, O, "1/26", None), (R, B, "1/26", None), (T, O, "1/26", None), (T, B, "1/26", None),
           (G, O, "7/26", None), (G, B, "8/26", None))
    assert v.case == "1/26" and v.check and v.other == "7/26"
    # a computer of an older version read only the original: that one reading counts as all of GLM-OCR's
    v = _c((R, O, "1/26", None), (R, B, "1/26", None), (T, O, "1/26", None), (G, O, "7/26", None))
    assert v.check


def test_cassette_vote():
    # read most often (and at least twice) wins
    v = _c((R, O, "1/26", "000001"), (R, B, "1/26", "000001"), (T, O, "1/26", "000007"))
    assert (v.code, v.unsure) == ("000001", False)
    v = _c((R, O, "1/26", "000001"), (T, O, "1/26", "000007"))
    assert (v.code, v.unsure) == ("000001", True)
    v = _c((R, O, "1/26", "000001"), (T, O, "1/26", None))
    assert (v.code, v.unsure) == ("000001", True)
    v = _c((R, O, "1/26", "000001"), (T, O, "1/26", "000001"), (R, B, "1/26", "000007"), (T, B, "1/26", "000007"))
    assert v.unsure
    v = _c((R, O, "1/26", None), (T, O, "1/26", None))
    assert (v.code, v.unsure) == (None, False)


# ---------------------------------------------------------------- reading a label six ways

class _Lines:
    """Engine A stand-in: lines of the original, `.bw(lines)` its lines of the black-and-white picture."""

    def __init__(self, lines, bw_lines):
        self.lines, self.bw_lines = lines, bw_lines

    def __call__(self, jpeg, upside_down=False):
        return self.lines

    def bw(self, lines):
        return self.bw_lines


def _second(answers, bw_answers):
    def read(line):
        return answers[str(line)]
    read.bw = lambda line: bw_answers[str(line)]
    return read


def test_read_label_six_takes_both_pictures():
    lines = ["10926/26", "000002"]
    r = S.read_label(b"x", _Lines(lines, ["10926/26", "000002"]),
                     _second({"10926/26": "10928/26", "000002": "000002"},
                             {"10926/26": "10926/26", "000002": "000002"}), six=True)
    assert r.six and r.case_a_bw == "10926/26" and r.case_b == "10928/26" and r.case_b_bw == "10926/26"
    assert r.text_a_bw == "10926/26\n000002" and r.text_bw == "10926/26\n000002"
    assert r.verdict() == ("10926/26", "000002", False, False)       # RapidOCR 2 + Tesseract b/w 1


def test_read_label_six_waits_when_engines_split():
    lines = ["10926/26", "000002"]
    r = S.read_label(b"x", _Lines(lines, ["10926/26"]),
                     _second({"10926/26": "10928/26", "000002": "000002"},
                             {"10926/26": "10928/26", "000002": "000002"}), six=True, angle=0)
    v = r.judged()
    assert r.decided()[0] is None and v.case is None
    assert (v.best, v.other) == ("10926/26", "10928/26")            # equal: RapidOCR's (read first) offered first


def test_rapidocr_alone_never_files_without_tesseract():
    lines = ["10926/26", "000002"]
    r = S.read_label(b"x", _Lines(lines, lines), None, six=True)
    assert r.six and not r.second and r.decided()[0] is None and r.judged().best == "10926/26"


def test_without_six_the_v066_rule_stays():
    lines = ["10926/26", "000002"]
    r = S.read_label(b"x", _Lines(lines, lines), _second({"10926/26": "10926/26", "000002": "000002"},
                                                         {"10926/26": "10926/26", "000002": "000002"}))
    assert not r.six and r.case_a_bw is None and r.verdict() == ("10926/26", "000002", False, False)


def test_bw_picture_stacks_the_cleaned_lines():
    import cv2
    import numpy as np
    from sinoptik import ocr
    crops = []
    for text in ("10926/26", "000002"):
        img = np.full((60, 400, 3), 230, np.uint8)
        cv2.putText(img, text, (10, 45), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (20, 20, 20), 3)
        crops.append(ocr.Line(text, crop=img))
    pic = ocr.bw_picture(crops)
    assert pic is not None and pic.shape[0] > 2 * 60 and set(np.unique(pic)) <= {0, 255}
    assert ocr.bw_picture([]) is None and ocr.bw_picture([ocr.Line("x")]) is None


# ---------------------------------------------------------------- the index and GLM-OCR's two readings

NAMES = [f"slide-2026-12-03T08-0{i}-00-R1-S{i}" for i in range(1, 6)]


def _index(tmp_path):
    shared = sqlite3.connect(str(tmp_path / "baza.db"))
    shared.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    return S.SlideIndex(sqlite3.connect(str(tmp_path / "preparati.db")), shared=shared), shared


def _read(idx, folder, a, a_bw, b, b_bw):
    r = S.read_label(b"x", _Lines(a, a_bw), _second(dict(zip(a, b)), dict(zip(a, b_bw))), six=True, angle=0)
    idx.record_read(folder, S.SlideRead(r, mtime=1.0))


def _glm(idx, shared, folder, orig, bw):
    idx.sync_third()
    assert folder in {i for _, i in ocr3.claim(shared, "STORAGE-PC", 10)}
    ocr3.finish(shared, folder, "STORAGE-PC", "CPU", *S.parse_label_text(orig)[:2], "\n".join(orig),
                bw=(*S.parse_label_text(bw)[:2], "\n".join(bw)))
    idx.sync_third()


def test_four_readings_file_and_glm_only_adds_za_proveru(tmp_path):
    idx, shared = _index(tmp_path)
    x = ["555/26", "000001"]
    _read(idx, NAMES[0], x, x, x, x)
    assert [s.folder for s in idx.for_case("555/26")] == [NAMES[0]]
    _glm(idx, shared, NAMES[0], ["565/26", "000001"], ["565/26", "000001"])
    got = idx.for_case("555/26")
    assert [s.folder for s in got] == [NAMES[0]] and got[0].check and got[0].other_case == "565/26"
    assert "GLM-OCR: 565/26 Kalup 1 (c-b: 565/26 Kalup 1)" in got[0].readings
    assert "drugo čitanje: 565/26" in got[0].caption


def test_glm_never_moves_a_slide_filed_on_the_first_pass(tmp_path):
    idx, shared = _index(tmp_path)
    x, y = ["555/26", "000001"], ["565/26", "000001"]
    _read(idx, NAMES[0], x, x, x, y)                       # 555: RapidOCR 2 + Tesseract 1; 565: Tesseract 1
    assert idx.for_case("555/26")
    _glm(idx, shared, NAMES[0], y, y)                       # 565 now has two engines and three readings
    got = idx.for_case("555/26")
    assert [s.folder for s in got] == [NAMES[0]] and got[0].check and not idx.for_case("565/26")


def test_glm_settles_a_nesigurno_label(tmp_path):
    idx, shared = _index(tmp_path)
    x, y = ["555/26", "000001"], ["565/26", "000001"]
    _read(idx, NAMES[1], x, x, y, y)                        # one engine each: nesigurno
    un = idx.unassigned()
    assert [s.folder for s in un] == [NAMES[1]] and un[0].six and un[0].best in ("555/26", "565/26")
    _glm(idx, shared, NAMES[1], x, ["", ""])               # GLM-OCR reads 555 on the original only
    got = idx.for_case("555/26")
    assert [s.folder for s in got] == [NAMES[1]] and got[0].check     # Tesseract read 565 on both pictures
    assert got[0].other_case == "565/26"


def test_glm_alone_never_files(tmp_path):
    idx, shared = _index(tmp_path)
    _read(idx, NAMES[2], ["000"], ["000"], ["000"], ["000"])    # nothing valid on the first pass
    _glm(idx, shared, NAMES[2], ["5/26", "000040"], ["5/26", "000040"])
    un = idx.unassigned()
    assert [s.folder for s in un] == [NAMES[2]] and un[0].best == "5/26"


def test_an_older_worker_reading_only_the_original_still_counts(tmp_path):
    idx, shared = _index(tmp_path)
    x, y = ["555/26", "000001"], ["565/26", "000001"]
    _read(idx, NAMES[3], x, x, y, y)
    idx.sync_third()
    ocr3.claim(shared, "OLD-PC", 10)
    ocr3.finish(shared, NAMES[3], "OLD-PC", "CPU", "555/26", "000001", "555/26\n000001")   # no bw
    idx.sync_third()
    got = idx.for_case("555/26")
    assert got and not got[0].has_c_bw and "GLM-OCR: 555/26 Kalup 1" in got[0].readings


def test_rows_read_before_six_keep_two_of_three(tmp_path):
    idx, shared = _index(tmp_path)
    r = S.read_label(b"x", _Lines(["555/26", "000001"], []), _second({"555/26": "555/26", "000001": "000001"}, {}))
    idx.record_read(NAMES[4], S.SlideRead(r, mtime=1.0))
    idx.sync_third()
    ocr3.claim(shared, "PC", 10)
    ocr3.finish(shared, NAMES[4], "PC", "CPU", "565/26", None, "565/26")
    idx.sync_third()
    got = idx.for_case("555/26")
    assert got and not got[0].six and got[0].check and "GLM-OCR: 565/26" in got[0].caption


def test_six_rows_are_worked_out_again_on_start(tmp_path):
    idx, shared = _index(tmp_path)
    x = ["555/26", "000001"]
    _read(idx, NAMES[0], x, x, x, x)
    _glm(idx, shared, NAMES[0], x, x)
    conn = idx.conn
    conn.execute("UPDATE slide_index SET case_number = NULL, source = 'none'")
    conn.commit()
    again = S.SlideIndex(conn, shared=shared)
    got = again.for_case("555/26")
    assert [s.folder for s in got] == [NAMES[0]] and not got[0].check


# ---------------------------------------------------------------- the queue and the worker

def test_old_queue_gets_the_black_and_white_columns(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "baza.db"))
    conn.execute("CREATE TABLE ocr3_queue (kind TEXT NOT NULL, item TEXT NOT NULL, queued_at TEXT NOT NULL, "
                 "priority INTEGER NOT NULL DEFAULT 1, claimed_by TEXT, claimed_at TEXT, read_at TEXT, read_by TEXT, "
                 "device TEXT, case_c TEXT, code_c TEXT, text_c TEXT, error TEXT, angle INTEGER NOT NULL DEFAULT 0, "
                 "PRIMARY KEY (kind, item))")
    ocr3.ensure_queue(conn)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(ocr3_queue)")}
    assert {"case_c_bw", "code_c_bw", "text_c_bw"} <= cols
    ocr3.ensure_queue(conn)                                 # twice is fine


def test_worker_reads_the_original_and_the_black_and_white_picture(tmp_path, monkeypatch):
    shared = sqlite3.connect(str(tmp_path / "baza.db"), check_same_thread=False)
    shared.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    root = tmp_path / "skenovi"
    (root / NAMES[0]).mkdir(parents=True)
    ocr3.enqueue(shared, [(NAMES[0], 1)])
    monkeypatch.setattr(S, "read_image", lambda p, kind="LABEL": b"ORIG")
    from sinoptik import ocr
    monkeypatch.setattr(ocr, "bw_label_jpeg", lambda jpeg: b"BW:" + jpeg)
    seen = []
    answers = {b"ORIG": ["10926/26", "000002"], b"BW:ORIG": ["10926/26", "000002"]}
    w = ocr3.Worker(lambda: shared, lambda kind: str(root), host="JAK", server=ocr3.LocalServer(tmp_path),
                    read_lines=lambda jpeg, upside_down=False: seen.append(jpeg) or answers[jpeg])
    assert w.step(shared) == 1 and seen == [b"ORIG", b"BW:ORIG"]          # original first, then black and white
    row = ocr3.readings_since(shared, bw=True)[0]
    assert row[5:7] == ("10926/26", "000002") and row[9:] == ("10926/26", "000002", "10926/26\n000002")
    assert len(ocr3.readings_since(shared)[0]) == 9                         # old callers unchanged


def test_worker_without_a_black_and_white_picture_writes_an_empty_reading(tmp_path, monkeypatch):
    shared = sqlite3.connect(str(tmp_path / "baza.db"), check_same_thread=False)
    shared.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    root = tmp_path / "skenovi"
    (root / NAMES[0]).mkdir(parents=True)
    ocr3.enqueue(shared, [(NAMES[0], 1)])
    monkeypatch.setattr(S, "read_image", lambda p, kind="LABEL": b"ORIG")
    from sinoptik import ocr
    monkeypatch.setattr(ocr, "bw_label_jpeg", lambda jpeg: None)
    w = ocr3.Worker(lambda: shared, lambda kind: str(root), host="JAK", server=ocr3.LocalServer(tmp_path),
                    read_lines=lambda jpeg, upside_down=False: ["10926/26"])
    assert w.step(shared) == 1
    assert ocr3.readings_since(shared, bw=True)[0][9:] == (None, None, "")


def test_photo_tiles_keep_one_reading(tmp_path):
    assert ocr3.KINDS["photo_tile"].bw is None and ocr3.KINDS[ocr3.SLIDE].bw is not None


def test_real_engines_read_both_pictures():
    from sinoptik import ocr
    from test_slides import _jpeg
    assert ocr.available() and ocr.ENGINE_B.available(), ocr.ENGINE_B.check()     # CI has both engines
    turned = _jpeg("10926/26\nOEXT2", (1651, 1291), upside_down=True)
    r = S.read_label(turned, ocr.read_label_lines, ocr.second_engine(), six=True)
    assert r.six and r.second and r.rotated, r
    assert (r.case, r.case_a_bw, r.case_b, r.case_b_bw) == ("10926/26",) * 4, r
    assert r.verdict()[:2] == ("10926/26", "EXT2"), r
    assert ocr.bw_label_jpeg(_jpeg("10926/26\nOEXT2", (1651, 1291)))[:2] == b"\xff\xd8"    # a JPEG for GLM-OCR
