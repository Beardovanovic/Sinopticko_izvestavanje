"""Second code review, fix group 6, third A: an order's code is never a case number (RO5a), a scan never counts as
a wrong password (RC1), Enter presses one button once (ENT1), the bug-report export removes order numbers and the
missed forms of case numbers (BR2S), an old cut conclusion can be changed (KZ1), ASCII digits only (NUM1).

Since v0.157.0 the bar code of an order sheet and its container sticker holds the ORDER number (IMG-0042/26,
GIN-0007/26, NM-0012/26). Order numbers are small running numbers per year like PH numbers, so nearly every one has
a PH twin; every place that reads a case number asks casenum.order_number first. Made-up data only."""
import os
from datetime import date

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import casecode as C  # noqa: E402
from sinoptik import casenum  # noqa: E402
from sinoptik import imaging_orders as O  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402

from tests.test_imaging import PW, _users  # noqa: E402
from tests.test_imaging_orders import _core, _saved  # noqa: E402

# what the scanner types for IMG-0042/26 on each keyboard layout of the hospital PCs
LAYOUTS = {"english": "IMG-0042/26", "serbian latin": "IMG'0042-26", "serbian cyrillic": "ИМГ'0042-26"}
ORDER_FORMS = [
    ("IMG-0042/26", "IMG-0042/26"), ("IMG'0042-26", "IMG-0042/26"), ("ИМГ'0042-26", "IMG-0042/26"),
    ("img 42/26", "IMG-0042/26"), ("IMG-0042/2026", "IMG-0042/26"), (" IMG - 0042 / 26 ", "IMG-0042/26"),
    ("GIN-0007/26", "GIN-0007/26"), ("ГИН'0007-26", "GIN-0007/26"), ("gin 7/26", "GIN-0007/26"),
    ("NM-0012/26", "NM-0012/26"), ("НМ'0012-26", "NM-0012/26"), ("nm-12-26", "NM-0012/26"),
]
NOT_ORDERS = ["1234/26", "C-1234/26", "PH 160/26", "110-114/26", "IMG_1234.JPG", "IMG", "104242", "XYZ-1/26",
              "10926/26-000001-2", "", None]


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def protocols():
    import lab_support as LS
    from sinoptik.engine import load_all
    return load_all(LS.ROOT / "protocols")


@pytest.fixture
def db(tmp_path):
    d = CaseDB(tmp_path / "guard.db", {})
    yield d
    d.conn.close()


# ---------------------------------------------------------------- RO5a: the one classifier
@pytest.mark.parametrize("typed, number", ORDER_FORMS)
def test_order_numbers_in_every_layout_are_recognised(typed, number):
    assert casenum.order_number(typed) == number
    assert casenum.parse(typed) is None and casenum.case_numbers(typed) == [] and casenum.first_key(typed) == ""
    k, why = casenum.check(typed)
    assert k is None and why == casenum.ORDER_REFUSED.format(number=number)
    assert "broj uputnice" in why and "prijem uputnica" in why


@pytest.mark.parametrize("text", NOT_ORDERS)
def test_case_numbers_and_other_texts_are_no_orders(text):
    assert casenum.order_number(text) is None and casenum.order_refusal(text) == ""


def test_case_numbers_are_read_as_before():
    assert casenum.parse("C-1234/26") == casenum.CaseNo(1234, 1234, 2026)       # letters before a PH number: as today
    assert casenum.parse("1234-26") == casenum.CaseNo(1234, 1234, 2026)
    assert casenum.check("110-114/26")[0].text() == "110-114/26"


def test_the_prefixes_come_from_the_order_source_registry():
    from sinoptik import order_sources as S
    assert set(S.order_prefixes()) == {"IMG", "NM", "GIN"}
    assert casenum.order_number("XQ-0001/26") is None
    S.register(S.Source(key="test_xq", name="Probni izvor", order_table="xq_orders", store=lambda c: None,
                        prefixes=("xq",)))
    try:                                                # a future order type needs no change in casenum
        assert casenum.order_number("XQ-0001/26") == "XQ-0001/26" and casenum.parse("XQ-0001/26") is None
        assert casenum.order_number("ЏЉ'1-26") == "XQ-0001/26"           # the same keys on the Cyrillic layout
    finally:
        S.unregister("test_xq")
    assert casenum.order_number("XQ-0001/26") is None


def test_the_ph_letter_prefixes_are_one_constant(monkeypatch):
    from sinoptik import photos
    assert casenum.PH_LETTER_PREFIXES == frozenset({"C"})          # Bojan 24 Dec 2026: only C (test_ph_letters.py)
    monkeypatch.setattr(casenum, "PH_LETTER_PREFIXES", None)          # None: any one to three letters, as until v0.159.0
    assert casenum.parse("AB-12/26") is not None
    monkeypatch.setattr(casenum, "PH_LETTER_PREFIXES", frozenset({"C"}))
    assert casenum.parse("C-1234/26") is not None and casenum.parse("c 1234/26") is not None
    assert casenum.parse("AB-1234/26") is None and casenum.parse("1234/26") is not None
    assert photos.parse_case_number("C-1234/26") is not None and photos.parse_case_number("AB-1234/26") is None
    monkeypatch.setattr(casenum, "PH_LETTER_PREFIXES", frozenset())
    assert casenum.parse("C-1234/26") is None and casenum.parse("1234/26") is not None


# ---------------------------------------------------------------- RO5a: every reader of case numbers
@pytest.mark.parametrize("layout", LAYOUTS)
def test_no_reader_of_case_numbers_takes_an_order_code(db, protocols, layout):
    from sinoptik import archive, case_lookup, photos, scan_open, slides
    from sinoptik import track as T
    from sinoptik.ui.photo_suggestions import number_from
    code = LAYOUTS[layout]
    db.save(None, {"case_number": "42/26", "patient_id": "111111"}, protocols["stomach"], {}, "", "draft")  # PH twin
    assert case_lookup.find(db.conn, "42/26") is not None
    message = casenum.ORDER_REFUSED.format(number="IMG-0042/26")
    assert scan_open.parse(code) is None and scan_open.refusal(code) == message
    assert case_lookup.find(db.conn, code) is None and case_lookup.not_found(code) == message
    assert case_lookup.not_found("555/26").startswith("Slučaj 555/26 ne postoji")
    with pytest.raises(T.TrackError, match="broj uputnice"):
        T.parse(code)
    with pytest.raises(archive.ArchiveError) as e:
        archive.parse_scan(code)
    assert str(e.value) == message and "samo broj slučaja" not in str(e.value)
    with pytest.raises(archive.ArchiveError, match="broj uputnice"):
        archive.norm_case(code)
    assert photos.parse_case_number(code) is None and photos.folder_name(code) is None
    assert slides.normalise_case(code) is None
    assert C.case_of_code(code) is None and C.parse_scan(code) is None
    assert number_from(code) == (None, message)


def test_a_tracking_scan_of_an_order_code_records_nothing(db):
    from sinoptik import track as T
    T.create(db.conn)
    before = db.conn.execute("SELECT COUNT(*) FROM track_scans").fetchone()[0] \
        if db.conn.execute("SELECT 1 FROM sqlite_master WHERE name='track_scans'").fetchone() else 0
    with pytest.raises(T.TrackError, match="Ništa nije zapisano"):
        T.parse("IMG-0042/26")
    after = db.conn.execute("SELECT COUNT(*) FROM track_scans").fetchone()[0] \
        if db.conn.execute("SELECT 1 FROM sqlite_master WHERE name='track_scans'").fetchone() else 0
    assert before == after


# ---------------------------------------------------------------- RO5a: the scanner burst (one barcode logic)
def _run(det, keys):
    """keys: (text, t, enter). Returns (what reaches the program in order, scans)."""
    out, scans = [], []
    for text, t, enter in keys:
        for k in det.flush_due(t):
            out.append(k.text)
        eat = det.feed(text, t, enter=enter, payload=None)
        out += [k.text for k in det.released]
        if det.scanned:
            scans.append(det.scanned)
            det.scanned = None
        elif not eat:
            out.append("⏎" if enter else text)
    out += [k.text for k in det.flush()]
    return out, scans


def _typed(text, start=0.0, gap=0.005, enter=True):
    keys, t = [], start
    for ch in text:
        keys.append((ch, t, False))
        t += gap
    if enter:
        keys.append(("", t, True))
    return keys


@pytest.mark.parametrize("layout", LAYOUTS)
def test_a_scanned_order_code_is_no_case_code_burst(layout):
    """The scanner types the letters first (they reach the focused field), then '0042/26' + Enter at the same
    speed: before RO5a those digits were taken as the case code of PH 42/26."""
    code = LAYOUTS[layout]
    for gap in (0.002, 0.005, 0.02, 0.045):
        out, scans = _run(C.ScanDetector(), _typed(code, gap=gap))
        assert scans == [] and out == list(code) + ["⏎"], (code, gap)


@pytest.mark.parametrize("raw, scanned", [
    ("1234/26", "1234/26"),                  # English layout
    ("1234-26", "1234/26"),                  # Serbian Latin and Cyrillic: the scanner's "/" arrives as "-"
    ("10926/26-000001-2", "10926/26-000001-2"),
    ("10926-26'000001'2", "10926/26-000001-2"),
])
def test_case_codes_and_labels_still_scan_on_every_layout(raw, scanned):
    for gap in (0.002, 0.005, 0.045):
        out, scans = _run(C.ScanDetector(), _typed(raw, gap=gap))
        assert out == [] and scans == [scanned], (raw, gap)
    det = C.ScanDetector()                   # two scans one after the other, a moment apart
    keys = _typed(raw) + _typed(raw, start=1.0)
    out, scans = _run(det, keys)
    assert out == [] and scans == [scanned, scanned]


def test_a_case_code_scanned_after_typing_still_opens():
    keys = _typed("napomena ", gap=0.15, enter=False) + _typed("1234/26", start=2.0)
    out, scans = _run(C.ScanDetector(), keys)
    assert scans == ["1234/26"] and out == list("napomena ")


def test_a_fast_human_typist_is_not_affected():
    for text in ("IMG-0042/26", "ab 1234/26", "1234/26", "pacijent 12"):
        keys = _typed(text, gap=0.07)          # just over the scanner gap: a quick typist
        out, scans = _run(C.ScanDetector(), keys)
        assert scans == [] and out == list(text) + ["⏎"], text
    keys = _typed("ab", gap=0.07, enter=False) + _typed("12", start=0.14 + 0.03, gap=0.07, enter=False)
    out, scans = _run(C.ScanDetector(), keys)  # a digit typed right after a letter: through, in order
    assert scans == [] and out == list("ab12")


# ---------------------------------------------------------------- RC1: the reception dialogs and the password
def _fails(db):
    return tuple(db.conn.execute("SELECT failed_attempts, locked_until FROM users WHERE username='teh'").fetchone())


def test_an_empty_password_is_never_a_failed_attempt(db):
    from sinoptik.auth import EMPTY_PASSWORD, MAX_ATTEMPTS, AuthError
    _users(db)
    for _ in range(MAX_ATTEMPTS + 2):
        with pytest.raises(AuthError) as e:
            db.users.authenticate("teh", "")
        assert str(e.value) == EMPTY_PASSWORD
    assert _fails(db) == (0, None)
    assert db.users.authenticate("teh", PW).username == "teh"
    with pytest.raises(AuthError, match="Pogrešno"):
        db.users.authenticate("teh", "pogresna")
    assert _fails(db)[0] == 1                  # a wrong password still counts


def test_the_store_refuses_an_empty_password_without_counting(db):
    u = _users(db)
    r = _saved(db, u)
    s = O.OrderStore(db.conn)
    a = s.save(_core(s, r, taken_at="2026-11-29T09:38", formalin_at="2026-11-29T09:40"), u["rad"])
    for _ in range(6):
        with pytest.raises(O.OrderError, match="Upišite lozinku"):
            s.receive(a["id"], db.users, "teh", "", 4)
    assert _fails(db) == (0, None) and s.get(a["id"])["stage"] == "biopsied"


def test_scans_with_enter_in_the_reception_dialog_never_lock_the_account(db, qapp):
    """Real key presses: the scanner types the order code and Enter into the field."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from sinoptik.ui import imaging_orders as OU
    u = _users(db)
    r = _saved(db, u)
    s = O.OrderStore(db.conn)
    orders = [s.save(_core(s, r, n, taken_at="2026-11-29T09:38", formalin_at="2026-11-29T09:40"), u["rad"])
              for n in (1, 2, 1)]
    d = OU.ReceiveDialog(db, u["teh"])
    try:
        d.show()
        qapp.processEvents()
        assert not d.ok.isDefault()
        for o in orders + orders[:2]:              # five scans before the password is typed
            d.pid.setFocus()
            d.pid.clear()
            QTest.keyClicks(d.pid, o["number"])
            QTest.keyClick(d.pid, Qt.Key_Return)
            qapp.processEvents()
            assert d.current()["id"] == o["id"] and "Pogrešno" not in d.result.text()
        assert _fails(db) == (0, None) and all(s.get(o["id"])["stage"] == "biopsied" for o in orders)
        d.ok.click()                               # a click without a password: a hint, no attempt
        assert d.result.text() == "Upišite lozinku za prijavu da biste potvrdili prijem." and _fails(db) == (0, None)
        d.password.setFocus()
        QTest.keyClicks(d.password, PW)
        assert d.ok.isDefault()                    # now Enter confirms
        QTest.keyClick(d.password, Qt.Key_Return)  # once: the success text stays
        qapp.processEvents()
        done = orders[1]
        assert s.get(done["id"])["stage"] == "received" and len(d.received) == 1
        assert d.result.text().startswith("Lozinka potvrđena: Tea") and not d.ok.isDefault()
        assert _fails(db) == (0, None)
    finally:
        d.deleteLater()


# ---------------------------------------------------------------- ENT1: Enter in search fields
def test_enter_in_the_teaching_search_does_not_reveal_the_diagnosis(db, qapp, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from sinoptik.ui import teaching as TU
    u = _users(db)
    monkeypatch.setattr(TU.CollectionWindow, "reload", lambda self, *a, **k: None)   # the quiz entry stays open
    w = TU.CollectionWindow(db, {}, u["admin"])
    try:
        shown = []
        w.b_show.clicked.connect(lambda *_a: shown.append("click"))
        w.show()
        qapp.processEvents()
        w.search.setFocus()
        QTest.keyClicks(w.search, "adeno")
        w.b_show.setEnabled(True)                  # the quiz: an entry with its diagnosis hidden is open
        QTest.keyClick(w.search, Qt.Key_Return)
        qapp.processEvents()
        assert shown == [] and w.isVisible()
    finally:
        w.close()
        w.deleteLater()


def test_enter_in_the_search_window_searches_once(db, qapp, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from sinoptik.ui.search import SearchWindow
    runs = []
    monkeypatch.setattr(SearchWindow, "run", lambda self, *a: runs.append(1))
    w = SearchWindow(db, {})
    try:
        w.show()
        qapp.processEvents()
        w.text.setFocus()
        QTest.keyClicks(w.text, "adeno")
        QTest.keyClick(w.text, Qt.Key_Return)
        qapp.processEvents()
        assert runs == [1]
    finally:
        w.close()
        w.deleteLater()


# ---------------------------------------------------------------- BR2S: the bug-report export
@pytest.mark.parametrize("text, kept", [
    ("Slučaj PH-160/26 se ne otvara", "Slučaj PH-"),
    ("D:/Makro/160-26/slika.jpg", "D:/Makro/"),
    ("file:///D:/Makro/160-26/slika.jpg", "file:///D:/Makro/"),
    ("//SERVER/Preparati/11123-11128_26/x.svs", "//SERVER/Preparati/"),
    (r"D:\Makro\160-26\slika.jpg", "D:\\Makro\\"),
    ("uputnica IMG-0042/26", "uputnica "),
    ("uputnice GIN-0007/26 i NM 12/26", "uputnice "),
    ("ID pacijenta: 1042421", "ID pacijenta: "),
])
def test_the_bug_report_export_removes_order_numbers_and_the_missed_forms(text, kept):
    from sinoptik import bugreport as B
    out = B.scrub(text)
    assert B.REMOVED in out and out.startswith(kept)
    for secret in ("160", "11123", "0042", "0007", "1042421", " 12/26"):
        assert secret not in out, (text, out)


@pytest.mark.parametrize("text", ["2026-12-23 10:11:12", "23/12/2026", "verzija 0.156.0",
                                  'File "C:\\BRPIS\\sinoptik\\ui\\main_window.py", line 1624', "IMGX 12"])
def test_dates_versions_and_tracebacks_stay(text):
    from sinoptik import bugreport as B
    assert B.scrub(text) == text


# ---------------------------------------------------------------- KZ1 and NUM1
def test_an_old_cut_conclusion_can_be_changed(db, protocols):
    from sinoptik import konzilijum as K
    u = _users(db)
    K.create(db.conn)
    cid = db.save(None, {"case_number": "77/26", "patient_id": "111111"}, protocols["stomach"], {}, "", "draft")
    bid = K.add_board(db.conn, "Konzilijum za dojku", u["admin"])
    K.add_case(db.conn, cid, bid, date.today().isoformat(), "Pitanje", u["pat"])
    eid = K.case_entries(db.conn, cid)[0]["id"]
    old = ("reč " * 600)[:K.MAX_CONCLUSION]    # cut at the limit just after a blank by the code before v0.157.0
    assert old.endswith(" ")
    with db.conn:
        db.conn.execute("UPDATE konz_entries SET conclusion=? WHERE id=?", (old, eid))
    seen = K.entry(db.conn, eid)["conclusion"]
    assert K.set_conclusion(db.conn, eid, "Novi zaključak.", u["pat"], expected=seen) is True
    assert K.entry(db.conn, eid)["conclusion"] == "Novi zaključak."
    with pytest.raises(K.KonzConflict):        # the guard itself still works
        K.set_conclusion(db.conn, eid, "Treći.", u["pat"], expected=seen)


@pytest.mark.parametrize("text, value", [("12", 12.0), ("12,5", 12.5), ("-3", -3.0), (".5", 0.5), ("١٢", None),
                                         ("１２", None), ("۱۲", None), ("nan", None), ("1e3", None)])
def test_numbers_take_ascii_digits_only(text, value):
    from sinoptik import imaging
    assert imaging.number(text) == value
    assert imaging.size_mm(text) == (value if value is not None and value > 0 else None)
