"""One double click starts SlideViewer (or the photo program, or an imaging order) once; the same slide asked for
again within two seconds is not started again; the start time goes to the log (opening.py, Bojan 2 Dec 2026)."""
import sqlite3
from pathlib import Path

import pytest

from sinoptik import opening
from sinoptik import slides as S


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _double_click(qapp, view, item):
    """What a real double click sends: press, release, then a double click on the same place."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    view.show()
    view.scrollToItem(item)
    pos = view.visualItemRect(item).center()
    QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=pos)
    QTest.mouseDClick(view.viewport(), Qt.LeftButton, pos=pos)
    qapp.processEvents()


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


# ---------------------------------------------------------------- the guard
def test_recent_opens_lets_the_same_path_through_once_in_two_seconds():
    clock = Clock()
    r = opening.RecentOpens(clock=clock)
    assert r.first(r"\\Storage\Preparati\slide-1")
    clock.t += 1.9
    assert not r.first(r"\\Storage\Preparati\slide-1")
    assert r.first(r"\\Storage\Preparati\slide-2")                    # another slide is not held up
    clock.t += 0.2                                                     # 2.1 s after the first start
    assert r.first(r"\\Storage\Preparati\slide-1")


def test_open_in_viewer_starts_once_and_logs_the_time(qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import QProcess
    import sinoptik.ui.slides as US
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "pd"))
    clock = Clock()
    monkeypatch.setattr(US, "_OPENED", opening.RecentOpens(clock=clock))
    exe = tmp_path / "SlideViewer.exe"
    exe.write_bytes(b"")
    slide = tmp_path / "Preparati" / "slide-2026-12-02T09-00-00-R1-S1"
    slide.mkdir(parents=True)
    (slide.parent / (slide.name + ".mrxs")).write_bytes(b"")
    started = []
    monkeypatch.setattr(QProcess, "startDetached", lambda prog, args: started.append((prog, args)) or True)
    assert US.open_in_viewer(None, slide, str(exe))
    assert US.open_in_viewer(None, slide, str(exe))                    # the second signal of the double click
    assert started == [(str(exe), [str(slide.parent / (slide.name + ".mrxs"))])]
    clock.t += 2.5
    assert US.open_in_viewer(None, slide, str(exe))                    # asked again later: started again
    assert len(started) == 2
    log = (tmp_path / "pd" / "Sinoptik" / "sinoptik.log").read_text(encoding="utf-8").splitlines()
    assert len(log) == 3
    assert "SlideViewer: slide-2026-12-02T09-00-00-R1-S1.mrxs pokrenut za " in log[0] and log[0].endswith(" ms od klika")
    assert "nije pokrenut drugi put" in log[1]
    assert str(tmp_path) not in "\n".join(log)                         # the file name only, never the folder


# ---------------------------------------------------------------- the lists
def _slide(root: Path, name: str) -> None:
    d = root / name
    d.mkdir(parents=True)
    (d / "Slidedat.ini").write_text("[GENERAL]\n", encoding="utf-8")


def test_double_click_in_preparati_opens_the_slide_once(qapp, tmp_path, monkeypatch):
    import sinoptik.ui.slides as US
    root = tmp_path / "Preparati"
    _slide(root, "slide-2026-12-02T09-00-00-R1-S1")
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    idx.record_ocr("slide-2026-12-02T09-00-00-R1-S1", "10741/26", "000001", "")
    opened = []
    monkeypatch.setattr(US, "open_in_viewer", lambda parent, path, viewer: opened.append(path) or True)
    panel = US.SlidePanel(cache_dir=tmp_path / "cache")
    panel.set_case("10741/26")
    panel.set_source(idx, str(root))
    assert panel.view.count() == 1
    _double_click(qapp, panel.view, panel.view.item(0))
    assert opened == [root / "slide-2026-12-02T09-00-00-R1-S1"]


def test_double_click_in_nerazvrstani_opens_the_slide_once(qapp, tmp_path, monkeypatch):
    import sinoptik.ui.slides as US
    root = tmp_path / "Preparati"
    _slide(root, "slide-2026-12-02T09-00-00-R1-S2")
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    idx.record_ocr("slide-2026-12-02T09-00-00-R1-S2", None, None, "")
    opened = []
    monkeypatch.setattr(US, "open_in_viewer", lambda parent, path, viewer: opened.append(path) or True)
    dlg = US.UnassignedDialog(idx, str(root), None, "dr", cache_dir=tmp_path / "cache")
    assert dlg.view.count() == 1
    _double_click(qapp, dlg.view, dlg.view.item(0))
    assert opened == [root / "slide-2026-12-02T09-00-00-R1-S2"]


def test_double_click_on_a_photo_opens_it_once(qapp, tmp_path, monkeypatch):
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QListWidgetItem
    from PySide6.QtCore import Qt
    import sinoptik.ui.photos as UP
    monkeypatch.setattr(UP, "_OPENED", opening.RecentOpens())
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()) or True)
    panel = UP.PhotoPanel()
    it = QListWidgetItem("1234-26_1_01.jpg")
    it.setData(Qt.UserRole, str(tmp_path / "1234-26_1_01.jpg"))
    panel.view.addItem(it)
    _double_click(qapp, panel.view, it)
    assert len(opened) == 1 and opened[0].endswith("1234-26_1_01.jpg")


def test_double_click_on_an_imaging_order_opens_it_once(qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QListWidgetItem
    from sinoptik.db import CaseDB
    from sinoptik.ui.imaging_window import ImagingWindow
    from tests.test_imaging import _users
    db = CaseDB(tmp_path / "ord.db", {})
    w = ImagingWindow(db, _users(db)["rad"], standalone=False)
    try:
        opened = []
        monkeypatch.setattr(w, "open_order", lambda order: opened.append(order))   # the dialog itself is modal
        it = QListWidgetItem("Uputnica 1/26")
        it.setData(Qt.UserRole, {"id": 1})
        w.orders_list.addItem(it)
        w.show()
        _double_click(qapp, w.orders_list, it)
        assert opened == [{"id": 1}]
    finally:
        w.dirty = False
        w.close()
        w.deleteLater()
        db.conn.close()
