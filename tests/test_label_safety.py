"""v0.58 safety fix: a slide is never filed on RapidOCR's reading alone (Tesseract missing or failed)."""
import os
import sqlite3

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import slides as S


def _a(lines):
    return lambda jpeg, upside_down=False: lines


def _b(answers):
    return lambda line: answers[str(line)]


# The six upside-down labels of the test set (29 Nov 2026) where RapidOCR put the number and '/yy' in two boxes:
# its lines join into a wrong case number. (what RapidOCR read, what Tesseract read on the same lines, the truth)
UPSIDE_DOWN = [
    (["000029", "/25 12624"], ["620000", "12624/25"], "12624/25"),
    (["000038", "/24 13417"], ["8E0000", "13417/24"], "13417/24"),
    (["000040", "/26 5"], ["00000", "5/26"], "5/26"),
    (["000034", "/24 10178"], ["E0000", "10178/24"], "10178/24"),
    (["000005", "/25 8964"], ["00000", "8964/25"], "8964/25"),
    (["0EXT2", "/24 572"], ["1X30", "572/24"], "572/24"),
]


@pytest.mark.parametrize("lines_a, lines_b, truth", UPSIDE_DOWN)
def test_upside_down_split_number_is_never_filed_on_rapidocr_alone(lines_a, lines_b, truth):
    r = S.read_label(b"x", _a(lines_a), None)                         # Tesseract missing
    assert r.case is not None and r.case != truth                    # RapidOCR's joined number is wrong …
    assert r.decided() == (None, None, False)                        # … and it is not filed
    r = S.read_label(b"x", _a(lines_a), lambda line: None)            # Tesseract failed
    assert r.decided() == (None, None, False)
    r = S.read_label(b"x", _a(lines_a), _b(dict(zip(lines_a, lines_b))))   # Tesseract reads it otherwise
    assert r.second and r.decided() == (None, None, False)


def test_rapidocr_alone_files_nothing():
    a = _a(["10926/26", "000002"])
    assert S.read_label(b"x", a, None).decided() == (None, None, False)
    assert S.read_label(b"x", a, lambda line: None).decided() == (None, None, False)
    assert S.read_label(b"x", a, _b({"10926/26": "10926/26", "000002": "000002"})).decided() == \
        ("10926/26", "000002", False)


def test_index_without_tesseract_puts_slides_in_nerazvrstani():
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    idx.record_ocr("slide-2026-11-26T08-01-00-R1-S1", None, None, "", False,
                   S.read_label(b"x", _a(["000029", "/25 12624"]), None))
    assert idx.for_case("29/25") == [] and len(idx.unassigned()) == 1
