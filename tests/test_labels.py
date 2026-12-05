"""Nalepnice za kasetice i pločice (v0.37): DataMatrix, oznake, ZPL, slanje, PDF, prozor."""
import hashlib
import os
import socket
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import datamatrix as D
from sinoptik import labels as L


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


# ---------------------------------------------------------------- DataMatrix

def _sha(m):
    return hashlib.sha1("".join("".join(map(str, r)) for r in m).encode()).hexdigest()


def test_iso_example_codewords():
    # ISO/IEC 16022 primer "123456": podaci 142 164 186, korekcija 114 25 5 88 102
    cw = D.ascii_codewords("123456")
    assert cw == [142, 164, 186]
    assert D.reed_solomon(cw, 5) == [114, 25, 5, 88, 102]


def test_known_symbols():
    # provereno čitačem (zxing-cpp) pri izradi: oba simbola se čitaju kao upisani tekst
    m = D.encode("10926/26-000001")
    assert (len(m), len(m[0])) == (16, 16)
    assert _sha(m) == "eaa801107ed7fe1ca71431c14319a41f75793bc9"
    r = D.encode("10926/26-0EXT1-2", "rect")
    assert (len(r), len(r[0])) == (12, 26)
    assert _sha(r) == "f4fd1ca7d3d62f207014aa6a17e63de35fc1bbdc"


@pytest.mark.parametrize("n", [1, 5, 12, 30, 60, 100, 140])
def test_finder_pattern(n):
    m = D.encode("A" * n)
    size = next(s for s in D.SIZES if s.rows == len(m) and s.cols == len(m[0]))
    rows, cols = len(m), len(m[0])
    assert all(m[rows - 1][c] == 1 for c in range(cols))          # donja ivica puna
    assert all(m[r][0] == 1 for r in range(rows))                 # leva ivica puna
    assert [m[0][c] for c in range(cols)][:4] == [1, 0, 1, 0]     # gornja naizmenično
    assert m[rows - 2][cols - 1] == 0 and m[rows - 1][cols - 1] == 1
    assert size.data >= len(D.ascii_codewords("A" * n))


def test_too_long_and_diacritics():
    with pytest.raises(D.TooLong):
        D.encode("x" * 200)
    assert D.plain("Šđ Ćč Žž") == "Sd Cc Zz"


# ---------------------------------------------------------------- codes, payload

def test_cassette_codes():
    assert L.cassette_code(1) == "000001"
    assert L.cassette_code("12") == "000012"
    assert L.cassette_code("EXT2") == L.cassette_code("e2") == L.cassette_code("00EXT2") == "EXT2"
    with pytest.raises(ValueError):
        L.cassette_code("A1")
    assert L.parse_cassettes("1-3, 8 EXT1-2, 2") == ["000001", "000002", "000003", "000008", "EXT1", "EXT2"]
    assert L.parse_cassettes("3-1") == ["000001", "000002", "000003"]
    with pytest.raises(ValueError):
        L.parse_cassettes("1-x")
    assert L.describe("000002") == "Kalup 2" and L.describe("0EXT1") == L.describe("EXT1") == "EXT1"


def test_payload_round_trip_and_keyboard_layouts():
    lab = L.Label(L.SLIDE, "10926/26", "000001", 2)
    assert lab.payload() == "10926/26-000001-2"
    assert L.parse_payload(lab.payload()) == ("10926/26", "000001", 2)
    # čitač u režimu tastature na srpskom rasporedu: '/' i '-' mogu izaći kao drugi znaci
    assert L.parse_payload("10926-26'000001'2") == ("10926/26", "000001", 2)
    assert L.parse_payload("10926&26/0EXT1") == ("10926/26", "EXT1", 0)
    assert L.parse_payload("nešto drugo") is None


def test_label_lists():
    cas = L.cassette_labels("010926/2026", ["1", "EXT1"])
    assert [c.payload() for c in cas] == ["10926/26-000001", "10926/26-EXT1"]
    with pytest.raises(ValueError):
        L.cassette_labels("bez broja", ["1"])
    sl = L.slide_labels("10926/26", [L.SlideSpec("1", "HE", 2), L.SlideSpec("2", "HE"),
                                     L.SlideSpec("1", "Ki-67", 1, "N2")])
    assert [(s.code, s.slide, s.stain) for s in sl] == [
        ("000001", 1, "HE"), ("000001", 2, "HE"), ("000002", 1, "HE"), ("000001", 3, "Ki-67")]
    assert sl[3].detail() == "Ki-67 N2"
    assert L.slide_labels("10926/26", [L.SlideSpec("1")], first={"000001": 5})[0].slide == 5


# ---------------------------------------------------------------- ZPL, folder, network

def test_zpl():
    labs = L.cassette_labels("10926/26", ["1", "2"])
    z = L.zpl(labs, L.Template(26, 12, dpi=300))
    assert z.count("^XA") == 2 and z.count("^XZ") == 2
    assert "^PW307" in z and "^BXN" in z and "^FD10926/26-000001^FS" in z and "^CI28" in z
    s = L.zpl(L.slide_labels("10926/26", [L.SlideSpec("1", "Ki-67^x", 1)]), L.Template(25, 25, rotate=180))
    assert "^POI" in s and "Ki-67 x" in s and "^FD10926/26-000001-1^FS" in s
    no_code = L.zpl(labs[:1], L.Template(26, 12, barcode=False))
    assert "^BX" not in no_code


def test_folder_job(tmp_path):
    labs = L.slide_labels("10926/26", [L.SlideSpec("1", "Gomori", 1)])
    p = L.folder_job(labs, tmp_path)
    text = p.read_text("utf-8-sig").splitlines()
    assert text[0].startswith("vrsta;slucaj;kalup")
    assert text[1] == "plocica;10926/26;000001;Kalup 1;1;Gomori;;10926/26-000001-1"
    assert not list(tmp_path.glob("*.tmp"))
    with pytest.raises(L.PrintError):
        L.folder_job(labs, tmp_path / "nema")


def test_send_network():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    got = []

    def accept():
        c, _ = srv.accept()
        with c:
            while chunk := c.recv(4096):
                got.append(chunk)

    t = threading.Thread(target=accept)
    t.start()
    out = L.Output("zpl_net", host="127.0.0.1", port=srv.getsockname()[1],
                   template=L.Template(26, 12))
    msg = L.send(L.cassette_labels("10926/26", ["1"]), out)
    t.join(5)
    srv.close()
    assert "Poslato 1" in msg
    assert b"^FD10926/26-000001^FS" in b"".join(got)


def test_send_errors(tmp_path):
    labs = L.cassette_labels("1/26", ["1"])
    with pytest.raises(L.PrintError):
        L.send([], L.Output("windows"))
    with pytest.raises(L.PrintError):
        L.send(labs, L.Output("zpl_net", host=""))
    with pytest.raises(L.PrintError):
        L.send(labs, L.Output("nepoznat"))
    out = L.Output("zpl_file", path=str(tmp_path / "a.zpl"))
    L.send(labs, out)
    assert (tmp_path / "a.zpl").read_text("utf-8").startswith("^XA")


# ---------------------------------------------------------------- drawing, pages, OCR of the printed label

def test_render_and_pages(app, tmp_path):
    labs = L.cassette_labels("10926/26", ["1", "2", "EXT1"])
    img = L.render_image(labs[0], L.DEFAULT_TEMPLATES[L.CASSETTE], 12)
    assert (img.width(), img.height()) == (312, 144)
    # nešto je nacrtano: ima tamnih piksela
    dark = sum(1 for x in range(0, img.width(), 3) for y in range(0, img.height(), 3)
               if img.pixelColor(x, y).lightness() < 100)
    assert dark > 50
    # one label = one page of the label's size: the pages as the Windows printer gets them (_paint_pages), written
    # here by the test into a file only to count them (labels are never saved as PDF by the program, 5 Dec 2026)
    from PySide6.QtGui import QPdfWriter
    tpl = L.DEFAULT_TEMPLATES[L.CASSETTE]
    w = QPdfWriter(str(tmp_path / "pages.pdf"))
    w.setResolution(300)
    w.setPageLayout(L._page_size(tpl))
    L._paint_pages(w, labs, tpl, w.newPage)
    del w
    data = (tmp_path / "pages.pdf").read_bytes()
    assert data.count(b"/Type /Page") - data.count(b"/Type /Pages") == 3


def test_no_pdf_driver_and_old_pdf_setting_falls_back_to_windows(app, tmp_path):
    from PySide6.QtCore import QSettings
    assert "pdf" not in L.DRIVERS and L.Output().driver == "windows" and not hasattr(L, "write_pdf")
    qs = QSettings(str(tmp_path / "old.ini"), QSettings.IniFormat)
    qs.setValue(f"labels/{L.CASSETTE}/driver", "pdf")                 # a PC set up before 5 Dec 2026
    qs.setValue(f"labels/{L.CASSETTE}/path", str(tmp_path / "n.pdf"))
    qs.sync()
    out = L.load_output(QSettings(str(tmp_path / "old.ini"), QSettings.IniFormat), L.CASSETTE)
    assert out.driver == "windows" and out.printer == ""
    with pytest.raises(L.PrintError):
        L.send(L.cassette_labels("1/26", ["1"]), L.Output("pdf", path=str(tmp_path / "x.pdf")))
    assert not (tmp_path / "x.pdf").exists()


def test_printed_slide_label_reads_like_scanner_labels(app):
    """Odštampana nalepnica pločice mora da se čita istim OCR-om kao skenirane (slučaj gore, kalup ispod)."""
    from sinoptik import ocr
    from sinoptik import slides as S
    if not ocr.available():
        pytest.skip("RapidOCR nije instaliran")
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    for lab in (L.Label(L.SLIDE, "10926/26", "000003", 1, "HE"),
                L.Label(L.SLIDE, "10926/26", "EXT1", 2, "Ki-67", "N2")):
        img = L.render_image(lab, L.DEFAULT_TEMPLATES[L.SLIDE], 24)
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.WriteOnly)
        img.save(buf, "JPG", 92)
        r = S.read_label(bytes(ba), ocr.read_lines)
        assert (r.case, r.code, r.rotated) == ("10926/26", lab.code, False)


# ---------------------------------------------------------------- settings and window

def test_settings_round_trip(app, tmp_path):
    from PySide6.QtCore import QSettings
    qs = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    out = L.Output("zpl_net", "", "10.0.0.9", 6101, "", L.Template(30, 10, 0.5, False, 203, 180))
    L.save_output(qs, L.CASSETTE, out)
    qs.sync()
    back = L.load_output(QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat), L.CASSETTE)
    assert back == out
    fresh = L.load_output(qs, L.SLIDE)
    assert fresh.driver == "windows" and fresh.template == L.DEFAULT_TEMPLATES[L.SLIDE]


def test_dialog(app, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QPushButton
    from sinoptik.ui.labels import LabelDialog
    qs = QSettings(str(tmp_path / "d.ini"), QSettings.IniFormat)
    d = LabelDialog(None, "10926/26", cassettes=["1-3", "EXT1"], settings=qs)
    assert d.kind() == L.CASSETTE
    assert [x.code for x in d.labels()] == ["000001", "000002", "000003", "EXT1"]
    assert d.preview.count() == 4 and "4 nalepnica" in d.count.text()
    d.case.setText("pogrešno")
    d.refresh()
    assert not d.b_print.isEnabled() and "1234/26" in d.status.text()
    d.case.setText("10926/26")
    d.tabs.setCurrentIndex(1)
    d._fill_from_cassettes()
    d.refresh()
    assert [(x.code, x.stain) for x in d.labels()] == [("000001", "HE"), ("000002", "HE"), ("000003", "HE"),
                                                       ("EXT1", "HE")]
    # no PDF: neither a driver nor a button (Bojan, 5 Dec 2026)
    assert d.driver.findData("pdf") == -1 and not hasattr(d, "b_pdf")
    assert not [b for b in d.findChildren(QPushButton) if "PDF" in b.text()]
    # ZPL u datoteku kao način štampe: podešavanje se pamti za pločice
    d.driver.setCurrentIndex(d.driver.findData("zpl_file"))
    d.path.setText(str(tmp_path / "pl.zpl"))
    d.print_labels()
    assert (tmp_path / "pl.zpl").exists() and "Sačuvano 4" in d.status.text()
    assert L.load_output(qs, L.SLIDE).path == str(tmp_path / "pl.zpl")
    d.close()

    s = LabelDialog(None, "5/26", slides=[L.SlideSpec("000002", "Ki-67", 2, "N1")], settings=qs)
    assert s.kind() == L.SLIDE
    assert [(x.code, x.slide, x.stain, x.note) for x in s.labels()] == [("000002", 1, "Ki-67", "N1"),
                                                                        ("000002", 2, "Ki-67", "N1")]
    s.close()
