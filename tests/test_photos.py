"""Makroskopske fotografije sa deljenog foldera (v0.30)."""
import os
import time
from datetime import datetime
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
    ("1234/26", "1234-26"), ("01234/26", "1234-26"), ("1234/2026", "1234-26"), (" 7/26 ", "7-26"),
    ("C-1234/26", "1234-26"), ("c 1234/26", "1234-26"), ("C1234/2026", "1234-26"), ("1234-26", "1234-26"),
])
def test_case_number_to_folder_name(text, name):
    assert P.folder_name(text) == name


@pytest.mark.parametrize("text", ["", "abc", "C-/26", "1234", "C-1234/2", "Ime Prezime 1234/26"])
def test_bad_case_numbers(text):
    assert P.parse_case_number(text) is None and P.candidate_folders("x", text) == []


def test_candidates_are_exact_paths(tmp_path):
    c = P.candidate_folders(tmp_path, "1234/26")
    assert c == [tmp_path / "2026" / "1234-26", tmp_path / "1234-26"]
    assert P.candidate_folders(tmp_path, "C-1234/26") == c          # prefix never in folder names
    assert P.candidate_folders(tmp_path, "123/26") == [tmp_path / "2026" / "123-26", tmp_path / "2026" / "0123-26",
                                                       tmp_path / "123-26", tmp_path / "0123-26"]


@pytest.mark.parametrize("stem,expected", [
    ("1234-26_1_02_presek", ("1", 2, "presek")),
    ("1234-26_2_01", ("2", 1, "")),
    ("1234-26_03", ("", 3, "")),
    ("1234-26_1_04_blokovi_detalj", ("1", 4, "blokovi_detalj")),
    ("C-1234-2026_1_01", ("1", 1, "")),
    ("IMG_0001", ("", None, "")),
    ("1235-26_1_01", ("", None, "")),        # another case's photo saved in the wrong folder
])
def test_file_names(stem, expected):
    assert P.parse_file_name(stem, P.parse_case_number("C-1234/26")) == expected


def test_find_photos_sorted_and_read_only(tmp_path):
    root = tmp_path / "Makroskopija"
    case = root / "2026" / "1234-26"
    for n in ("1234-26_2_01.jpg", "1234-26_1_02_presek.jpg", "1234-26_1_01.JPG", "IMG_0007.jpg"):
        _jpg(case / n)
    (case / "beleska.txt").write_text("nije slika")
    _jpg(case / "3" / "IMG_0100.jpg")                               # a subfolder per part
    (case / "1234-26_1_03.mp4").write_bytes(b"\0" * 10)
    _jpg(root / "2026" / "1235-26" / "1235-26_1_01.jpg")      # neighbouring case
    before = _snapshot(root)
    folder, items = P.find_photos(root, "C-1234/26")
    assert folder == case
    names = [p.path.name for p in items]
    assert names == ["1234-26_1_01.JPG", "1234-26_1_02_presek.jpg", "1234-26_1_03.mp4",
                     "1234-26_2_01.jpg", "IMG_0100.jpg", "IMG_0007.jpg"]
    assert [p.part for p in items] == ["1", "1", "1", "2", "3", ""]
    assert items[2].video and not items[0].video
    assert items[1].caption.startswith("Deo 1 · 02 · presek\n")
    assert items[-1].caption.startswith("IMG_0007\n")
    assert _snapshot(root) == before                               # nothing created, changed or removed
    assert P.find_photos(root, "C-01234/26")[0] == case           # typed differently, same folder
    assert P.find_photos(root, "C-9999/26") == (None, [])
    assert P.find_photos(None, "C-1234/26") == (None, [])
    assert P.find_photos(root / "nema", "C-1234/26") == (None, [])


def test_folder_without_year_level_is_found(tmp_path):
    _jpg(tmp_path / "55-26" / "55-26_1_01.jpg")
    folder, items = P.find_photos(tmp_path, "55/26")
    assert folder == tmp_path / "55-26" and len(items) == 1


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
    case = tmp_path / "2026" / "1234-26"
    _jpg(case / "1234-26_1_01.jpg", size=(400, 300))
    _jpg(case / "1234-26_2_01.jpg", "blue")
    counts = []
    panel = PhotoPanel()
    panel.count_changed.connect(counts.append)
    panel.set_case("C-1234/26")
    assert "nije podešen" in panel.head.text()
    panel.set_root(str(tmp_path))
    assert _wait(qapp, lambda: panel.view.count() == 2)
    assert counts[-1] == 2 and panel.open_btn.isEnabled()
    assert _wait(qapp, lambda: not panel.view.item(0).icon().pixmap(200, 200).isNull()
                 and panel.view.item(0).icon().actualSize(panel.view.iconSize()).width() == 160)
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


def test_photo_folder_dialog(qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui.photos import PhotoFolderDialog
    asked = []                           # on Windows tmp_path is C:\… → drive-letter warning; never a modal box in tests
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a[2]))
    d = PhotoFolderDialog(r"\\SERVER\Makroskopija", "", can_shared=True)
    assert d.r_shared.isChecked() and not d.reset_btn.isEnabled()
    d.path.setText(str(tmp_path))
    d._ok()
    assert (d.result_scope, d.result_path) == ("shared", str(tmp_path))
    d = PhotoFolderDialog(r"\\SERVER\Makroskopija", str(tmp_path), can_shared=False)   # not an administrator
    assert not d.r_shared.isEnabled() and d.r_local.isChecked() and d.reset_btn.isEnabled()
    d._ok()
    assert d.result_scope == "local"
    d._reset_local()
    assert d.result_scope == "reset"
    d = PhotoFolderDialog("", "", can_shared=True)
    d.path.setText("X:\\Makroskopija")
    d._ok()                              # missing folder and drive letter: both asked, answered yes
    assert d.result_scope == "shared" and any("ne postoji" in q for q in asked) and any("mapirani" in q for q in asked)


def test_main_window_photos_left_and_local_folder_wins(qapp, tmp_path):
    from PySide6.QtCore import QSettings
    from sinoptik.db import CaseDB
    from sinoptik.engine import load_all
    from sinoptik.ui.main_window import MainWindow
    _jpg(tmp_path / "shared" / "2026" / "1234-26" / "1234-26_1_01.jpg")
    _jpg(tmp_path / "local" / "2026" / "1234-26" / "1234-26_1_01.jpg")
    _jpg(tmp_path / "local" / "2026" / "1234-26" / "1234-26_2_01.jpg")
    db = CaseDB(tmp_path / "s.db")
    db.set_setting(P.SETTING_KEY, str(tmp_path / "shared"))
    w = MainWindow(load_all(Path(__file__).resolve().parents[1] / "protocols"), db)
    w.settings = QSettings(str(tmp_path / "sinoptik_test.ini"), QSettings.IniFormat)   # never the real one
    w.photo_panel.set_root(w._photo_root())
    assert w.left_split.indexOf(w.photo_panel.parentWidget()) == 1        # below the case list
    w.f_case.setText("C-1234/26")
    w.refresh_photos()
    assert _wait(qapp, lambda: w.photo_panel.view.count() == 1) and "(1)" in w.photo_title.text()
    w.settings.setValue(P.SETTING_KEY, str(tmp_path / "local"))
    w.photo_panel.set_root(w._photo_root())
    assert _wait(qapp, lambda: w.photo_panel.view.count() == 2)
    w.settings.remove(P.SETTING_KEY)
    assert w._photo_root() == str(tmp_path / "shared")
    w.dirty = False


def test_photos_found_by_folder_subfolder_and_file_names(tmp_path):
    import time as _t
    root = tmp_path / "Makroskopija"
    usual = root / "2026" / "1234-26"
    usual.mkdir(parents=True)
    (usual / "1234-26_1_01.jpg").write_bytes(b"x")
    other = root / "stanica 2" / "novembar" / "C-01234_26 dojka"           # another spelling, deeper
    (other / "deo 2").mkdir(parents=True)
    (other / "deo 2" / "slika.jpg").write_bytes(b"x")
    day = root / "2026" / "2026-11" / "25"                                   # date folders are not cases
    day.mkdir(parents=True)
    (day / "1234-2026_3_01.jpg").write_bytes(b"x")                           # loose photo named for the case
    (day / "999-26_1_01.jpg").write_bytes(b"x")                              # another case
    (day / "beleska.txt").write_text("x")
    assert P.parse_folder_name("2026-11") is None and P.parse_folder_name("1234-26 (2)") == P.CaseKey(1234, 2026)
    P.FolderIndex._by_root.clear()
    folder, photos = P.find_photos(root, "1234/26")
    assert folder == usual
    assert sorted((p.path.name, p.part) for p in photos) == [("1234-2026_3_01.jpg", "3"), ("1234-26_1_01.jpg", "1"),
                                                             ("slika.jpg", "2")]
    folder, photos = P.find_photos(root, "999/26")
    assert folder == day and [p.path.name for p in photos] == ["999-26_1_01.jpg"]
    # a new folder appears: a case that has none is looked up again after a minute, not at every opening
    new = root / "2026" / "555-26"
    new.mkdir()
    (new / "a.jpg").write_bytes(b"x")
    assert P.find_photos(root, "555/26")[0] == new                           # usual place still found at once
    idx = P.FolderIndex.for_root(root)
    idx.built = _t.time() - P.INDEX_MISS_AGE - 1
    (root / "x" / "0777-26").mkdir(parents=True)
    (root / "x" / "0777-26" / "b.jpg").write_bytes(b"x")
    assert P.find_photos(root, "777/26")[0] == root / "x" / "0777-26"


def test_photo_range_folder_of_one_case_and_four_levels(tmp_path):
    root = tmp_path / "Foto"
    r1 = root / "a" / "b" / "c" / "1234-0001-26"                            # case 1234/26, photos 1 …
    r2 = root / "a" / "b" / "1234-0040-26"                                  # … and from 40 on
    for d, n in ((r1, "IMG_0001.jpg"), (r2, "IMG_0040.jpg")):
        d.mkdir(parents=True)
        (d / n).write_bytes(b"x")
    deep = root / "a" / "b" / "c" / "01300-26"                              # case folder 4 levels down
    deep.mkdir(parents=True)
    (deep / "y.jpg").write_bytes(b"x")
    assert P.parse_range_name("1234-0001-26") == (1234, 1, 2026) and P.parse_folder_name("1234-0001-26") is None
    P.FolderIndex._by_root.clear()
    assert sorted(p.path.name for p in P.find_photos(root, "1234/26")[1]) == ["IMG_0001.jpg", "IMG_0040.jpg"]
    assert P.find_photos(root, "1/26")[1] == []
    assert [p.path.name for p in P.find_photos(root, "1300/26")[1]] == ["y.jpg"]


def test_index_stats_and_window(qapp, tmp_path):
    root = tmp_path / "Foto"
    (root / "2026" / "1234-26").mkdir(parents=True)
    (root / "2026" / "1234-26" / "a.jpg").write_bytes(b"x")
    (root / "razno").mkdir()
    (root / "razno" / "IMG_1.jpg").write_bytes(b"x")
    (root / "razno" / "555-26_1_01.jpg").write_bytes(b"x")
    P.FolderIndex._by_root.clear()
    idx = P.FolderIndex.for_root(root)
    idx.build()
    st = idx.stats()
    assert (st["cases"], st["case_folders"], st["loose"], st["unmatched"]) == (2, 1, 2, 1)
    assert round(st["percent"]) == 67 and st["unmatched_dirs"][0][0].endswith("razno")
    from sinoptik.ui.indexing import IndexingDialog
    import sqlite3, time
    from sinoptik import slides as S
    calls = []
    dlg = IndexingDialog(str(root), str(tmp_path / "nema"), S.SlideIndex(sqlite3.connect(":memory:")),
                         lambda: calls.append(1), tab=0)
    end = time.time() + 5
    while time.time() < end and ("66.7" not in dlg.p_info.text() or "Preparata" not in dlg.s_info.text()):
        qapp.processEvents()
        time.sleep(0.02)
    assert "66.7 %" in dlg.p_info.text() and "razno" in dlg.p_bad.toPlainText()
    assert "Preparata u folderu: <b>0</b>" in dlg.s_info.text()
    assert "Čitanje nalepnica:" in dlg.s_info.text() and dlg.s_again.isEnabled()
    dlg._slides_now()
    assert calls == [1]
    dlg.reject()
    dlg = IndexingDialog(None, str(tmp_path / "nema"), S.SlideIndex(sqlite3.connect(":memory:")),
                         lambda: None, tab=1, can_reread=False)        # not an administrator
    assert not dlg.s_again.isEnabled()
    dlg.reject()


# ---------------------------------------------------------------- v0.39.2: every subfolder, names and folders

def _touch(p: Path, data: bytes = b"x") -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


def test_name_keys_and_numbers():
    K = P.CaseKey
    assert P.name_keys("10926-26") == [K(10926, 2026)] and P.name_keys("O10926 _ 26") == [K(10926, 2026)]
    assert P.name_keys("10926-10927-26") == [K(10926, 2026), K(10927, 2026)]      # ex tempore pair
    assert P.name_keys("10926-10929/26") == [K(n, 2026) for n in range(10926, 10930)]   # 4 materials, all
    assert P.name_info("1234-0001-26") == ([K(1234, 2026)], "nejasan opseg 1234-1/26")   # not higher
    assert P.name_info("1234-1300-26")[1] == "nejasan opseg 1234-1300/26"                # longer than 50
    assert P.name_info("1234-1237-26")[1] == "iz opsega 1234-1237/26"
    assert P.name_keys("20000-26") == [] and P.name_keys("IMG_1234") == []
    assert P.range_is_clear(10926, 10927) and P.range_is_clear(10926, 10976)
    assert not P.range_is_clear(10926, 10926) and not P.range_is_clear(10926, 10977)
    assert P.name_number("10926_1_02") == 10926 and P.name_number("10926 dojka") == 10926
    assert P.name_number("IMG_1234") is None and P.name_number("DSC01234") is None and P.name_number("01") is None
    assert P.name_number("2026", folder=True) is None and P.name_number("2026") == 2026


def test_every_subfolder_any_depth(tmp_path):
    root = tmp_path / "Foto"
    deep = root / "a" / "b" / "c" / "d" / "e" / "f" / "g"
    _touch(deep / "10926-26_1_01.jpg")                                  # own name, 8 levels down
    _touch(root / "x" / "y" / "1234-26" / "deo 2" / "sub" / "01.jpg")   # nearest case folder above
    _touch(root / "par" / "10926-10928-26" / "slika.jpg")               # every case of the range
    _touch(root / "nejasno" / "555-0001-26" / "0001.jpg")               # second not higher: only 555/26
    P.FolderIndex._by_root.clear()
    idx = P.FolderIndex.for_root(root)
    idx.build()
    K = P.CaseKey
    names = lambda k: sorted(p.name for p in idx.files.get(k, []))
    assert names(K(10926, 2026)) == ["10926-26_1_01.jpg", "slika.jpg"]
    assert names(K(10927, 2026)) == names(K(10928, 2026)) == ["slika.jpg"] and names(K(1234, 2026)) == ["01.jpg"]
    assert names(K(555, 2026)) == ["0001.jpg"] and K(1, 2026) not in idx.files
    _, photos = P.find_photos(root, "1234/26")
    assert [(ph.path.name, ph.part) for ph in photos] == [("01.jpg", "2")]
    _, photos = P.find_photos(root, "10926/26")
    assert len(photos) == 2 and len({ph.path for ph in photos}) == 2              # never shown twice
    _, photos = P.find_photos(root, "10927/26")
    assert photos[0].note == "iz opsega 10926-10928/26" and "iz opsega" in photos[0].caption


def test_number_without_year_takes_the_photos_year(tmp_path):
    root = tmp_path / "Foto"
    exif = b"\xff\xd8\xff\xe1" + b"Exif\x00\x00" + b"2025:03:04 10:11:12\x00" + b"2026:11:26 08:00:00\x00"
    _touch(root / "dan" / "10926_1_01.jpg", exif)                # EXIF: taken in 2025
    _touch(root / "10931" / "DSC0001.jpg")                       # folder with a bare number, file date
    _touch(root / "2026" / "IMG_4000.jpg")                       # a year folder is not a case
    P.FolderIndex._by_root.clear()
    idx = P.FolderIndex.for_root(root)
    idx.build()
    year = datetime.now().year
    assert [p.name for p in idx.files[P.CaseKey(10926, 2025)]] == ["10926_1_01.jpg"]
    assert [p.name for p in idx.files[P.CaseKey(10931, year)]] == ["DSC0001.jpg"]
    assert idx.unmatched == {str(root / "2026"): 1} and idx.stats()["year_guess"] == 2
    _, photos = P.find_photos(root, "10926/25")
    assert photos[0].year_guess and "godina iz datuma" in photos[0].caption
    _touch(root / "10926-26" / "10926_1_01.jpg")                 # a year in the folder name wins
    idx.build()
    assert not idx.guessed(root / "10926-26" / "10926_1_01.jpg")


def test_rescan_lists_only_changed_folders_and_skips_unreadable(tmp_path, monkeypatch):
    root = tmp_path / "Foto"
    for i in range(30):
        _touch(root / f"g{i}" / f"{100 + i}-26" / "01.jpg")
    P.FolderIndex._by_root.clear()
    idx = P.FolderIndex.for_root(root)
    seen = []
    idx.build(progress=seen.append)
    assert idx.relisted == idx.dirs == 61 and seen[-1] == 61
    idx.build()
    assert idx.relisted == 0 and len(idx.files) == 30
    os.utime(root / "g3", ns=(1, 10 ** 18))                                # pretend it changed
    _touch(root / "g3" / "999-26.jpg")
    idx.build()
    assert idx.relisted >= 1 and P.CaseKey(999, 2026) in idx.files
    real = os.scandir
    monkeypatch.setattr(os, "scandir", lambda d: (_ for _ in ()).throw(PermissionError(d)) if "g5" in str(d)
                        else real(d))
    os.utime(root / "g5", ns=(1, 10 ** 18 + 5))
    idx.build()
    assert P.CaseKey(105, 2026) not in idx.files and P.CaseKey(106, 2026) in idx.files


def test_links_are_not_followed(tmp_path):
    root = tmp_path / "Foto"
    _touch(root / "1234-26" / "01.jpg")
    try:
        os.symlink(root, root / "petlja", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("simbolične veze nisu dozvoljene")
    P.FolderIndex._by_root.clear()
    idx = P.FolderIndex.for_root(root)
    idx.build()
    assert len(idx.files[P.CaseKey(1234, 2026)]) == 1
