"""v0.154.0, code review fix group 2 third B: codes and numbers that must never file a photo, a slide or a label
under the wrong case (findings C57, SB2, SB1, LB1, C52, NT2, GA1, SR2, PS1). Made-up data only."""
import os
import sqlite3
from datetime import date
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from numcases import add_cases  # noqa: E402
from sinoptik import case_lookup, casecode  # noqa: E402
from sinoptik import labels as L  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DEC_2026 = date(2026, 12, 22)


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def protocols():
    from sinoptik.engine import load_all
    return load_all(ROOT / "protocols")


@pytest.fixture
def db(tmp_path, protocols):
    from sinoptik.db import CaseDB
    return CaseDB(tmp_path / "g.db", protocols)


class _Said(list):
    answer: dict


@pytest.fixture
def quiet(monkeypatch):
    """Every message box is answered at once and written down (a modal box would hang a test)."""
    from PySide6.QtWidgets import QMessageBox
    said = _Said()
    for name in ("warning", "information", "critical"):
        monkeypatch.setattr(QMessageBox, name, lambda *a, _n=name, **k: said.append((_n, a[2] if len(a) > 2 else "")))
    answer = {"question": QMessageBox.Yes}
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a, **k: (said.append(("question", a[2] if len(a) > 2 else "")), answer["question"])[1])
    said.answer = answer
    return said


# ---------------------------------------------------------------- case_lookup (SB2)
def test_lookup_finds_a_number_a_range_member_and_nothing_else():
    conn = sqlite3.connect(":memory:")
    one, rng = add_cases(conn, "1234/26", "110-114/26")
    assert case_lookup.find(conn, "1234/26").id == one
    assert case_lookup.find(conn, " 1234 / 26 ").id == one          # the usual tidy form of a typed number
    found = case_lookup.find(conn, "112/26")                         # any number of a range finds the range
    assert found.id == rng and found.case_number == "110-114/26"
    assert case_lookup.find(conn, "110-114/26").id == rng
    assert case_lookup.find(conn, "1235/26") is None
    assert case_lookup.find(conn, "1234/25") is None                 # same number, another year
    assert case_lookup.find(conn, "nije broj") is None and case_lookup.find(conn, "") is None
    assert case_lookup.find(None, "1234/26") is None
    assert case_lookup.exists(conn, "114/26") and not case_lookup.exists(conn, "115/26")
    assert case_lookup.existing(conn, [(1234, 2026), (113, 2026), (999, 2026), (1234, 2025)]) == {
        (1234, 2026), (113, 2026)}
    assert case_lookup.existing(None, [(1, 2026)]) == set()
    assert "999/26" in case_lookup.not_found("999/26") and "ne postoji" in case_lookup.not_found("999/26")


def test_lookup_says_what_the_number_was_understood_as(protocols):
    f = case_lookup.Found(1, "1234/26", "breast_invasive_res", "final")
    text = f.understood(protocols)
    assert text.startswith("1234/26 – ") and text.endswith("potpisan")
    assert protocols["breast_invasive_res"].title in text
    assert case_lookup.Found(2, "5/26", "nepoznat", "draft").understood({}) == "5/26 – nepoznat, nacrt"


def test_lookup_many_numbers_in_parts():
    conn = sqlite3.connect(":memory:")
    add_cases(conn, *(f"{n}/26" for n in range(1, 1201, 2)))
    wanted = [(n, 2026) for n in range(1, 1201)]
    assert case_lookup.existing(conn, wanted) == {(n, 2026) for n in range(1, 1201, 2)}


# ---------------------------------------------------------------- C57: only codes BRPIS printed
@pytest.mark.parametrize("text, case", [
    ("1234/26", "1234/26"), ("1/26", "1/26"), ("15000/26", "15000/26"),
    ("1234/26-000002", "1234/26"), ("1234/26-000002-1", "1234/26"), ("1234/26-EXT1", "1234/26"),
    ("1234/26-EXT12-3", "1234/26"), (L.Label(L.SLIDE, "10926/26", "000002", 3, "HE").payload(), "10926/26"),
    (L.Label(L.CASSETTE, "77/26", "000004").payload(), "77/26"), (casecode.content("812/26"), "812/26"),
])
def test_own_codes_are_read(text, case):
    assert casecode.own_code_case(text, today=DEC_2026) == case


@pytest.mark.parametrize("text", [
    # the texts of the review's proof script (misc_checks2.py part 4) that are not BRPIS codes
    "11/27", "2026-12", "12-26", "1234/26-A", "LOT 1234/26", "8600123456789", "0108600123456789172612311012AB",
    "2026/12345", "12345/2026", "12345-26", "P-12345/26", "EXP 12/26", "04/27", "1234 26", "1234.26",
    "0001234/26", "REF 1234-26", "26/1234", "15001/26", "5/99",
    # and more of the same kind
    "1234567/26", "2026-12-03", "01234/26", " 1234/26", "1234/26 ", "1234 / 26", "1234/26-12345", "1234/26-0000001",
    "1234/26-000002-0", "1234/26-EXT0", "0/26", "", None,
])
def test_foreign_codes_are_never_a_case(text):
    assert casecode.own_code_case(text, today=DEC_2026) is None


def test_a_case_year_in_the_future_is_an_expiry_date_until_that_year_comes():
    assert casecode.own_code_case("1234/27", today=DEC_2026) is None
    assert casecode.own_code_case("1234/27", today=date(2027, 1, 2)) == "1234/27"
    assert casecode.year_in_use(2026, DEC_2026) and not casecode.year_in_use(2027, DEC_2026)
    assert not casecode.year_in_use(1999, DEC_2026)


def test_the_loose_reading_of_a_scan_no_longer_splits_digits():
    # the separator of the loose form was any character, a digit too: '2026/12345' read as 2/26
    assert casecode.case_of_code("2026/12345") is None
    assert casecode.case_of_code("1234567/26") is None
    assert casecode.case_of_code("12345/2026") is None
    assert casecode.case_of_code("1234/26") == "1234/26"
    assert casecode.case_of_code("1234&26") == "1234/26"            # a scanner on a Serbian keyboard layout
    nxt = date.today().year % 100 + 1
    assert casecode.case_of_code(f"12/{nxt:02d}-LOT") is None        # a future year in a longer code: never a case
    assert casecode.case_of_code("12/26-LOT") == "12/26"


def test_photo_codes_keep_only_what_brpis_printed():
    from sinoptik import photo_assign as PA
    assert PA.code_case("1234/26-000002-1") == PA.case_keys("1234/26")
    for text in ("2026/12345", "EXP 12/26", "LOT 1234/26", "0001234/26"):
        assert PA.code_case(text) == ()
    assert casecode._numbers(["2026/12345", "1234/26-000001", "1234/26", "EXP 12/26", "5/26"]) == ["1234/26", "5/26"]


def test_a_code_of_a_case_that_does_not_exist_files_nothing_and_says_so():
    from sinoptik import photo_assign as A
    from sinoptik.photos import CaseKey
    import time
    t0 = time.time() - 3600

    def it(rel, minute, **kw):
        return A.Item(rel, t0 + 60 * minute, **kw)
    k300, k999 = (CaseKey(300, 2026),), (CaseKey(999, 2026),)
    res = A.assign([it("a.jpg", 0, unknown=[k999]), it("b.jpg", 1)], [], now=t0 + 600)[0]
    a = res["a.jpg"]
    assert a.status == A.NONE and a.keys == () and a.source == A.SRC_CODE
    assert "999/26" in a.reason and "ne postoji" in a.reason
    assert res["b.jpg"].status == A.NONE
    # a burst filed by a real code: its photo with an unknown code is not taken along
    res = A.assign([it("a.jpg", 0, codes=[k300]), it("b.jpg", 1, unknown=[k999]), it("c.jpg", 2)], [],
                   now=t0 + 600)[0]
    assert res["c.jpg"].status == A.FILED and res["c.jpg"].keys == k300
    assert res["b.jpg"].status == A.NONE and "ne postoji" in res["b.jpg"].reason


def test_known_codes_ask_the_department_database(db):
    from sinoptik import photos as P
    add_cases(db.conn, "300/26", "110-112/26")
    rows = [("a.jpg", 1.0, "", "300/2026;999/2026", ""), ("b.jpg", 2.0, "", "111/2026", ""), ("c.jpg", 3.0, "", "", "")]
    P.use_shared_db(None)
    assert P.known_codes(rows) is None                     # nothing to ask: the codes file nothing in this pass
    P.use_shared_db(db)
    try:
        assert P.known_codes(rows) == {(300, 2026), (111, 2026)}
        assert P.known_codes([("c.jpg", 3.0, "", "", "")]) == set()
    finally:
        P.use_shared_db(None)
    assert P._all_known(PA_keys("110-112/26"), {(110, 2026), (111, 2026), (112, 2026)})
    assert not P._all_known(PA_keys("110-112/26"), {(110, 2026)}) and not P._all_known((), set())


def PA_keys(number):
    from sinoptik import photo_assign as PA
    return PA.case_keys(number)


def test_a_photo_with_a_code_of_no_case_is_not_filed_by_the_index(qapp, tmp_path, db):
    zxingcpp = pytest.importorskip("zxingcpp")  # noqa: F841 – installed on every build (requirements)
    import time
    from datetime import datetime
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor
    from sinoptik import photos as P
    from sinoptik.ui import casecode as U
    from test_photo_assign import _exif_photo
    root = tmp_path / "Makroskopija"
    t0 = time.time() - 3600

    def code(p):
        p.fillRect(QRectF(100, 100, 400, 300), QColor("white"))
        U.paint_code(p, 120, 120, 8.0, "999/26", "qr")
    _exif_photo(root / "IMG_20.jpg", datetime.fromtimestamp(t0), painter=code)
    add_cases(db.conn, "321/26")
    P.use_shared_db(db)
    P.FolderIndex._by_root.clear()
    try:
        P.FolderIndex.for_root(root).build()
        assert P.find_photos(root, "999/26")[1] == []
        reason = db.conn.execute("SELECT reason FROM photo_pending WHERE rel LIKE '%IMG_20.jpg'").fetchone()
        assert reason is not None and "999/26" in reason[0] and "ne postoji" in reason[0]
    finally:
        P.use_shared_db(None)
        P.FolderIndex._by_root.clear()


# ---------------------------------------------------------------- SB2: photos given to a number by hand
def test_a_photo_decision_needs_an_existing_case(db):
    from sinoptik import photo_store as S
    add_cases(db.conn, "812/26")
    S.decide(db.conn, ["a.jpg"], S.CHANGED, "812/26", "teh")
    with pytest.raises(ValueError, match="ne postoji"):
        S.decide(db.conn, ["b.jpg"], S.CHANGED, "813/26", "teh")
    S.decide(db.conn, ["c.jpg"], S.REJECTED, None, "teh")             # rejecting needs no case
    assert set(S.decisions(db.conn)) == {"a.jpg", "c.jpg"}


def test_number_asked_for_photos_is_checked_and_shown_as_understood(qapp, db, quiet, monkeypatch):
    from PySide6.QtWidgets import QInputDialog, QMessageBox
    from sinoptik.ui.photo_suggestions import SuggestionsWidget
    add_cases(db.conn, "812/26")
    w = SuggestionsWidget(None, db)
    typed = {"text": "812/26"}
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (typed["text"], True))
    assert w.ask_number() == "812/26"
    assert quiet[-1][0] == "question" and "Razumljeno kao slučaj: 812/26 – " in quiet[-1][1]
    quiet.answer["question"] = QMessageBox.No
    assert w.ask_number() is None                                    # the person did not mean that case
    typed["text"] = "813/26"
    assert w.ask_number() is None and quiet[-1] == ("warning", case_lookup.not_found("813/26"))
    typed["text"] = "nije broj"
    assert w.ask_number() is None and quiet[-1][0] == "warning"


# ---------------------------------------------------------------- PS1: a list that could not be read
def test_an_unread_photo_list_is_never_shown_as_empty(qapp, db, monkeypatch):
    from sinoptik.ui.photo_suggestions import SuggestionsDialog, SuggestionsWidget
    w = SuggestionsWidget(None, db)
    assert w.error == "" and "Nema" in w.head.text()

    def broken():
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(w, "load_rows", broken)
    w.reload()
    assert "nije mogao da se pročita" in w.head.text() and "database is locked" in w.head.text()
    assert w.error and w.rows == []
    assert w.head.property("tone") == "alarm"

    d = SuggestionsDialog(None, db, duty=True)
    try:
        assert d.b_go.isEnabled()                                    # nothing waits: the case may close
        monkeypatch.setattr(d.widget, "load_rows", broken)
        d.widget.b_reload.click()
        assert not d.b_go.isEnabled() and "Osveži" in d.b_go.toolTip()
        monkeypatch.undo()
        d.widget.b_reload.click()
        assert d.b_go.isEnabled() and d.widget.error == ""
    finally:
        d.close()


# ---------------------------------------------------------------- SB2 and SB1: the Skener board
@pytest.fixture
def scanner(tmp_path):
    from sinoptik import live, workplace
    from sinoptik import scanner_orders as O
    from sinoptik import slides as S
    shared = sqlite3.connect(str(tmp_path / "baza.db"))
    shared.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    workplace.create(shared)
    live.create(shared)
    idx = S.SlideIndex(sqlite3.connect(str(tmp_path / "preparati.db")), shared=shared)
    workplace.set_role(shared, "SKENER-PC", workplace.SCANNER)
    workplace.set_current(None, "STORAGE-PC")
    add_cases(shared, "10741/26")
    shared.execute("INSERT INTO settings VALUES (?, ?)", (O.SINCE_KEY, "2026-11-29T00:00:00Z"))
    shared.commit()
    folder = "slide-2026-11-30T08-01-00-R1-S1"
    idx.record_read(folder, S.SlideRead(S.read_label(b"x", lambda jpeg, upside_down=False: ["hut"], str),
                                        mtime=1.0))
    idx.sync_orders()
    yield idx, shared, folder
    workplace.set_current(None)


class _DB:
    def __init__(self, conn):
        self.conn = conn

    def setting(self, key):
        r = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return r[0] if r else None


def test_skener_board_refuses_a_number_no_case_has(qapp, scanner, quiet):
    from sinoptik import scanner_orders as O
    from sinoptik.ui.scanner_board import ScannerBoard
    idx, shared, folder = scanner
    b = ScannerBoard(_DB(shared), None, standalone=False, index=idx)
    try:
        card = b.cards[folder]
        card.case_edit.setText("10742/26")                           # one digit off
        assert "Nema slučaja 10742/26 u bazi." in card.found.text()
        assert not card.give_number()
        assert quiet[-1] == ("warning", case_lookup.not_found("10742/26"))
        assert folder in b.cards and idx.for_case("10742/26") == [] and O.finished(shared) == []
        card.case_edit.setText("10741 / 26")
        assert card.found.text().startswith("Slučaj: 10741/26 – ")
        assert card.give_number()
        assert [s.folder for s in idx.for_case("10741/26")] == [folder] and folder not in b.cards
        assert [o["case_number"] for o in O.finished(shared)] == ["10741/26"]
    finally:
        b.close()


def test_skener_order_stays_open_when_the_slide_could_not_be_filed(qapp, scanner, quiet, monkeypatch):
    from sinoptik import scanner_orders as O
    from sinoptik.ui.scanner_board import ScannerBoard
    idx, shared, folder = scanner
    b = ScannerBoard(_DB(shared), None, standalone=False, index=idx)
    try:
        def fails(*a, **k):
            raise ValueError("preparat nije pronađen u indeksu")
        monkeypatch.setattr(idx, "assign", fails)
        assert not b.finish(folder, O.TYPED, case="10741/26")
        assert quiet[-1] == ("warning", "preparat nije pronađen u indeksu")
        assert O.finished(shared) == [] and [o["folder"] for o in O.open_orders(shared)] == [folder]
    finally:
        b.close()


def test_assigning_with_keep_order_leaves_the_order_to_the_board(scanner):
    from sinoptik import scanner_orders as O
    idx, shared, folder = scanner
    idx.assign(folder, "10741/26", None, "teh", keep_order=True)
    assert [o["folder"] for o in O.open_orders(shared)] == [folder]
    O.finish(shared, folder, "teh", O.TYPED, case_number="10741/26")
    assert O.open_orders(shared) == [] and O.finished(shared)[0]["how"] == O.TYPED


# ---------------------------------------------------------------- SB2: slides given to a number by hand
def test_slide_given_by_hand_only_to_an_existing_case(qapp, scanner, quiet, monkeypatch):
    from PySide6.QtWidgets import QInputDialog, QMessageBox
    from sinoptik.ui import slides as US
    idx, shared, folder = scanner
    typed = {"text": "10742/26"}
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (typed["text"], True))
    assert not US.ask_reassign(None, idx, folder, "patolog")
    assert quiet[-1] == ("warning", case_lookup.not_found("10742/26")) and idx.for_case("10742/26") == []
    typed["text"] = "10741/26"
    quiet.answer["question"] = QMessageBox.No
    assert not US.ask_reassign(None, idx, folder, "patolog") and idx.for_case("10741/26") == []
    assert "Razumljeno kao slučaj: 10741/26 – " in quiet[-1][1]
    quiet.answer["question"] = QMessageBox.Yes
    assert US.ask_reassign(None, idx, folder, "patolog")
    assert [s.folder for s in idx.for_case("10741/26")] == [folder]
    typed["text"] = ""                                               # back to the unassigned: nothing to check
    assert US.ask_reassign(None, idx, folder, "patolog") and idx.for_case("10741/26") == []


def test_known_case_without_and_with_a_department_database(qapp, quiet):
    from sinoptik.ui import slides as US

    class Idx:
        shared = None
    assert US.known_case(None, Idx(), "1/26", "t") is True              # a viewer without the shared database
    conn = sqlite3.connect(":memory:")
    add_cases(conn, "1/26")
    Idx.shared = conn
    assert US.known_case(None, Idx(), "1/26", "t").case_number == "1/26"
    assert US.known_case(None, Idx(), "2/26", "t") is None and quiet[-1][0] == "warning"
    conn.close()
    assert US.known_case(None, Idx(), "1/26", "t") is None and "nije mogao da se proveri" in quiet[-1][1]


# ---------------------------------------------------------------- LB1: slide numbers across print sessions
def _out(tmp_path, name):
    return L.Output(driver="zpl_file", path=str(tmp_path / name))


def test_next_slide_numbers_go_on_from_what_was_printed(db):
    from sinoptik import rfzo
    assert L.next_slide_numbers(db.conn, "12/26") == {}
    day1 = L.slide_labels("12/26", [L.SlideSpec("000001", "HE", 1), L.SlideSpec("000002", "HE", 2)])
    rfzo.record_labels(db.conn, None, day1)
    assert L.next_slide_numbers(db.conn, "12/26") == {"000001": 2, "000002": 3}
    day2 = L.slide_labels("12/26", [L.SlideSpec("000001", "PAS", 1), L.SlideSpec("000003", "HE", 1)],
                          first=L.next_slide_numbers(db.conn, "12/26"))
    assert [(x.code, x.slide, x.stain) for x in day2] == [("000001", 2, "PAS"), ("000003", 1, "HE")]
    assert len({x.payload() for x in day1 + day2}) == 5                # no two slides share a code
    assert L.next_slide_numbers(db.conn, "13/26") == {}
    assert L.next_slide_numbers(sqlite3.connect(":memory:"), "12/26") == {}   # no label_prints table yet
    assert [(x.code, x.slide) for x in L.printed_slides(db.conn, "12/26")] == [("000001", 1), ("000002", 1),
                                                                               ("000002", 2)]


def test_a_reprint_is_recorded_and_counts_nothing(db):
    from sinoptik import rfzo
    first = L.slide_labels("12/26", [L.SlideSpec("000001", "HE", 2)])
    rfzo.record_labels(db.conn, None, first)
    before = db.conn.execute("SELECT COUNT(*) FROM label_prints").fetchone()[0]

    class U:
        username = "teh"
    assert L.record_reprint(db.conn, U(), first[:1], host="LAB-PC") == 1
    assert db.conn.execute("SELECT COUNT(*) FROM label_prints").fetchone()[0] == before
    r = L.reprints(db.conn, "12/26")
    assert [(x["code"], x["slide"], x["stain"], x["by_user"], x["host"]) for x in r] == [
        ("000001", 1, "HE", "teh", "LAB-PC")]
    assert L.next_slide_numbers(db.conn, "12/26") == {"000001": 3}
    assert L.reprints(db.conn, "13/26") == [] and L.reprints(sqlite3.connect(":memory:"), "12/26") == []


def test_label_window_continues_numbers_refuses_unknown_cases_and_reprints(qapp, tmp_path, db, quiet):
    from PySide6.QtCore import QSettings
    from sinoptik.ui.labels import LabelDialog, ReprintDialog
    add_cases(db.conn, "12/26")
    qs = QSettings(str(tmp_path / "l.ini"), QSettings.IniFormat)
    d = LabelDialog(None, "12/26", slides=[L.SlideSpec("000001", "HE", 2)], settings=qs, db=db)
    try:
        out = _out(tmp_path, "a.zpl")
        d.current_output = lambda: out
        assert d.found.text().startswith("Slučaj: 12/26 – ")
        assert [(x.code, x.slide) for x in d.labels()] == [("000001", 1), ("000001", 2)]
        d.print_labels()
        assert (tmp_path / "a.zpl").exists() and "Sačuvano 2" in d.status.text()
        # the same table printed again goes on from slide 3 (LB1), and says so
        assert [(x.code, x.slide) for x in d.labels()] == [("000001", 3), ("000001", 4)]
        assert "nastavlja se od ranije odštampanih" in d.count.text() and "od pl. 3" in d.count.text()
        # a reprint repeats a number on purpose and is written down as such
        done = L.printed_slides(db.conn, "12/26")
        rd = ReprintDialog(done, d)
        from PySide6.QtCore import Qt
        rd.list.item(1).setCheckState(Qt.Checked)
        assert [(x.code, x.slide) for x in rd.chosen()] == [("000001", 2)]
        assert d.print_reprint(rd.chosen()) and "(ponovna štampa)" in d.status.text()
        assert [(x["code"], x["slide"]) for x in L.reprints(db.conn, "12/26")] == [("000001", 2)]
        assert [(x.code, x.slide) for x in d.labels()] == [("000001", 3), ("000001", 4)]
        # a number no case has: shown at once, nothing printed
        d.case.setText("13/26")
        d.refresh()
        assert "Nema slučaja 13/26 u bazi" in d.found.text()
        (tmp_path / "a.zpl").unlink()
        d.print_labels()
        assert not (tmp_path / "a.zpl").exists() and quiet[-1] == ("warning", case_lookup.not_found("13/26"))
    finally:
        d.close()


def test_reprint_without_earlier_prints_says_so(qapp, tmp_path, db, quiet):
    from PySide6.QtCore import QSettings
    from sinoptik.ui.labels import LabelDialog
    add_cases(db.conn, "14/26")
    qs = QSettings(str(tmp_path / "l.ini"), QSettings.IniFormat)
    d = LabelDialog(None, "14/26", slides=[L.SlideSpec("000001", "HE", 1)], settings=qs, db=db)
    try:
        d.reprint()
        assert quiet[-1][0] == "information" and "još nije odštampana nijedna" in quiet[-1][1]
    finally:
        d.close()


# ---------------------------------------------------------------- C52: neighbouring slides
def test_neighbouring_slides_only_when_uncertain_and_unfiled():
    from sinoptik import slides as S
    sl = S.Slide("f", None, None, None, None, "ocr", case_a="10818/26", case_b="10816/26", case_b_bw=" 10818 / 26")
    assert S.readings_of(sl) == ["10818/26", "10816/26"]
    assert S.uncertain_for(sl, "10818/26") and S.uncertain_for(sl, "10817/26")      # one slip from a reading
    assert not S.uncertain_for(sl, "10900/26")
    setattr(sl, "case_number", "10816/26")
    assert not S.uncertain_for(sl, "10818/26")                       # filed under another case: never offered
    setattr(sl, "case_number", None)
    setattr(sl, "source", "manual")
    assert not S.uncertain_for(sl, "10818/26")                       # a person's decision is never second-guessed


# ---------------------------------------------------------------- NT2: the nodule of the linked order
def test_the_framed_nodule_is_the_one_of_the_linked_order():
    from sinoptik import order_links as OL
    from sinoptik.ui.nm_tab import linked_nodule
    orders = [{"id": 7, "nodule_n": 1}, {"id": 9, "nodule_n": 3}]
    assert linked_nodule(orders, [{"source": OL.NM, "order_id": 9}]) == 3
    assert linked_nodule(orders, [{"source": OL.NM, "order_id": 7}]) == 1
    assert linked_nodule(orders, []) is None                         # the case is linked to none of them
    assert linked_nodule(orders, [{"source": OL.IMG, "order_id": 9}]) is None   # same id, another kind of order
    assert linked_nodule([], [{"source": OL.NM, "order_id": 9}]) is None


# ---------------------------------------------------------------- GA1: idle time after weeks of uptime
def test_idle_time_survives_the_32_bit_tick_wrap():
    from sinoptik.ui.gross_activity import TICK_WRAP, idle_ms
    assert idle_ms(5_000, 2_000) == 3_000
    assert idle_ms(0x0000_1000, 0xFFFF_F000) == 0x2000                # the counter wrapped after 49.7 days
    day = 86_400_000
    t = 25 * day                                                     # past 24.9 days: above 2**31 ms
    assert t > 2 ** 31 and idle_ms(t + 20 * 60_000, t) == 20 * 60_000
    # GetTickCount read as a signed int before v0.154.0: a negative number now gives the same idle time
    signed = (t + 60_000) - TICK_WRAP
    assert signed < 0 and idle_ms(signed, t) == 60_000
    assert idle_ms(t, t) == 0


# ---------------------------------------------------------------- SR2: search rows and case ids stay paired
def test_search_rows_and_ids_stay_paired_after_a_delete(qapp, db, protocols):
    from sinoptik import search_export as SE
    from PySide6.QtCore import Qt
    from sinoptik.ui.search import SearchWindow
    a, gone, b = add_cases(db.conn, "100/26", "101/26", "102/26")
    db.conn.execute("DELETE FROM cases WHERE id = ?", (gone,))
    db.conn.commit()
    kept = []
    header, rows = SE.build_table(db, [a, gone, b], [], protocols, kept=kept)
    assert kept == [a, b] and [r[0] for r in rows] == ["100/26", "102/26"]
    w = SearchWindow(db, protocols)
    try:
        w.case_ids = [a, gone, b]
        w._fill()
        assert w.case_ids == [a, b]
        pairs = [(w.table.item(i, 0).text(), w.table.item(i, 0).data(Qt.UserRole)) for i in range(w.table.rowCount())]
        assert sorted(pairs) == [("100/26", a), ("102/26", b)]
        opened = []
        w.openCase.connect(opened.append)
        row = next(i for i in range(w.table.rowCount()) if w.table.item(i, 0).text() == "102/26")
        w._open(w.table.model().index(row, 0))
        assert opened == [b]
    finally:
        w.close()
