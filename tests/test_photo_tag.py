"""v0.62 (Bojan 29 Nov 2026): „Oznaka za fotografiju” – a printed tag with the case number and the case code put
beside the specimen – and ONE barcode logic for every code Sinoptik prints and reads."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import casecode as C  # noqa: E402
from sinoptik import labels as L  # noqa: E402

zxingcpp = pytest.importorskip("zxingcpp")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _sheet_code(number, kind, dpmm=12.0):
    from PySide6.QtGui import QColor, QImage, QPainter
    from sinoptik.ui import casecode as U
    w, h = C.code_size_mm(number, kind)
    img = QImage(round((w + 10) * dpmm), round((h + 10) * dpmm), QImage.Format_RGB32)
    img.fill(QColor("white"))
    p = QPainter(img)
    U.paint_code(p, 5 * dpmm, 5 * dpmm, dpmm, number, kind)
    p.end()
    return img


# ---------------------------------------------------------------- one reader for every printed code
@pytest.mark.parametrize("kind", ["bar", "qr"])
def test_grossing_sheet_code_reads_through_the_one_reader(qapp, kind):
    assert C.read_image_codes(_sheet_code("10926/26", kind)) == ["10926/26"]


@pytest.mark.parametrize("label", [L.Label(L.CASSETTE, "10926/26", "000002"),
                                   L.Label(L.CASSETTE, "812/26", "EXT1"),
                                   L.Label(L.SLIDE, "10926/26", "000002", 3, "HE")])
def test_cassette_and_slide_labels_read_through_the_one_reader(qapp, label):
    img = L.render_image(label, L.DEFAULT_TEMPLATES[label.kind], px_per_mm=24.0)
    assert C.read_image_codes(img) == [label.case_number]


@pytest.mark.parametrize("size", list(C.TAG_SIZES))
@pytest.mark.parametrize("kind", ["bar", "qr"])
def test_photo_tag_reads_and_carries_the_case_code(qapp, kind, size):
    from sinoptik.ui.casecode import render_photo_tag
    for number in ("7/26", "15000/26"):
        img = render_photo_tag(number, kind, size, dpmm=10.0)
        found = [r.text for r in zxingcpp.read_barcodes(C.gray_array(img))]
        assert found == [C.content(number)]                     # exactly the payload of every case code
        assert C.read_image_codes(img) == [number]


def test_case_of_code_takes_every_payload():
    assert C.case_of_code("1234/26") == "1234/26"
    assert C.case_of_code("1234&26") == "1234/26"            # a scanner on a Serbian keyboard layout
    assert C.case_of_code(L.Label(L.SLIDE, "10926/26", "000002", 1).payload()) == "10926/26"
    assert C.case_of_code("10926/26-EXT1") == "10926/26"
    for bad in ("", "hello", "99999/26", "0/26", "1234"):
        assert C.case_of_code(bad) is None


@pytest.mark.parametrize("kind", ["bar", "qr"])
def test_usb_scanner_reading_a_tag_opens_the_case_like_the_case_code(qapp, kind):
    """A keyboard-mode scanner types what the tag's code holds: the ScanDetector (the one path that opens a
    scanned case, main_window.open_scanned) takes it exactly as it takes the case code of the grossing sheet."""
    from sinoptik.ui.casecode import render_photo_tag
    for number in ("1234/26", "110-114/26"):
        text = zxingcpp.read_barcodes(C.gray_array(render_photo_tag(C.content(number), kind)))[0].text
        sheet = zxingcpp.read_barcodes(C.gray_array(_sheet_code(C.content(number), kind)))[0].text
        assert text == sheet
        det, t = C.ScanDetector(), 0.0
        for ch in text:
            assert det.feed(ch, t)
            t += 0.005
        assert det.feed("", t, enter=True) and det.scanned == C.content(number)


def test_tag_sizes_and_module_setting():
    lay = C.tag_layout("15000/26", "qr", "a6")
    assert lay["w"] == 105 and lay["h"] == 148
    x, y, w, h = lay["code"]
    assert x >= C.TAG_MARGIN_MM and y + h <= 148 - C.TAG_MARGIN_MM + 1e-6
    assert w / (21 + 2 * C.QR_QUIET) == pytest.approx(1.5)      # 1.5 mm modules on A6
    assert C.tag_layout("15000/26", "bar", "a6")["scale"] * C.BAR_MODULE_MM == pytest.approx(0.6)
    # never wider than the tag: the module shrinks
    for size in C.TAG_SIZES:
        for kind in ("bar", "qr"):
            lay = C.tag_layout("15000/26", kind, size, module_mm=4.0)
            x, y, w, h = lay["code"]
            assert x >= C.TAG_MARGIN_MM - 1e-6 and x + w <= lay["w"] - C.TAG_MARGIN_MM + 1e-6
            assert y + h <= lay["h"] - C.TAG_MARGIN_MM + 1e-6
    assert C.tag_module("a6", "2,5") == 2.5 and C.tag_module("a6", "x") == 1.5 and C.tag_module("a6", "9") == 1.5


# ---------------------------------------------------------------- synthetic photos of a specimen with its tag
def _photo(tag, angle=0.0, blur=False, glare=False, frame=(4000, 3000), at=(2600, 900)):
    """A 'whole-specimen' frame 40 cm wide at 4000 px (10 px/mm) with the tag (rendered at 10 px/mm) on it."""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter, QRadialGradient, QTransform
    if angle:
        tag = tag.transformed(QTransform().rotate(angle), Qt.SmoothTransformation)
    if blur:
        tag = tag.scaled(tag.width() // 2, tag.height() // 2, Qt.IgnoreAspectRatio, Qt.SmoothTransformation) \
            .scaled(tag.width(), tag.height(), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    img = QImage(*frame, QImage.Format_RGB32)
    img.fill(QColor(70, 80, 95))                                     # the cutting board
    p = QPainter(img)
    p.setBrush(QColor(170, 90, 85))
    p.setPen(Qt.NoPen)
    p.drawEllipse(QRectF(400, 500, 1800, 1500))                      # the specimen
    p.drawImage(QPointF(*at), tag)
    if glare:
        g = QRadialGradient(QPointF(at[0] + tag.width() * 0.25, at[1] + tag.height() * 0.2), tag.width() * 0.35)
        g.setColorAt(0, QColor(255, 255, 255, 230))
        g.setColorAt(1, QColor(255, 255, 255, 0))
        p.setBrush(g)
        p.drawRect(QRectF(at[0], at[1], tag.width(), tag.height()))
    p.end()
    return img


@pytest.mark.parametrize("size", ["a6", "label"])
@pytest.mark.parametrize("kind", ["bar", "qr"])
@pytest.mark.parametrize("angle,blur,glare", [(0, False, False), (180, False, False), (90, False, False),
                                              (17, False, False), (0, True, False), (0, False, True)])
def test_tag_is_read_from_a_specimen_photo(qapp, tmp_path, kind, size, angle, blur, glare):
    from sinoptik.ui.casecode import render_photo_tag
    from sinoptik import photo_assign as A
    from sinoptik.photos import CaseKey
    tag = render_photo_tag("10926/26", kind, size, dpmm=10.0)
    img = _photo(tag, angle, blur, glare)
    path = tmp_path / "foto.jpg"
    assert img.save(str(path), "JPG", 90)
    assert A.read_codes(str(path)) == [(CaseKey(10926, 2026),)]


def test_label_printer_tag_is_small_in_the_frame(qapp):
    """The 60 × 40 mm tag covers 2 % of the frame and is still read."""
    from sinoptik.ui.casecode import render_photo_tag
    tag = render_photo_tag("321/26", "qr", "label", dpmm=10.0)
    img = _photo(tag)
    assert tag.width() * tag.height() / (img.width() * img.height()) <= 0.02
    assert C.read_image_codes(img) == ["321/26"]


def test_tags_print_one_per_page_to_pdf(qapp, tmp_path):
    from PySide6.QtCore import QSizeF
    from PySide6.QtGui import QPageSize
    from PySide6.QtPrintSupport import QPrinter
    from sinoptik.ui.casecode import print_photo_tags
    pdf = tmp_path / "oznake.pdf"
    printer = QPrinter(QPrinter.HighResolution)
    printer.setOutputFormat(QPrinter.PdfFormat)
    printer.setOutputFileName(str(pdf))
    printer.setPageSize(QPageSize(QSizeF(105, 148), QPageSize.Millimeter, "Oznaka", QPageSize.ExactMatch))
    assert print_photo_tags(printer, ["812/26", "813/26"], "qr", "a6", copies=2) == 4
    del printer
    assert pdf.read_bytes().startswith(b"%PDF")


def test_tag_numbers_one_per_number_of_an_ex_tempore_pair(qapp):
    from types import SimpleNamespace
    from sinoptik.ui.casecode import tag_numbers

    class _Db:
        def __init__(self, link):
            self.link = link

        def et_link(self, case_id):
            return self.link
    w = SimpleNamespace(f_case=SimpleNamespace(text=lambda: "813/26"), case_id=1,
                        db=_Db(("main", {"case_number": "812/26"})))
    assert tag_numbers(w) == ["813/26", "812/26"]
    w.db = _Db((None, None))
    w.f_case = SimpleNamespace(text=lambda: "110-114/26")         # a range: the first number, as every case code
    assert tag_numbers(w) == ["110/26"]


def test_only_technician_and_admin_see_the_tag(qapp, tmp_path):
    from pathlib import Path
    from sinoptik.db import CaseDB
    from sinoptik.engine import load_all
    from sinoptik.ui.main_window import MainWindow, _ActivityFilter
    db = CaseDB(tmp_path / "t.db", load_all(Path(__file__).resolve().parents[1] / "protocols"))
    seen = {}
    for name, level, kw in (("adm", "admin", {}), ("pat", "pathologist", {}), ("teh", "technician", {"lab": "histo"})):
        u = db.users.create(name, name.title(), level, "lozinka-1234", must_change=False, **kw)
        w = MainWindow(db.protocols, db, u)
        seen[level] = w.a_tag.isVisible() == w.a_slip.isVisible() and w.a_slip.isVisible()
        w.dirty = False
        w.close()
        for f in w.findChildren(_ActivityFilter):
            qapp.removeEventFilter(f)
    assert seen == {"admin": True, "pathologist": False, "technician": True}
