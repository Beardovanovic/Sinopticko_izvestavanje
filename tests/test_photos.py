"""Makroskopske fotografije sa deljenog foldera (v0.30)."""
import os
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import photos as P


def _snapshot(root: Path) -> dict:
    return {str(p.relative_to(root)): (p.stat().st_size, p.stat().st_mtime_ns) for p in root.rglob("*")}


def _jpg(path: Path, color="red", size=(64, 48)):
    from PySide6.QtGui import QColor, QImage
    path.parent.mkdir(parents=True, exist_ok=True)
    img = QImage(*size, QImage.Format_RGB32)
    img.fill(QColor(color))
    assert img.save(str(path), "JPG")
    return path


@pytest.mark.parametrize("text,name", [
    ("C-1234/26", "C-1234-26"), ("c 01234/26", "C-1234-26"), ("C1234/2026", "C-1234-26"),
    (" C-7/26 ", "C-7-26"), ("1234/26", "1234-26"), ("C-1234-26", "C-1234-26"),
])
def test_case_number_to_folder_name(text, name):
    assert P.folder_name(text) == name


@pytest.mark.parametrize("text", ["", "abc", "C-/26", "1234", "C-1234/2", "Ime Prezime 1234/26"])
def test_bad_case_numbers(text):
    assert P.parse_case_number(text) is None and P.candidate_folders("x", text) == []


def test_candidates_are_exact_paths(tmp_path):
    c = P.candidate_folders(tmp_path, "C-1234/26")
    assert c[0] == tmp_path / "2026" / "C-1234-26"
    assert all("1234" in p.name for p in c)
    no_prefix = P.candidate_folders(tmp_path, "1234/26")          # prefix forgotten: C- is tried first
    assert no_prefix[0] == tmp_path / "2026" / "C-1234-26" and tmp_path / "2026" / "1234-26" in no_prefix


@pytest.mark.parametrize("stem,expected", [
    ("C-1234-26_1_02_presek", ("1", 2, "presek")),
    ("C-1234-26_2_01", ("2", 1, "")),
    ("C-1234-26_03", ("", 3, "")),
    ("C-1234-26_1_04_blokovi_detalj", ("1", 4, "blokovi_detalj")),
    ("C-1234-2026_1_01", ("1", 1, "")),
    ("IMG_0001", ("", None, "")),
    ("C-1235-26_1_01", ("", None, "")),        # another case's photo saved in the wrong folder
])
def test_file_names(stem, expected):
    assert P.parse_file_name(stem, P.parse_case_number("C-1234/26")) == expected


def test_find_photos_sorted_and_read_only(tmp_path):
    root = tmp_path / "Makroskopija"
    case = root / "2026" / "C-1234-26"
    for n in ("C-1234-26_2_01.jpg", "C-1234-26_1_02_presek.jpg", "C-1234-26_1_01.JPG", "IMG_0007.jpg"):
        _jpg(case / n)
    (case / "beleska.txt").write_text("nije slika")
    _jpg(case / "3" / "IMG_0100.jpg")                               # a subfolder per part
    (case / "C-1234-26_1_03.mp4").write_bytes(b"\0" * 10)
    _jpg(root / "2026" / "C-1235-26" / "C-1235-26_1_01.jpg")      # neighbouring case
    before = _snapshot(root)
    folder, items = P.find_photos(root, "C-1234/26")
    assert folder == case
    names = [p.path.name for p in items]
    assert names == ["C-1234-26_1_01.JPG", "C-1234-26_1_02_presek.jpg", "C-1234-26_1_03.mp4",
                     "C-1234-26_2_01.jpg", "IMG_0100.jpg", "IMG_0007.jpg"]
    assert [p.part for p in items] == ["1", "1", "1", "2", "3", ""]
    assert items[2].video and not items[0].video
    assert items[1].caption.startswith("Deo 1 · 02 · presek\n")
    assert items[-1].caption.startswith("IMG_0007\n")
    assert _snapshot(root) == before                               # nothing created, changed or removed
    assert P.find_photos(root, "c 01234/26")[0] == case           # typed differently, same folder
    assert P.find_photos(root, "C-9999/26") == (None, [])
    assert P.find_photos(None, "C-1234/26") == (None, [])
    assert P.find_photos(root / "nema", "C-1234/26") == (None, [])


def test_folder_without_year_level_is_found(tmp_path):
    _jpg(tmp_path / "C-55-26" / "C-55-26_1_01.jpg")
    folder, items = P.find_photos(tmp_path, "C-55/26")
    assert folder == tmp_path / "C-55-26" and len(items) == 1


def test_check_root(tmp_path):
    assert P.check_root(tmp_path) is None
    assert "ne postoji" in P.check_root(tmp_path / "nema")


# ---------------------------------------------------------------- Qt
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _wait(qapp, cond, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_photo_panel_shows_thumbnails(qapp, tmp_path):
    from sinoptik.ui.photos import PhotoPanel
    case = tmp_path / "2026" / "C-1234-26"
    _jpg(case / "C-1234-26_1_01.jpg", size=(400, 300))
    _jpg(case / "C-1234-26_2_01.jpg", "blue")
    counts = []
    panel = PhotoPanel()
    panel.count_changed.connect(counts.append)
    panel.set_case("C-1234/26")
    assert "nije podešen" in panel.head.text()
    panel.set_root(str(tmp_path))
    assert _wait(qapp, lambda: panel.view.count() == 2)
    assert counts[-1] == 2 and panel.open_btn.isEnabled()
    assert _wait(qapp, lambda: not panel.view.item(0).icon().pixmap(200, 200).isNull()
                 and panel.view.item(0).icon().actualSize(panel.view.iconSize()).width() == 180)
    panel.set_case("C-77/26")
    assert _wait(qapp, lambda: "ne postoji" in panel.head.text())
    assert panel.view.count() == 0 and counts[-1] == 0 and not panel.open_btn.isEnabled()
    panel.set_case("Petar 12")
    assert "nije u obliku" in panel.head.text()


def test_photo_setting_lives_in_shared_db(tmp_path):
    from sinoptik.db import CaseDB
    db = CaseDB(tmp_path / "s.db")
    db.set_setting(P.SETTING_KEY, r"\\SERVER\Makroskopija")
    assert CaseDB(tmp_path / "s.db").setting(P.SETTING_KEY) == r"\\SERVER\Makroskopija"
