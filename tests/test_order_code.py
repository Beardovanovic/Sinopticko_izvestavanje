"""RO5 (code review of v0.152.1; Bojan 23 Dec 2026, v0.157.0): the bar code on the order sheet and on the container
sticker of all four order types carries the ORDER NUMBER, read back with the program's own reader; the hospital
patient ID is printed as text only."""
from __future__ import annotations

import pytest

from sinoptik import casecode


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _image(w_mm: float, h_mm: float, dpmm: float):
    from PySide6.QtGui import QImage
    img = QImage(round(w_mm * dpmm), round(h_mm * dpmm), QImage.Format_RGB32)
    img.fill(0xFFFFFF)
    return img


def _codes(img) -> list[str]:
    return casecode.decode_zxing(casecode.gray_array(img))


ORDERS = [("imaging_orders", {"number": "IMG-0042/26", "patient_id": "104242", "side": "R", "finding_n": 1,
                              "answers": {"o_procedure": "Core biopsija", "o_cores": 4}}),
          ("lirads_orders", {"number": "IMG-0107/26", "patient_id": "104242", "obs_n": 1, "answers": {}}),
          ("orads_orders", {"number": "GIN-0003/26", "patient_id": "104242", "lesion_n": 2, "kind": "biopsy",
                            "answers": {}}),
          ("thyroid_orders", {"number": "NM-0012/26", "patient_id": "104242", "nodule_n": 1,
                              "answers": {"o_smears": 4}})]


@pytest.mark.parametrize("module, order", ORDERS, ids=[m for m, _o in ORDERS])
def test_the_sticker_code_is_the_order_number(qapp, module, order):
    import importlib

    from PySide6.QtGui import QPainter
    from sinoptik.ui.order_base import LABEL_MM
    ui = importlib.import_module(f"sinoptik.ui.{module}")
    store = importlib.import_module(f"sinoptik.{module}")
    order = dict(order, id=1)
    dpmm = 300 / 25.4                                    # a 300 dpi label printer
    img = _image(*LABEL_MM, dpmm)
    p = QPainter(img)
    try:
        ui.paint_label(p, dpmm, order)
    finally:
        p.end()
    assert _codes(img) == [order["number"]]              # the scan opens exactly this order
    first, _second = store.label_lines(order)
    assert first.startswith("ID 104242") and order["number"] not in first   # the number is beneath the code


def test_the_order_sheet_code_is_the_order_number(qapp):
    from PySide6.QtGui import QPainter
    from sinoptik.ui.order_base import PAGE_MM, paint_order_page
    order = {"id": 1, "number": "NM-0012/26", "patient_id": "104242"}
    dpmm = 300 / 25.4
    img = _image(*PAGE_MM, dpmm)
    p = QPainter(img)
    try:
        paint_order_page(p, dpmm, order, "UPUTNICA", ["ID pacijenta: 104242"])
    finally:
        p.end()
    assert _codes(img) == ["NM-0012/26"]


def test_an_unsaved_order_has_no_code(qapp):
    from PySide6.QtGui import QPainter
    from sinoptik.ui.order_base import LABEL_MM, code_content, paint_sticker
    assert code_content({"patient_id": "104242"}) == ""   # never the patient ID
    dpmm = 300 / 25.4
    img = _image(*LABEL_MM, dpmm)
    p = QPainter(img)
    try:
        paint_sticker(p, dpmm, {"patient_id": "104242"}, ["ID 104242", "vreme: __________"])
    finally:
        p.end()
    assert _codes(img) == []


@pytest.mark.parametrize("typed, read", [
    ("IMG-0042/26", "IMG-0042/26"),
    ("img 42/26", "IMG-0042/26"),
    ("IMG'0042-26", "IMG-0042/26"),          # a scanner typing through the Serbian Latin layout
    ("ИМГ-0042/26", "IMG-0042/26"),          # ... through the Serbian Cyrillic layout
    ("нм-7-26", "NM-0007/26"),
    ("GIN 3 26", "GIN-0003/26"),
    ("104242", "104242"),                    # a patient ID (older paper) is left as it is
    ("  104242 ", "104242"),
])
def test_typed_text(typed, read):
    from sinoptik.ui.order_base import typed_text
    assert typed_text(typed) == read


@pytest.mark.parametrize("module, number", [("imaging_orders", "IMG-0042/26"), ("lirads_orders", "IMG-0042/26"),
                                            ("orads_orders", "GIN-0042/26"), ("thyroid_orders", "NM-0042/26")])
def test_every_store_reads_a_scanned_number(module, number):
    import importlib

    from sinoptik.ui.order_base import typed_text
    store = importlib.import_module(f"sinoptik.{module}")
    scanned = number.replace("-", "'").replace("/", "-")             # the Serbian Latin layout
    assert store.parse_number(typed_text(scanned)) == store.parse_number(number) is not None
