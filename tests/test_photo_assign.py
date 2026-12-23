"""Grossing photos given to cases by active case, printed code, bursts and sequence (v0.63.0)."""
import os
import struct
import time
from datetime import datetime

import pytest

from numcases import add_cases

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import photo_assign as A
from sinoptik.photos import CaseKey



@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


T0 = time.mktime(datetime(2026, 11, 30, 9, 0, 0).timetuple())


def K(n, y=2026):
    return (CaseKey(n, y),)


def _exif_jpeg(when: str, tag=0x9003, endian="<") -> bytes:
    """A minimal JPEG header with an EXIF block holding one date (no picture data: only the header is read)."""
    e = endian
    date = when.encode() + b"\x00"                       # 20 bytes
    # TIFF: header (8) | IFD0 with one entry (ExifIFD pointer) at 8 | Exif IFD at 26 | date at 44
    ifd0 = struct.pack(e + "H", 1) + struct.pack(e + "HHII", 0x8769, 4, 1, 26) + struct.pack(e + "I", 0)
    sub = struct.pack(e + "H", 1) + struct.pack(e + "HHII", tag, 2, len(date), 44) + struct.pack(e + "I", 0)
    tiff = (b"II*\x00" if e == "<" else b"MM\x00*") + struct.pack(e + "I", 8) + ifd0 + sub + date
    app1 = b"Exif\x00\x00" + tiff
    return b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00" + b"\x00" * 9 + \
        b"\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1 + b"\xff\xda"


@pytest.mark.parametrize("endian", ["<", ">"])
def test_exif_date_taken(endian):
    assert A.exif_datetime(_exif_jpeg("2026:11:30 09:14:05", endian=endian)) == datetime(2026, 11, 30, 9, 14, 5)


def test_exif_falls_back_to_digitized_and_none_without_exif():
    assert A.exif_datetime(_exif_jpeg("2026:01:02 03:04:05", tag=0x9004)) == datetime(2026, 1, 2, 3, 4, 5)
    assert A.exif_datetime(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 9 + b"\xff\xda") is None
    assert A.exif_datetime(b"not a picture") is None
    assert A.exif_datetime(_exif_jpeg("garbage date here!!")) is None


def test_capture_time_exif_else_file(tmp_path):
    p = tmp_path / "a.jpg"
    p.write_bytes(_exif_jpeg("2026:11:30 09:00:00"))
    assert A.capture_time(str(p)) == (T0, "exif")
    q = tmp_path / "b.jpg"
    q.write_bytes(b"\xff\xd8\xff\xda")
    assert A.capture_time(str(q), created=123.0) == (123.0, "datoteka")
    assert A.capture_time(str(q))[1] == "datoteka"


@pytest.mark.parametrize("text,keys", [
    ("1234/26", K(1234)), ("1234/26-000002", K(1234)), ("1234/26-EXT1-2", K(1234)), ("01234 / 26", ()),
    ("20000/26", ()), ("0/26", ()), ("hello", ()), ("", ()),
])
def test_code_payload_must_be_a_case_number(text, keys):
    assert A.code_case(text) == keys


# ---------------------------------------------------------------- reading the printed code in a photo
def _photo_with(tmp_path, painter, size=(3000, 2250)):
    from PySide6.QtGui import QColor, QImage, QPainter
    img = QImage(*size, QImage.Format_RGB32)
    img.fill(QColor(150, 90, 80))                       # tissue-coloured background
    p = QPainter(img)
    painter(p)
    p.end()
    path = tmp_path / "foto.jpg"
    assert img.save(str(path), "JPG", 92)
    return str(path)


@pytest.mark.parametrize("kind", ["bar", "qr"])
def test_case_code_on_the_grossing_sheet_is_read(qapp, tmp_path, kind):
    pytest.importorskip("zxingcpp")
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor
    from sinoptik.ui import casecode as U

    def paint(p):
        p.fillRect(QRectF(400, 300, 900, 700), QColor("white"))      # the sheet
        U.paint_code(p, 450, 350, 12.0, "1234/26", kind)              # ~12 px per mm
    assert A.read_codes(_photo_with(tmp_path, paint)) == [K(1234)]


def test_cassette_datamatrix_is_read(qapp, tmp_path):
    pytest.importorskip("zxingcpp")
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor
    from sinoptik import datamatrix

    m = datamatrix.encode("555/26-000002")

    def paint(p):
        p.fillRect(QRectF(1000, 800, 40 * (len(m) + 4), 40 * (len(m) + 4)), QColor("white"))
        for y, row in enumerate(m):
            for x, v in enumerate(row):
                if v:
                    p.fillRect(QRectF(1000 + 40 * (x + 2), 800 + 40 * (y + 2), 40, 40), QColor("black"))
    assert A.read_codes(_photo_with(tmp_path, paint)) == [K(555)]


def test_no_code_no_case(qapp, tmp_path):
    pytest.importorskip("zxingcpp")
    assert A.read_codes(_photo_with(tmp_path, lambda p: None)) == []
    assert A.read_codes(str(tmp_path / "missing.jpg")) == []


# ---------------------------------------------------------------- the clock offset
def _iv(n, start_min, end_min, host="GROSS-1"):
    return A.Interval(K(n), host, T0 + 60 * start_min, None if end_min is None else T0 + 60 * end_min)


def test_offset_found_from_anchors():
    ivs = [_iv(100 + i, 10 * i, 10 * i + 8) for i in range(8)]
    # the camera is 7 minutes behind the PC: a photo of case 100+i taken at PC time 10i+3 reads 10i-4
    anchors = [(T0 + 60 * (10 * i + 3) - 420, K(100 + i)) for i in range(8)]
    off, stable, used = A.estimate_offset(anchors, ivs, now=T0 + 3600)
    assert stable and used == 8
    assert off == 480                                 # the middle of 4 to 12 minutes, all 8 in their case


def test_offset_not_stable_with_few_anchors_or_disagreement():
    ivs = [_iv(100 + i, 10 * i, 10 * i + 8) for i in range(8)]
    few = [(T0 + 60 * (10 * i + 3), K(100 + i)) for i in range(3)]
    assert A.estimate_offset(few, ivs, now=T0 + 3600)[1] is False
    mixed = [(T0 + 60 * (10 * i + 3) + (0 if i % 2 else 2400), K(100 + i)) for i in range(8)]
    assert A.estimate_offset(mixed, ivs, now=T0 + 3600)[1] is False
    assert A.estimate_offset([], ivs, now=T0) == (0.0, False, 0)


def test_old_anchors_do_not_count():
    ivs = [_iv(100 + i, 10 * i, 10 * i + 8) for i in range(8)]
    anchors = [(T0 + 60 * (10 * i + 3), K(100 + i)) for i in range(8)]
    assert A.estimate_offset(anchors, ivs, now=T0 + 15 * 86400)[2] == 0


# ---------------------------------------------------------------- assigning
def _it(rel, minute, **kw):
    return A.Item(rel, T0 + 60 * minute, **kw)


def _anchored(n_cases=6):
    """Cases 100..105 open 10 min each, every one with a named photo: a stable offset of 0."""
    ivs = [_iv(100 + i, 10 * i, 10 * i + 8) for i in range(n_cases)]
    items = [_it(f"n{i}.jpg", 10 * i + 1, name=K(100 + i)) for i in range(n_cases)]
    return ivs, items


def test_name_files_and_active_case_files_with_a_stable_clock():
    ivs, items = _anchored()
    items.append(_it("x.jpg", 25, ))                   # case 102 is open at minute 25
    res, info = A.assign(items, ivs, now=T0 + 7200)
    assert info["stable"]
    assert res["n0.jpg"].status == A.FILED and res["n0.jpg"].source == A.SRC_NAME
    assert res["x.jpg"].status == A.FILED and res["x.jpg"].source == A.SRC_ACTIVE and res["x.jpg"].keys == K(102)


def test_active_case_only_suggests_without_a_known_clock():
    ivs = [_iv(200, 0, 10)]
    res, info = A.assign([_it("x.jpg", 5)], ivs, now=T0 + 7200)
    r = res["x.jpg"]
    assert not info["stable"]
    assert r.status == A.SUGGESTED and r.suggest == K(200) and r.keys == ()
    assert "aktivan slučaj" in r.reason and "sat kamere" in r.reason


def test_two_grossing_pcs_at_once_only_suggest():
    ivs, items = _anchored()
    ivs.append(_iv(900, 20, 30, host="GROSS-2"))
    items.append(_it("x.jpg", 25))
    r = A.assign(items, ivs, now=T0 + 7200)[0]["x.jpg"]
    assert r.status == A.SUGGESTED and "više računara" in r.reason


def test_conflict_name_and_code_stays_filed_by_name():
    r = A.assign([_it("x.jpg", 0, name=K(10), codes=[K(11)])], [], now=T0)[0]["x.jpg"]
    assert r.status == A.CONFLICT and r.keys == K(10) and r.conflict == [(A.SRC_CODE, K(11))]
    assert "10/26" in r.reason and "11/26" in r.reason


def test_code_files_its_burst_but_not_the_next_one():
    items = [_it("a.jpg", 0, codes=[K(300)]), _it("b.jpg", 1), _it("c.jpg", 2), _it("d.jpg", 30)]
    res = A.assign(items, [], now=T0)[0]
    assert res["a.jpg"].source == A.SRC_CODE
    assert res["b.jpg"].status == A.FILED and res["b.jpg"].source == A.SRC_CODE_BURST and res["b.jpg"].keys == K(300)
    assert res["d.jpg"].status == A.NONE
    assert res["a.jpg"].burst == res["c.jpg"].burst != res["d.jpg"].burst


def test_name_in_a_burst_only_offers_its_neighbours():
    res = A.assign([_it("a.jpg", 0, name=K(300)), _it("b.jpg", 1)], [], now=T0)[0]
    assert res["b.jpg"].status == A.SUGGESTED and res["b.jpg"].suggest == K(300)
    assert res["b.jpg"].keys == ()


def test_sequence_offers_the_number_in_between():
    items = [_it("a.jpg", 0, name=K(100)), _it("b.jpg", 10), _it("b2.jpg", 11), _it("c.jpg", 20, name=K(102))]
    res = A.assign(items, [], now=T0)[0]
    for rel in ("b.jpg", "b2.jpg"):
        r = res[rel]
        assert r.status == A.SUGGESTED and r.source == A.SRC_TIME and r.suggest == K(101)
        assert r.reason == "po vremenu, između 100/26 i 102/26"


def test_sequence_several_numbers_in_order_and_uncertain_when_counts_differ():
    items = [_it("a.jpg", 0, name=K(100)), _it("b.jpg", 10), _it("c.jpg", 20), _it("d.jpg", 30, name=K(103))]
    res = A.assign(items, [], now=T0)[0]
    assert res["b.jpg"].suggest == K(101) and res["c.jpg"].suggest == K(102)
    assert "nesigurno" not in res["b.jpg"].reason
    items = [_it("a.jpg", 0, name=K(100)), _it("b.jpg", 10), _it("d.jpg", 30, name=K(103))]
    res = A.assign(items, [], now=T0)[0]
    assert res["b.jpg"].suggest == K(101) and "nesigurno" in res["b.jpg"].reason


def test_no_sequence_when_numbers_go_down_or_over_another_day_or_already_have_photos():
    items = [_it("a.jpg", 0, name=K(102)), _it("b.jpg", 10), _it("c.jpg", 20, name=K(100))]
    assert A.assign(items, [], now=T0)[0]["b.jpg"].status == A.NONE
    items = [_it("a.jpg", 0, name=K(100)), _it("b.jpg", 10), _it("c.jpg", 24 * 60, name=K(102))]
    assert A.assign(items, [], now=T0)[0]["b.jpg"].status == A.NONE
    items = [_it("a.jpg", 0, name=K(100)), _it("b.jpg", 10), _it("c.jpg", 20, name=K(102)),
             _it("z.jpg", 600, name=K(101))]       # 101 already has its photos later that day
    assert A.assign(items, [], now=T0)[0]["b.jpg"].status == A.NONE


def test_ex_tempore_opened_then_is_offered_instead_of_the_sequence():
    items = [_it("a.jpg", 0, name=K(100)), _it("et.jpg", 10), _it("b.jpg", 20), _it("c.jpg", 30, name=K(103))]
    et = [(K(101), T0 + 60 * 8)]                     # ex tempore 101/26 opened at 09:08
    res = A.assign(items, [], et_cases=et, now=T0)[0]
    assert res["et.jpg"].source == A.SRC_ET and res["et.jpg"].suggest == K(101)
    assert "ex tempore slučaj 101/26 otvoren u 09:08" == res["et.jpg"].reason
    assert res["b.jpg"].source == A.SRC_TIME and res["b.jpg"].suggest == K(102)


def test_a_person_wins_and_a_rejection_is_kept():
    items = [_it("a.jpg", 0, name=K(10), person=("changed", K(12))), _it("b.jpg", 1, person=("rejected", ())),
             _it("c.jpg", 30, person=("confirmed", K(40)))]
    res = A.assign(items, [_iv(99, 0, 5)], now=T0)[0]
    assert res["a.jpg"].status == A.FILED and res["a.jpg"].keys == K(12) and res["a.jpg"].source == A.SRC_PERSON
    assert res["b.jpg"].status == A.REJECTED and res["b.jpg"].suggest == ()
    assert res["c.jpg"].keys == K(40)


def test_confirmed_photos_are_anchors_for_the_clock():
    ivs = [_iv(100 + i, 10 * i, 10 * i + 8) for i in range(6)]
    items = [_it(f"p{i}.jpg", 10 * i + 2, person=("confirmed", K(100 + i))) for i in range(6)]
    items.append(_it("x.jpg", 43))
    res, info = A.assign(items, ivs, now=T0 + 7200)
    assert info["stable"] and res["x.jpg"].status == A.FILED and res["x.jpg"].keys == K(104)


def test_show_and_keys_text():
    assert A.show(K(5)) == "5/26"
    assert A.show((CaseKey(110, 2026), CaseKey(111, 2026), CaseKey(112, 2026))) == "110-112/26"
    assert A.keys_parse(A.keys_text(K(7) + K(8))) == K(7) + K(8)
    assert A.case_keys("110-112/26") == (CaseKey(110, 2026), CaseKey(111, 2026), CaseKey(112, 2026))


def _dmtx_photo(tmp_path):
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor
    from sinoptik import datamatrix

    m = datamatrix.encode("777/26-000001")

    def paint(p):
        p.fillRect(QRectF(600, 500, 30 * (len(m) + 4), 30 * (len(m) + 4)), QColor("white"))
        for y, row in enumerate(m):
            for x, v in enumerate(row):
                if v:
                    p.fillRect(QRectF(600 + 30 * (x + 2), 500 + 30 * (y + 2), 30, 30), QColor("black"))
    return _photo_with(tmp_path, paint)


def _libdmtx_loads():
    from sinoptik import casecode as C
    return C.load_dmtx() is not None     # None: the package is there but its native library is not (Linux CI)


def test_pylibdmtx_imports_without_distutils(monkeypatch):
    """v0.66.1: pylibdmtx 0.1.10 imports distutils.version.LooseVersion; distutils left Python in 3.12 and the
    zip's Python has no setuptools, so libdmtx was silently off (v0.63.0-v0.66.0). The small stand-in compares
    versions the way pylibdmtx needs, and the real distutils is left alone when it is there."""
    import sys
    from sinoptik import casecode as C
    monkeypatch.setitem(sys.modules, "distutils", None)          # as in the zip: no distutils at all
    monkeypatch.setitem(sys.modules, "distutils.version", None)
    C.ensure_distutils_version()
    from distutils.version import LooseVersion
    assert LooseVersion("0.7.4") < LooseVersion("0.7.5") and not LooseVersion("0.7.5") < LooseVersion("0.7.5")
    assert LooseVersion("0.7.10") >= LooseVersion("0.7.5") and LooseVersion("0.7.5") == "0.7.5"
    assert LooseVersion("1.0") > "0.7.5" and LooseVersion("0.7") < "0.7.5"
    real = sys.modules["distutils.version"]
    C.ensure_distutils_version()                                 # already importable: nothing is replaced
    assert sys.modules["distutils.version"] is real


def test_libdmtx_is_tried_only_when_zxing_finds_nothing(qapp, tmp_path, monkeypatch):
    """v0.63 (Bojan, coordinator): libdmtx is the second DataMatrix reader, tried only when zxing-cpp finds no code."""
    from sinoptik import casecode as C
    path = _dmtx_photo(tmp_path)
    called = []
    monkeypatch.setattr(C, "decode_dmtx", lambda gray: called.append(1) or ["777/26-000001"])
    assert A.read_codes(path) == [K(777)] and called == []          # zxing-cpp read it: libdmtx not asked
    monkeypatch.setattr(C, "decode_zxing", lambda gray: [])
    assert A.read_codes(path) == [K(777)] and called == [1]         # zxing-cpp found nothing: libdmtx once


def test_libdmtx_reads_the_datamatrix_or_stays_out_of_the_way(qapp, tmp_path, monkeypatch):
    """With libdmtx's library (the Windows zip: the DLL is inside the pylibdmtx wheel) it reads the code for real.
    Without it, reading never fails: no code is found and nothing is raised."""
    from sinoptik import casecode as C
    path = _dmtx_photo(tmp_path)
    monkeypatch.setattr(C, "decode_zxing", lambda gray: [])
    if _libdmtx_loads():
        assert A.read_codes(path) == [K(777)]
    else:
        assert A.read_codes(path) == []


# ---------------------------------------------------------------- the department database (schema 18)
def _db(tmp_path):
    from sinoptik.db import CaseDB
    from pathlib import Path
    from sinoptik.engine import load_all
    return CaseDB(tmp_path / "s.db", load_all(Path(__file__).resolve().parents[1] / "protocols"))


def test_schema_18_tables_and_activity(tmp_path):
    from sinoptik import photo_store as S
    from sinoptik.db import SCHEMA_VERSION
    db = _db(tmp_path)
    assert SCHEMA_VERSION >= 18 and db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION  # 19: v0.64
    a = S.start(db.conn, "GROSS-1", "100/26", "teh", now=T0)
    assert S.start(db.conn, "GROSS-1", "not a case", "teh", now=T0) is None
    S.seen(db.conn, a, T0 + 300)
    b = S.start(db.conn, "GROSS-1", "101/26", "teh", now=T0 + 600)      # the first one ends here
    ivs = S.intervals(db.conn, since=T0 - 3600, now=T0 + 700)
    assert [(iv.keys, iv.start, iv.end) for iv in ivs] == [(K(100), T0, T0 + 600), (K(101), T0 + 600, None)]
    # nobody touched the PC for more than 20 minutes: the open case ends 20 min after the last input
    ivs = S.intervals(db.conn, since=T0 - 3600, now=T0 + 600 + 3600)
    assert ivs[1].end == T0 + 600 + A.IDLE_SECONDS
    S.end(db.conn, b, T0 + 900)
    assert S.intervals(db.conn, since=T0 - 3600, now=T0 + 7200)[1].end == T0 + 900
    assert S.intervals(db.conn, since=T0 + 7200, now=T0 + 7200) == []


def test_decisions_are_kept_and_bump_live_photos(tmp_path):
    from sinoptik import live, photo_store as S
    db = _db(tmp_path)
    add_cases(db.conn, "100/26")
    before = live.counters(db.conn)["photos"]
    S.decide(db.conn, ["2026/a.jpg", "2026/b.jpg"], S.CONFIRMED, "100/26", "dr")
    S.decide(db.conn, ["2026/c.jpg"], S.REJECTED, None, "dr")
    assert live.counters(db.conn)["photos"] > before
    assert S.decisions(db.conn) == {"2026/a.jpg": ("confirmed", K(100)), "2026/b.jpg": ("confirmed", K(100)),
                                    "2026/c.jpg": ("rejected", ())}
    with pytest.raises(ValueError):
        S.decide(db.conn, ["x"], S.CHANGED, "nope", "dr")
    with pytest.raises(ValueError, match="ne postoji"):                 # SB2 (v0.154.0): no such case
        S.decide(db.conn, ["x"], S.CHANGED, "999/26", "dr")
    assert "x" not in S.decisions(db.conn)
    S.undo(db.conn, ["2026/c.jpg"])
    assert "2026/c.jpg" not in S.decisions(db.conn)


# ---------------------------------------------------------------- the photo index (photos.FolderIndex)
def _exif_photo(path, when: datetime, qapp=None, painter=None):
    """A real JPEG (Qt) with an EXIF date taken put in after its first marker."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QColor, QImage, QPainter
    img = QImage(800, 600, QImage.Format_RGB32)
    img.fill(QColor(150, 90, 80))
    if painter is not None:
        p = QPainter(img)
        painter(p)
        p.end()
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "JPG", 92)
    data = bytes(ba)
    exif = _exif_jpeg(when.strftime("%Y:%m:%d %H:%M:%S"))
    app1 = exif[exif.index(b"\xff\xe1"):exif.index(b"\xff\xda")]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data[:2] + app1 + data[2:])
    return path


def test_index_files_by_active_case_and_offers_the_rest(qapp, tmp_path, monkeypatch):
    from sinoptik import photo_store as S, photos as P
    db = _db(tmp_path)
    add_cases(db.conn, *[f"{100 + i}/26" for i in range(6)])
    root = tmp_path / "Makroskopija"
    now = time.time()
    day = datetime.fromtimestamp(now - 3600).replace(hour=9, minute=0, second=0, microsecond=0)
    t0 = day.timestamp()
    # six cases opened one after another on the Grossing PC, each with one photo named by the technician
    for i in range(6):
        a = S.start(db.conn, "GROSS-1", f"{100 + i}/26", "teh", now=t0 + 600 * i)
        S.seen(db.conn, a, t0 + 600 * i + 400)
        _exif_photo(root / f"{100 + i}-26" / f"{100 + i}-26_1_01.jpg", datetime.fromtimestamp(t0 + 600 * i + 60))
    S.end(db.conn, a, t0 + 3600)
    # the camera's own names, no case number: taken while 103/26 was open, and one later with nothing open
    _exif_photo(root / "kamera" / "IMG_0001.jpg", datetime.fromtimestamp(t0 + 1800 + 200))
    _exif_photo(root / "kamera" / "IMG_0002.jpg", datetime.fromtimestamp(t0 + 1800 + 260))
    P.use_shared_db(db)
    try:
        P.FolderIndex._by_root.clear()
        idx = P.FolderIndex.for_root(root)
        idx.build()
        assert idx.assign_info["stable"] and idx.assign_info["anchors"] == 6
        folder, photos = P.find_photos(root, "103/26")
        names = sorted(p.path.name for p in photos)
        assert names == ["103-26_1_01.jpg", "IMG_0001.jpg", "IMG_0002.jpg"]
        # a decision of a person moves a photo at once (here: to 104/26) and is never undone by a pass
        S.decide(db.conn, ["kamera/IMG_0002.jpg"], S.CHANGED, "104/26", "dr")
        idx.reload()
        assert sorted(p.path.name for p in P.find_photos(root, "104/26")[1]) == ["104-26_1_01.jpg", "IMG_0002.jpg"]
        idx.build()
        assert "IMG_0002.jpg" not in [p.path.name for p in P.find_photos(root, "103/26")[1]]
    finally:
        P.use_shared_db(None)
        P.FolderIndex._by_root.clear()


def test_index_offers_without_filing_and_lists_suggestions(qapp, tmp_path):
    from sinoptik import photo_store as S, photos as P
    db = _db(tmp_path)
    add_cases(db.conn, "200/26", "201/26", "202/26")
    root = tmp_path / "Makroskopija"
    t0 = datetime.fromtimestamp(time.time() - 7200).replace(hour=8, minute=0, second=0, microsecond=0).timestamp()
    _exif_photo(root / "200-26" / "a.jpg", datetime.fromtimestamp(t0))
    _exif_photo(root / "kamera" / "IMG_1.jpg", datetime.fromtimestamp(t0 + 900))     # between 200 and 202
    _exif_photo(root / "202-26" / "b.jpg", datetime.fromtimestamp(t0 + 1800))
    P.use_shared_db(db)
    try:
        P.FolderIndex._by_root.clear()
        idx = P.FolderIndex.for_root(root)
        idx.build()
        assert P.find_photos(root, "201/26")[1] == []                 # only offered: not in the case
        sug = idx.suggestions()
        assert [(s["rel"], s["suggest"], s["source"]) for s in sug] == [("kamera/IMG_1.jpg", "201/2026", "vreme")]
        assert sug[0]["reason"] == "po vremenu, između 200/26 i 202/26"
        S.decide(db.conn, ["kamera/IMG_1.jpg"], S.CONFIRMED, "201/26", "dr")
        assert idx.suggestions() == []
        idx.reload()
        assert [p.path.name for p in P.find_photos(root, "201/26")[1]] == ["IMG_1.jpg"]
    finally:
        P.use_shared_db(None)
        P.FolderIndex._by_root.clear()


def test_code_in_a_photo_files_it_and_its_burst(qapp, tmp_path):
    pytest.importorskip("zxingcpp")
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor
    from sinoptik import photos as P
    from sinoptik.ui import casecode as U
    root = tmp_path / "Makroskopija"
    t0 = time.time() - 3600

    def code(p):
        p.fillRect(QRectF(100, 100, 400, 300), QColor("white"))
        U.paint_code(p, 120, 120, 8.0, "321/26", "qr")
    _exif_photo(root / "IMG_10.jpg", datetime.fromtimestamp(t0), painter=code)
    _exif_photo(root / "IMG_11.jpg", datetime.fromtimestamp(t0 + 40))
    db = _db(tmp_path)
    add_cases(db.conn, "321/26")                       # C57 (v0.154.0): a code files only an existing case
    P.use_shared_db(db)
    P.FolderIndex._by_root.clear()
    try:
        idx = P.FolderIndex.for_root(root)
        idx.build()
        assert sorted(p.path.name for p in P.find_photos(root, "321/26")[1]) == ["IMG_10.jpg", "IMG_11.jpg"]
    finally:
        P.use_shared_db(None)
        P.FolderIndex._by_root.clear()


# ---------------------------------------------------------------- the „Predlozi” list
def test_suggestions_window_confirms_a_whole_burst(qapp, tmp_path):
    from sinoptik import photo_store as S, photos as P
    from sinoptik.ui.photo_suggestions import SuggestionsWidget, describe
    db = _db(tmp_path)
    add_cases(db.conn, "200/26", "201/26", "202/26")
    root = tmp_path / "Makroskopija"
    t0 = datetime.fromtimestamp(time.time() - 7200).replace(hour=8, minute=0, second=0, microsecond=0).timestamp()
    _exif_photo(root / "200-26" / "a.jpg", datetime.fromtimestamp(t0))
    _exif_photo(root / "kamera" / "IMG_1.jpg", datetime.fromtimestamp(t0 + 900))
    _exif_photo(root / "kamera" / "IMG_2.jpg", datetime.fromtimestamp(t0 + 960))
    _exif_photo(root / "202-26" / "b.jpg", datetime.fromtimestamp(t0 + 1800))
    P.use_shared_db(db)
    try:
        P.FolderIndex._by_root.clear()
        P.FolderIndex.for_root(root).build()
        w = SuggestionsWidget(str(root), db)
        assert w.list.count() == 2 and "Predlog: 201/26" in describe(w.rows[0])
        assert "po vremenu, između 200/26 i 202/26" in w.list.item(0).text()
        w.list.item(0).setSelected(True)
        assert {r["rel"] for r in w.targets()} == {"kamera/IMG_1.jpg", "kamera/IMG_2.jpg"}   # ceo niz
        w.confirm()
        assert w.list.count() == 0
        assert S.decisions(db.conn) == {"kamera/IMG_1.jpg": ("confirmed", K(201)),
                                        "kamera/IMG_2.jpg": ("confirmed", K(201))}
        P.FolderIndex.for_root(root).reload()
        assert sorted(p.path.name for p in P.find_photos(root, "201/26")[1]) == ["IMG_1.jpg", "IMG_2.jpg"]
    finally:
        P.use_shared_db(None)
        P.FolderIndex._by_root.clear()


def test_conflict_choices():
    from sinoptik.ui.photo_suggestions import conflict_choices
    row = {"filed": "10/2026", "conflict": "kod=11/2026;aktivan=12/2026"}
    assert conflict_choices(row) == ["10/26", "11/26", "12/26"]
