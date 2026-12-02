"""v0.66: several source folders for grossing photos and scanned slides („Folderi fotografija”, „Folderi
preparata”), each with the one computer that indexes it, and the black-and-white pass of Tesseract."""
import os
import sqlite3
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import localindex, sources
from sinoptik import photos as P
from sinoptik import slides as S


@pytest.fixture
def db(tmp_path):
    from sinoptik.db import CaseDB
    return CaseDB(tmp_path / "server" / "sinoptik.db")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _fresh_photo_indexes():
    P.FolderIndex._by_root.clear()
    yield
    P.FolderIndex._by_root.clear()


def _jpg(path: Path, color="red"):
    from PySide6.QtGui import QColor, QImage
    path.parent.mkdir(parents=True, exist_ok=True)
    img = QImage(64, 48, QImage.Format_RGB32)
    img.fill(QColor(color))
    assert img.save(str(path), "JPG")
    return path


# ---------------------------------------------------------------- the same place under two names
def test_overlap_inside_and_same_share_under_two_names():
    drives = {"Z:": r"\\SERVER\Makroskopija"}.get
    shares = {"Foto": r"D:\Foto"}.get
    kw = dict(host="GROSS-PC", drives=drives, shares=shares)
    assert sources.canonical(r"\\Server.bolnica.local\Makroskopija\2026\\", **kw) == \
        r"\\server\makroskopija\2026"
    assert sources.overlap(r"\\SERVER\Makroskopija", r"\\SERVER\Makroskopija", **kw) == "isti folder"
    assert sources.overlap(r"\\server\makroskopija\\", r"\\SERVER\Makroskopija", **kw) == \
        "isti folder pod drugim imenom"
    assert sources.overlap(r"Z:\\", r"\\SERVER\Makroskopija", **kw) == "isti folder pod drugim imenom"
    assert sources.overlap(r"Z:\2026", r"\\SERVER\Makroskopija", **kw) == "nalazi se unutar njega"
    assert sources.overlap(r"\\SERVER\Makroskopija", r"\\SERVER\Makroskopija\2026", **kw) == \
        "on se nalazi unutar ovog"
    assert sources.overlap(r"\\GROSS-PC\Foto", r"D:\Foto\2026", **kw) == "on se nalazi unutar ovog"   # own share
    assert sources.overlap(r"\\localhost\Foto\x", r"d:\foto", **kw) == "nalazi se unutar njega"
    assert sources.overlap(r"\\SERVER\Makroskopija2", r"\\SERVER\Makroskopija", **kw) is None
    assert sources.overlap(r"\\SERVER\Skener", r"\\SERVER\Makroskopija", **kw) is None
    assert sources.overlap("/data/foto/2026", "/data/foto") == "nalazi se unutar njega"
    assert sources.overlap("/data/foto", "/data/fotografije") is None


def test_keys_name_their_folder():
    assert sources.gkey(3, "2026/1234-26/a.jpg") == "3:2026/1234-26/a.jpg"
    assert sources.split("3:2026/1234-26/a.jpg") == (3, "2026/1234-26/a.jpg")
    assert sources.split("2026/1234-26/a.jpg") == (None, "2026/1234-26/a.jpg")
    assert sources.split("slide-2026-11-04T07-06-34-R1-S1") == (None, "slide-2026-11-04T07-06-34-R1-S1")
    assert sources.gkey(None, "x") == "x"


# ---------------------------------------------------------------- the Administrator's lists
def test_add_rename_move_remove_and_restore(db, tmp_path):
    conn = db.conn
    a, b, c = tmp_path / "foto1", tmp_path / "foto2", tmp_path / "skener"
    with pytest.raises(sources.FolderError, match="računar"):
        sources.add(conn, sources.PHOTOS, "Makroskopija", str(a), "")         # the indexing PC is required
    f1 = sources.add(conn, sources.PHOTOS, "Makroskopija", str(a), "GROSS", "admin")
    f2 = sources.add(conn, sources.PHOTOS, "Stara makroskopija", str(b), "STORAGE")
    s1 = sources.add(conn, sources.SLIDES, "Skener", str(c), "STORAGE")
    assert f1.main and not f2.main and not s1.main                            # the first photo folder is the main one
    with pytest.raises(sources.FolderError, match="već postoji"):
        sources.add(conn, sources.PHOTOS, "makroskopija", str(tmp_path / "x"), "GROSS")
    with pytest.raises(sources.FolderError, match="unutar"):
        sources.add(conn, sources.PHOTOS, "Godina", str(a / "2026"), "GROSS")
    with pytest.raises(sources.FolderError, match="preparata „Skener”"):     # photos and slides never share one
        sources.add(conn, sources.PHOTOS, "Skener 2", str(c), "GROSS")
    sources.rename(conn, f2.id, "Arhiva")
    with pytest.raises(sources.FolderError):
        sources.rename(conn, f2.id, "MAKROSKOPIJA")
    with pytest.raises(sources.FolderError):
        sources.set_indexer(conn, f2.id, " ")
    sources.set_indexer(conn, f2.id, "PATOLOG-1")
    sources.move(conn, f2.id, -1)
    assert [f.name for f in sources.folders(conn, sources.PHOTOS)] == ["Arhiva", "Makroskopija"]
    sources.set_main(conn, f2.id)
    assert [f.main for f in sources.folders(conn, sources.PHOTOS)] == [True, False]
    # removal is soft: the main folder passes on, and the same place added again comes back with its id
    sources.remove(conn, f2.id)
    left = sources.folders(conn, sources.PHOTOS)
    assert [f.name for f in left] == ["Makroskopija"] and left[0].main
    assert sources.get(conn, f2.id).removed_at
    back = sources.add(conn, sources.PHOTOS, "Arhiva opet", str(b) + os.sep, "GROSS")
    assert back.id == f2.id and back.removed_at is None and back.indexer == "GROSS" and not back.main
    assert [f.id for f in sources.folders(conn, sources.PHOTOS)] == [f1.id, f2.id]


def test_migration_moves_every_key_onto_the_first_folder(tmp_path):
    """Schema 20 once: the one folder setting of v0.65 becomes the first folder, its computer taken from the
    workplace role, and every key of the department database gets that folder's id."""
    from sinoptik import ocr3, photo_store, scanner_orders, workplace
    from sinoptik.db import CaseDB
    path = tmp_path / "s.db"
    db = CaseDB(path)
    conn = db.conn
    photo_store.create(conn)
    scanner_orders.ensure(conn)
    ocr3.ensure_queue(conn)
    S.SlideIndex(conn)                                    # the shared slide_index table
    with conn:
        conn.execute("DROP TABLE source_folders")
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('photo_root', ?)", (str(tmp_path / "f"),))
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('slide_root', ?)", (str(tmp_path / "s"),))
        conn.execute("INSERT INTO photo_assign (rel, case_number, action, at) VALUES ('2026/a.jpg', '1/26', "
                     "'confirmed', 'x')")
        conn.execute("INSERT INTO photo_pending (rel, status) VALUES ('2026/b.jpg', 'predlog')")
        conn.execute("INSERT INTO slide_index (folder, source, updated_at) VALUES ('slide-1', 'manual', 'x')")
        conn.execute("INSERT INTO scanner_orders (folder, created_at, reason) VALUES ('slide-2', 'x', 'UNREADABLE')")
        conn.execute("INSERT INTO ocr3_queue (kind, item, queued_at) VALUES ('slide', 'slide-3', 'x')")
        conn.execute("INSERT INTO ocr3_queue (kind, item, queued_at) VALUES ('photo_tile', '2026/c.jpg#1,2,3,4', 'x')")
        conn.execute("PRAGMA user_version = 19")
    workplace.set_role(conn, "STORAGE-PC", workplace.STORAGE)
    conn.close()
    db = CaseDB(path)
    conn = db.conn
    ph, sl = sources.folders(conn, sources.PHOTOS), sources.folders(conn, sources.SLIDES)
    assert [(f.name, f.path, f.main, f.migrated) for f in ph] == [("Fotografije", str(tmp_path / "f"), True, True)]
    assert [(f.name, f.indexer, f.migrated) for f in sl] == [("Skener", "STORAGE-PC", True)]
    p, s = ph[0].id, sl[0].id
    assert conn.execute("SELECT rel FROM photo_assign").fetchone()[0] == f"{p}:2026/a.jpg"
    assert conn.execute("SELECT rel FROM photo_pending").fetchone()[0] == f"{p}:2026/b.jpg"
    assert conn.execute("SELECT folder FROM slide_index").fetchone()[0] == f"{s}:slide-1"
    assert conn.execute("SELECT folder FROM scanner_orders").fetchone()[0] == f"{s}:slide-2"
    assert sorted(r[0] for r in conn.execute("SELECT item FROM ocr3_queue")) == \
        sorted([f"{s}:slide-3", f"{p}:2026/c.jpg#1,2,3,4"])
    assert sources.migrate(conn) == {}                                    # once
    assert conn.execute("SELECT folder FROM slide_index").fetchone()[0] == f"{s}:slide-1"


def test_this_computers_old_folder_applies_to_the_migrated_folder_only(db, tmp_path):
    class Settings(dict):
        def value(self, key, default=None):
            return self.get(key, default)
    db.set_setting(P.SETTING_KEY, r"\\SERVER\Makroskopija")
    with db.conn:
        sources.migrate(db.conn)
    other = sources.add(db.conn, sources.PHOTOS, "Druga", r"\\SERVER\Druga", "GROSS")
    sources.load(db.conn, Settings(photo_root=str(tmp_path / "lokalno")))
    got = {f.name: f.where for f in sources.current(sources.PHOTOS)}
    assert got == {"Fotografije": str(tmp_path / "lokalno"), other.name: r"\\SERVER\Druga"}


# ---------------------------------------------------------------- photos from every folder
def test_photos_of_a_case_from_every_folder_once(tmp_path, monkeypatch):
    a, b, c = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    shot = _jpg(a / "2026" / "1234-26" / "1234-26_1_01.jpg")
    _jpg(a / "2026" / "1234-26" / "1234-26_1_02.jpg", "green")
    copy = b / "kopija" / "1234-26_1_01.jpg"                              # the same file copied to a 2nd folder
    copy.parent.mkdir(parents=True)
    copy.write_bytes(shot.read_bytes())
    os.utime(copy, (shot.stat().st_atime, shot.stat().st_mtime))
    _jpg(b / "2026" / "1234-26" / "1234-26_3_01.jpg", "blue")
    folders = [sources.Folder(1, "photos", "Makroskopija", str(a), "GROSS", main=True, position=1),
               sources.Folder(2, "photos", "Arhiva", str(b), "STORAGE", position=2),
               sources.Folder(3, "photos", "Ugašen", str(c), "PATOLOG-1", position=3)]
    sources.use(folders)
    monkeypatch.setattr(sources, "reachable", lambda f, timeout=3.0, now=None: f.id != 3)
    first, photos, away = P.find_all("1234/26")
    assert away == ["Ugašen"]                                              # skipped, „nedostupan”
    assert first == a / "2026" / "1234-26"
    assert [(p.path.parent.name, p.path.name, p.where) for p in photos] == [
        ("1234-26", "1234-26_1_01.jpg", "Makroskopija"), ("1234-26", "1234-26_1_02.jpg", "Makroskopija"),
        ("1234-26", "1234-26_3_01.jpg", "Arhiva")]
    assert "folder Arhiva" in photos[2].caption
    # each folder has its own index file
    names = sorted(p.name for p in localindex.index_dir().glob("fotografije-*.db"))
    assert names == ["fotografije-1.db", "fotografije-2.db"]


def test_photo_panel_shows_every_folder_and_names_the_one_away(qapp, tmp_path, monkeypatch):
    from sinoptik.ui.photos import PhotoPanel
    _jpg(tmp_path / "a" / "2026" / "905-26" / "905-26_1_01.jpg")
    _jpg(tmp_path / "b" / "905-26_2_01.jpg")
    sources.use([sources.Folder(1, "photos", "Makroskopija", str(tmp_path / "a"), "GROSS", main=True),
                 sources.Folder(2, "photos", "Arhiva", str(tmp_path / "b"), "GROSS", position=2),
                 sources.Folder(3, "photos", "Server 2", str(tmp_path / "nema"), "PC-3", position=3)])
    monkeypatch.setattr(sources, "reachable", lambda f, timeout=3.0, now=None: f.id != 3)
    panel = PhotoPanel()
    panel.set_root(str(tmp_path / "a"))
    panel.set_case("905/26")
    end = __import__("time").time() + 10
    while panel.view.count() < 2 and __import__("time").time() < end:
        qapp.processEvents()
    assert panel.view.count() == 2
    assert "Server 2 je nedostupan" in panel.head.text()


# ---------------------------------------------------------------- slides from every folder
def test_slide_set_routes_each_slide_to_its_folder(tmp_path):
    shared = sqlite3.connect(":memory:")
    a, b = tmp_path / "sken1", tmp_path / "sken2"
    one = sources.Folder(1, "slides", "Skener 1", str(a), "STORAGE", position=1)
    two = sources.Folder(2, "slides", "Skener 2", str(b), "STORAGE", position=2)
    sources.use([one, two])
    sset = S.SlideSet(shared=shared)
    sset.set_folders([one, two])
    t1, t2 = "slide-2026-11-04T07-06-34-R1-S1", "slide-2026-11-04T08-00-00-R1-S1"
    sset.index_of(1).record_ocr(t1, "10741/26", "000001", "")
    sset.index_of(2).record_ocr(t1, "10741/26", "000001", "")                # the same slide copied: shown once
    sset.index_of(2).record_ocr(t2, "10741/26", "000002", "")
    got = sset.for_case("10741/26")
    assert [(sl.folder, sl.where) for sl in got] == [(f"1:{t1}", "Skener 1"), (f"2:{t2}", "Skener 2")]
    assert got[1].path == b / t2 and S.slide_path(None, got[1].folder) == b / t2
    sset.assign(f"2:{t2}", "10742/26", "000001", "dr")
    assert sset.index_of(2).for_case("10742/26")[0].folder == t2
    assert shared.execute("SELECT folder FROM slide_index WHERE case_number = '10742/26'").fetchone()[0] == f"2:{t2}"
    assert sset.counts()["indexed"] == 3
    with pytest.raises(ValueError):
        sset.assign(f"9:{t2}", "1/26", None, "dr")                           # a folder no longer in the list
    sset.set_folders([one])                                                  # taken out of the list
    assert [sl.folder for sl in sset.for_case("10741/26")] == [f"1:{t1}"]
    sset.close()


# ---------------------------------------------------------------- the black-and-white pass (Tesseract only)
def test_black_and_white_reading_only_settles_rapidocrs_number():
    lines = ["10926/26", "000001"]
    plain = {"10926/26": "10928/26", "000001": "000001"}                     # Tesseract misreads the original
    clean = {"10926/26": "10926/26", "000001": "000001"}

    def second(line):
        return plain[str(line)]
    second.bw = lambda line: clean[str(line)]
    vote, text, used = S._with_bw("10926/26", lines, [second(x) for x in lines], second)
    assert used and vote == ["10926/26", "000001"] and "10926/26" in text
    # the original already agrees: the cleaned crop is not even read
    vote, text, used = S._with_bw("10926/26", lines, ["10926/26", "000001"], second)
    assert not used and text == ""
    # the cleaned crop reads a third number: the original stays the vote
    clean["10926/26"] = "10929/26"
    vote, text, used = S._with_bw("10926/26", lines, [second(x) for x in lines], second)
    assert not used and vote == ["10928/26", "000001"] and "10929/26" in text
    # RapidOCR read no number: nothing to settle
    assert S._with_bw(None, lines, ["x"], second) == (["x"], "", False)
    # no black-and-white pass at all (Tesseract missing it): as before
    assert S._with_bw("10926/26", lines, ["10928/26"], lambda line: line) == (["10928/26"], "", False)


def test_clean_crop_keeps_digits_and_drops_the_edge():
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    from sinoptik import ocr
    img = np.full((40, 160), 200, np.uint8)
    img[:, :6] = 40                                                           # the label's dark edge
    cv2.putText(img, "1234/26", (12, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.9, 20, 2)
    out = ocr.clean_crop(img)                                                 # 64 px high, black on white
    assert out.shape == (64, 256, 3) and set(np.unique(out)) <= {0, 255}
    assert out[:, :10].min() == 255                                           # the edge is gone
    assert (out[:, 16:240, 0] == 0).sum() > 200                               # the digits stay
    assert ocr.clean_crop(np.full((40, 160), 200, np.uint8)) is None          # nothing like a character
    assert ocr.BW_CHARS == "0123456789/EXT"


# ---------------------------------------------------------------- the Administrator's window
def test_source_folders_dialog(qapp, db, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui.source_folders import SourceFoldersDialog
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    monkeypatch.setattr(sources, "reachable", lambda f, timeout=3.0, now=None: "nema" not in f.path)
    dlg = SourceFoldersDialog(db, sources.PHOTOS)
    assert dlg.table.rowCount() == 0
    (tmp_path / "foto").mkdir()
    assert dlg.add(("Makroskopija", str(tmp_path / "foto"), "GROSS"))
    assert dlg.add(("Server 2", str(tmp_path / "nema"), "PC-2"))
    assert not dlg.add(("Godina", str(tmp_path / "foto" / "2026"), "GROSS")) and "unutar" in warned[-1]
    dlg._pool.waitForDone(5000)
    qapp.processEvents()
    rows = [[dlg.table.item(r, c).text() for c in range(5)] for r in range(dlg.table.rowCount())]
    assert rows[0][:4] == ["Makroskopija", str(tmp_path / "foto"), "GROSS", "da"]
    assert rows[1][4] == "nedostupan" and rows[1][3] == ""
    assert rows[0][4] in ("dostupan", "indeksiranje kasni (PC GROSS)")
    dlg.table.selectRow(1)
    dlg.make_main()
    assert sources.main_folder(db.conn).name == "Server 2"
    dlg.table.selectRow(1)
    dlg.remove(ask=False)
    assert [f.name for f in sources.folders(db.conn, sources.PHOTOS)] == ["Makroskopija"] and dlg.changed
    slides = SourceFoldersDialog(db, sources.SLIDES)
    assert slides.table.isColumnHidden(3) and slides.b_main.isHidden()
    dlg.done(0)
    slides.done(0)
