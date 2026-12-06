"""I2 fragment count: pieces of tissue on a scanned slide against the number in the gross description.

Synthetic pictures and texts only (no real slide in the repository): the tissue mask and count (tissue.py), the
Serbian gross text and cassette key (fragments.py), the comparison and the badge, the counter on the computer that
indexes the slides (a small .mrxs made here), the Administrator settings, and the badge in the „Preparati” panel."""
import json
import os
import sqlite3
import struct
import time
from datetime import date, datetime
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import fragments as F  # noqa: E402
from sinoptik import tissue  # noqa: E402
from sinoptik import slides as S  # noqa: E402

PINK, PURPLE, GLASS = (200, 140, 230), (170, 90, 150), (245, 244, 246)   # BGR


# ---------------------------------------------------------------- pictures
def _glass(w=400, h=300):
    import numpy as np
    img = np.zeros((h, w, 3), np.uint8)
    img[:] = GLASS
    return img


def _blob(img, centre, axes, colour=PINK):
    import cv2
    cv2.ellipse(img, centre, axes, 0, 0, 360, colour, -1)


def test_three_separate_pieces_are_three():
    img = _glass()
    for c in ((60, 60), (200, 150), (330, 240)):
        _blob(img, c, (30, 20))
    areas = tissue.piece_areas(img, 12.0)
    assert len(areas) == 3
    # an ellipse of 30 × 20 px at 12 µm/px: π·0.36·0.24 mm² ≈ 0.27 mm²
    assert all(0.2 < a < 0.33 for a in areas)
    assert tissue.count(areas, 0.05) == 3


def test_unscanned_black_dust_and_pen_are_not_tissue():
    img = _glass()
    img[:, :100] = 0                                   # the scanner did not scan there
    img[150:153, 150:153] = PURPLE                     # a speck of 3 × 3 px: under the opening
    img[200:206, 250:390] = (30, 30, 30)               # a dark pen line: grey, not stained
    _blob(img, (300, 80), (25, 25))
    areas = tissue.piece_areas(img, 12.0)
    assert len(areas) == 1


def test_frayed_edge_and_a_hole_stay_one_piece_and_small_pieces_can_be_left_out():
    import cv2
    img = _glass()
    _blob(img, (120, 150), (60, 40))
    cv2.circle(img, (120, 150), 12, GLASS, -1)         # a hole (fat, a crack)
    img[150:152, 182:184] = GLASS                      # a 2 px gap on the edge is closed
    _blob(img, (186, 151), (6, 6))
    _blob(img, (330, 60), (4, 4), PURPLE)              # a crumb of ~0.007 mm²
    areas = tissue.piece_areas(img, 12.0)
    assert len(areas) == 2
    assert tissue.count(areas, 0.05) == 1 and tissue.count(areas, 0.005) == 2
    assert tissue.count(None, 0.05) is None


def test_a_blank_picture_has_no_pieces():
    import numpy as np
    assert tissue.piece_areas(np.zeros((50, 50, 3), np.uint8), 12.0) == []
    assert tissue.piece_areas(_glass(), 12.0) == []


# ---------------------------------------------------------------- a small .mrxs slide
def _jpeg(img) -> bytes:
    import cv2
    ok, enc = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 95])
    assert ok
    return enc.tobytes()


def make_mrxs(root: Path, name: str, pieces: int, mpp: float = 12.0) -> Path:
    """A .mrxs slide (layout per OpenSlide) with one zoom level of 2 × 2 tiles of 200 × 150 px, one tile missing
    (not scanned), and `pieces` stained pieces in the other three."""
    tw, th = 200, 150
    full = _glass(2 * tw, 2 * th)
    spots = [(60, 60), (300, 80), (90, 220), (140, 100), (60, 250), (160, 30)][:pieces]
    for c in spots:
        _blob(full, c, (18, 14))
    d = root / name
    d.mkdir(parents=True)
    (root / f"{name}.mrxs").write_bytes(b"\0" * 16)
    slide_id = "f00dcafe"
    data = b"\0" * 64
    tile_spots = []
    for i in range(4):
        y, x = divmod(i, 2)
        if i == 3:
            continue                                   # the scanner skipped this field
        jpeg = _jpeg(full[y * th:(y + 1) * th, x * tw:(x + 1) * tw])
        tile_spots.append((i, len(data), len(jpeg)))
        data += jpeg
    (d / "Data0000.dat").write_bytes(data)
    head = b"01.02" + slide_id.encode()
    hier_table = len(head) + 8
    nonhier_table = hier_table + 4
    base = nonhier_table + 4
    page = base
    body = struct.pack("<ii", 0, page + 8) + struct.pack("<ii", len(tile_spots), 0)
    body += b"".join(struct.pack("<4i", i, pos, size, 0) for i, pos, size in tile_spots)
    index = head + struct.pack("<ii", hier_table, nonhier_table) + struct.pack("<i", page) + \
        struct.pack("<i", 0) + body
    (d / "Index.dat").write_bytes(index)
    (d / "Slidedat.ini").write_text(
        "[GENERAL]\nSLIDE_ID = " + slide_id + "\nIMAGENUMBER_X = 2\nIMAGENUMBER_Y = 2\n\n"
        "[HIERARCHICAL]\nINDEXFILE = Index.dat\nHIER_COUNT = 1\nHIER_0_NAME = Slide zoom level\nHIER_0_COUNT = 1\n"
        "HIER_0_VAL_0 = ZoomLevel_0\nHIER_0_VAL_0_SECTION = LAYER_0_LEVEL_0_SECTION\n"
        "NONHIER_COUNT = 0\n\n"
        f"[LAYER_0_LEVEL_0_SECTION]\nMICROMETER_PER_PIXEL_X = {mpp}\n"
        f"DIGITIZER_WIDTH = {tw}\nDIGITIZER_HEIGHT = {th}\nIMAGE_FORMAT = JPEG\nIMAGE_CONCAT_FACTOR = 0\n\n"
        "[DATAFILE]\nFILE_COUNT = 1\nFILE_0 = Data0000.dat\n", encoding="utf-8")
    return d


def test_pieces_of_a_mrxs_slide_are_counted_from_its_tiles(tmp_path):
    d = make_mrxs(tmp_path, "slide-2026-12-04T08-00-00-R1-S1", 3)
    areas, mpp = tissue.slide_areas(d)
    assert mpp == pytest.approx(12.0)
    assert tissue.count(areas, 0.05) == 3


def test_a_finer_scan_is_scaled_down_first(tmp_path):
    d = make_mrxs(tmp_path, "slide-2026-12-04T08-00-00-R1-S2", 2, mpp=6.0)
    img, mpp = tissue.picture(d)
    assert mpp == pytest.approx(12.0) and img.shape[:2] == (150, 200)
    assert tissue.count(tissue.piece_areas(img, mpp), 0.01) == 2


def test_a_folder_without_a_scan_cannot_be_counted(tmp_path):
    (tmp_path / "prazno").mkdir()
    with pytest.raises(tissue.TissueError):
        tissue.picture(tmp_path / "prazno")


# ---------------------------------------------------------------- the gross description
@pytest.mark.parametrize("text,expected", [
    ("Primljena 3 fragmenta tkiva sivobele boje, dimenzija do 5 mm.", 3),
    ("Dva isečka tkiva.", 2),
    ("Primljen 1 fragment.", 1),
    ("3 sivobela, elastična fragmenta", 3),
    ("4 cilindra tkiva dužine 10-15 mm. Sva 4 cilindra uzeta u kalup.", 4),
    ("2 dela tkiva", 2),
    ("Tri uzorka tkiva, najveći 4 mm", 3),
    ("Sest isecaka bez oznaka", 6),
    ("Primljeno više sitnih fragmenata tkiva.", None),
    ("Multipli fragmenti, ukupno do 10 mm.", None),
    ("Do 3 fragmenta tkiva", None),
    ("1-3 fragmenta", None),
    ("nekoliko fragmenata", None),
    ("Fragmentovano tkivo 3 x 2 mm", None),
    ("Primljena 2 fragmenta i 1 cilindar tkiva", None),
    ("Jedan od fragmenata je veći.", None),
    ("Kalup 1. Fragment tkiva 3 mm", None),
    ("5 mm fragment", None),
    ("", None),
])
def test_count_in_a_gross_text(text, expected):
    assert F.text_count(text) == expected


@pytest.mark.parametrize("key,expected", [
    ("1 – 3 fragmenta; 2 – 2 fragmenta", {1: 3, 2: 2}),
    ("kalup 1 – 3 fragmenta tkiva", {1: 3}),
    ("K1: 2 isečka\nK2: jedan isečak", {1: 2, 2: 1}),
    ("A1 – tumor (2 fragmenta); A2–A4 po 1 fragment", {1: 2, 2: 1, 3: 1, 4: 1}),
    ("A1 – 2 cilindra; A2 – 1 cilindar", {1: 2, 2: 1}),
    ("A1 – 2 fragmenta; B1 – 3 fragmenta", {}),          # two letters: which is Kalup 1 is not known
    ("A1-A3 – 3 fragmenta", {}),                         # not known per cassette
    ("3 fragmenta", {}),
    ("1 - margina; 2 - tumor", {}),
    ("", {}),
])
def test_counts_per_cassette_in_the_cassette_key(key, expected):
    assert F.cassette_counts(key) == expected


def test_what_the_gross_description_says_for_a_slide():
    one = {"gross_description": "Primljena 3 fragmenta tkiva.", "gross_cassettes": "1 – sve"}
    assert F.described(one, "000001", ["000001"]) == 3
    assert F.described(one, "00000", ["00000"]) == 3                 # 00000: a misprint, one cassette
    assert F.described(one, "EXT1", ["EXT1"]) is None                # ex tempore
    assert F.described({"gross_pieces": 4, "gross_description": "3 fragmenta"}, "000001", []) == 4
    no_key = {"gross_description": "2 isečka"}
    assert F.described(no_key, "000001", ["000001", "000001"]) == 2  # serial slides of one cassette
    assert F.described(no_key, "000001", ["000001", "000002"]) is None   # two cassettes, no count per cassette
    per = {"gross_description": "5 fragmenata", "gross_cassettes": "1 – 3 fragmenta; 2 – 2 fragmenta"}
    assert F.described(per, "000002", ["000001", "000002"]) == 2
    assert F.described(per, "000003", ["000003"]) is None
    assert F.described({"gross_description": "multipli fragmenti"}, "000001", []) is None
    assert F.described(None, "000001", []) is None


# ---------------------------------------------------------------- comparison
def test_the_comparison():
    b = F.judge(3, 3)
    assert b.text == "Fragmenti: opis 3, preparat 3" and not b.warn
    b = F.judge(3, 6)
    assert "2 preseka" in b.text and not b.warn
    b = F.judge(3, 2)
    assert b.text == "Fragmenti: opis 3, preparat 2" and b.warn and "MANJE" in b.tip
    b = F.judge(3, 0)
    assert b.warn
    assert not F.judge(3, 4).warn and F.judge(3, 4, warn_more=True).warn
    b = F.judge(None, 5)
    assert b.text == "" and not b.warn and "5" in b.tip
    assert F.judge(3, None).text == ""


def _shared():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("CREATE TABLE changes (area TEXT PRIMARY KEY, n INTEGER NOT NULL DEFAULT 0, at TEXT)")
    conn.execute("INSERT INTO changes (area, n) VALUES ('slides', 0)")
    return conn


def _sl(folder, case, code, unsure=False):
    return S.Slide(folder, None, None, case, code, "ocr", code_unsure=unsure)


def test_badges_of_a_case_and_of_a_range():
    conn = _shared()
    F.ensure(conn)
    F.record(conn, "a", [0.3, 0.2])                      # 2 pieces
    F.record(conn, "b", [0.3, 0.2, 0.1])                 # 3
    F.record(conn, "c", [0.3, 0.01])                     # 1 at 0.05 mm²
    F.record(conn, "d", None, error="preparat nema sken male uvećanja")
    answers = {"gross_description": "Primljena 3 fragmenta.",
               "_gross_parts": [{"num": "101/26", "gross_description": "jedan cilindar tkiva"}]}
    slides = [_sl("a", "100/26", "000001"), _sl("b", "100/26", "000001"), _sl("c", "101/26", "000001"),
              _sl("d", "100/26", "000001"), _sl("e", "100/26", "000001")]
    got = F.badges(conn, slides, answers, "100-101/26")
    assert got["a"].warn and got["a"].text == "Fragmenti: opis 3, preparat 2"
    assert not got["b"].warn and got["b"].text == "Fragmenti: opis 3, preparat 3"
    assert got["c"].text == "Fragmenti: opis 1, preparat 1"      # its own number's box
    assert got["d"].text == "" and "nema sken" in got["d"].tip
    assert "e" not in got                                        # not counted yet
    F.save_settings(conn, min_area=0.005)
    assert "preparat 2 (2 preseka)" in F.badges(conn, slides, answers, "100-101/26")["c"].text
    assert F.badges(conn, [_sl("a", "100/26", "000001", unsure=True)], answers, "100-101/26")["a"].text == ""
    F.save_settings(conn, enabled=False)
    assert F.badges(conn, slides, answers, "100-101/26") == {}


def test_badges_without_the_table_or_the_settings_are_none():
    assert F.badges(sqlite3.connect(":memory:"), [_sl("a", "1/26", "000001")], {}, "1/26") == {}


def test_settings_are_kept_in_range_and_changed_only_by_the_administrator():
    from sinoptik import auth
    conn = _shared()
    st = F.settings(conn)
    assert st.enabled and st.min_area == F.MIN_AREA_DEFAULT and not st.warn_more and not st.all_slides
    st = F.save_settings(conn, min_area=99, warn_more=True, all_slides=True)
    assert st.min_area == F.MIN_AREA_RANGE[1] and st.warn_more and st.all_slides

    class Tech:
        def can(self, action):
            return False
    with pytest.raises(auth.AuthError):
        F.save_settings(conn, Tech(), enabled=False)
    with pytest.raises(auth.AuthError):
        F.count_again(conn, Tech())
    assert F.settings(conn).enabled


def test_results_change_the_live_counter_of_slides():
    conn = _shared()
    F.ensure(conn)
    F.record(conn, "x", [0.2])
    F.record(conn, "x", [0.2, 0.1])
    assert conn.execute("SELECT n FROM changes WHERE area = 'slides'").fetchone()[0] == 2
    assert F.counts(conn) == {"counted": 1, "failed": 0}
    assert F.count_again(conn) == 1 and F.counts(conn) == {"counted": 0, "failed": 0}


# ---------------------------------------------------------------- the counter
def _index(tmp_path, folders):
    path = tmp_path / "preparati.db"
    idx = S.SlideIndex(sqlite3.connect(path))
    for f in folders:
        idx.assign(f, "100/26", "000001")
    idx.conn.close()
    return path


def test_the_counter_counts_new_slides_once_and_old_ones_only_on_request(tmp_path):
    root = tmp_path / "sken"
    today = date.today().strftime("%Y-%m-%d")
    new, old = f"slide-{today}T08-00-00-R1-S1", "slide-2020-01-02T08-00-00-R1-S1"
    make_mrxs(root, new, 3)
    make_mrxs(root, old, 2)
    local = _index(tmp_path, [new, old])
    conn = _shared()
    connect = lambda name: sqlite3.connect(local)                 # noqa: E731
    assert F.step(conn, [(None, root)], "STORAGE-PC", connect_local=connect) == 1
    assert F.settings(conn).since == today
    row = conn.execute("SELECT slide, areas, counted_by, version FROM slide_fragments").fetchall()
    assert len(row) == 1 and row[0][0] == new and row[0][2] == "STORAGE-PC" and row[0][3] == tissue.VERSION
    assert tissue.count(json.loads(row[0][1]), 0.05) == 3
    assert F.step(conn, [(None, root)], connect_local=connect) == 0          # the old slide waits
    F.save_settings(conn, all_slides=True)
    assert F.step(conn, [(None, root)], connect_local=connect) == 1
    assert F.step(conn, [(None, root)], connect_local=connect) == 0
    assert F.counts(conn)["counted"] == 2


def test_the_counter_writes_nothing_when_off_or_when_the_folder_is_away(tmp_path):
    root = tmp_path / "sken"
    today = date.today().strftime("%Y-%m-%d")
    make_mrxs(root, f"slide-{today}T09-00-00-R1-S1", 1)
    local = _index(tmp_path, [f"slide-{today}T09-00-00-R1-S1"])
    conn = _shared()
    connect = lambda name: sqlite3.connect(local)                 # noqa: E731
    assert F.step(conn, [(None, tmp_path / "nema")], connect_local=connect) == 0
    F.save_settings(conn, enabled=False)
    assert F.step(conn, [(None, root)], connect_local=connect) == 0
    assert conn.execute("SELECT name FROM sqlite_master WHERE name = 'slide_fragments'").fetchone() is None
    assert F.settings(conn).since is None


def test_a_slide_that_cannot_be_read_is_noted_and_not_tried_again(tmp_path):
    root = tmp_path / "sken"
    today = date.today().strftime("%Y-%m-%d")
    (root / f"slide-{today}T10-00-00-R1-S1").mkdir(parents=True)          # no scan in it
    local = _index(tmp_path, [f"slide-{today}T10-00-00-R1-S1"])
    conn = _shared()
    connect = lambda name: sqlite3.connect(local)                 # noqa: E731
    assert F.step(conn, [(None, root)], connect_local=connect) == 1
    assert F.counts(conn) == {"counted": 0, "failed": 1}
    assert F.step(conn, [(None, root)], connect_local=connect) == 0


def test_the_counter_thread_counts_and_stops(tmp_path, monkeypatch):
    root = tmp_path / "sken"
    today = date.today().strftime("%Y-%m-%d")
    make_mrxs(root, f"slide-{today}T11-00-00-R1-S1", 2)
    local = _index(tmp_path, [f"slide-{today}T11-00-00-R1-S1"])
    db = tmp_path / "odeljenje.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    conn.commit()
    from sinoptik import localindex
    monkeypatch.setattr(localindex, "connect", lambda name: sqlite3.connect(local))
    monkeypatch.setattr(F, "PAUSE_SECONDS", 0.01)
    c = F.Counter(lambda: sqlite3.connect(db), "STORAGE-PC")
    c.tick([(None, str(root))])
    try:
        end = time.time() + 20
        while c.done < 1 and time.time() < end:
            time.sleep(0.05)
    finally:
        c.stop()
    assert c.done == 1 and not c.running
    assert F.counts(conn)["counted"] == 1
    c.tick([])                                                    # no folder indexed here: nothing runs
    assert not c.running


# ---------------------------------------------------------------- the window
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_the_badge_in_the_slide_panel_and_the_preview(qapp, tmp_path):
    from PySide6.QtCore import Qt
    from sinoptik.ui import theme
    from sinoptik.ui.slides import SlidePanel
    root = tmp_path / "sken"
    root.mkdir()
    shared = _shared()
    idx = S.SlideIndex(sqlite3.connect(tmp_path / "preparati.db"), shared=shared)
    for f, code in (("slide-2026-12-04T08-00-00-R1-S1", "000001"), ("slide-2026-12-04T08-01-00-R1-S2", "000001")):
        idx.assign(f, "100/26", code)
    F.ensure(shared)
    F.record(shared, "slide-2026-12-04T08-00-00-R1-S1", [0.3, 0.2])
    F.record(shared, "slide-2026-12-04T08-01-00-R1-S2", [0.3, 0.2, 0.2, 0.1, 0.1, 0.1])
    panel = SlidePanel(cache_dir=tmp_path / "cache")
    panel.gross_answers = lambda: {"gross_description": "Primljena 3 fragmenta tkiva."}
    panel.set_source(idx, str(root))
    panel.set_case("100/26")
    items = {panel.view.item(i).data(Qt.UserRole): panel.view.item(i) for i in range(panel.view.count())}
    lost = items["slide-2026-12-04T08-00-00-R1-S1"]
    assert lost.text().endswith("Fragmenti: opis 3, preparat 2")
    assert lost.data(theme.TONE_ROLE) == "warn" and "MANJE" in lost.toolTip()
    serial = items["slide-2026-12-04T08-01-00-R1-S2"]
    assert "(2 preseka)" in serial.text() and serial.data(theme.TONE_ROLE) is None
    dlg = panel.preview(lost)
    try:
        assert dlg.fragment_badge is not None and dlg.fragment_badge.warn
        dlg._on_details(dlg._token, [])
        labels = [dlg.form.itemAt(i).widget() for i in range(dlg.form.count())]
        assert any(getattr(w, "text", lambda: "")() == "Fragmenti" for w in labels if w is not None)
    finally:
        dlg.close()
    F.save_settings(shared, enabled=False)
    panel.reload()
    assert all("Fragmenti" not in panel.view.item(i).text() for i in range(panel.view.count()))
    panel.deleteLater()


def test_the_settings_window(qapp):
    from sinoptik.ui.fragments import FragmentsDialog
    conn = _shared()
    F.ensure(conn)
    F.record(conn, "x", [0.2])
    dlg = FragmentsDialog(conn)
    assert "Prebrojano preparata: 1" in dlg.status.text()
    dlg.min_area.setValue(0.1)
    dlg.warn_more.setChecked(True)
    dlg.enabled.setChecked(False)
    dlg.accept()
    st = F.settings(conn)
    assert st.min_area == pytest.approx(0.1) and st.warn_more and not st.enabled
    dlg2 = FragmentsDialog(conn)
    assert dlg2.count_again(confirm=False) == 1
    assert "Prebrojano preparata: 0" in dlg2.status.text()
    dlg2.close()
    dlg.deleteLater()
    dlg2.deleteLater()
