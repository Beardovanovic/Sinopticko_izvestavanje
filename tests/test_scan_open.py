"""P9: scan a slide or cassette label (or type its number) to open the case, block or slide in each main window."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as LS  # noqa: E402
from sinoptik import casecode as C  # noqa: E402
from sinoptik import labels  # noqa: E402
from sinoptik import scan_open as SO  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def protocols():
    return load_all(LS.ROOT / "protocols")


# ---------------------------------------------------------------- what a scan or a typed text names

def test_parse_label_payloads_as_scanners_type_them():
    T = SO.Target
    assert SO.parse("10926/26-000001") == T("10926/26", "000001", 0)
    assert SO.parse("10926/26-000001-2") == T("10926/26", "000001", 2)
    assert SO.parse("10926-26'000003'1") == T("10926/26", "000003", 1)          # Serbian layout signs
    assert SO.parse("010926/26-0EXT1") == T("10926/26", "EXT1", 0)
    assert SO.parse("10926/26-EXT2-1") == T("10926/26", "EXT2", 1)
    # every printed label reads back as itself
    for lab in labels.slide_labels("1234/26", [labels.SlideSpec("000002", "HE", 2)]) + \
            labels.cassette_labels("1234/26", ["000001", "EXT1"]):
        t = SO.parse(lab.payload())
        assert (t.case, t.code, t.slide) == (lab.case_number, lab.code, lab.slide)


def test_parse_case_codes_and_typed_numbers():
    T = SO.Target
    assert SO.parse("1234/26") == T("1234/26")
    assert SO.parse(" 01234-26 ") == T("1234/26")
    assert SO.parse("1234/26 2") == T("1234/26", "000002")                       # typed: case and cassette
    assert SO.parse("1234/26 kalup 3") == T("1234/26", "000003")
    assert SO.parse("1234/26 E1") == T("1234/26", "EXT1")
    assert SO.parse("11123-11128/26") == T("11123/26")                          # a typed range: its first number
    for bad in ("", "   ", "abc", "0/26", "15001/26-000001", "1234", "12/26/1/2/3"):
        assert SO.parse(bad) is None, bad


def test_target_texts():
    assert SO.Target("1234/26").what() == "1234/26"
    assert SO.Target("1234/26", "000002", 1).what() == "1234/26, kalup 2, pločica 1"
    assert SO.Target("1234/26", "EXT1").what() == "1234/26, EXT1"
    assert SO.Target("1234/26", "000002").block_number() == 2 and SO.Target("1/26", "EXT1").block_number() is None


def test_block_and_order_matching():
    assert SO.block_matches("2", "000002") and SO.block_matches("000002", "000002")
    assert SO.block_matches("1, 2", "000002") and SO.block_matches("EXT1", "EXT1")
    assert not SO.block_matches("A2", "000002") and not SO.block_matches("12", "000002")
    assert not SO.block_matches("", "000002") and not SO.block_matches("2", None)
    t = SO.Target("112/26", "000001")
    assert SO.order_matches({"case_number": "110-114/26", "num": ""}, t)          # a number of the range
    assert SO.order_matches({"case_number": "110-114/26", "num": "112/26"}, t)
    assert not SO.order_matches({"case_number": "110-114/26", "num": "113/26"}, t)   # another number's block
    assert not SO.order_matches({"case_number": "1112/26"}, t)


def test_readings_and_cassette_key_lines():
    assert SO.text_names("10741/26 000001", "10741/26") and SO.text_names("x 010741-26", "10741/26")
    assert not SO.text_names("10741/26", "741/26") and not SO.text_names("", "741/26")
    key = "1 – rub resekcije\n2 – tumor\nKalup 3: limfni čvorovi\n12 – ostalo\nEXT1 ex tempore"
    assert key[SO.cassette_line(key, "000002"):].startswith("2 – tumor")
    assert key[SO.cassette_line(key, "000003"):].startswith("Kalup 3")
    assert key[SO.cassette_line(key, "000012"):].startswith("12 –")
    assert key[SO.cassette_line(key, "EXT1"):].startswith("EXT1")
    assert SO.cassette_line(key, "000004") == -1 and SO.cassette_line("", "000001") == -1


# ---------------------------------------------------------------- the scanner burst

def _burst(det, text, t0=100.0, gap=0.004):
    t, eaten = t0, []
    det.back = []
    for ch in text:
        t += gap
        eaten.append(det.feed(ch, t))
        det.back += det.released
        if not eaten[-1]:                     # passed straight through (RO5a: a digit right after another key)
            det.back.append(C.Key(ch, t))
    t += gap
    eaten.append(det.feed("", t, enter=True))
    det.back += det.released
    return eaten


def test_detector_takes_label_payloads():
    for raw, out in (("10926/26-000001-2", "10926/26-000001-2"), ("10926-26'000001", "10926/26-000001"),
                     ("10926/26-EXT1", "10926/26-EXT1"), ("010926/26-0EXT1-1", "10926/26-EXT1-1"),
                     ("1234/26", "1234/26")):
        det = C.ScanDetector()
        eaten = _burst(det, raw)
        assert all(eaten) and det.scanned == out and det.back == [], raw


def test_detector_gives_back_what_is_not_a_label():
    for raw in ("10926/26-000001-2x", "10926/26-A1", "10926/26--", "10926/26-000001-2222"):
        det = C.ScanDetector()
        _burst(det, raw)
        back = "".join(k.text for k in det.back + det.flush())
        assert det.scanned is None and back == raw, raw          # every key comes back, in order


# ---------------------------------------------------------------- the reporting window

@pytest.fixture()
def win(qapp, tmp_path, monkeypatch, protocols):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox
    import sinoptik.ui.main_window as MW
    from sinoptik.db import CaseDB
    db = CaseDB(tmp_path / "s.db", protocols)
    for n in ("1234/26", "110-114/26"):
        db.save(None, {"case_number": n, "patient_id": "HID-1"}, protocols["stomach"], {}, "tekst", "draft")
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.No)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: asked.append(a[2]))
    w = MW.MainWindow(protocols, db)
    w.settings = QSettings(str(tmp_path / "t.ini"), QSettings.IniFormat)
    yield w, db, asked
    w.dirty = False
    w.close()


def _status(w):
    return w.statusBar().currentMessage()


def test_the_field_is_always_visible_with_ctrl_k(win, qapp):
    from PySide6.QtTest import QTest
    w, db, asked = win
    assert w.scan_kind == "main" and w.scan_field.placeholderText() == "Skeniraj ili upiši broj"
    w.show()
    qapp.processEvents()
    assert w.scan_field.isVisible()
    w.activateWindow()
    QTest.qWaitForWindowActive(w)
    w.f_case.setFocus()
    qapp.processEvents()
    QTest.keyClick(qapp.focusWidget(), "K", __import__("PySide6.QtCore", fromlist=["Qt"]).Qt.ControlModifier)
    qapp.processEvents()
    assert qapp.focusWidget() is w.scan_field


def test_label_scan_opens_the_case(win):
    from sinoptik.ui import scan_open as U
    w, db, asked = win
    U.deliver(w, "1234/26-000002-1", ask=False)
    assert w.f_case.text() == "1234/26" and asked == []
    assert "1234/26" in _status(w) and "kalup 2" in _status(w)
    U.deliver(w, "112/26-000001", ask=False)                       # a range case by any of its numbers
    assert w.f_case.text() == "110-114/26"
    U.deliver(w, "1234/26-000001", ask=True)                       # active user: asked first, default No
    assert asked[-1] == "Skeniran je kod za slučaj 1234/26. Otvoriti ga?" and w.f_case.text() == "110-114/26"


def test_unknown_or_forbidden_label_is_one_quiet_line(win, monkeypatch):
    from sinoptik.ui import scan_open as U
    w, db, asked = win
    count = len(db.search())
    U.deliver(w, "555/26-000001-1", ask=False)
    assert asked == [] and _status(w) == "Nije pronađen slučaj za „555/26-000001-1”." and len(db.search()) == count
    U.deliver(w, "nešto", ask=False, typed=True)
    assert asked == [] and _status(w).startswith("Nije pronađen slučaj za „nešto”")
    monkeypatch.setattr(U, "opens_case", lambda user, case: False)  # a case the user may not open by hand
    U.deliver(w, "1234/26-000001", ask=False)
    assert asked == [] and w.case_id is None and _status(w).startswith("Nije pronađen slučaj")


def test_typed_number_opens_without_asking_and_never_offers_a_new_case(win):
    w, db, asked = win
    w.scan_field.setText("1234/26")
    w.scan_field.go()
    assert w.f_case.text() == "1234/26" and asked == [] and w.scan_field.text() == ""
    w.scan_field.setText("999/26")
    w.scan_field.go()
    assert asked == [] and w.f_case.text() == "1234/26" and _status(w).startswith("Nije pronađen")


@pytest.mark.parametrize("code", ["IMG-1234/26", "IMG'1234-26", "ИМГ'1234-26", "GIN-1234/26", "NM-1234/26"])
def test_an_order_code_never_opens_its_ph_twin(win, monkeypatch, code):
    """RO5a (code review 2): the order sheet's code IMG-1234/26 is not PH 1234/26 (another patient's case)."""
    from sinoptik import casenum
    from sinoptik.ui import scan_open as U
    w, db, asked = win
    count = len(db.search())
    w.scan_field.setText(code)                                    # typed, or scanned into the field
    w.scan_field.go()
    U.deliver(w, code, ask=False)                                 # or delivered as a scan
    assert w.case_id is None and w.f_case.text() == "" and asked == [] and len(db.search()) == count
    assert _status(w) == casenum.ORDER_REFUSED.format(number=casenum.order_number(code))
    marked = []                                                   # the lab and Skener boards mark nothing either
    monkeypatch.setattr(U, "find_on_board", lambda *a: marked.append(a))
    monkeypatch.setattr(U, "find_on_scanner", lambda *a: marked.append(a))
    for kind in ("lab", "skener"):
        monkeypatch.setattr(w, "scan_kind", kind)
        U.deliver(w, code, ask=False, typed=True)
    assert marked == []


def test_case_code_scan_keeps_v042(win):
    from sinoptik.ui import scan_open as U
    w, db, asked = win
    U.deliver(w, "555/26", ask=False)                              # the grossing sheet's code: v0.42 offer
    assert asked[-1] == "Slučaj 555/26 ne postoji. Započeti novi slučaj sa tim brojem?"


def test_label_selects_the_slide_of_its_cassette(win, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QListWidgetItem
    from sinoptik import slides as S
    from sinoptik.ui import scan_open as U
    w, db, asked = win
    U.deliver(w, "1234/26", ask=False, typed=True)
    panel = w.slide_panel
    panel.view.clear()
    panel._slides, panel._maybe, panel._et = {}, {"f-maybe"}, set()
    for folder, case, code in (("f-maybe", "1234/26", "000002"), ("f1", "1234/26", "000001"),
                               ("f2", "1234/26", "000002"), ("f3", "1234/26", "000002")):
        panel._slides[folder] = S.Slide(folder, None, None, case, code, "ocr")
        li = QListWidgetItem(folder)
        li.setData(Qt.UserRole, folder)
        panel.view.addItem(li)
    assert U.select_slide(w, SO.Target("1234/26", "000002", 1))
    assert panel.view.currentItem().data(Qt.UserRole) == "f2"        # the first sure slide of kalup 2
    assert not U.select_slide(w, SO.Target("1234/26", "000007"))
    assert "nema preparata" in _status(w)


def test_grossing_puts_the_cursor_on_the_cassette_line(win, qapp):
    from PySide6.QtTest import QTest
    from sinoptik.ui import scan_open as U
    w, db, asked = win
    U.deliver(w, "1234/26", ask=False, typed=True)
    box = w.form.widget_for("gross_cassettes")
    if box is None:                                                # the protocol has no cassette key
        pytest.fail("stomach has no Ključ kaseta")
    w.show()
    QTest.qWaitForWindowExposed(w)
    box.edit.setPlainText("1 – rub\n2 – tumor\n3 – limfni čvorovi")
    # the typing's own preview refresh (150 ms timer) is done now, as it is long before a real scan: left
    # pending, it overwrites the scan's status line whenever the events below take longer than 150 ms (e.g. the
    # spell check dictionaries start loading when the cursor enters the field)
    w._preview_timer.stop()
    w.update_preview()
    w.grossing = True
    U.deliver(w, "1234/26-000002", ask=False)
    qapp.processEvents()
    assert box.edit.textCursor().selectedText() == "2 – tumor"
    assert _status(w) == "Slučaj 1234/26, kalup 2 – Ključ kaseta."
    w.grossing = False


# ---------------------------------------------------------------- the filter answers the boards too

def test_filter_listens_to_boards_but_not_to_fields_that_take_scans(qapp):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLineEdit, QMainWindow, QVBoxLayout, QWidget
    from sinoptik.ui import casecode as CU
    from sinoptik.ui import scan_open as U
    w = QMainWindow()
    got = []
    w.columns = {}
    U.install(w, "lab")
    central = QWidget()
    own = QLineEdit()
    own.setProperty("takesScans", True)
    other = QLineEdit()
    lay = QVBoxLayout(central)
    lay.addWidget(own)
    lay.addWidget(other)
    w.setCentralWidget(central)
    w.show()
    w.activateWindow()
    QTest.qWaitForWindowActive(w)
    f = CU.ScanFilter(None, lambda n, ask: got.append(n))
    qapp.installEventFilter(f)

    class Clock:
        t = 500.0

        def __call__(self):
            return self.t
    clock = Clock()
    f.clock = clock

    def scan(target, text):
        for ch in text + "\n":
            clock.t += 0.004
            if ch == "\n":
                ev = QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier, "\r")
            else:
                ev = QKeyEvent(QEvent.KeyPress, Qt.Key(ord(ch.upper())) if ch.isalnum() else Qt.Key_Minus,
                               Qt.NoModifier, ch)
            qapp.sendEvent(target, ev)
        QTest.qWait(20)
    try:
        other.setFocus()
        qapp.processEvents()
        assert f.listening()
        scan(other, "1234/26-000002-1")
        assert got == ["1234/26-000002-1"] and other.text() == ""
        own.setFocus()
        qapp.processEvents()
        assert not f.listening()
        scan(own, "1234/26-000002-1")
        assert got == ["1234/26-000002-1"] and own.text() == "1234/26-000002-1"   # the field got it as typed
    finally:
        qapp.removeEventFilter(f)
        w.close()


# ---------------------------------------------------------------- the laboratory board and the Skener board

@pytest.fixture(scope="module")
def base(protocols, tmp_path_factory):
    return LS.template(tmp_path_factory.mktemp("scan") / "base.db", protocols)


def test_board_marks_the_cards_of_the_block(qapp, base, protocols, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from sinoptik.ui import scan_open as U
    from sinoptik.ui.lab_window import LabWindow
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    db, u = LS.fresh(base, tmp_path, protocols)
    case = {"case_id": None, "case_number": "1234/26", "patient_id": "0099", "organ": "Želudac",
            "pathologist": "dr Petar Petrović", "pathologist_user": "pat"}
    rng = dict(case, case_number="110-114/26")
    b2 = LS.order(db, u["pat"], LS.LEVELS, case=case, block="2", levels=2)
    a1 = LS.order(db, u["pat"], LS.LEVELS, case=case, block="A1", levels=2)
    r112 = LS.order(db, u["pat"], LS.LEVELS, case=rng, block="1", levels=2, num="112/26")
    r113 = LS.order(db, u["pat"], LS.LEVELS, case=rng, block="1", levels=2, num="113/26")
    w = LabWindow(db, u["his"], standalone=False)
    try:
        assert w.scan_kind == "lab" and w.done_number.property("takesScans")
        ids = lambda cards: sorted(c.order["id"] for c in cards)            # noqa: E731
        assert ids(U.find_on_board(w, SO.Target("1234/26", "000002", 1), "x")) == [b2]
        assert ids(U.find_on_board(w, SO.Target("1234/26", "000005"), "x")) == sorted([b2, a1])   # no such block
        found = U.find_on_board(w, SO.Target("112/26", "000001"), "x")
        assert ids(found) == [r112] and found[0].property("found") is True
        assert w.statusBar().currentMessage() == "112/26, kalup 1: 1 kartica na tabli."
        assert U.find_on_board(w, SO.Target("999/26", "000001"), "999/26-000001") == []
        assert w.statusBar().currentMessage() == "Nije pronađen slučaj za „999/26-000001”."
        assert r113
    finally:
        w.close()
        db.conn.close()


def test_cards_word():
    from sinoptik.ui import scan_open as U
    assert [U.cards_word(n) for n in (1, 2, 4, 5, 11, 12, 21, 22)] == [
        "1 kartica", "2 kartice", "4 kartice", "5 kartica", "11 kartica", "12 kartica", "21 kartica", "22 kartice"]


def test_skener_board_only_marks_never_assigns(qapp):
    from PySide6.QtWidgets import QFrame, QMainWindow, QScrollArea
    from sinoptik.ui import scan_open as U
    w = QMainWindow()
    w.scroll = QScrollArea()
    w.cards = {}
    for folder, readings in (("s1", {"a": "10741/26 000001", "b": None, "c": ""}),
                             ("s2", {"a": "10744/26", "b": "", "c": ""})):
        c = QFrame()
        c.setObjectName("labCard")
        c.order = {"folder": folder, "readings": readings}
        w.cards[folder] = c
    try:
        found = U.find_on_scanner(w, SO.Target("10741/26", "000001", 1), "x")
        assert [c.order["folder"] for c in found] == ["s1"] and found[0].property("found") is True
        assert "case_number" not in found[0].order
        assert U.find_on_scanner(w, SO.Target("1/26"), "1/26") == []
        assert w.statusBar().currentMessage() == "Nije pronađen slučaj za „1/26”."
    finally:
        w.close()
