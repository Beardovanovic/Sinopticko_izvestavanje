"""Text on grossing photos (v0.62.0): tag digits and labels, turned upright first, two of three readers."""
import os
import sqlite3
import time
from datetime import datetime

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import ocr3, photo_ocr as O
from sinoptik.photo_ocr import PhotoText, Tile


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_two_of_three_and_nothing_from_an_unoriented_tile():
    case = ("321/26", None)
    assert Tile((0, 0, 9, 9), None, case, case).verdict() is None            # not oriented: never a number
    assert Tile((0, 0, 9, 9), 0, case, case).verdict() == "321/26"            # RapidOCR and Tesseract agree
    assert Tile((0, 0, 9, 9), 0, case, None).verdict() is None                # RapidOCR alone never
    assert Tile((0, 0, 9, 9), 0, case, ("322/26", None)).verdict() is None    # they disagree, no GLM-OCR yet
    assert Tile((0, 0, 9, 9), 0, case, ("322/26", None), case).verdict() == "321/26"   # GLM-OCR sides with one
    assert Tile((0, 0, 9, 9), 0, None, None, case).verdict() is None          # GLM-OCR alone never
    assert Tile((0, 0, 9, 9), 0, case, case, ("999/26", None)).verdict() is None       # za proveru: a person


def test_tiles_of_a_photo_agree_or_give_nothing():
    a = Tile((0, 0, 9, 9), 90, ("321/26", None), ("321/26", None), q="t")
    b = Tile((50, 50, 9, 9), 0, ("321/26", "000001"), ("321/26", "000001"))
    assert PhotoText([a, b]).agreed() == "321/26"
    c = Tile((90, 90, 9, 9), 0, ("400/26", None), ("400/26", None))
    assert PhotoText([a, c]).agreed() == ""                                  # two cases in one photo: a person
    back = PhotoText.loads(PhotoText([a, c]).dumps())
    assert [(t.box, t.angle, t.a, t.b, t.c, t.q) for t in back.tiles] == \
        [((0, 0, 9, 9), 90, ("321/26", None), ("321/26", None), None, "t"),
         ((90, 90, 9, 9), 0, ("400/26", None), ("400/26", None), None, "")]
    assert PhotoText.loads("nije json").tiles == [] and PhotoText.loads(None).tiles == []
    assert O.split(O.item("2026/novembar#1/IMG 1.jpg", (1, 2, 3, 4))) == ("2026/novembar#1/IMG 1.jpg", (1, 2, 3, 4))
    assert O.keys_of("321/26") == "321/2026" and O.keys_of("") == ""


def test_upright_checks_the_half_turn():
    """RapidOCR turns an upside-down line by itself; without that help only the upright tile reads."""
    reads = {0: [], 180: [("321/26", 0.97)]}
    from sinoptik import orient
    orient_turn = orient.turn_jpeg
    try:
        orient.turn_jpeg = lambda jpeg, a: str(a % 360).encode()
        plain = lambda jpeg: reads.get(int(jpeg.decode()), [])          # noqa: E731
        assert O.upright(b"x", 0, "321/26", plain) == 180
        reads.update({0: [("321/26", 0.99)]})
        assert O.upright(b"x", 0, "321/26", plain) == 0
        reads.update({0: [], 180: []})
        assert O.upright(b"x", 90, "321/26", plain) == 90                 # reads at neither: as it was
        assert O.upright(b"x", 90, None, plain) == 90
    finally:
        orient.turn_jpeg = orient_turn


def _tag_photo(path, angle, text="12345/26"):
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter
    img = QImage(3000, 2250, QImage.Format_RGB32)
    img.fill(QColor(150, 90, 80))                         # tissue-coloured background
    p = QPainter(img)
    p.translate(1500, 1100)
    p.rotate(angle)
    p.fillRect(QRectF(-450, -150, 900, 300), QColor("white"))
    f = QFont()
    f.setPixelSize(150)
    f.setBold(True)
    p.setFont(f)
    p.setPen(QColor("black"))
    p.drawText(QRectF(-450, -150, 900, 300), Qt.AlignCenter, text)
    p.end()
    assert img.save(str(path), "JPG", 92)
    return str(path)


def _rapid_reads_plain_text(tmp_path) -> bool:
    """Whether RapidOCR on this computer reads an upright tag cut out of a photo at all."""
    from sinoptik import ocr
    img = O._decode(_tag_photo(tmp_path / "uspravno.jpg", 0))
    lines = ocr.read_lines(O.crop_jpeg(img, (900, 800, 1200, 600)))
    return any("12345" in ln.replace(" ", "") for ln in lines)


@pytest.mark.parametrize("angle", [90, 180])
def test_tag_digits_read_upright_in_any_position(qapp, tmp_path, angle):
    from sinoptik import ocr, orient, photos
    path = _tag_photo(tmp_path / "foto.jpg", angle)
    found = O.read_photo(path)
    if not (photos.ocr_ready() and ocr.second_engine()):
        assert found.tiles == []                          # no readers on this computer: nothing, never a guess
        return
    assert found.agreed() in ("", "12345/26")             # never another number
    if not _rapid_reads_plain_text(tmp_path):
        # RapidOCR reads nothing even on an upright tag here (the Windows runner's known label-reading fault,
        # fixed separately): the photo then gets no number, which is the safe outcome
        assert found.agreed() == ""
        return
    assert found.agreed() == "12345/26"
    tile = next(t for t in found.tiles if t.verdict())
    img = O._decode(path)
    upright = orient.turn_jpeg(O.crop_jpeg(img, tile.box), tile.angle)
    assert "12345/26" in [c for c, _s in O._plain_cases(upright)]        # GLM-OCR gets it upright


def test_photo_without_text_gives_nothing(qapp, tmp_path):
    from PySide6.QtGui import QColor, QImage
    img = QImage(1600, 1200, QImage.Format_RGB32)
    img.fill(QColor(150, 90, 80))
    path = tmp_path / "prazno.jpg"
    img.save(str(path), "JPG", 92)
    assert O.read_photo(str(path)).tiles == []
    assert O.read_photo(str(tmp_path / "nema.jpg")).tiles == []


# ---------------------------------------------------------------- in the photo index, with GLM-OCR's queue
def _db(tmp_path):
    from pathlib import Path
    from sinoptik.db import CaseDB
    from sinoptik.engine import load_all
    return CaseDB(tmp_path / "s.db", load_all(Path(__file__).resolve().parents[1] / "protocols"))


def _photo(path, when):
    from test_photo_assign import _exif_photo
    _exif_photo(path, when)


@pytest.mark.parametrize("b_case", ["321/26", "322/26"])
def test_index_files_by_text_and_takes_glm_reading(qapp, tmp_path, monkeypatch, b_case):
    from sinoptik import photo_assign as PA, photos as P
    db = _db(tmp_path)
    root = tmp_path / "Makroskopija"
    _photo(root / "kamera" / "IMG_0001.jpg", datetime.fromtimestamp(time.time() - 3600))
    seen = []

    def fake_read(path):
        seen.append(os.path.basename(path))
        return PhotoText([Tile((10, 20, 300, 300), 90, ("321/26", None), (b_case, None), None, "321/26")])
    monkeypatch.setattr(O, "read_photo", fake_read)
    monkeypatch.setattr(P, "ocr_ready", lambda: True)
    monkeypatch.setattr(PA, "decoder_available", lambda: False)
    P.use_shared_db(db)
    try:
        P.FolderIndex._by_root.clear()
        idx = P.FolderIndex.for_root(root)
        idx.build()
        agreed = b_case == "321/26"
        assert seen == ["IMG_0001.jpg"] and idx.assign_info["texts_read"] == 1
        names = [p.path.name for p in P.find_photos(root, "321/26")[1]]
        assert names == (["IMG_0001.jpg"] if agreed else [])
        it = O.item("kamera/IMG_0001.jpg", (10, 20, 300, 300))
        q = db.conn.execute("SELECT angle, priority FROM ocr3_queue WHERE kind = ? AND item = ?",
                            (O.KIND, it)).fetchone()
        assert tuple(q) == (90, 2 if agreed else 1)       # GLM-OCR reads the same upright tile
        # the computer with the model reads it: the same number files it either way, another one does not
        got = ocr3.claim(db.conn, "JAK", kinds=[O.KIND])
        assert [(g[1], g.angle) for g in got] == [(it, 90)]
        ocr3.finish(db.conn, it, "JAK", "cpu", "321/26", None, "321/26", kind=O.KIND)
        idx.build()
        assert seen == ["IMG_0001.jpg"]                   # read once
        assert [p.path.name for p in P.find_photos(root, "321/26")[1]] == ["IMG_0001.jpg"]
        assert ocr3.counts(db.conn, O.KIND) == {"waiting": 0, "reading": 0}
        assert not ocr3.readings_since(db.conn, "", O.KIND)          # taken in and off the queue
    finally:
        P.use_shared_db(None)
        P.FolderIndex._by_root.clear()


def test_glm_reading_another_number_leaves_it_to_a_person(qapp, tmp_path, monkeypatch):
    from sinoptik import photo_assign as PA, photos as P
    db = _db(tmp_path)
    root = tmp_path / "Makroskopija"
    _photo(root / "IMG_7.jpg", datetime.fromtimestamp(time.time() - 3600))
    monkeypatch.setattr(O, "read_photo", lambda path: PhotoText(
        [Tile((0, 0, 200, 200), 0, ("321/26", None), ("321/26", None))]))
    monkeypatch.setattr(P, "ocr_ready", lambda: True)
    monkeypatch.setattr(PA, "decoder_available", lambda: False)
    P.use_shared_db(db)
    try:
        P.FolderIndex._by_root.clear()
        idx = P.FolderIndex.for_root(root)
        idx.build()
        assert [p.path.name for p in P.find_photos(root, "321/26")[1]] == ["IMG_7.jpg"]
        it = O.item("IMG_7.jpg", (0, 0, 200, 200))
        ocr3.claim(db.conn, "JAK", kinds=[O.KIND])
        ocr3.finish(db.conn, it, "JAK", "cpu", "999/26", None, "999/26", kind=O.KIND)
        idx.build()
        assert P.find_photos(root, "321/26")[1] == []     # za proveru: not filed on the text any more
    finally:
        P.use_shared_db(None)
        P.FolderIndex._by_root.clear()


def test_photos_with_a_name_or_a_code_are_not_read(qapp, tmp_path, monkeypatch):
    from sinoptik import photo_assign as PA, photos as P
    root = tmp_path / "Makroskopija"
    when = datetime.fromtimestamp(time.time() - 3600)
    _photo(root / "500-26" / "a.jpg", when)
    _photo(root / "IMG_2.jpg", when)
    seen = []
    monkeypatch.setattr(O, "read_photo", lambda path: seen.append(os.path.basename(path)) or PhotoText())
    monkeypatch.setattr(P, "ocr_ready", lambda: True)
    monkeypatch.setattr(PA, "decoder_available", lambda: False)
    P.FolderIndex._by_root.clear()
    try:
        idx = P.FolderIndex.for_root(root)
        idx.build()
        assert seen == ["IMG_2.jpg"]
        idx.build()
        assert seen == ["IMG_2.jpg"]                      # nothing found is remembered too
    finally:
        P.FolderIndex._by_root.clear()


def test_worker_does_not_take_tiles_whose_folder_is_away(tmp_path):
    shared = sqlite3.connect(":memory:")
    shared.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    slides = tmp_path / "skenovi"
    slides.mkdir()
    ocr3.enqueue(shared, [("IMG_1.jpg#0,0,10,10", 0)], kind=O.KIND)
    w = ocr3.Worker(lambda: shared, lambda kind: str(slides) if kind == ocr3.SLIDE else None, host="JAK",
                    server=ocr3.LocalServer(tmp_path), read_lines=lambda jpeg, upside_down=False: [])
    assert w.step(shared) == 0
    assert ocr3.counts(shared, O.KIND) == {"waiting": 1, "reading": 0}   # left for a computer that sees it
