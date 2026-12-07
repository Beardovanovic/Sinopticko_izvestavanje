"""Thumbnails of grossing photos kept on this computer, and a photo change that fetches only what is new
(optimisation review, finding 3)."""
import os
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _jpg(path: Path, color="red", size=(400, 300)):
    from PySide6.QtGui import QColor, QImage
    path.parent.mkdir(parents=True, exist_ok=True)
    img = QImage(*size, QImage.Format_RGB32)
    img.fill(QColor(color))
    assert img.save(str(path), "JPG")
    return path


def _wait(qapp, cond, timeout=30):     # returns as soon as cond holds; 30 s for a slow Windows runner
    end = time.time() + timeout
    while time.time() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def reads(monkeypatch):
    """Every photo read from the share (not from the cache) is noted here."""
    from sinoptik.ui import photo_thumbs as T
    seen = []
    real = T.read_scaled
    monkeypatch.setattr(T, "read_scaled", lambda path, side: seen.append(Path(path).name) or real(path, side))
    return seen


def _has_icon(panel, i):
    """The photo's own thumbnail is on screen, not the file placeholder (which also draws a picture). Checking only
    for a non-empty icon let the tests go on before the thumbnails came: on a slow runner (Windows CI, v0.122.5) a
    thumbnail was still being read when the test cleared its list of reads."""
    from PySide6.QtCore import Qt
    it = panel.view.item(i)
    return it.data(Qt.UserRole) in panel._icons and it.icon().cacheKey() != panel._placeholder.cacheKey()


def test_thumbnail_is_kept_on_this_computer_and_made_again_when_the_photo_changes(qapp, tmp_path, reads):
    from sinoptik.ui import photo_thumbs as T
    photo = _jpg(tmp_path / "share" / "1234-26_1_01.jpg")
    cache = tmp_path / "kes"
    st = photo.stat()
    img = T.thumbnail(photo, st.st_size, st.st_mtime, 160, cache)
    assert not img.isNull() and max(img.width(), img.height()) == 160
    assert reads == ["1234-26_1_01.jpg"]
    files = list(cache.rglob("*.jpg"))
    assert len(files) == 1 and "1234" not in files[0].name            # a hash, never the case number
    again = T.thumbnail(photo, st.st_size, st.st_mtime, 160, cache)
    assert reads == ["1234-26_1_01.jpg"] and again.size() == img.size()  # a hit: the share is not read
    _jpg(photo, "blue", size=(300, 400))                                # the photo is replaced
    os.utime(photo, (st.st_atime, st.st_mtime + 5))
    st2 = photo.stat()
    turned = T.thumbnail(photo, st2.st_size, st2.st_mtime, 160, cache)
    assert reads == ["1234-26_1_01.jpg", "1234-26_1_01.jpg"] and turned.height() == 160
    assert not list(cache.rglob("*.tmp"))
    assert T.thumbnail(photo, st2.st_size, st2.st_mtime, 160, None).height() == 160   # no cache: still works


def test_cache_does_not_grow_without_limit(tmp_path):
    from sinoptik.ui import photo_thumbs as T
    cache = tmp_path / "kes"
    now = time.time()
    (cache / "ab").mkdir(parents=True)
    old = cache / "ab" / "old.jpg"
    old.write_bytes(b"x" * 10)
    os.utime(old, (now - 100 * 86400, now - 100 * 86400))               # not used for 100 days
    leftover = cache / "ab" / "half.123.tmp"
    leftover.write_bytes(b"x")
    os.utime(leftover, (now - 2 * 86400, now - 2 * 86400))
    fresh = []
    for i in range(5):
        f = cache / "ab" / f"f{i}.jpg"
        f.write_bytes(b"x" * 100)
        os.utime(f, (now - (10 - i) * 86400, now - (10 - i) * 86400))   # f0 the oldest
        fresh.append(f)
    assert T.prune(cache, now=now, max_bytes=350, keep_bytes=250) == 5
    assert not old.exists() and not leftover.exists()
    assert [f.exists() for f in fresh] == [False, False, False, True, True]   # the oldest went first
    assert T.prune(cache, now=now) == 0
    assert T.prune(tmp_path / "nema") == 0                              # no folder yet: nothing to do


def test_old_thumbnail_in_use_is_marked_so_the_clean_up_keeps_it(qapp, tmp_path):
    from sinoptik.ui import photo_thumbs as T
    photo = _jpg(tmp_path / "1234-26_1_01.jpg")
    cache = tmp_path / "kes"
    st = photo.stat()
    T.thumbnail(photo, st.st_size, st.st_mtime, 160, cache)
    f = T.cache_file(cache, photo, st.st_size, st.st_mtime, 160)
    month = time.time() - 40 * 86400
    os.utime(f, (month, month))
    T.thumbnail(photo, st.st_size, st.st_mtime, 160, cache)
    assert time.time() - f.stat().st_mtime < 3600


def test_cache_of_the_tests_is_never_the_real_one(tmp_path):
    from sinoptik.ui import photo_thumbs as T
    assert T.default_cache_dir() == Path(os.environ["SINOPTIK_INDEX_DIR"]) / "kes-fotografija"


def test_case_opened_again_reads_nothing_from_the_share(qapp, tmp_path, reads):
    from sinoptik.ui.photos import PhotoPanel
    case = tmp_path / "2026" / "1234-26"
    _jpg(case / "1234-26_1_01.jpg")
    _jpg(case / "1234-26_2_01.jpg", "blue")
    panel = PhotoPanel(cache_dir=tmp_path / "kes")
    panel.set_root(str(tmp_path))
    panel.set_case("1234/26")
    assert _wait(qapp, lambda: panel.view.count() == 2 and _has_icon(panel, 0) and _has_icon(panel, 1))
    assert sorted(reads) == ["1234-26_1_01.jpg", "1234-26_2_01.jpg"]
    panel.set_case("77/26")
    assert _wait(qapp, lambda: "Nema fotografija" in panel.head.text())
    panel.set_case("1234/26")                                           # opened again
    assert _wait(qapp, lambda: panel.view.count() == 2 and _has_icon(panel, 0) and _has_icon(panel, 1))
    other = PhotoPanel(cache_dir=tmp_path / "kes")                      # e.g. after a restart of the program
    other.set_root(str(tmp_path))
    other.set_case("1234/26")
    assert _wait(qapp, lambda: other.view.count() == 2 and _has_icon(other, 0) and _has_icon(other, 1))
    assert len(reads) == 2                                              # all from this computer's cache
    panel.reload_btn.click()                                            # „Osveži” too
    assert _wait(qapp, lambda: panel.view.count() == 2 and _has_icon(panel, 0) and _has_icon(panel, 1))
    assert len(reads) == 2


def test_photo_change_fetches_only_new_photos_and_keeps_the_list(qapp, tmp_path, reads):
    from PySide6.QtCore import Qt
    from sinoptik.ui.photos import PhotoPanel
    case = tmp_path / "2026" / "1234-26"
    _jpg(case / "1234-26_1_01.jpg")
    _jpg(case / "1234-26_1_02.jpg", "blue")
    panel = PhotoPanel(cache_dir=tmp_path / "kes")
    counts = []
    panel.count_changed.connect(counts.append)
    panel.set_root(str(tmp_path))
    panel.set_case("1234/26")
    assert _wait(qapp, lambda: panel.view.count() == 2 and _has_icon(panel, 0) and _has_icon(panel, 1))
    reads.clear()
    first = panel.view.item(0)
    panel.view.setCurrentItem(panel.view.item(1))

    panel.refresh()                                                     # a photo filed for another case
    assert _wait(qapp, lambda: "Tražim" not in panel.head.text() and panel._token and not panel._refreshing)
    assert _wait(qapp, lambda: counts[-1] == 2)
    assert panel.view.item(0) is first and reads == []                  # nothing changed: the list is left alone

    _jpg(case / "1234-26_1_03.jpg", "green")                            # a new photo of this case
    panel.refresh()
    assert panel.view.count() == 2 and "Tražim" not in panel.head.text()   # the list stays while it is listed
    assert _wait(qapp, lambda: panel.view.count() == 3 and _has_icon(panel, 2))
    assert reads == ["1234-26_1_03.jpg"]                                # only the new one is fetched
    assert _has_icon(panel, 0) and _has_icon(panel, 1)                  # the others kept their thumbnails at once
    assert panel.view.currentItem().data(Qt.UserRole).endswith("1234-26_1_02.jpg")   # the selection stays
    assert counts[-1] == 3

    reads.clear()
    p2 = case / "1234-26_1_02.jpg"
    _jpg(p2, "yellow", size=(300, 400))                                 # a photo changed (e.g. turned)
    later = time.time() + 10
    os.utime(p2, (later, later))
    (case / "1234-26_1_01.jpg").unlink()                                # and one taken away
    panel.refresh()
    assert _wait(qapp, lambda: panel.view.count() == 2 and reads == ["1234-26_1_02.jpg"]
                 and _has_icon(panel, 0))
    names = [Path(panel.view.item(i).data(Qt.UserRole)).name for i in range(2)]
    assert names == ["1234-26_1_02.jpg", "1234-26_1_03.jpg"] and counts[-1] == 2
    assert set(panel._icons) == {str(case / n) for n in names}         # the removed photo is forgotten

    for n in names:
        (case / n).unlink()                                             # every photo taken away
    panel.refresh()
    assert _wait(qapp, lambda: panel.view.count() == 0 and "Folder" in panel.head.text() and counts[-1] == 0)


def test_live_photo_change_refreshes_instead_of_reloading(monkeypatch):
    from sinoptik import live
    from sinoptik.ui import live as live_ui
    calls = []

    class Panel:
        def refresh(self):
            calls.append("refresh")

        def reload(self):
            calls.append("reload")

    class Win:
        _locked = False
        photo_panel = Panel()

        def isVisible(self):
            return True

    live_ui.on_changed(Win(), {live.PHOTOS})
    assert calls == ["refresh"]
