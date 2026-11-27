"""v0.42: case code (QR + Code 128) on paper and read back by a USB scanner in keyboard mode."""
import os
import random
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import casecode as C  # noqa: E402
from sinoptik import code128, qrcode  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
NUMBERS = ["1/26", "7/26", "99/26", "1234/26", "9999/25", "10926/26", "15000/26"]


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


# ---------------------------------------------------------------- content

def test_content_is_the_main_number():
    assert C.content("1234/26") == "1234/26"
    assert C.content(" 0110 - 0114/2026") == "110/26"        # a range: the first number
    assert C.content("00012/26") == "12/26"                  # leading zeros stripped
    assert C.content("") == "" and C.content("abc") == ""


def test_parse_scan_any_separator():
    for raw in ("1234/26", "1234-26", "1234&26", "1234.26", "1234ž26", "01234/26", "001234_26"):
        assert C.parse_scan(raw) == "1234/26", raw
    assert C.parse_scan("15000/26") == "15000/26"
    for raw in ("0/26", "15001/26", "12//26", "12/2", "12/265", "/26", "1234", "12a/26", "1234/26\n"):
        assert C.parse_scan(raw) is None, raw


def test_one_minute_rule():
    assert C.decide(100.0, None) == "open"
    assert C.decide(100.0, 40.0) == "open"          # 60 s without input
    assert C.decide(100.0, 39.0) == "open"
    assert C.decide(100.0, 41.0) == "ask"           # 59 s
    assert C.decide(100.0, 99.5) == "ask"


# ---------------------------------------------------------------- encoders, read by an independent decoder

def _decode(img):
    import zxingcpp           # test-only dependency (CI installs it), not in the portable build
    return [(r.text, r.format.name) for r in zxingcpp.read_barcodes(img)]


def _raster(matrix, scale, quiet):
    import numpy as np
    a = np.pad(np.array(matrix, dtype=np.uint8), quiet)
    a = np.kron(a, np.ones((scale, scale), dtype=np.uint8))
    return (255 - a * 255).astype(np.uint8)


@pytest.mark.parametrize("text", NUMBERS + ["Sinoptik 0.42 – test", "x" * 40])
def test_qr_decodes(text):
    for level in ("Q", "M"):
        m = qrcode.encode(text, level)
        assert len(m) in (21, 25, 29, 33)
        assert _decode(_raster(m, 5, 4)) == [(text, "QRCode")]


def test_qr_case_number_is_version_1():
    for n in NUMBERS:
        assert len(qrcode.encode(n)) == 21
    with pytest.raises(qrcode.TooLong):
        qrcode.encode("x" * 100)


@pytest.mark.parametrize("text", NUMBERS + ["ABC-xyz 09"])
def test_code128_decodes(text):
    import numpy as np
    row = np.array([0] * 10 + code128.modules(text) + [0] * 10, dtype=np.uint8)
    img = (255 - np.tile(np.repeat(row, 3), (60, 1)) * 255).astype(np.uint8)
    assert _decode(img) == [(text, "Code128")]


def test_code128_reference_values():
    # check symbol of "1234/26": (104 + 1*17 + 2*18 + 3*19 + 4*20 + 5*15 + 6*18 + 7*22) % 103 = 13
    assert C.content("1234/26") == "1234/26"
    assert code128.values("1234/26") == [104, 17, 18, 19, 20, 15, 18, 22, 13, 106]
    assert len(code128.modules("1234/26")) == 9 * 11 + 13


def _qimage_gray(img):
    import numpy as np
    from PySide6.QtGui import QImage
    g = img.convertToFormat(QImage.Format_Grayscale8)
    w, h, bpl = g.width(), g.height(), g.bytesPerLine()
    return np.frombuffer(bytes(g.constBits()), dtype=np.uint8).reshape(h, bpl)[:, :w].copy()


@pytest.mark.parametrize("dpi", [300, 600, 1200])
@pytest.mark.parametrize("kind,fmt", [("bar", "Code128"), ("qr", "QRCode")])
def test_printed_code_reads_and_fits_4_by_2_cm(qapp, dpi, kind, fmt):
    from PySide6.QtGui import QImage, QPainter
    from sinoptik.ui import casecode as U
    dpmm = dpi / 25.4
    for n in ("1234/26", "15000/26", "7/26"):
        w, h = C.code_size_mm(n, kind)
        assert w <= C.MAX_W_MM and h <= C.MAX_H_MM                     # Bojan: at most about 4 × 2 cm
        img = QImage(int((w + 10) * dpmm), int((h + 10) * dpmm), QImage.Format_RGB32)
        img.fill(0xFFFFFF)
        p = QPainter(img)
        dw, dh = U.paint_code(p, 5 * dpmm, 5 * dpmm, dpmm, n, kind)
        p.end()
        assert dw <= C.MAX_W_MM * dpmm + 1 and dh <= C.MAX_H_MM * dpmm + 1
        assert _decode(_qimage_gray(img)) == [(n, fmt)], (n, dpi)       # only the chosen code is printed


def test_modules_are_whole_printer_dots():
    for dpi in (300, 600, 1200):
        dpmm = dpi / 25.4
        for mm in (C.BAR_MODULE_MM, C.QR_MODULE_MM):
            assert abs(mm * dpmm - round(mm * dpmm)) < 0.01


def test_slips_and_gross_sheet_pages(qapp, tmp_path):
    from PySide6.QtGui import QPageSize, QPdfWriter
    from sinoptik.ui import casecode as U

    def writer(name):
        w = QPdfWriter(str(tmp_path / name))
        w.setPageSize(QPageSize(QPageSize.A4))
        w.setResolution(300)
        return w

    assert U.slips_per_page("bar") == (4, 11) and U.slips_per_page("qr") == (9, 11)     # 44 / 99 per A4 sheet
    for kind in ("bar", "qr"):
        cols, rows = U.slips_per_page(kind)
        assert U.print_slips(writer("1.pdf"), "1234/26", 1, (3, 4), kind) == 1
        assert U.print_slips(writer("n.pdf"), "1234/26", cols * rows, None, kind) == 1
        assert U.print_slips(writer("m.pdf"), "1234/26", cols * rows + 1, None, kind) == 2
    assert U.print_gross(writer("g.pdf"), "110-114/26", [("Broj slučaja", "110-114/26")], "Opis: kratak") == 1
    long = "\n".join(f"Red {i}: preparat dužine 12 cm sa tumorom" for i in range(200))
    assert U.print_gross(writer("l.pdf"), "1234/26", [], long) >= 3
    assert (tmp_path / "g.pdf").read_bytes().startswith(b"%PDF")


def test_gross_lines(qapp):
    from sinoptik import gross
    from sinoptik.engine import load_all
    p = load_all(ROOT / "protocols")["stomach"]
    lines = gross.gross_lines(p, {"gross_dimensions": "25 × 6 × 4", "gross_description": "ulcerozni tumor"})
    assert lines[0] == "MAKROSKOPSKI OPIS"
    assert any("ulcerozni tumor" in ln for ln in lines) and any("25 × 6 × 4" in ln for ln in lines)
    assert gross.gross_lines(p, {}) == []


# ---------------------------------------------------------------- scan detection (no Qt)

def _run(det, keys):
    """keys: (text, t, enter). Returns (what reaches the program in order, scans)."""
    out, scans = [], []
    for text, t, enter in keys:
        for k in det.flush_due(t):                   # the timer of the UI
            out.append(k.text)
        eat = det.feed(text, t, enter=enter, payload=None)
        out += [k.text for k in det.released]
        if det.scanned:
            scans.append(det.scanned)
            det.scanned = None
        elif not eat:
            out.append("⏎" if enter else text)
    out += [k.text for k in det.flush()]
    return out, scans


def _typed(text, start=0.0, gap=0.005, enter=True):
    keys, t = [], start
    for ch in text:
        keys.append((ch, t, False))
        t += gap
    if enter:
        keys.append(("", t, True))
    return keys


def test_scanner_burst_is_a_scan_and_is_eaten():
    for raw in ("1234/26", "1234-26", "01234&26", "15000/26"):
        out, scans = _run(C.ScanDetector(), _typed(raw))
        assert out == [] and scans == [C.parse_scan(raw)]
    out, scans = _run(C.ScanDetector(), _typed("1234/26", gap=0.045))   # a slow scanner
    assert scans == ["1234/26"]


def test_not_a_scan_is_given_back_in_order():
    cases = [
        _typed("1234/26", gap=0.120),                       # by hand
        _typed("12/26", gap=0.005, enter=False),            # fast, but no Enter
        _typed("12a4/26", gap=0.005),                       # a letter
        _typed("12//26", gap=0.005),                        # two separators
        _typed("1234567890123", gap=0.005),                 # too long
        _typed("0/26", gap=0.005),                          # not a valid number
        _typed("15001/26", gap=0.005),
        _typed("abc", gap=0.005),                           # does not start with a digit
    ]
    for keys in cases:
        out, scans = _run(C.ScanDetector(), keys)
        assert scans == []
        assert out == [("⏎" if e else t) for t, _, e in keys], keys


def test_fast_hand_typing_never_reorders_or_drops_keys():
    rnd = random.Random(42)
    alphabet = "0123456789/-abc "
    for _ in range(3000):
        keys, t = [], 0.0
        for _ in range(rnd.randint(1, 14)):
            t += rnd.choice([0.005, 0.02, 0.035, 0.055, 0.07, 0.1, 0.3])
            enter = rnd.random() < 0.1
            keys.append(("" if enter else rnd.choice(alphabet), t, enter))
        out, scans = _run(C.ScanDetector(), keys)
        expected = [("⏎" if e else s) for s, _, e in keys]
        if not scans:
            assert out == expected, keys
        else:              # a scan took exactly its own keys out; everything else is there, in order
            assert len(out) < len(expected)
            it = iter(expected)
            assert all(any(x == y for y in it) for x in out), keys


# ---------------------------------------------------------------- the Qt filter

class _Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _host(qapp):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLineEdit, QVBoxLayout, QWidget
    from sinoptik.ui import casecode as U
    w = QWidget()
    edit = QLineEdit(w)
    QVBoxLayout(w).addWidget(edit)
    w.show()
    w.activateWindow()
    QTest.qWaitForWindowActive(w)
    edit.setFocus()
    qapp.processEvents()
    clock = _Clock()
    scans = []
    f = U.ScanFilter(w, lambda n, ask: scans.append((n, ask)), clock=clock)
    qapp.installEventFilter(f)
    return w, edit, f, clock, scans


def _key(qapp, target, ch, clock, gap):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    clock.t += gap
    if ch == "\n":
        ev = QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier, "\r")
    else:
        code = Qt.Key(ord(ch.upper())) if ch.isalnum() and ch.isascii() else Qt.Key_Slash
        ev = QKeyEvent(QEvent.KeyPress, code, Qt.NoModifier, ch)
    qapp.sendEvent(target, ev)


def test_filter_eats_a_scan_and_keeps_typing(qapp):
    from PySide6.QtTest import QTest
    w, edit, f, clock, scans = _host(qapp)
    try:
        assert qapp.focusWidget() is edit and f.listening()
        clock.t += 120                                     # two minutes without input
        for ch in "1234/26\n":
            _key(qapp, edit, ch, clock, 0.004)
        QTest.qWait(20)
        assert scans == [("1234/26", False)] and edit.text() == ""
        # by hand, then fast digits: everything arrives, in order
        for ch in "12":
            _key(qapp, edit, ch, clock, 0.2)
        for ch in "345x6":
            _key(qapp, edit, ch, clock, 0.02)
        QTest.qWait(150)                                   # the last digit comes back after the gap
        assert edit.text() == "12345x6"
        # input 30 s ago -> ask
        clock.t += 30
        for ch in "77/26\n":
            _key(qapp, edit, ch, clock, 0.004)
        QTest.qWait(20)
        assert scans[-1] == ("77/26", True) and edit.text() == "12345x6"
        # a mouse click counts as input, a scan does not
        clock.t += 120
        for ch in "8/26\n":
            _key(qapp, edit, ch, clock, 0.004)
        QTest.qWait(20)
        assert scans[-1] == ("8/26", False)
        QTest.mouseClick(edit, __import__("PySide6.QtCore", fromlist=["Qt"]).Qt.LeftButton)
        clock.t += 59
        for ch in "9/26\n":
            _key(qapp, edit, ch, clock, 0.004)
        QTest.qWait(20)
        assert scans[-1] == ("9/26", True)
    finally:
        qapp.removeEventFilter(f)
        w.close()


def test_filter_ignores_scans_under_a_dialog(qapp):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDialog, QLineEdit, QVBoxLayout
    w, edit, f, clock, scans = _host(qapp)
    d = QDialog(w)
    d.setModal(True)
    de = QLineEdit(d)
    QVBoxLayout(d).addWidget(de)
    d.show()
    QTest.qWaitForWindowActive(d)
    de.setFocus()
    qapp.processEvents()
    try:
        assert not f.listening()
        for ch in "1234/26\n":
            _key(qapp, de, ch, clock, 0.004)
        QTest.qWait(20)
        assert scans == [] and de.text() == "1234/26"        # the dialog gets the keys, nothing opens
    finally:
        d.close()
        qapp.removeEventFilter(f)
        w.close()


# ---------------------------------------------------------------- the main window

@pytest.fixture()
def win(qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox
    import sinoptik.ui.main_window as MW
    from sinoptik.db import CaseDB
    from sinoptik.engine import load_all
    protocols = load_all(ROOT / "protocols")
    db = CaseDB(tmp_path / "s.db", protocols)
    for n in ("1234/26", "110-114/26"):
        db.save(None, {"case_number": n, "patient_id": "HID-1"}, protocols["stomach"], {}, "tekst", "draft")
    asked, answers = [], []
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a, **k: asked.append(a[2]) or (answers.pop(0) if answers else QMessageBox.No))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: asked.append(a[2]))
    w = MW.MainWindow(protocols, db)
    w.settings = QSettings(str(tmp_path / "t.ini"), QSettings.IniFormat)
    yield w, db, asked, answers
    w.dirty = False
    w.close()


def test_scan_opens_the_case(win):
    from PySide6.QtWidgets import QMessageBox
    w, db, asked, answers = win
    w.open_scanned("112/26", ask=False)                       # idle: straight away, a range by any number
    assert w.f_case.text() == "110-114/26" and asked == []
    assert w.search.text() == "112/26"                         # and the list on the left shows it
    w.open_scanned("1234/26", ask=True)                       # active: asked, default No
    assert asked[-1] == "Skeniran je kod za slučaj 1234/26. Otvoriti ga?" and w.f_case.text() == "110-114/26"
    assert w.search.text() == "112/26"                         # declined: neither field changes
    answers.append(QMessageBox.Yes)
    w.open_scanned("1234/26", ask=True)
    assert w.f_case.text() == "1234/26"
    n = len(asked)
    w.open_scanned("1234/26", ask=True)                       # already open: nothing asked
    assert len(asked) == n


def test_scan_never_loses_unsaved_text(win):
    from PySide6.QtWidgets import QMessageBox
    w, db, asked, answers = win
    w.open_scanned("1234/26")
    w.f_pid.setText("HID-izmenjen")
    assert w.dirty
    answers.append(QMessageBox.Cancel)                        # "Nesačuvane izmene": Odustani
    w.open_scanned("112/26", ask=False)
    assert asked[-1].startswith("Postoje nesačuvane izmene") and w.f_case.text() == "1234/26"
    assert w.f_pid.text() == "HID-izmenjen"


def test_scan_of_an_unknown_number(win):
    from PySide6.QtWidgets import QMessageBox
    w, db, asked, answers = win
    count = len(db.search())
    w.open_scanned("555/26", ask=False)                       # default No: nothing happens
    assert asked[-1] == "Slučaj 555/26 ne postoji. Započeti novi slučaj sa tim brojem?"
    assert len(db.search()) == count
    answers.append(QMessageBox.Yes)
    w.open_scanned("555/26", ask=False)
    assert w.case_id is None and w.f_case.text() == "555/26" and len(db.search()) == count   # nothing saved


# ---------------------------------------------------------------- position of the code on A4

def test_grid_cells_and_guard_band():
    assert (C.GRID_COLS, C.GRID_ROWS) == (21, 29)
    assert C.DEFAULT_KIND == "bar" and C.parse_kind(None) == "bar" and C.parse_kind("qr") == "qr"
    assert C.footprint("bar") == (4, 2) and C.footprint("qr") == (2, 2)      # 15000/26: 36.3 × 17.2 / 14.7 × 19 mm
    assert C.limits("bar") == (1, 16, 1, 26) and C.limits("qr") == (1, 18, 1, 26)
    assert C.default_cell("bar") == (16, 1) and C.default_cell("qr") == (18, 1)      # top right
    assert C.clamp(0, 0) == (1, 1) and C.clamp(20, 28) == (16, 26) and C.clamp(5, 10) == (5, 10)
    assert C.clamp(20, 28, "qr") == (18, 26)
    assert C.parse_cell(None) == (16, 1) and C.parse_cell("x") == (16, 1) and C.parse_cell("3,4") == (3, 4)
    assert C.parse_cell("19,28") == (16, 26) and C.cell_text(40, -3) == "16,1"
    for kind in ("bar", "qr"):
        for col in range(C.GRID_COLS):
            for row in range(C.GRID_ROWS):
                x, y, w, h = C.code_rect_mm(C.clamp(col, row, kind), kind=kind)
                assert x >= C.EDGE_MM and y >= C.EDGE_MM
                assert x + w <= C.PAGE_W_MM - C.EDGE_MM and y + h <= C.PAGE_H_MM - C.EDGE_MM
    assert C.code_rect_mm((3, 4), "1234/26")[:2] == (30.0, 40.0)   # cm from the paper edge


def test_code_lands_on_its_cell(qapp):
    from PySide6.QtGui import QImage, QPainter
    from sinoptik.ui import casecode as U
    dpmm = 200 / 25.4
    img = QImage(int(210 * dpmm), int(297 * dpmm), QImage.Format_RGB32)
    img.fill(0xFFFFFF)
    p = QPainter(img)
    U.paint_at_cell(p, dpmm, (3, 20), "1234/26", "qr")
    U.paint_at_cell(p, dpmm, (12, 5), "1234/26", "bar")
    p.end()
    import zxingcpp
    res = {r.format.name: r for r in zxingcpp.read_barcodes(_qimage_gray(img))}
    assert res["QRCode"].text == res["Code128"].text == "1234/26"
    q = 4 * C.QR_MODULE_MM
    tl = res["QRCode"].position.top_left
    assert abs(tl.x / dpmm - (30 + q)) < 1.5 and abs(tl.y / dpmm - (200 + q)) < 1.5
    b = res["Code128"].position.top_left
    assert abs(b.x / dpmm - (120 + 10 * C.BAR_MODULE_MM)) < 1.5 and 50 - 0.5 < b.y / dpmm < 50 + C.BAR_HEIGHT_MM


def test_text_flows_around_the_code(qapp, tmp_path):
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QFont, QPageSize, QPdfWriter
    from sinoptik.ui import casecode as U
    w = QPdfWriter(str(tmp_path / "f.pdf"))
    w.setPageSize(QPageSize(QPageSize.A4))
    w.setResolution(300)
    d = 300 / 25.4
    font = QFont("Arial")
    font.setPixelSize(round(3.9 * d))
    paras = [(" ".join(["preparat dužine 12 cm sa ulceroznim tumorom"] * 6), font) for _ in range(120)]
    body = U.body_rect(d)
    for cell in [(12, 1), (1, 1), (6, 14), (12, 26), (1, 26)]:
        x, y, cw, ch = C.code_rect_mm(cell)
        reserved = QRectF(x * d, y * d, cw * d, ch * d)
        pad = U.TEXT_PAD_MM * d
        pages = U.flow_lines(paras, body, reserved.adjusted(-pad, -pad, pad, pad), w)
        assert len(pages) >= 2
        for lines in pages:
            assert lines
            for _layout, line in lines:
                r = QRectF(line.position().x(), line.position().y(), line.naturalTextWidth(), line.height())
                assert not r.intersects(reserved), cell
                assert body.adjusted(-1, -1, 1, 1).contains(r) or r.width() == 0, cell
        # nothing is lost: every paragraph's text is laid out
        n = sum(1 for lines in pages for _ in lines)
        assert n >= len(paras)
    long = "\n".join(f"Red {i}: preparat" for i in range(150))
    assert U.print_gross(w, "1234/26", [("Broj slučaja", "1234/26")], long, (6, 14)) >= 2


def test_position_dialog_saves_for_all_computers(qapp, tmp_path):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from sinoptik.db import CaseDB
    from sinoptik.engine import load_all
    from sinoptik.ui import casecode as U
    db = CaseDB(tmp_path / "p.db", load_all(ROOT / "protocols"))
    assert U.shared_layout(db) == ("bar", (16, 1))
    dlg = U.PositionDialog(db)
    assert dlg.kind.currentData() == "bar"
    g = dlg.grid
    px, m = g.PX, g.MARGIN
    QTest.mouseClick(g, Qt.LeftButton, pos=QPoint(m + 3 * px + px // 2, m + 20 * px + px // 2))
    assert g.cell == (3, 20) and "3 cm od leve i 20 cm od gornje" in dlg.where.text()
    QTest.mouseClick(g, Qt.LeftButton, pos=QPoint(m + 20 * px + 5, m + 28 * px + 5))     # off the page: back inside
    assert g.cell == (16, 26)
    dlg.kind.setCurrentIndex(dlg.kind.findData("qr"))                     # the footprint follows the kind
    assert g.kind == "qr" and g.cell == (16, 26) and "2 × 2 cm" in dlg.where.text()
    g.set_cell(19, 3)
    assert g.cell == (18, 3)
    dlg.b_default.click()
    assert g.cell == (18, 1)
    g.set_cell(4, 7)
    dlg.save()
    assert db.setting(C.POSITION_KEY) == "4,7" and db.setting(C.KIND_KEY) == "qr"
    assert U.shared_layout(db) == ("qr", (4, 7))


def test_one_filter_for_all_windows(win, qapp):
    from PySide6.QtTest import QTest
    import sinoptik.ui.main_window as MW
    w, db, asked, answers = win
    w2 = MW.MainWindow(w.protocols, db)
    try:
        assert w.scan_filter is w2.scan_filter
        w.show()
        w.activateWindow()
        QTest.qWaitForWindowActive(w)
        w.f_case.setFocus()
        qapp.processEvents()
        f = w.scan_filter
        assert f.listening()
        clock = _Clock()
        f.clock, f.last_input = clock, None
        for ch in "112/26\n":
            _key(qapp, qapp.focusWidget(), ch, clock, 0.004)
        QTest.qWait(30)
        assert w.f_case.text() == "110-114/26"                 # idle: opened, by any number of the range
    finally:
        import time
        f.clock, f.last_input = time.monotonic, time.monotonic()
        w2.dirty = False
        w2.close()


def test_parse_scan_ignores_spaces_around_slash():
    for raw in ("1234 / 26", "1234\t/26", "1234/ 26"):
        assert C.parse_scan(raw) == "1234/26", raw


def test_scan_of_either_number_finds_the_case_that_owns_it(tmp_path):
    """v0.48: an ex tempore case and its linked regular case each own one number – a scanned code of either
    number finds only its owner (open_scanned looks the number up with db.numbered_cases). Written against the
    database because the window is being reworked for v0.48; open_scanned itself is covered above."""
    from sinoptik.db import CaseDB
    from sinoptik.engine import load_all
    protocols = load_all(ROOT / "protocols")
    db = CaseDB(tmp_path / "s.db", protocols)
    et = db.save(None, {"case_number": "812/26", "patient_id": "HID-1", "et_stage": "finding"},
                 protocols["stomach"], {}, "ex tempore", "final")
    main = db.create_linked_case(et, "0813/26", protocols["stomach"])
    assert db.et_link(main)[0] == "main" and db.et_link(main)[1]["case_number"] == "812/26"
    assert db.et_link(et)[0] == "frozen"
    for scanned, owner in (("812/26", et), ("813/26", main)):
        number = C.parse_scan(scanned)
        assert [r["id"] for r in db.numbered_cases(number)] == [owner], scanned
    assert C.content(db.get(main)["case_number"]) == "813/26"     # its printed code carries its own number
