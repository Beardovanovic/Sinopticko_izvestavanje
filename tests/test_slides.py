"""Skenirani preparati (3DHISTECH, DICOM) – v0.31."""
import os
import sqlite3
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import slides as S


def _jpeg(text: str = "", size=(320, 240)) -> bytes:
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


def _snapshot(root: Path) -> dict:
    return {str(p.relative_to(root)): (p.stat().st_size, p.stat().st_mtime_ns) for p in root.rglob("*")}


def test_folder_names():
    n = "slide-2026-11-04T07-06-34-R1-S12"
    assert S.scan_time(n).isoformat() == "2026-11-04T07:06:34"
    assert S.slot(n) == "R1-S12" and S.scan_time("nesto") is None and S.slot("nesto") == ""


@pytest.mark.parametrize("lines,expected", [
    (["10741/26", "000001"], ("10741/26", 1)),
    (["10741 / 26", "000003"], ("10741/26", 3)),
    (["10741/26 000002"], ("10741/26", 2)),
    (["x", "07/26"], ("7/26", None)),
    (["hut", "894413"], (None, None)),           # handwriting read without the '/': never guessed
    (["1074126", "000001"], (None, None)),
    ([], (None, None)),
])
def test_parse_label_text(lines, expected):
    assert S.parse_label_text(lines) == expected


def test_read_label_and_overview_only_small_files(tmp_path):
    d = _slide(tmp_path, "slide-2026-11-04T07-06-34-R1-S1", "10741/26\n000001")
    before = _snapshot(tmp_path)
    label = S.read_image(d, "LABEL")
    assert label.startswith(b"\xff\xd8") and S.read_image(d, "OVERVIEW").startswith(b"\xff\xd8")
    assert S.read_image(d, "THUMBNAIL") is None
    assert S.read_image(tmp_path / "nema", "LABEL") is None
    assert _snapshot(tmp_path) == before                      # read only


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

    def fake_ocr(jpeg):
        calls.append(jpeg)
        return by_label[jpeg]

    assert S.index_new(idx, root, fake_ocr) == 4 and len(calls) == 4
    assert S.index_new(idx, root, fake_ocr) == 0 and len(calls) == 4          # each label read once
    got = idx.for_case("C-10741/2026")
    assert [(s.folder, s.cassette, s.source) for s in got] == [(names[0], 1, "ocr"), (names[1], 2, "ocr")]
    assert [s.folder for s in idx.unassigned()] == [names[2]]
    idx.assign(names[2], "10741/26", 3, "dr")
    idx.record_ocr(names[2], None, None, "")                                   # OCR never overrides a person
    assert [s.cassette for s in idx.for_case("10741/26")] == [1, 2, 3] and idx.unassigned() == []
    idx.assign(names[0], None, None)                                           # moved back to unassigned
    assert [s.folder for s in idx.unassigned()] == [names[0]]
    with pytest.raises(ValueError):
        idx.assign(names[0], "Petar", None)
    assert S.attach_paths(idx.for_case("10742/26"), root)[0].path == root / names[3]


def test_slide_index_lives_in_shared_db_without_schema_change(tmp_path):
    from sinoptik.db import SCHEMA_VERSION, CaseDB
    db = CaseDB(tmp_path / "s.db")
    S.SlideIndex(db.conn).record_ocr("slide-2026-11-04T07-06-34-R1-S1", "10741/26", 1, "10741/26\n000001")
    db2 = CaseDB(tmp_path / "s.db")
    assert db2.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION    # older PCs still open it
    assert S.SlideIndex(db2.conn).for_case("10741/26")[0].cassette == 1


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
    assert S.parse_label_text(lines) == ("10741/26", 1), lines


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
    idx.record_ocr(names[0], "10741/26", 1, "")
    idx.record_ocr(names[1], None, None, "")
    idx.record_ocr(names[2], None, None, "")
    panel = SlidePanel(cache_dir=tmp_path / "cache")
    counts = []
    panel.count_changed.connect(counts.append)
    panel.set_case("10741/26")
    assert "nije podešen" in panel.head.text()
    panel.set_source(idx, str(root))
    assert panel.view.count() == 1 and counts[-1] == 1
    assert _wait(qapp, lambda: not panel.view.item(0).icon().pixmap(200, 150).isNull()
                 and panel.view.item(0).icon().actualSize(panel.view.iconSize()).width() == 200)
    assert list((tmp_path / "cache").glob("*.jpg"))                           # thumbnail kept on this PC
    dlg = UnassignedDialog(idx, str(root), None, "dr", cache_dir=tmp_path / "cache")
    assert dlg.view.count() == 2
    dlg.case.setText("Petar")
    dlg.view.selectAll()
    assert dlg.assign_selected() == 0                                         # bad number: nothing assigned
    dlg.case.setText("C-10741/26")
    dlg.cassette.setValue(2)
    dlg.view.selectAll()
    assert dlg.assign_selected() == 2 and dlg.view.count() == 0
    panel.reload()
    assert panel.view.count() == 3 and counts[-1] == 3
    assert [panel.view.item(i).text().split(" · ")[0] for i in range(3)] == ["Kaseta 1", "Kaseta 2", "Kaseta 3"]
    panel.set_case("Petar")
    assert "nije u obliku" in panel.head.text()


def test_main_window_slides_lower_right(qapp, tmp_path):
    from PySide6.QtCore import QSettings
    from sinoptik.db import CaseDB
    from sinoptik.engine import load_all
    from sinoptik.ui.main_window import MainWindow
    root = tmp_path / "Root directory"
    _slide(root, "slide-2026-11-04T07-06-34-R1-S1", "10741/26\n000001")
    db = CaseDB(tmp_path / "s.db")
    S.SlideIndex(db.conn).record_ocr("slide-2026-11-04T07-06-34-R1-S1", "10741/26", 1, "")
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
