"""v0.58: a label is turned upright before it is read (Bojan, 29 Nov 2026)."""
import os
import sqlite3
from datetime import date

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import orient as O
from sinoptik import slides as S

from test_label_safety import UPSIDE_DOWN


def _table(by_angle):
    calls = []

    def read(angle):
        calls.append(angle)
        return list(by_angle.get(angle, []))
    return read, calls


def test_upright_label_is_read_once():
    read, calls = _table({0: ["10926/26", "000002"]})
    o = O.find(read, O.judge_label)
    assert (o.angle, o.how) == (0, O.BY_TEXT) and calls == [0]


def test_upside_down_label_is_turned():
    read, calls = _table({0: ["0EXT2", "10926/26"], 180: ["10926/26", "OEXT2"]})
    o = O.find(read, O.judge_label)
    assert (o.angle, o.how) == (180, O.BY_TRIES) and calls == [0, 180]


@pytest.mark.parametrize("lines_a, lines_b, truth", UPSIDE_DOWN)
def test_split_number_loses_to_the_turn_that_reads_in_one_piece(lines_a, lines_b, truth):
    case, code, _ = S.parse_label_text([truth, "000001"])
    read, calls = _table({0: lines_a, 180: [truth, "000001"]})
    o = O.find(read, O.judge_label)
    assert o.angle == 180 and o.chosen.key == truth


def test_label_turned_sideways():
    read, calls = _table({90: ["555/26", "000001"]})
    o = O.find(read, O.judge_label)
    assert o.angle == 90 and calls == [0, 180, 90]


def test_a_line_standing_on_its_side_is_not_upright():
    """RapidOCR also reads text lines standing on their side: at 0° a label turned by 90° can read as a number
    (seen on 4 of 408 test pictures). A deciding line must lie wider than tall."""
    import numpy as np
    from sinoptik.ocr import Line
    side = [Line("000029 504 /26", 0.98, crop=np.zeros((572, 582, 3), np.uint8))]
    flat = [Line("504/26", 0.98, crop=np.zeros((60, 300, 3), np.uint8)),
            Line("000029", 0.98, top=80, crop=np.zeros((60, 280, 3), np.uint8))]
    read, calls = _table({0: side, 270: flat})
    o = O.find(read, O.judge_label)
    assert not o.tries[0].good and o.angle == 270 and o.chosen.key == "504/26"


def test_two_turns_reading_different_numbers_equally_well_is_not_oriented():
    read, _ = _table({0: ["hut"], 180: ["16/26"], 90: ["91/26"]})           # no code line on either
    o = O.find(read, O.judge_label)
    assert o.angle is None and o.how == O.NOT_ORIENTED
    read, _ = _table({0: ["000029", "/25 12624"], 180: ["000029", "/25 12624"], 90: ["12624/25", "000029"]})
    assert O.find(read, O.judge_label).angle == 90                 # read in one piece beats a joined number


def test_nonsense_in_every_turn_is_not_oriented():
    read, calls = _table({0: ["hut"], 180: ["ʇnɥ"]})
    o = O.find(read, O.judge_label)
    assert o.angle is None and sorted(calls) == [0, 90, 180, 270]


def test_implausible_year_is_a_wrong_turn():
    assert not O.plausible_year("97", date(2026, 11, 29)) and O.plausible_year("27", date(2026, 11, 29))
    read, _ = _table({0: ["97/97601", "ZLXE0"], 180: ["10926/26", "0EXT2"]})
    assert O.find(read, O.judge_label).angle == 180


def test_the_code_points_the_way():
    read, calls = _table({0: ["16/26", "000001"], 270: ["555/26", "000001"]})
    o = O.find(read, O.judge_label, prefer=270)
    assert (o.angle, o.how) == (270, O.BY_CODE) and calls == [270]


def test_not_oriented_label_files_nothing_and_is_listed():
    def ocr(jpeg, upside_down=False):
        return ["hut"]
    r = S.read_label(b"x", ocr, str)
    assert r.angle is None and r.decided() == (None, None, False)
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    idx.record_ocr("slide-2026-11-26T08-01-00-R1-S1", None, None, "", False, r)
    got = idx.unoriented_slides()
    assert [s.unoriented for s in got] == [True] and idx.third_counts()["unoriented"] == 1
    assert idx.third_counts()["waiting"] == 0                     # GLM-OCR does not read an unknown turn
    idx.assign(got[0].folder, "555/26", None, "dr")
    assert idx.unoriented_slides() == []


def test_a_person_turns_and_reads_again():
    def ocr(jpeg, upside_down=False):
        return ["555/26", "000001"] if upside_down else ["hut"]
    r = S.read_label(b"x", ocr, str, angle=180)
    assert (r.angle, r.how, r.decided()) == (180, O.BY_PERSON, ("555/26", "000001", False))


def test_turn_jpeg():
    cv2 = pytest.importorskip("cv2")
    import numpy as np
    img = np.zeros((20, 40, 3), np.uint8)
    img[0, 0] = 255
    ok, enc = cv2.imencode(".png", img)
    jpeg = cv2.imencode(".jpg", img)[1].tobytes()
    out = cv2.imdecode(np.frombuffer(O.turn_jpeg(jpeg, 90), np.uint8), cv2.IMREAD_COLOR)
    assert out.shape[:2] == (40, 20)
    assert O.turn_jpeg(jpeg, 0) is jpeg and O.turn_jpeg(b"x", 90) is None


def test_datamatrix_on_the_label_gives_the_turn():
    pytest.importorskip("zxingcpp")
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from sinoptik import labels as L
    img = L.render_image(L.Label(L.SLIDE, "10926/26", "000003", 1, "HE"), L.DEFAULT_TEMPLATES[L.SLIDE], 24)
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "JPG", 95)
    jpeg = bytes(ba)
    if O.code_angle(jpeg) is None:
        pytest.skip("this label template has no DataMatrix")
    assert O.code_angle(jpeg) == 0
    for turn in (90, 180, 270):
        assert O.code_angle(O.turn_jpeg(jpeg, turn)) == (360 - turn) % 360


def test_rendered_label_in_all_four_turns_reads_the_same_or_nothing():
    from sinoptik import ocr
    if not ocr.available():
        pytest.skip("RapidOCR nije instaliran")
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from sinoptik import labels as L
    img = L.render_image(L.Label(L.SLIDE, "10926/26", "000003", 1, "HE"), L.DEFAULT_TEMPLATES[L.SLIDE], 24)
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "JPG", 92)
    for turn in O.ANGLES:
        r = S.read_label(O.turn_jpeg(bytes(ba), turn), ocr.read_label_lines, ocr.second_engine() or str)
        assert r.decided()[0] in ("10926/26", None), (turn, r)
        if r.angle is not None:
            assert r.angle == (360 - turn) % 360
