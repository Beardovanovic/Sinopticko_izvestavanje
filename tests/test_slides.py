"""Skenirani preparati (3DHISTECH, DICOM i .mrxs) – v0.31."""
import os
import sqlite3
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import slides as S


def _jpeg(text: str = "", size=(320, 240), upside_down: bool = False) -> bytes:
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    img = QImage(*size, QImage.Format_RGB32)
    img.fill(QColor(205, 215, 235))
    if text:
        p = QPainter(img)
        f = QFont("Arial")
        f.setPixelSize(size[1] // 6)
        p.setFont(f)
        p.setPen(QColor(20, 20, 30))
        for i, line in enumerate(text.split("\n")):
            p.drawText(0, int(size[1] * (0.3 + 0.35 * i)), size[0], size[1] // 4, Qt.AlignHCenter, line)
        p.end()
    if upside_down:
        from PySide6.QtGui import QTransform
        img = img.transformed(QTransform().rotate(180))
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "JPG", 92)
    return bytes(ba)


def _dicom(path: Path, kind: str, jpeg: bytes):
    import pydicom
    from pydicom.dataset import FileDataset, FileMetaDataset
    from pydicom.encaps import encapsulate
    from pydicom.uid import JPEGBaseline8Bit, generate_uid
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = "1.2.840.10008.5.1.4.1.1.77.1.6"
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = JPEGBaseline8Bit
    ds = FileDataset(str(path), {}, file_meta=meta, preamble=b"\0" * 128)
    ds.SOPClassUID = meta.MediaStorageSOPClassUID
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.ImageType = ["ORIGINAL", "PRIMARY", kind, "NONE"]
    ds.PatientName = "Unscheduled^Patient^1"
    ds.Rows, ds.Columns, ds.SamplesPerPixel = 240, 320, 3
    ds.PhotometricInterpretation = "YBR_FULL_422"
    ds.BitsAllocated, ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 8, 8, 7, 0
    ds.PlanarConfiguration = 0
    ds.NumberOfFrames = 1
    ds.PixelData = encapsulate([jpeg])
    ds["PixelData"].is_undefined_length = True
    path.parent.mkdir(parents=True, exist_ok=True)
    pydicom.dcmwrite(str(path), ds, enforce_file_format=True)


def _slide(root: Path, name: str, label_text: str = "") -> Path:
    d = root / name
    _dicom(d / "2", "LABEL", _jpeg(label_text))
    _dicom(d / "3", "OVERVIEW", _jpeg("", (120, 320)))
    (d / "4_0").write_bytes(b"\0" * 1000)                      # pyramid: never opened
    (root / f"{name}.xml").write_text("<CaseCenterSlideMetadata><barcode></barcode></CaseCenterSlideMetadata>")
    return d


def _mrxs(root: Path, name: str, label: bytes, macro: bytes | None = None, whole: bytes | None = None) -> Path:
    """Minimal .mrxs slide as the scanner writes it (layout per OpenSlide): name.mrxs + folder with
    Slidedat.ini, Index.dat and one Data file holding the associated JPEGs and a 2 × 2 grid of scan tiles."""
    import struct
    d = root / name
    d.mkdir(parents=True)
    (root / f"{name}.mrxs").write_bytes(b"\0" * 16)
    slide_id = "a1b2c3d4"
    images = [macro or _jpeg("", (120, 320)), label, whole or _jpeg("staklo", (160, 440))]   # macro, label, whole
    tiles = [_jpeg(str(i), (40, 30)) for i in range(4)]                                       # scan, level 0
    data = b"\0" * 64
    spots, tile_spots = [], []
    for img in images:
        spots.append((len(data), len(img)))
        data += img
    for t in tiles:
        tile_spots.append((len(data), len(t)))
        data += t
    (d / "Data0000.dat").write_bytes(data)
    head = b"01.02" + slide_id.encode()
    hier_table = len(head) + 8                     # hier root, nonhier root, then the record tables
    nonhier_table = hier_table + 4
    base = nonhier_table + 4 * len(images)
    body = b""
    hier_page = base + len(body)                   # first page: no items, points to the data page
    body += struct.pack("<ii", 0, hier_page + 8) + struct.pack("<ii", len(tiles), 0)
    body += b"".join(struct.pack("<4i", i, pos, size, 0) for i, (pos, size) in enumerate(tile_spots))
    pages = []
    for pos, size in spots:
        page = base + len(body)
        body += struct.pack("<ii", 0, page + 8) + struct.pack("<iiii", 1, 0, 0, 0) + struct.pack("<iii", pos, size, 0)
        pages.append(page)
    index = (head + struct.pack("<ii", hier_table, nonhier_table) + struct.pack("<i", hier_page)
             + b"".join(struct.pack("<i", pg) for pg in pages) + body)
    (d / "Index.dat").write_bytes(index)
    (d / "Slidedat.ini").write_text(
        "[GENERAL]\nSLIDE_ID = " + slide_id + "\nSLIDE_CREATIONDATETIME = 23/11/2026 17:12:39\n"
        "SLIDE_CREATION_FINISHED = True\nOBJECTIVE_MAGNIFICATION = 20\nIMAGENUMBER_X = 2\nIMAGENUMBER_Y = 2\n\n"
        "[HIERARCHICAL]\nINDEXFILE = Index.dat\nHIER_COUNT = 1\nHIER_0_NAME = Slide zoom level\nHIER_0_COUNT = 1\n"
        "HIER_0_VAL_0 = ZoomLevel_0\nHIER_0_VAL_0_SECTION = LAYER_0_LEVEL_0_SECTION\n"
        "NONHIER_COUNT = 1\nNONHIER_0_NAME = Scan data layer\nNONHIER_0_COUNT = 3\n"
        "NONHIER_0_VAL_0 = ScanDataLayer_SlideThumbnail\nNONHIER_0_VAL_0_SECTION = THUMB\n"
        "NONHIER_0_VAL_1 = ScanDataLayer_SlideBarcode\nNONHIER_0_VAL_1_SECTION = BARCODE\n"
        "NONHIER_0_VAL_2 = ScanDataLayer_WholeSlide\nNONHIER_0_VAL_2_SECTION = WHOLE\n\n"
        "[WHOLE]\nWHOLE_SLIDE_IMAGE_TYPE = JPEG\n\n"
        "[NONHIERLAYER_0_SECTION]\nSCANNER_HARDWARE_VERSION = Pannoramic 250\nSCANNING_TIME_IN_SEC = 186\n"
        "SCANNED_FOV_COUNT = 1045\n\n[LAYER_0_LEVEL_0_SECTION]\nMICROMETER_PER_PIXEL_X = 0.1977\n"
        "DIGITIZER_WIDTH = 40\nDIGITIZER_HEIGHT = 30\nIMAGE_FORMAT = JPEG\nIMAGE_CONCAT_FACTOR = 0\n\n"
        "[THUMB]\nTHUMBNAIL_IMAGE_TYPE = JPEG\n\n[BARCODE]\nBARCODE_IMAGE_TYPE = JPEG\n\n"
        "[DATAFILE]\nFILE_COUNT = 1\nFILE_0 = Data0000.dat\n", encoding="utf-8")
    return d


def _snapshot(root: Path) -> dict:
    return {str(p.relative_to(root)): (p.stat().st_size, p.stat().st_mtime_ns) for p in root.rglob("*")}


def test_folder_names():
    n = "slide-2026-11-04T07-06-34-R1-S12"
    assert S.scan_time(n).isoformat() == "2026-11-04T07:06:34"
    assert S.slot(n) == "R1-S12" and S.scan_time("nesto") is None and S.slot("nesto") == ""


@pytest.mark.parametrize("lines,expected", [
    (["10741/26", "000001"], ("10741/26", "000001", False)),
    (["10741 / 26", "000003"], ("10741/26", "000003", False)),
    (["10741/26 000002"], ("10741/26", "000002", False)),
    (["10926/26", "OEXT2"], ("10926/26", "EXT2", False)),     # ex tempore 2: 0 or letter O in front dropped
    (["0EXT2", "10926/26"], ("10926/26", "EXT2", True)),      # label image upside down
    (["1111/26", "EXT 2"], ("1111/26", "EXT2", False)),       # v0.62: OCR put a space in: still cassette EXT 2
    (["1111/26 EXT 02"], ("1111/26", "EXT2", False)),
    (["1111/26", "0EXT    0002"], ("1111/26", "EXT2", False)),  # any spaces, any zeros (Bojan, 29 Nov)
    (["1111/26", "EXT0002"], ("1111/26", "EXT2", False)),
    (["EXT 123/26"], ("123/26", "EXT", False)),               # … but never eats the case number
    (["x", "07/26"], ("7/26", None, False)),
    (["10741/26"], ("10741/26", None, False)),
    (["hut", "894413"], (None, None, False)),                  # handwriting read without the '/': never guessed
    (["1074126", "000001"], (None, None, False)),
    ([], (None, None, False)),
])
def test_parse_label_text(lines, expected):
    assert S.parse_label_text(lines) == expected


def test_read_label_turns_upside_down_label():
    def ocr(jpeg, upside_down=False):
        return ["10926/26", "OEXT2"] if upside_down else ["0EXT2", "10926/26"]
    r = S.read_label(b"x", ocr)
    assert (r.case, r.code, r.rotated, r.text) == ("10926/26", "EXT2", True, "10926/26\nOEXT2")
    assert tuple(S.read_label(b"x", ocr, str)) == ("10926/26", "EXT2", True, "10926/26\nOEXT2")

    def not_confirmed(jpeg, upside_down=False):
        return ["nesto"] if upside_down else ["AB", "10926/26"]
    r = S.read_label(b"x", not_confirmed)
    assert (r.case, r.code, r.rotated) == ("10926/26", "AB", False)


def test_codes_cassette_and_ex_tempore():
    assert S.describe_code("000002") == "Kalup 2" and S.describe_code("00000") == "Kalup 0"
    assert S.describe_code("OEXT2") == "EXT2" and S.describe_code("00EXT13") == "EXT13"
    assert S.clean_code("o0ext1") == "EXT1" and S.describe_code(None) == ""


def test_slides_ordered_by_kalup_then_ext():
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    for i, code in enumerate(["0EXT1", "10", "000002", None, "1"]):
        idx.record_ocr(f"slide-2026-11-04T07-0{i}-00-R1-S{i}", "10741/26", code, "")
    assert [s.caption.split("\n")[0].split(" · ")[0] for s in idx.for_case("10741/26")][:4] == \
        ["Kalup 1", "Kalup 2", "Kalup 10", "EXT1"]


def test_next_code():
    assert [S.next_code("000001", i) for i in range(3)] == ["000001", "000002", "000003"]
    assert S.next_code("0EXT2", 1) == "0EXT2" and S.next_code(None, 2) is None


def test_mrxs_label_macro_and_viewer_target(tmp_path):
    label = _jpeg("10741/26\n000001")
    d = _mrxs(tmp_path, "slide-2026-11-04T07-06-34-R1-S1", label)
    before = _snapshot(tmp_path)
    assert S.is_mrxs(d) and S.read_image(d, "LABEL") == label
    assert S.read_image(d, "OVERVIEW").startswith(b"\xff\xd8") and S.read_image(d, "THUMBNAIL") is None
    assert S.read_image(d, "WHOLE").startswith(b"\xff\xd8") and S.read_image(d, "PREVIEW") is None
    rows = dict(S.slide_details(d))
    assert rows["Format"].startswith(".mrxs") and rows["Skenirano"] == "23.11.2026 17:12:39"
    assert rows["Objektiv"] == "20×" and rows["Rezolucija"] == "0,198 µm/piksel"
    assert rows["Trajanje skeniranja"] == "3 min 6 s (1045 polja)" and "Upozorenje" not in rows
    assert [p.name for p in S.list_slide_folders(tmp_path)] == [d.name]      # the .mrxs file is not a slide twice
    assert S.viewer_target(d) == tmp_path / f"{d.name}.mrxs"
    assert _snapshot(tmp_path) == before                      # read only
    from sinoptik.ui.slides import slide_thumbnail
    up, turned = slide_thumbnail(d, tmp_path / "c"), slide_thumbnail(d, tmp_path / "c", turned=True)
    assert up.height() == 264 and up.height() > up.width()                     # whole glass, upright
    assert turned.size() == up.size() and turned != up
    w, h, tiles, info = S.scan_tiles(d)
    assert (w, h) == (80, 60) and sorted((x, y) for x, y, _ in tiles) == [(0, 0), (0, 30), (40, 0), (40, 30)]
    assert len(list((tmp_path / "c").glob("*.jpg"))) == 2      # upright and turned cached apart
    (d / "Index.dat").write_bytes(b"02.00garbage")
    with pytest.raises(S.SlideFormatError):
        S.read_image(d, "LABEL")
    dicom = _slide(tmp_path, "slide-2026-11-04T07-10-00-R1-S2", "x")
    assert S.viewer_target(dicom) == dicom


def test_read_label_and_overview_only_small_files(tmp_path):
    d = _slide(tmp_path, "slide-2026-11-04T07-06-34-R1-S1", "10741/26\n000001")
    before = _snapshot(tmp_path)
    label = S.read_image(d, "LABEL")
    assert label.startswith(b"\xff\xd8") and S.read_image(d, "OVERVIEW").startswith(b"\xff\xd8")
    assert S.read_image(d, "THUMBNAIL") is None
    assert S.read_image(tmp_path / "nema", "LABEL") is None
    assert _snapshot(tmp_path) == before                      # read only


def test_dicom_details_and_no_whole_slide(tmp_path):
    d = _slide(tmp_path, "slide-2026-11-04T07-06-34-R1-S1", "x")
    assert S.read_image(d, "WHOLE") == S.read_image(d, "OVERVIEW")             # DICOM overview = whole glass
    assert S.scan_tiles(d) is None                                            # no pyramid level written here
    rows = dict(S.slide_details(d))
    assert rows["Format"] == "DICOM" and "Veličina na disku" in rows
    assert all("Patient" not in v and "Unscheduled" not in v for v in rows.values())     # no patient fields
    assert S.slide_details(tmp_path / "nema")[0][0] == "Format"                 # missing folder: no crash


def test_label_found_by_type_not_by_name(tmp_path):
    d = tmp_path / "slide-2026-11-04T07-06-34-R1-S1"
    _dicom(d / "2", "OVERVIEW", _jpeg())
    _dicom(d / "3", "LABEL", _jpeg("x"))
    lab = S.read_image(d, "LABEL")
    assert lab and lab in (d / "3").read_bytes() and lab not in (d / "2").read_bytes()


def test_index_ocr_manual_wins_and_case_lookup(tmp_path):
    root = tmp_path / "Root directory"
    names = [f"slide-2026-11-04T07-{m:02d}-00-R1-S{i}" for i, m in enumerate((6, 12, 15, 20), 1)]
    for i, n in enumerate(names):
        _slide(root, n, f"slide {i}")
    (root / "nije-preparat").mkdir()
    assert [p.name for p in S.list_slide_folders(root)] == names
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    answers = {0: ["10741/26", "000001"], 1: ["10741/26", "000002"], 2: ["hut", "894413"], 3: ["10742/26", "000001"]}
    by_label = {S.read_image(root / n, "LABEL"): answers[i] for i, n in enumerate(names)}
    calls = []

    def fake_ocr(jpeg, upside_down=False):
        calls.append(jpeg)
        return by_label[jpeg]

    assert S.index_new(idx, root, fake_ocr, second=str) == 4                      # Tesseract agrees (str)
    assert len(calls) == 3 + 4             # v0.60: the unreadable label is tried in all four turns
    assert S.index_new(idx, root, fake_ocr, second=str) == 0 and len(calls) == 7   # each label read once
    got = idx.for_case("C-10741/2026")
    assert [(s.folder, s.code, s.source) for s in got] == [(names[0], "000001", "ocr"), (names[1], "000002", "ocr")]
    assert [s.folder for s in idx.unassigned()] == [names[2]]
    idx.assign(names[2], "10741/26", "000003", "dr")
    idx.record_ocr(names[2], None, None, "")                                   # OCR never overrides a person
    assert [s.code for s in idx.for_case("10741/26")] == ["000001", "000002", "000003"] and idx.unassigned() == []
    idx.assign(names[0], None, None)                                           # moved back to unassigned
    assert [s.folder for s in idx.unassigned()] == [names[0]]
    with pytest.raises(ValueError):
        idx.assign(names[0], "Petar", None)
    assert S.attach_paths(idx.for_case("10742/26"), root)[0].path == root / names[3]


def test_slide_index_lives_in_shared_db_without_schema_change(tmp_path):
    from sinoptik.db import SCHEMA_VERSION, CaseDB
    db = CaseDB(tmp_path / "s.db")
    S.SlideIndex(db.conn).record_ocr("slide-2026-11-04T07-06-34-R1-S1", "10741/26", "000001", "", True)
    db2 = CaseDB(tmp_path / "s.db")
    assert db2.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION    # older PCs still open it
    got = S.SlideIndex(db2.conn).for_case("10741/26")[0]
    assert got.code == "000001" and got.rotated


def test_slide_index_upgrades_early_test_table():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE slide_index (folder TEXT PRIMARY KEY, scanned TEXT, case_number TEXT, "
                 "cassette INTEGER, source TEXT NOT NULL, ocr_text TEXT, updated_at TEXT NOT NULL, updated_by TEXT)")
    idx = S.SlideIndex(conn)
    idx.record_ocr("slide-2026-11-04T07-06-34-R1-S1", "10741/26", "0EXT2", "", True)
    assert idx.for_case("10741/26")[0].caption.startswith("EXT2")


def test_find_slideviewer(tmp_path):
    exe = tmp_path / "PF" / "3DHISTECH" / "SlideViewer 2.9" / "SlideViewer.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    assert S.find_slideviewer(env={"ProgramFiles": str(tmp_path / "PF")}) == exe
    assert S.find_slideviewer(env={}) is None
    assert S.find_slideviewer(str(exe)) == exe and S.find_slideviewer(str(tmp_path / "x.exe")) is None


def test_ocr_reads_printed_label():
    from sinoptik import ocr
    if not ocr.available():
        pytest.skip("rapidocr nije instaliran")
    lines = ocr.read_lines(_jpeg("10741/26\n000001", (1711, 1281)))
    assert S.parse_label_text(lines) == ("10741/26", "000001", False), lines
    turned = _jpeg("10926/26\nOEXT2", (1651, 1291), upside_down=True)          # how .mrxs labels come out
    r = S.read_label(turned, ocr.read_lines)
    assert (r.case, r.code, r.rotated) == ("10926/26", "EXT2", True)


def _wait(qapp, cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_panel_and_unassigned_dialog(qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui.slides import SlidePanel, UnassignedDialog
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    root = tmp_path / "Root directory"
    names = [f"slide-2026-11-04T07-0{i}-00-R1-S{i}" for i in range(1, 4)]
    for n in names:
        _slide(root, n, "x")
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    idx.record_ocr(names[0], "10741/26", "000001", "")
    _uncertain(idx, names[1], "10741/26", "10747/26")                 # C52: uncertain readings, not filed
    _uncertain(idx, names[2], "10741/26", None)
    panel = SlidePanel(cache_dir=tmp_path / "cache")
    counts = []
    panel.count_changed.connect(counts.append)
    panel.set_case("10741/26")
    assert "nije podešen" in panel.head.text()
    panel.set_source(idx, str(root))
    assert panel.view.count() == 3 and counts[-1] == 1                       # + 2 unread from the same run
    assert [panel.view.item(i).text()[:2] for i in (1, 2)] == ["? ", "? "]
    assert _wait(qapp, lambda: not panel.view.item(0).icon().pixmap(200, 150).isNull()
                 and panel.view.item(0).icon().actualSize(panel.view.iconSize()).height() > 100)
    assert list((tmp_path / "cache").glob("*.jpg"))                           # thumbnail kept on this PC
    dlg = UnassignedDialog(idx, str(root), None, "dr", cache_dir=tmp_path / "cache")
    assert dlg.view.count() == 2
    dlg.case.setText("Petar")
    dlg.view.selectAll()
    assert dlg.assign_selected() == 0                                         # bad number: nothing assigned
    dlg.case.setText("C-10741/26")
    dlg.cassette.setText("000002")
    dlg.view.selectAll()
    assert dlg.assign_selected() == 2 and dlg.view.count() == 0
    panel.reload()
    assert panel.view.count() == 3 and counts[-1] == 3
    assert [panel.view.item(i).text().split(" · ")[0] for i in range(3)] == ["Kalup 1", "Kalup 2", "Kalup 3"]
    panel.set_case("Petar")
    assert "nije u obliku" in panel.head.text()


def test_preview_window_shows_images_and_details(qapp, tmp_path):
    from sinoptik.ui.slides import SlidePanel
    root = tmp_path / "Root directory"
    name = "slide-2026-11-23T17-12-05-R6-S2"
    _mrxs(root, name, _jpeg("10926/26\n0EXT2"))
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    idx.record_ocr(name, "10926/26", "0EXT2", "", True)
    panel = SlidePanel(cache_dir=tmp_path / "cache")
    panel.set_source(idx, str(root))
    panel.set_case("10926/26")
    before = _snapshot(root)
    dlg = panel.preview(panel.view.item(0))
    assert "EXT2" in dlg.windowTitle()
    assert _wait(qapp, lambda: len(dlg._images) == 4 and not dlg.loading.isVisible())
    assert dlg.tabs.tabText(0) == "Sken" and dlg.views["SCAN"].item.pixmap().size().width() == 80
    assert dlg.views["WHOLE"].item is not None
    texts = [dlg.form.itemAt(i).widget().text() for i in range(dlg.form.count()) if dlg.form.itemAt(i).widget()]
    assert "Pannoramic 250" in texts and "20×" in texts
    shown = dlg.views["LABEL"].item.pixmap().toImage()
    dlg.turn()
    assert dlg.views["LABEL"].item.pixmap().toImage() != shown                 # turned by 180°
    dlg.close()
    assert _snapshot(root) == before                                          # read only


def test_main_window_slides_lower_right(qapp, tmp_path):
    from PySide6.QtCore import QSettings
    from sinoptik.db import CaseDB
    from sinoptik.engine import load_all
    from sinoptik.ui.main_window import MainWindow
    root = tmp_path / "Root directory"
    _slide(root, "slide-2026-11-04T07-06-34-R1-S1", "10741/26\n000001")
    db = CaseDB(tmp_path / "s.db")
    S.SlideIndex(db.conn).record_ocr("slide-2026-11-04T07-06-34-R1-S1", "10741/26", "000001", "")
    db.set_setting(S.SETTING_KEY, str(root))
    w = MainWindow(load_all(Path(__file__).resolve().parents[1] / "protocols"), db)
    w.settings = QSettings(str(tmp_path / "sinoptik_test.ini"), QSettings.IniFormat)
    w.slide_panel.set_source(w.slide_index, w._slide_root())
    assert w.right_split.indexOf(w.right_tabs) == 0 and w.right_split.indexOf(w.slide_panel.parentWidget()) == 1
    w.f_case.setText("10741/26")
    w.refresh_photos()
    assert w.slide_panel.view.count() == 1 and "(1)" in w.slide_title.text()
    w.dirty = False
    w.close()


def test_slides_found_in_any_subfolders(tmp_path):
    root = tmp_path / "Preparati"
    _slide(root / "2026" / "novembar", "slide-2026-11-04T07-06-00-R1-S1", "a")       # usual name, deep
    _slide(root / "stari", "bilo-sta", "b")                                        # DICOM, any name
    _mrxs(root / "2026" / "mrxs", "10926-26 EXT2", _jpeg("10926/26"))             # .mrxs, any name
    (root / "prazno" / "jos").mkdir(parents=True)
    found = S.list_slide_folders(root)
    keys = sorted(S.slide_key(root, p) for p in found)
    assert keys == ["2026/mrxs/10926-26 EXT2", "2026/novembar/slide-2026-11-04T07-06-00-R1-S1", "stari/bilo-sta"]
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    assert S.index_new(idx, root, lambda jpeg, upside_down=False: ["10926/26", "0EXT2"], second=str) == 3
    assert S.index_new(idx, root, None) == 0                                       # each slide read once
    sl = S.attach_paths(idx.for_case("10926/26"), root)
    assert {s.path for s in sl} == set(found) and all(s.path.is_dir() for s in sl)
    assert S.slot("2026/novembar/slide-2026-11-04T07-06-00-R1-S1") == "R1-S1"


def test_label_case_number_with_dash():
    assert S.parse_label_text(["10926-26", "0EXT2"]) == ("10926/26", "EXT2", False)
    assert S.normalise_case("10926-26") == S.normalise_case("10926/26") == "10926/26"


def _uncertain(idx, folder, a, b, code="000001"):
    """A label the two engines read differently: the slide is filed under no case (C52, v0.154.0)."""
    idx.record_read(folder, S.SlideRead(S.LabelReading(a, code, False, a or "", True, b, code, b or ""), mtime=1.0))


def test_maybe_slides_of_a_case_and_counts():
    """C52 (v0.154.0): only an unfiled slide whose readings disagree, one of them this case or one slip from it,
    is offered; never a slide filed under another case, an unread one or a manual assignment."""
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    idx.record_ocr("slide-2026-11-24T10-00-00-R1-S1", "10818/26", "000002", "")
    idx.record_ocr("slide-2026-11-24T10-01-00-R1-S2", None, None, "")              # not read: not offered now
    idx.record_ocr("slide-2026-11-24T10-02-00-R1-S3", "10816/26", "000003", "")    # filed under another case
    idx.record_ocr("slide-2026-11-24T10-03-00-R1-S4", "10818/26", "000004", "")
    _uncertain(idx, "slide-2026-11-24T10-04-00-R1-S5", "1018/26", "10813/26")     # one digit dropped, unfiled
    _uncertain(idx, "slide-2026-11-24T10-07-00-R1-S8", "10818/26", "10813/26")    # one engine read this case
    _uncertain(idx, "slide-2026-11-24T10-08-00-R1-S9", "10700/26", "10913/26")    # neither near this case
    idx.record_ocr("slide-2026-11-24T15-00-00-R2-S1", None, None, "")              # not read, hours later
    idx.record_ocr("slide-2026-11-24T10-05-00-R1-S6", "20818/27", "000001", "")    # two characters off
    idx.assign("slide-2026-11-24T10-06-00-R1-S7", "10819/26", "000001")            # a person decided: kept
    assert [s.code for s in idx.for_case("10818/26")] == ["000002", "000004"]
    maybe = idx.maybe_for_case("10818/26")
    assert [s.folder[-5:] for s in maybe] == ["R1-S5", "R1-S8"]
    assert idx.counts() == {"indexed": 10, "ocr": 4, "manual": 1, "unread": 5}
    assert idx.forget_ocr() == 9 and idx.counts()["indexed"] == 1


def test_neighbouring_cases_are_not_offered_each_others_slides():
    """C52 proof (review script slides_timing.py): five filed slides per case of numbers 10740-10749 and last
    year's same numbers – no case is offered a single slide of another."""
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    i = 0
    for year in ("25", "26"):
        for n in range(10740, 10750):
            for k in range(1, 6):
                i += 1
                idx.record_ocr(f"slide-2026-11-24T{8 + i // 60:02d}-{i % 60:02d}-00-R1-S{k}", f"{n}/{year}",
                               f"00000{k}", "")
    for n in range(10740, 10750):
        assert idx.maybe_for_case(f"{n}/26") == []


def test_panel_shows_maybe_slides_and_assigns_them(qapp, tmp_path):
    from sinoptik.ui.slides import SlidePanel
    root = tmp_path / "Root directory"
    names = ["slide-2026-11-24T10-00-00-R1-S1", "slide-2026-11-24T10-01-00-R1-S2"]
    for n in names:
        _slide(root, n, "x")
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    idx.record_ocr(names[0], "10818/26", "000001", "")
    _uncertain(idx, names[1], "10818/26", "10816/26")                  # C52: an uncertain, unfiled reading
    panel = SlidePanel(cache_dir=tmp_path / "c")
    panel.set_source(idx, str(root))
    panel.set_case("10818/26")
    assert panel.view.count() == 2 and panel.view.item(1).text().startswith("? ")
    assert "možda" in panel.head.text()
    panel._assign_here(names[1])
    assert [s.folder for s in idx.for_case("10818/26")] == names and not panel._maybe


@pytest.mark.parametrize("lines, expected", [
    (["O0123/26", "0EXT1"], ("123/26", "EXT1")),
    (["00123/26", "00EXT1"], ("123/26", "EXT1")),
    (["1O818/26", "000002"], ("10818/26", "000002")),          # letter O inside the number
    (["15000/26", "000001"], ("15000/26", "000001")),
    (["15001/26", "000001"], (None, None)),                    # outside 1–15000: not a case number
    (["0/00000"], (None, None)),
])
def test_label_numbers_without_leading_zeros(lines, expected):
    assert S.parse_label_text(lines)[:2] == expected


def test_old_index_rows_are_normalised():
    conn = sqlite3.connect(":memory:")
    idx = S.SlideIndex(conn)
    with conn:
        conn.execute("INSERT INTO slide_index (folder, case_number, code, source, updated_at) VALUES "
                     "('a', '10926/26', '0EXT2', 'ocr', 'x'), ('b', '20000/26', '000001', 'ocr', 'x'), "
                     "('c', '20000/26', '000001', 'manual', 'x')")
    S.SlideIndex(conn)                                          # next start of the program
    rows = dict((r[0], r[1:]) for r in conn.execute("SELECT folder, case_number, code, source FROM slide_index"))
    assert rows == {"a": ("10926/26", "EXT2", "ocr"), "b": (None, "000001", "none"),
                    "c": ("20000/26", "000001", "manual")}


# ---------------------------------------------------------------- v0.32.2: two engines read every label

def _a(lines):
    return lambda jpeg, upside_down=False: lines


def _b(answers):
    return lambda line: answers[str(line)]


def test_two_engines_agree_differ_or_b_missing():
    a = _a(["10926/26", "000002"])
    r = S.read_label(b"x", a, _b({"10926/26": "10926/26", "000002": "000002"}))
    assert r.second and r.decided() == ("10926/26", "000002", False)
    r = S.read_label(b"x", a, _b({"10926/26": "10928/26", "000002": "000002"}))     # case differs
    assert r.decided() == (None, None, False) and (r.case, r.case_b) == ("10926/26", "10928/26")
    r = S.read_label(b"x", a, _b({"10926/26": "", "000002": "000002"}))             # B read nothing valid
    assert r.decided() == (None, None, False)
    r = S.read_label(b"x", a, _b({"10926/26": "10926/26", "000002": "000003"}))     # only the cassette differs
    assert r.decided() == ("10926/26", "000002", True)
    r = S.read_label(b"x", a, _b({"10926/26": "00926/26", "000002": "0EXT2"}))
    assert r.decided() == (None, None, False)
    assert S.read_label(b"x", a, None).decided() == (None, None, False)    # Tesseract missing: not filed (v0.60)
    r = S.read_label(b"x", a, lambda line: None)                          # Tesseract failed: not filed either
    assert not r.second and r.decided() == (None, None, False) and r.case == "10926/26"
    r = S.read_label(b"x", a, _b({"10926/26": "O10926/26", "000002": "OEXT2"}))       # normalised both sides
    assert r.decided() == ("10926/26", "000002", True) and r.code_b == "EXT2"


def test_second_engine_reads_the_kept_pass_of_an_upside_down_label():
    def ocr(jpeg, upside_down=False):
        return ["10926/26", "OEXT2"] if upside_down else ["0EXT2", "10926/26"]
    seen = []
    r = S.read_label(b"x", ocr, lambda line: seen.append(str(line)) or str(line))
    assert seen == ["10926/26", "OEXT2"] and r.rotated and r.decided() == ("10926/26", "EXT2", False)


def test_index_keeps_both_readings_and_unsure_cassette():
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    names = [f"slide-2026-11-26T08-0{i}-00-R1-S{i}" for i in range(1, 4)]
    a = _a(["10926/26", "000002"])
    idx.record_ocr(names[0], None, None, "", False,
                   S.read_label(b"x", a, _b({"10926/26": "10926/26", "000002": "000002"})))
    idx.record_ocr(names[1], None, None, "", False,
                   S.read_label(b"x", a, _b({"10926/26": "10926/26", "000002": "000003"})))
    idx.record_ocr(names[2], None, None, "", False,
                   S.read_label(b"x", a, _b({"10926/26": "10928/26", "000002": "000002"})))
    got = idx.for_case("10926/26")
    assert [s.folder for s in got] == names[:2]
    assert not got[0].code_unsure and got[0].caption.startswith("Kalup 2 ·")
    assert got[1].code_unsure and got[1].caption.startswith("Kalup 2 ili Kalup 3?")
    assert "Tesseract: 10926/26 Kalup 3" in got[1].readings
    un = idx.unassigned()
    assert [s.folder for s in un] == [names[2]] and (un[0].case_a, un[0].case_b) == ("10926/26", "10928/26")
    assert [s.folder for s in idx.maybe_for_case("10926/26")] == [names[2]]        # one engine read this case
    assert names[2] in [s.folder for s in idx.maybe_for_case("10928/26")]
    assert idx.unsure_counts() == {"case": 1, "code": 1, "both": 3}
    idx.assign(names[1], "10926/26", "000003", "dr")                               # person confirms the cassette
    assert not idx.for_case("10926/26")[1].code_unsure and idx.for_case("10926/26")[1].readings == ""


def test_index_new_with_second_engine(tmp_path):
    root = tmp_path / "Root directory"
    names = ["slide-2026-11-26T09-00-00-R1-S1", "slide-2026-11-26T09-01-00-R1-S2"]
    for i, n in enumerate(names):
        _slide(root, n, f"slide {i}")
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    labels = {S.read_image(root / n, "LABEL"): i for i, n in enumerate(names)}
    ocr = lambda jpeg, upside_down=False: [f"1074{labels[jpeg]}/26", "000001"]
    second = lambda line: "10740/26" if "/" in str(line) else "000001"
    assert S.index_new(idx, root, ocr, second=second) == 2
    assert [s.folder for s in idx.for_case("10740/26")] == names[:1]
    assert [s.folder for s in idx.unassigned()] == names[1:]


def test_old_table_gets_second_reading_columns():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE slide_index (folder TEXT PRIMARY KEY, scanned TEXT, case_number TEXT, code TEXT, "
                 "rotated INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL, ocr_text TEXT, updated_at TEXT NOT NULL, "
                 "updated_by TEXT)")
    conn.execute("INSERT INTO slide_index (folder, case_number, code, source, updated_at) "
                 "VALUES ('a', '10926/26', '000001', 'ocr', 'x')")
    conn.execute("PRAGMA user_version = 6")
    idx = S.SlideIndex(conn)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(slide_index)")}
    assert {"case_a", "code_a", "case_b", "code_b", "ocr_text_b", "code_unsure"} <= cols
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 6                # database schema untouched
    sl = idx.for_case("10926/26")[0]
    assert not sl.code_unsure and sl.readings == "" and sl.caption.startswith("Kalup 1")


def test_missing_tesseract_leaves_rapidocr_alone(tmp_path, monkeypatch):
    from sinoptik import ocr
    eng = ocr.TesseractEngine(exe=tmp_path / "nema" / "tesseract.exe")
    assert not eng.available() and "nije pronađen" in eng.check()[1]
    monkeypatch.setattr(ocr, "ENGINE_B", eng)
    assert ocr.second_engine() is None and ocr.second_reading(ocr.Line("10926/26")) is None
    if ocr.available():
        assert ocr.status().startswith("UPOZORENJE: radi samo RapidOCR")
    bad = tmp_path / "tesseract.exe"
    bad.write_bytes(b"not a program")
    assert not ocr.TesseractEngine(exe=bad).available()


def test_tesseract_reads_the_line_crops():
    from sinoptik import ocr
    if not ocr.available():
        pytest.skip("rapidocr nije instaliran")
    if not ocr.ENGINE_B.available():
        pytest.skip("Tesseract nije instaliran: " + ocr.ENGINE_B.check()[1])
    turned = _jpeg("10926/26\nOEXT2", (1651, 1291), upside_down=True)
    r = S.read_label(turned, ocr.read_label_lines, ocr.second_engine())
    assert r.second and r.rotated, r
    assert r.decided()[0] == "10926/26", r
    assert "Tesseract" in ocr.status() and "dvostruko" in ocr.status()


def test_panel_marks_unsure_cassette_and_confirms_it(qapp, tmp_path):
    from sinoptik.ui.slides import SlidePanel, UnassignedDialog
    root = tmp_path / "Root directory"
    names = ["slide-2026-11-26T10-00-00-R1-S1", "slide-2026-11-26T10-01-00-R1-S2"]
    for n in names:
        _slide(root, n, "x")
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    a = _a(["10926/26", "000002"])
    idx.record_ocr(names[0], None, None, "", False,
                   S.read_label(b"x", a, _b({"10926/26": "10926/26", "000002": "000003"})))
    idx.record_ocr(names[1], None, None, "", False,
                   S.read_label(b"x", a, _b({"10926/26": "10928/26", "000002": "000002"})))
    panel = SlidePanel(cache_dir=tmp_path / "c")
    panel.set_source(idx, str(root))
    panel.set_case("10926/26")
    texts = [panel.view.item(i).text() for i in range(panel.view.count())]
    assert texts[0].startswith("? Kalup 2 ili Kalup 3?") and "Tesseract" in panel.view.item(0).toolTip()
    assert texts[1].startswith("? ") and "RapidOCR: 10926/26" in panel.view.item(1).toolTip()
    panel._confirm_code(names[0], "000003")
    assert idx.for_case("10926/26")[0].code == "000003" and not idx.for_case("10926/26")[0].code_unsure
    dlg = UnassignedDialog(idx, str(root), None, "dr", cache_dir=tmp_path / "c")
    assert "A: 10926/26 · B: 10928/26" in dlg.view.item(0).text()


def test_tesseract_dropped_slash_is_put_back():
    from sinoptik import ocr
    assert ocr._slash("1092626") == "10926/26" and ocr._slash("10926 26") == "10926/26"
    assert ocr._slash("10926/26") == "10926/26" and ocr._slash("12") == "12" and ocr._slash("") == ""
    assert "Q" not in ocr.CODE_CHARS and set("EXT") <= set(ocr.CODE_CHARS)
    a = _a(["14200/26", "000007"])
    second = lambda line: ocr._slash("1420126" if "/" in str(line) else "000007")   # 14201/26: Tesseract's own
    assert S.read_label(b"x", a, second).decided() == (None, None, False)
    second = lambda line: ocr._slash("1500126" if "/" in str(line) else "000007")   # 15001/26: out of range
    r = S.read_label(b"x", a, second)
    assert r.second and r.case_b is None and r.decided() == (None, None, False)


# ---------------------------------------------------------------- v0.39.1: spaces never matter, EXT nnnnn/yy

@pytest.mark.parametrize("line", ["10926/26", "10926 /26", "10926/ 26", "10926   /   26", "10 926 / 26",
                                  "1 0 9 2 6/2 6", "O10926 / 26", "10926 - 26", "2 10926/26"])
def test_spaces_in_case_number_do_not_matter(line):
    assert S.parse_label_text([line, "000002"]) == ("10926/26", "000002", False)


@pytest.mark.parametrize("line", ["EXT 10926/26", "EXT10926 / 26", "0EXT 10926/26", "OEXT   10926 /  26",
                                  "E XT 10 926/26"])
def test_ext_in_front_indexes_the_case_number(line):
    assert S.parse_label_text([line, "000001"]) == ("10926/26", "EXT1", False)
    assert S.parse_label_text([line]) == ("10926/26", "EXT", False)
    assert S.describe_code("EXT") == "EXT" and S.clean_code("0EXT") == "EXT"


def test_digits_are_never_joined_across_lines():
    assert S.parse_label_text(["10926", "000002"]) == (None, None, False)   # no '/yy' on the next line
    assert S.parse_label_text(["000002", "10926"]) == (None, None, False)
    assert S.parse_label_text(["10926/26 000002"]) == ("10926/26", "000002", False)
    assert S.parse_label_text(["000002 10926/26"])[0] == "10926/26"


def test_rapidocr_boxes_on_one_line_are_joined():
    from sinoptik import ocr
    boxes = [(10, 100, 200, 160, "10926", 0.9), (230, 104, 300, 158, "/26", 0.8),    # one printed line …
             (20, 220, 200, 270, "000002", 0.9), (5, 0, 60, 20, "x", 0.9)]           # … and two others
    rows = ocr.same_line_groups(boxes)
    assert [" ".join(b[4] for b in r) for r in rows] == ["x", "10926 /26", "000002"]
    import numpy as np
    line = ocr._crop_line(np.zeros((300, 400, 3), np.uint8), rows[1])
    assert line.text == "10926 /26" and line.score == 0.8 and line.crop.shape[1] > 290
    assert S.parse_label_text([ln for ln in ["x", line.text, "000002"]])[:2] == ("10926/26", "000002")


def test_tesseract_slash_repair_ignores_spaces_and_keeps_ext():
    from sinoptik import ocr
    assert ocr._slash("10 926 26") == "10926/26" and ocr._slash("EXT 1092626") == "EXT 10926/26"
    assert S.parse_label_text([ocr._slash("0EXT1092626"), "000001"]) == ("10926/26", "EXT1", False)
    assert set("EXT") <= set(ocr.EXT_CASE_CHARS)


def test_both_engines_agree_whatever_the_spacing():
    r = S.read_label(b"x", _a(["10926 /26", "000002"]),
                     _b({"10926 /26": "10926/ 26", "000002": "000002"}))
    assert r.decided() == ("10926/26", "000002", False)


def test_stored_readings_are_worked_out_again_on_start():
    conn = sqlite3.connect(":memory:")
    idx = S.SlideIndex(conn)
    rows = [("slide-2026-11-26T10-00-00-R1-S1", "926/26", "000002", "10 926/26\n000002", "10926/26\n000002", "ocr"),
            ("slide-2026-11-26T10-01-00-R1-S1", None, None, "10926 /26\n000003", "10926/ 26\n000003", "none"),
            ("slide-2026-11-26T10-02-00-R1-S1", None, None, "EXT 10926/26\n000001", "EXT 10926/26\n000001", "none"),
            ("slide-2026-11-26T10-03-00-R1-S1", "123/26", None, "10926 /26", None, "manual"),
            ("slide-2026-11-26T10-04-00-R1-S1", None, None, "10926 /26", "10928/26", "none"),
            ("slide-2026-11-26T10-05-00-R1-S1", "10926/26", "000009", "", None, "ocr")]
    with conn:
        for f, case, code, text, text_b, src in rows:
            conn.execute("INSERT INTO slide_index (folder, case_number, code, source, ocr_text, ocr_text_b, "
                         "updated_at) VALUES (?,?,?,?,?,?,'x')", (f, case, code, src, text, text_b))
    idx = S.SlideIndex(conn)
    got = {sl.folder[-12:-9]: (sl.case_number, sl.code, sl.source) for sl in idx._rows("1")}
    assert got["-00"] == ("10926/26", "000002", "ocr")         # was 926/26
    assert got["-01"] == ("10926/26", "000003", "ocr")         # was in Nerazvrstani
    assert got["-02"] == ("10926/26", "EXT1", "ocr")
    assert got["-03"] == ("123/26", None, "manual")            # by hand: never touched
    assert got["-04"] == (None, None, "none")                  # the engines really disagree
    assert got["-05"] == ("10926/26", "000009", "ocr")         # nothing stored to read again: kept


def test_ocr_reads_spaced_label():
    from sinoptik import ocr
    if not ocr.available():
        pytest.skip("rapidocr nije instaliran")
    for text in ("10926   /   26\n000002", "EXT   10926 / 26\n000001"):
        r = S.read_label(_jpeg(text, (1711, 1281)), ocr.read_label_lines, ocr.second_engine())
        assert r.case == "10926/26", (text, r)
        if r.second:
            assert r.case_b == "10926/26", (text, r)


# ---------------------------------------------------------------- v0.41: local index, every pass complete, gaps

def test_slides_found_at_any_depth_newest_first(tmp_path):
    root = tmp_path / "Root"
    deep = root / "a" / "b" / "c" / "d" / "e" / "f" / "g" / "h"
    _slide(deep, "slide-2026-11-20T08-00-00-R1-S1")
    _slide(root, "slide-2026-11-26T08-00-00-R1-S1")
    _slide(root / "x", "slide-2026-11-23T08-00-00-R1-S1")
    listing, complete = S.list_slides(root)
    assert complete and [p.name[6:16] for p, _ in listing] == ["2026-11-26", "2026-11-23", "2026-11-20"]
    assert all(t > 0 for _, t in listing)


def test_pass_never_stops_at_known_and_resumes_after_interruption(tmp_path):
    root = tmp_path / "Root"
    names = [f"slide-2026-11-{d:02d}T08-00-00-R1-S1" for d in (10, 20, 25, 26)]
    for i, n in enumerate(names):
        _slide(root, n, f"{100 + i}/26\n000001")
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    def ocr(jpeg, upside_down=False):
        return ["123/26", "000001"]
    idx.record_read(names[2], S.SlideRead(None, mtime=1.0))            # one in the middle known already
    calls = iter([False, True])                                         # stop after one label
    assert S.index_new(idx, root, ocr, stop=lambda: next(calls, True)) == 1
    known = idx.known()
    assert names[3] in known and names[0] not in known and names[1] not in known   # newest first
    assert S.index_new(idx, root, ocr) == 3                            # the rest, and the changed known one
    assert set(idx.known()) == set(names)
    assert S.index_new(idx, root, ocr) == 0                            # nothing new: nothing read
    os.utime(root / names[0], (5e9, 5e9))                              # a slide changed on the disk
    assert S.index_new(idx, root, ocr) == 1
    idx.assign(names[1], "555/26", None)
    os.utime(root / names[1], (6e9, 6e9))                              # changed, but assigned by hand
    assert S.index_new(idx, root, ocr) == 0 and idx.for_case("555/26")


def test_failed_label_is_tried_again_and_missing_is_kept(tmp_path):
    root = tmp_path / "Root"
    a = _slide(root, "slide-2026-11-26T08-00-00-R1-S1", "1/26")
    b = _slide(root, "slide-2026-11-26T09-00-00-R1-S1", "2/26")
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    assert S.index_new(idx, root, None) == 2                           # no OCR: both failed …
    assert idx.status()["failed"] == 2
    assert S.index_new(idx, root, lambda j, upside_down=False: ["10926/26", "000002"], second=str) == 2  # again
    assert idx.status() == {"ok": 2, "failed": 0, "missing": 0} and len(idx.for_case("10926/26")) == 2
    import shutil
    shutil.rmtree(a)
    S.index_new(idx, root, None)
    assert idx.status()["missing"] == 1 and len(idx.for_case("10926/26")) == 1
    assert a.name in idx.known()                                       # kept, only marked


def test_old_rows_are_not_read_again_only_their_time_noted(tmp_path):
    root = tmp_path / "Root"
    n = "slide-2026-11-26T08-00-00-R1-S1"
    _slide(root, n, "x")
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    idx.record_ocr(n, "10926/26", "000001", "10926/26")                 # read by a version before v0.41
    assert S.index_new(idx, root, lambda j, upside_down=False: ["1/26"]) == 0
    assert idx.known()[n][0] is not None and idx.for_case("10926/26")


def test_local_index_is_filled_from_shared_and_manual_reaches_every_pc(tmp_path):
    shared = sqlite3.connect(str(tmp_path / "shared.db"))
    old = S.SlideIndex(shared)                                         # what older versions wrote there
    old.record_ocr("slide-2026-11-26T08-00-00-R1-S1", "10926/26", "000001", "10926/26")
    old.assign("slide-2026-11-26T08-10-00-R1-S1", "10927/26", "000002", "dr A")
    pc1 = S.SlideIndex(sqlite3.connect(str(tmp_path / "pc1.db")), shared=shared)
    pc2 = S.SlideIndex(sqlite3.connect(str(tmp_path / "pc2.db")), shared=shared)
    for pc in (pc1, pc2):
        assert len(pc.for_case("10926/26")) == 1 and pc.for_case("10927/26")[0].source == "manual"
    pc1.record_read("slide-2026-11-26T08-20-00-R1-S1", S.SlideRead(
        S.LabelReading("10928/26", "000003", False, "10928/26"), mtime=1.0))
    assert not pc2.for_case("10928/26")                                # OCR stays on the computer …
    import time as _t
    _t.sleep(1.1)
    pc1.assign("slide-2026-11-26T08-00-00-R1-S1", "10930/26", "000001", "dr B")   # … a correction does not
    assert pc2.sync_manual() == 1
    assert pc2.for_case("10930/26") and not pc2.for_case("10926/26")  # manual wins over the local reading
    pc2.record_read("slide-2026-11-26T08-00-00-R1-S1", S.SlideRead(
        S.LabelReading("10926/26", "000001", False, "10926/26"), mtime=2.0))
    assert pc2.for_case("10930/26")                                    # a later OCR pass does not undo it
    assert shared.execute("SELECT case_number FROM slide_index WHERE folder = ?",
                          ("slide-2026-11-26T08-00-00-R1-S1",)).fetchone()[0] == "10930/26"


def test_missing_cassettes_and_candidates():
    def sl(folder, case, code, t, **kw):
        return S.Slide(folder, None, datetime(2026, 11, 26, *t), case, code, "ocr", **kw)
    from datetime import datetime
    got = S.missing_numbers([sl("a", "10/26", "000001", (8, 0)), sl("b", "10/26", "000002", (8, 1)),
                             sl("c", "10/26", "000004", (8, 2)), sl("d", "10/26", "000008", (8, 3)),
                             sl("e", "10/26", "EXT1", (8, 4)), sl("f", "10/26", "0EXT3", (8, 5)),
                             sl("g", "10/26", "00000", (8, 6)), sl("h", "11/26", "000001", (8, 7)),
                             sl("i", "11/26", None, (8, 8))])
    assert got == {"10/26": ([3, 5, 6, 7], [2])}                       # 11/26 complete, 00000 and unread ignored
    unsure = sl("j", "12/26", "000003", (9, 0), code_a="000003", code_b="000002", code_unsure=True)
    assert S.missing_numbers([sl("k", "12/26", "000001", (9, 1)), unsure]) == {}   # either reading counts
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    for f, case, code, t in (("slide-2026-11-26T08-00-00-R1-S1", "10/26", "000001", "x"),
                             ("slide-2026-11-26T08-05-00-R1-S1", "10/26", "000004", "x")):
        idx.record_ocr(f, case, code, t)
    _uncertain(idx, "slide-2026-11-26T15-00-00-R1-S1", "10/26", "16/26", "000003")  # same day, later
    _uncertain(idx, "slide-2026-11-26T08-20-00-R1-S1", "10/26", "18/26", "000002")  # same day, nearest
    _uncertain(idx, "slide-2026-11-25T08-03-00-R1-S1", "19/26", "11/26")            # day before
    idx.record_ocr("slide-2026-11-26T08-21-00-R1-S1", None, None, "")                # unread: never offered (C52)
    # C52 (v0.154.0): every unfiled slide with an uncertain reading of this case, the same day first, then by time
    near = [s.folder[6:22] for s in idx.maybe_for_case("10/26")]
    assert near == ["2026-11-26T08-20", "2026-11-26T15-00", "2026-11-25T08-03"]
    assert [s.folder[6:22] for s in idx.maybe_for_case("10/26", same_day=True)] == near


def test_panel_shows_red_notice_for_missing_slides(qapp, tmp_path):
    from sinoptik.ui.slides import SlidePanel
    root = tmp_path / "Root"
    root.mkdir()
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    for i, code in enumerate(("000001", "000002", "000004", "000008")):
        idx.record_ocr(f"slide-2026-11-26T08-0{i}-00-R1-S1", "110/26", code, "x")
    _uncertain(idx, "slide-2026-11-26T11-00-00-R1-S1", "110/26", "116/26")   # C52: an uncertain reading
    panel = SlidePanel(cache_dir=tmp_path / "c")
    panel.set_source(idx, str(root))
    panel.set_case("110/26")
    assert not panel.gap.isHidden()
    assert "Kalupi 3, 5, 6, 7" in panel.gap.text() and "nije skeniran" in panel.gap.text()
    assert "kandidati (1)" in panel.gap.text() and panel.view.item(4).text().startswith("? ")
    idx.record_ocr("slide-2026-11-26T08-09-00-R1-S1", "111/26", "000001", "x")
    panel.set_case("111/26")
    assert panel.gap.isHidden()


def test_index_copy_is_merged_and_checked(tmp_path, monkeypatch):
    from sinoptik import localindex
    other = tmp_path / "drugi"
    monkeypatch.setenv(localindex.ENV, str(other))
    full = S.SlideIndex(localindex.connect(localindex.SLIDES))
    full.record_read("slide-2026-11-26T08-00-00-R1-S1", S.SlideRead(
        S.LabelReading("10926/26", "000001", False, "10926/26", True, "10926/26", "000001", "10926/26"), mtime=1.0))
    full.record_read("slide-2026-11-26T09-00-00-R1-S1", S.SlideRead(
        S.LabelReading("10927/26", "000001", False, "10927/26", True, "10927/26", "000001", "10927/26"), mtime=1.0))
    full.conn.close()
    copy = other / localindex.SLIDES
    monkeypatch.setenv(localindex.ENV, str(tmp_path / "ovaj"))
    mine = S.SlideIndex(localindex.connect(localindex.SLIDES))
    mine.assign("slide-2026-11-26T09-00-00-R1-S1", "999/26", None)
    assert localindex.import_copy(copy, localindex.SLIDES, ("slide_index",)) == 1
    assert mine.for_case("10926/26") and mine.for_case("999/26") and not mine.for_case("10927/26")
    with pytest.raises(ValueError):
        bad = tmp_path / "bad.db"
        bad.write_bytes(b"not a database at all" * 100)
        localindex.import_copy(bad, localindex.SLIDES, ("slide_index",))


# ---------------------------------------------------------------- v0.42.2: spaces around '/' never matter, anywhere

@pytest.mark.parametrize("line", ["10926  /26", "10926     /     26", "10926\t/\t26", "10926  / 26",
                                  "10926   / 26", "10926 _ 26", "10926 | 26", "10926 ! 26", "10926 l 26",
                                  "10926/ / 26", "10926 5 / 26", "10926 1 26", "10926 ∕ 26", "10926 ／ 26",
                                  "10926   26"])
def test_wide_gap_around_slash_is_one_case_number(line):
    assert S.parse_label_text([line, "000003"]) == ("10926/26", "000003", False)
    assert S.parse_label_text(["EXT " + line, "000003"]) == ("10926/26", "EXT3", False)


def test_number_and_year_on_two_lines_are_joined():
    """RapidOCR may put '10926' and '/26' in boxes of different lines (and older readings stored them so)."""
    assert S.parse_label_text(["10926", "/26", "000002"]) == ("10926/26", "000002", False)
    assert S.parse_label_text(["EXT 10926", "/ 26", "000001"]) == ("10926/26", "EXT1", False)


class _FakeB:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def available(self):
        return True

    def read_line(self, crop, chars):
        self.calls.append((crop.shape[1], chars))
        return self.answer(crop, chars)


def _with_b(fake, fn):
    from sinoptik import ocr
    old = ocr.ENGINE_B
    ocr.ENGINE_B = fake
    try:
        return fn()
    finally:
        ocr.ENGINE_B = old


def test_engine_b_reads_the_gap_line_as_a_case_number():
    """'10926 _ 26' from engine A used to send engine B to read the line as a cassette (letters and digits)."""
    from sinoptik import ocr
    import numpy as np
    fake = _FakeB(lambda crop, chars: "1092626" if "/" in chars else "000003")
    line = ocr.Line("10926 _ 26", crop=np.full((40, 400, 3), 255, np.uint8))
    assert _with_b(fake, lambda: ocr.second_reading(line)) == "10926/26" and "/" in fake.calls[0][1]


def test_engine_b_retries_with_the_gap_closed():
    from sinoptik import ocr
    import numpy as np
    crop = np.full((40, 600, 3), 255, np.uint8)
    for x0 in (10, 40, 70, 300, 560):                       # five dark marks, two wide gaps
        crop[8:32, x0:x0 + 15] = 0
    closed = ocr.close_gaps(crop)
    assert closed is not None and closed.shape[0] == 40 and closed.shape[1] < 250
    fake = _FakeB(lambda img, chars: "109268/26" if img.shape[1] == 600 else "10926/26")
    got = _with_b(fake, lambda: ocr.second_reading(ocr.Line("10926   /26", crop=crop)))
    assert got == "10926/26" and len(fake.calls) == 2
    fake = _FakeB(lambda img, chars: "10926/26")                     # already right: read once
    assert _with_b(fake, lambda: ocr.second_reading(ocr.Line("10926/26", crop=crop))) == "10926/26"
    assert len(fake.calls) == 1


def test_labels_read_without_a_number_are_read_again_once(tmp_path):
    conn = sqlite3.connect(":memory:")
    S.SlideIndex(conn)
    with conn:
        conn.execute("DELETE FROM slide_meta")                  # an index from v0.42.1 and older
        for i, (case, src) in enumerate([(None, "none"), ("10926/26", "ocr"), ("5/26", "manual"), (None, "manual")]):
            conn.execute("INSERT INTO slide_index (folder, case_number, source, updated_at, mtime, state) "
                         "VALUES (?,?,?,'x',1,'ok')", (f"slide-2026-11-26T10-0{i}-00-R1-S1", case, src))
    idx = S.SlideIndex(conn)
    states = {f[-12:-9]: k[1] for f, k in idx.known().items()}
    assert states == {"-00": "reread", "-01": "ok", "-02": "ok", "-03": "ok"}
    listing = [(tmp_path / f, 1.0) for f in idx.known()]
    todo, touch, missing = S.plan(idx.known(), listing, tmp_path)
    assert [p.name[-12:-9] for p, _ in todo] == ["-00"] and not missing
    assert idx.status()["ok"] == 4
    with conn:
        conn.execute("UPDATE slide_index SET state = 'ok'")
    assert all(k[1] == "ok" for k in S.SlideIndex(conn).known().values())   # same rules: nothing again


def test_ocr_reads_wide_gap_labels():
    from sinoptik import ocr
    if not ocr.available():
        pytest.skip("rapidocr nije instaliran")
    for top in ("10926  /  26", "10926     /   26", "10926   /26", "10926 /     26", "EXT 10926  /  26",
                "EXT 10926   /   26"):
        r = S.read_label(_jpeg(top + "\n000003", (1711, 1281)), ocr.read_label_lines, ocr.second_engine())
        assert r.case == "10926/26", (top, r)
        if r.second:
            assert r.case_b == "10926/26", (top, r)


def test_copy_made_under_older_label_rules_is_read_again(tmp_path, monkeypatch):
    from sinoptik import localindex
    monkeypatch.setenv(localindex.ENV, str(tmp_path / "pc1"))
    old = S.SlideIndex(localindex.connect(localindex.SLIDES))
    old.record_ocr("slide-2026-11-26T08-00-00-R1-S1", None, None, "10926 _ 26")
    old.record_ocr("slide-2026-11-26T08-01-00-R1-S1", "10926/26", "000001", "x")
    with old.conn:
        old.conn.execute("DELETE FROM slide_meta")                     # made by v0.42.1
    old.conn.close()
    monkeypatch.setenv(localindex.ENV, str(tmp_path / "pc2"))
    mine = S.SlideIndex(localindex.connect(localindex.SLIDES))
    assert localindex.import_copy(tmp_path / "pc1" / localindex.SLIDES, localindex.SLIDES, ("slide_index",)) == 2
    states = {f[-12:-9]: k[1] for f, k in S.SlideIndex(mine.conn).known().items()}
    assert states == {"-00": "reread", "-01": "ok"}


def test_linked_scanner_folders_are_followed_once(tmp_path):
    root = tmp_path / "Sken"
    (root / "a" / "slide-2026-11-26T10-00-00-R1-S1").mkdir(parents=True)
    other = tmp_path / "drugi" / "2025"
    (other / "slide-2025-11-26T10-00-00-R1-S1").mkdir(parents=True)
    try:
        os.symlink(other, root / "2025", target_is_directory=True)
        os.symlink(root, other / "nazad", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("linkovi nisu dozvoljeni")
    listing, complete = S.list_slides(root)
    names = sorted(p.name for p, _ in listing)
    assert names == ["slide-2025-11-26T10-00-00-R1-S1", "slide-2026-11-26T10-00-00-R1-S1"] and complete


def test_linked_case_also_shows_ex_tempore_slides_labelled(qapp, tmp_path, monkeypatch):
    """v0.48: the regular case linked to an ex tempore case also shows the slides indexed under the ex tempore
    number (EXTn), labelled and after its own; they are never offered as „?” slides of the regular case even when
    the numbers are one apart (the old nnnn/nnnn+1 pairs). The ex tempore case shows only its own slides."""
    from PySide6.QtCore import Qt
    from sinoptik.ui.slides import SlidePanel
    root = tmp_path / "Root directory"
    names = ["slide-2026-11-24T09-00-00-R1-S1", "slide-2026-11-24T09-01-00-R1-S2",     # ex tempore 812/26
             "slide-2026-11-25T10-00-00-R2-S1", "slide-2026-11-25T10-01-00-R2-S2",     # regular 813/26
             "slide-2026-11-26T10-00-00-R3-S1"]                                         # another case 905/26
    for n in names:
        _slide(root, n, "x")
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    idx.record_ocr(names[0], "812/26", "0EXT1", "")
    idx.record_ocr(names[1], "812/26", "0EXT2", "")
    idx.record_ocr(names[2], "813/26", "000001", "")
    idx.record_ocr(names[3], "813/26", "000002", "")
    idx.record_ocr(names[4], "905/26", "000001", "")
    calls = []
    real = idx.for_case
    monkeypatch.setattr(idx, "for_case", lambda n: calls.append(n) or real(n))
    panel = SlidePanel(cache_dir=tmp_path / "cache")
    counts = []
    panel.count_changed.connect(counts.append)
    panel.set_source(idx, str(root))
    panel.set_case("813/26", also="0812/26")
    texts = [panel.view.item(i).text() for i in range(panel.view.count())]
    assert len(texts) == 4 and counts[-1] == 4
    assert [t.split(" · ")[0] for t in texts[:2]] == ["Kalup 1", "Kalup 2"]            # own number first
    assert all(t.startswith("Ex tempore 812/26\nEXT") for t in texts[2:]), texts
    assert {panel.view.item(i).data(Qt.UserRole) for i in (2, 3)} == set(names[:2])
    assert panel.view.item(2).data(Qt.UserRole + 1) == "Ex tempore 812/26"
    assert "Ex tempore 812/26" in panel.view.item(2).toolTip()
    assert not panel._maybe and not any(t.startswith("? ") for t in texts)
    assert "2 za slučaj 813/26, 2 iz ex tempore 812/26" in panel.head.text()
    assert _wait(qapp, lambda: not panel.view.item(3).icon().pixmap(200, 150).isNull()
                 and panel.view.item(3).icon().actualSize(panel.view.iconSize()).height() > 100)
    calls.clear()
    panel.set_case("905/26")                                       # an ordinary case: one lookup, as before
    assert panel.view.count() == 1 and counts[-1] == 1 and calls == ["905/26"]
    panel.set_case("812/26")                                       # the ex tempore case: only its own
    texts = [panel.view.item(i).text() for i in range(panel.view.count())]
    assert [t for t in texts if not t.startswith("? ")] and not any("Ex tempore" in t for t in texts)
    assert sorted(panel.view.item(i).data(Qt.UserRole) for i in range(panel.view.count())
                  if not texts[i].startswith("? ")) == names[:2] and counts[-1] == 2
    panel.set_case("905/26", also="812/26")                        # nothing missing of its own, EXT after it
    assert counts[-1] == 3 and panel.view.item(0).data(Qt.UserRole) == names[4]
