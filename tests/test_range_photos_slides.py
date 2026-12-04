"""Range PR 4: photos and slides per number of a range case (11123-11128/26).

Bojan: the numbers of a range are indexed together but separate. Covers the department database (gross_activity
gets the number of the box in use; its photos go to that number only, an old database gains the column), the
Grossing PC (the focus entering a Makroskopski opis box of a number starts a stretch for that number; fields written
once for the whole range do not), the „Fotografije” tab (each photo headed with its number, „Ceo raspon” for photos
filed to every number, counts per number) and the „Preparati” tab (each slide headed with its number, in the order
of the range)."""
import os
import sqlite3
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import photo_assign as PA  # noqa: E402
from sinoptik import photo_store  # noqa: E402
from sinoptik import slides as S  # noqa: E402
from sinoptik import workplace as W  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

from test_photos import _jpg, _wait  # noqa: E402
from test_slides import _slide  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RANGE = "100-102/26"


@pytest.fixture(scope="module")
def protocols():
    return load_all(ROOT / "protocols")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _key(n):
    return PA.CaseKey(n, 2026)


# ---------------------------------------------------------------- the department database
def test_activity_of_a_box_gives_its_photos_to_that_number_only():
    conn = sqlite3.connect(":memory:")
    photo_store.create(conn)
    t = time.time() - 600
    whole = photo_store.start(conn, "GROSS-1", RANGE, "pat", now=t)
    photo_store.start(conn, "GROSS-1", RANGE, "pat", now=t + 60, num="101/26")       # box of 101/26 in use
    photo_store.start(conn, "GROSS-1", RANGE, "pat", now=t + 120, num="999/26")      # not of the range: whole
    ivs = photo_store.intervals(conn, t - 1)
    assert [iv.keys for iv in ivs] == [(_key(100), _key(101), _key(102)), (_key(101),),
                                       (_key(100), _key(101), _key(102))]
    assert ivs[0].end == pytest.approx(t + 60) and ivs[1].end == pytest.approx(t + 120)
    assert [iv.keys for iv in photo_store.user_intervals(conn, "pat", t - 1)][1] == (_key(101),)
    assert whole is not None


def test_activity_keys():
    assert photo_store.activity_keys(RANGE, None) == (_key(100), _key(101), _key(102))
    assert photo_store.activity_keys(RANGE, "102/26") == (_key(102),)
    assert photo_store.activity_keys(RANGE, "5/26") == (_key(100), _key(101), _key(102))
    assert photo_store.activity_keys("7/26", "7/26") == (_key(7),)
    assert photo_store.activity_keys("x", "101/26") == ()


def test_old_department_database_gains_the_column():
    conn = sqlite3.connect(":memory:")
    conn.executescript("""CREATE TABLE gross_activity (id INTEGER PRIMARY KEY AUTOINCREMENT, host TEXT NOT NULL,
        case_number TEXT NOT NULL, user TEXT, started_at REAL NOT NULL, seen_at REAL NOT NULL, ended_at REAL);
        INSERT INTO gross_activity (host, case_number, user, started_at, seen_at) VALUES ('G', '5/26', 'pat', 1, 1);""")
    photo_store.create(conn)
    photo_store.create(conn)                                  # every start: nothing more to add
    assert "num" in {r[1] for r in conn.execute("PRAGMA table_info(gross_activity)")}
    assert conn.execute("SELECT case_number, num FROM gross_activity").fetchall() == [("5/26", None)]


# ---------------------------------------------------------------- the Grossing PC
@pytest.fixture
def window(qapp, protocols, tmp_path):
    from PySide6.QtCore import QSettings
    from sinoptik import photos
    from sinoptik.ui.main_window import MainWindow, _ActivityFilter
    made = []

    def make(db, user):
        w = MainWindow(protocols, db, user)
        w.settings = QSettings(str(tmp_path / f"w{len(made)}.ini"), QSettings.IniFormat)
        made.append(w)
        return w
    yield make
    for w in made:
        w.dirty = False
        w.close()
        for f in w.findChildren(_ActivityFilter):
            qapp.removeEventFilter(f)
    photos.use_shared_db(None)
    W.set_current(None)


def _rows(db):
    return [tuple(r) for r in db.conn.execute(
        "SELECT case_number, num, ended_at IS NULL FROM gross_activity ORDER BY id")]


def test_box_in_use_starts_a_stretch_for_its_number(protocols, tmp_path, window):
    db = CaseDB(tmp_path / "g.db", protocols)
    pat = db.users.create("pat", "Pat", "pathologist", "lozinka-1234", must_change=False)
    cid = db.save(None, {"case_number": RANGE, "patient_id": "HID-1", "assigned_to": "pat"}, protocols["stomach"],
                  {}, "tekst", "draft")
    W.set_current(W.GROSSING)
    w = window(db, pat)
    w.open_case(cid)
    act = w.gross_activity
    assert _rows(db) == [(RANGE, None, 1)]
    first = w.form.widgets["gross_description"]
    second = next(x for x in w.form.part_widgets if x.key == "gross_description#2")
    third = next(x for x in w.form.part_widgets if x.key.endswith("#3"))
    once = w.form.widgets["gross_fixative"]
    assert act.box_of(once) == "" and act.box_of(None) == ""
    assert act.box_of(first) == "100/26" and act.box_of(third) == "102/26"
    act._focus(None, once)                                    # Fiksacija is one for the whole range
    assert _rows(db) == [(RANGE, None, 1)]
    from PySide6.QtWidgets import QWidget
    act._focus(None, second.findChildren(QWidget)[0])        # a field inside the box of 101/26
    assert _rows(db) == [(RANGE, None, 0), (RANGE, "101/26", 1)]
    act._focus(None, second)                                  # the same box again: nothing new
    assert len(_rows(db)) == 2
    act._focus(None, first)
    assert _rows(db)[-1] == (RANGE, "100/26", 1) and act.num == "100/26"
    w.new_case(ask=False)
    assert all(r[2] == 0 for r in _rows(db)) and act.num == ""


def test_one_number_case_records_no_box(protocols, tmp_path, window):
    db = CaseDB(tmp_path / "o.db", protocols)
    pat = db.users.create("pat", "Pat", "pathologist", "lozinka-1234", must_change=False)
    cid = db.save(None, {"case_number": "200/26", "patient_id": "HID-1", "assigned_to": "pat"},
                  protocols["stomach"], {}, "tekst", "draft")
    W.set_current(W.GROSSING)
    w = window(db, pat)
    w.open_case(cid)
    w.gross_activity._focus(None, w.form.widgets["gross_description"])
    assert _rows(db) == [("200/26", None, 1)]


# ---------------------------------------------------------------- the „Fotografije” tab
def test_photos_of_a_range_are_headed_with_their_number(qapp, tmp_path, monkeypatch):
    from sinoptik.ui import photos as UP
    _jpg(tmp_path / "2026" / "101-26" / "101-26_1_01.jpg")
    _jpg(tmp_path / "2026" / "100-26" / "100-26_1_01.jpg", "blue")
    _jpg(tmp_path / "2026" / "100-26" / "100-26_1_02.jpg", "green")
    _jpg(tmp_path / "2026" / "stari" / "raspon_01.jpg", "red")
    from sinoptik import photos as P
    real = UP.P.find_photos
    shared = P.Photo(tmp_path / "2026" / "stari" / "raspon_01.jpg", "9", 1, "", 0.0)

    def find(root, n):
        folder, found = real(root, n)
        return folder, found + [shared]                        # filed to every number before range PR 4
    monkeypatch.setattr(UP.P, "find_photos", find)
    counts = []
    panel = UP.PhotoPanel()
    panel.count_changed.connect(counts.append)
    panel.set_root(str(tmp_path))
    panel.set_case(RANGE)
    assert _wait(qapp, lambda: panel.view.count() == 4)
    heads = [panel.view.item(i).text().split("\n")[0] for i in range(4)]
    assert heads == ["100/26", "100/26", "101/26", UP.WHOLE_RANGE]
    assert counts[-1] == 4
    assert "(100/26: 2, 101/26: 1, Ceo raspon: 1)" in panel.head.text()
    panel.set_case("100/26")                                  # one number: no headings, as before
    assert _wait(qapp, lambda: panel.view.count() == 3 and counts[-1] == 3)
    assert not panel.view.item(0).text().startswith("100/26")


def test_range_label():
    from sinoptik.ui.photos import WHOLE_RANGE, range_label
    nums = ["100/26", "101/26", "102/26"]
    assert range_label(["101/26"], nums) == "101/26"
    assert range_label(nums, nums) == WHOLE_RANGE
    assert range_label(["100/26", "101/26"], nums) == "100/26, 101/26"
    assert range_label(["100/26"], ["100/26"]) == ""


# ---------------------------------------------------------------- the „Preparati” tab
def test_slides_of_a_range_are_headed_with_their_number_in_range_order(qapp, tmp_path):
    from sinoptik.ui.slides import SlidePanel
    root = tmp_path / "Root directory"
    names = ["slide-2026-11-25T10-00-00-R1-S1", "slide-2026-11-25T10-01-00-R1-S2",
             "slide-2026-11-25T10-02-00-R1-S3"]
    for n in names:
        _slide(root, n, "x")
    idx = S.SlideIndex(sqlite3.connect(":memory:"))
    idx.record_ocr(names[0], "102/26", "000001", "")
    idx.record_ocr(names[1], "100/26", "000001", "")
    idx.record_ocr(names[2], "100/26", "000002", "")
    panel = SlidePanel(cache_dir=tmp_path / "cache")
    counts = []
    panel.count_changed.connect(counts.append)
    panel.set_source(idx, str(root))
    panel.set_case(RANGE)
    texts = [panel.view.item(i).text() for i in range(panel.view.count())]
    assert [t.split("\n")[0] for t in texts] == ["100/26", "100/26", "102/26"]
    assert texts[0].split("\n")[1].startswith("Kalup 1") and texts[1].split("\n")[1].startswith("Kalup 2")
    assert panel.view.item(2).toolTip().startswith("Broj 102/26\n")
    assert counts[-1] == 3 and f"3 za slučaj {RANGE} (100/26: 2, 102/26: 1)" in panel.head.text()
    panel.set_case("100/26")                                  # one number: as before
    texts = [panel.view.item(i).text() for i in range(panel.view.count())]
    assert [t.split(" · ")[0] for t in texts if not t.startswith("? ")] == ["Kalup 1", "Kalup 2"]
    assert "2 za slučaj 100/26" in panel.head.text()
