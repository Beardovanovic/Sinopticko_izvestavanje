"""Only C before a PH number (Bojan, 24 Dec 2026; code review 2, RO5a question 1), and the dictation model's memory
freed on the window's thread (GC1, found by the CI thread).

Until v0.159.0 casenum took any one to three letters before a PH number ('AB-1234/26' was PH 1234/26). Bojan: letters
are used in his department, and the one he named is C. So wherever a PH number is typed or scanned only C (upper or
lower case, also as the Cyrillic key of C) may stand before it; other letters are refused with a message and never
open a case. A case saved earlier with other letters still opens, shows and saves. Made-up data only."""
import os
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lab_support as LS  # noqa: E402
from sinoptik import casenum  # noqa: E402
from sinoptik.db import CaseDB  # noqa: E402
from sinoptik.engine import load_all  # noqa: E402

ALLOWED = ["C-1234/26", "c-1234/26", "C 1234/26", "C1234/26", "c1234-26", "C-01234/2026", " C - 1234 / 26 ",
           "C'1234-26",                 # a scanner typing C-1234/26 through the Serbian Latin layout
           "Ц-1234/26", "ц1234-26"]      # the key of C on the Serbian Cyrillic layout
REFUSED = ["AB-1234/26", "X-1234/26", "x 1234/26", "ABC1234/26", "S-1234/26", "С-1234/26",   # С: the Cyrillic S key
           "PH-1234/26", "CC-1234/26", "X'1234-26"]


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def protocols():
    return load_all(LS.ROOT / "protocols")


@pytest.fixture
def db(tmp_path, protocols):
    d = CaseDB(tmp_path / "letters.db", protocols)
    yield d
    d.conn.close()


# ---------------------------------------------------------------- casenum: the one place
def test_only_c_is_allowed_and_it_is_one_constant():
    assert casenum.PH_LETTER_PREFIXES == frozenset({"C"})
    assert casenum.allowed_letters_text() == "C"


@pytest.mark.parametrize("text", ALLOWED)
def test_c_before_a_ph_number_is_read_as_before(text):
    assert casenum.parse(text) == casenum.CaseNo(1234, 1234, 2026)
    k, why = casenum.check(text)
    assert k is not None and k.text() == "1234/26" and why == ""
    assert casenum.refusal(text) == "" and casenum.case_numbers(text) == ["1234/26"]


@pytest.mark.parametrize("text", REFUSED)
def test_other_letters_are_refused_with_a_message(text):
    assert casenum.parse(text) is None and casenum.case_numbers(text) == [] and casenum.first_key(text) == ""
    k, why = casenum.check(text)
    assert k is None and why == casenum.letters_refusal(text) == casenum.refusal(text)
    assert why.startswith(f"„{casenum.tidy(text)}” nije broj slučaja (PH)")
    assert "samo C (npr. C-1234/26)" in why and "nijedno slovo (1234/26)" in why
    assert "citolog" not in why.lower()                # the meaning of C was not stated: no meaning in the text


def test_plain_numbers_ranges_and_order_numbers_are_unchanged():
    assert casenum.check("1234/26")[0].text() == "1234/26" and casenum.check("1234-26")[0].text() == "1234/26"
    assert casenum.check("110-114/26")[0].text() == "110-114/26"
    assert casenum.refusal("1234/26") == casenum.letters_refusal("1234/26") == ""
    for text in ("", "nešto", "IMG_1234.JPG", "10926/26-000001-2", "PH 160"):
        assert casenum.letters_refusal(text) == ""
    order = casenum.ORDER_REFUSED.format(number="IMG-0042/26")        # an order number keeps its own message
    assert casenum.check("IMG-0042/26")[1] == casenum.refusal("IMG-0042/26") == order
    assert casenum.letters_refusal("IMG-0042/26") == ""


def test_the_constant_steers_every_reader(monkeypatch):
    from sinoptik import photos
    monkeypatch.setattr(casenum, "PH_LETTER_PREFIXES", frozenset({"C", "B"}))
    assert casenum.parse("B-12/26") is not None and photos.parse_case_number("B-12/26") is not None
    assert "samo B ili C" in casenum.check("X-12/26")[1]
    monkeypatch.setattr(casenum, "PH_LETTER_PREFIXES", frozenset())
    assert casenum.parse("C-12/26") is None and photos.parse_case_number("C-12/26") is None
    assert "ne pišu slova" in casenum.check("C-12/26")[1]


def test_a_number_saved_before_the_rule_is_still_read_as_saved():
    assert casenum.parse("X-12/26") is None
    assert casenum.parse("X-12/26", saved=True) == casenum.CaseNo(12, 12, 2026)
    assert casenum.check("X-12/26", saved=True)[0].text() == "12/26"
    assert casenum.case_numbers("X-12/26", saved=True) == ["12/26"] and casenum.first_key("X-12/26", saved=True)
    assert casenum.saved_text("X-12/26") == "12/26" and casenum.saved_text("C-12/26") == "C-12/26"
    assert casenum.saved_text("110-114/26") == "110-114/26" and casenum.saved_text("nešto") == "nešto"
    assert casenum.parse("IMG-0042/26", saved=True) is None           # an order number never, also not saved


# ---------------------------------------------------------------- every place a PH number is typed or scanned
@pytest.mark.parametrize("code", ["X-42/26", "AB 42/26", "S-42/26"])
def test_no_reader_takes_other_letters_for_the_ph_twin(db, protocols, code):
    from sinoptik import archive, case_lookup, external, photos, scan_open, slides
    from sinoptik import casecode as CC
    from sinoptik import track as T
    from sinoptik.ui.lab_paper import find_case
    from sinoptik.ui.photo_suggestions import number_from
    db.save(None, {"case_number": "42/26", "patient_id": "111111"}, protocols["stomach"], {}, "", "draft")  # PH twin
    assert case_lookup.find(db.conn, "42/26") is not None and case_lookup.find(db.conn, "C-42/26") is not None
    message = casenum.letters_refusal(code)
    assert message
    assert scan_open.parse(code) is None and scan_open.refusal(code) == message
    assert case_lookup.find(db.conn, code) is None and case_lookup.not_found(code) == message
    with pytest.raises(T.TrackError) as e:
        T.parse(code)
    assert str(e.value).startswith(message) and "Ništa nije zapisano" in str(e.value)
    with pytest.raises(archive.ArchiveError) as e:
        archive.parse_scan(code)
    assert str(e.value) == message
    with pytest.raises(archive.ArchiveError) as e:
        archive.norm_case(code)
    assert str(e.value) == message
    with pytest.raises(T.TrackError):
        T.timeline(db.conn, code)
    assert photos.parse_case_number(code) is None and photos.folder_name(code) is None
    assert slides.normalise_case(code) is None
    assert CC.case_of_code(code) is None and CC.parse_scan(code) is None
    assert number_from(code) == (None, message)
    assert external.check_number(db.conn, code)[1] == message
    assert find_case(db, code) == (None, message)
    assert db.numbered_cases(code) == [] and 1 not in {c["id"] for c in db.quick_search(code)}
    assert scan_open.parse("C-42/26") == scan_open.Target("42/26")     # C still opens it


# ---------------------------------------------------------------- the reporting window
@pytest.fixture
def win(qapp, tmp_path, monkeypatch, protocols):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox
    import sinoptik.ui.main_window as MW
    d = CaseDB(tmp_path / "w.db", protocols)
    pat = d.users.create("pat", "Petar Patolog", "pathologist", "lozinka-1234", title="dr", must_change=False)
    said = []
    for kind in ("warning", "information"):
        monkeypatch.setattr(QMessageBox, kind, lambda *a, **k: said.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: said.append(a[2]) or QMessageBox.Yes)
    monkeypatch.setattr(MW, "confirm_password", lambda *a, **k: True)
    w = MW.MainWindow(protocols, d, pat)
    w.settings = QSettings(str(tmp_path / "t.ini"), QSettings.IniFormat)
    yield w, d, said
    w.dirty = False
    w.close()


def test_the_case_field_refuses_other_letters_and_never_opens_the_twin(win, protocols):
    w, d, said = win
    twin = d.save(None, {"case_number": "42/26", "patient_id": "HID-1"}, protocols["stomach"], {}, "t", "draft",
                  user=w.user)
    w.new_case(ask=False)
    w.f_case.setText("X-42/26")
    w._recall_case()                                     # leaving the field: no „pripada slučaju 42/26” question
    assert w.case_id is None and said == []
    assert w.statusBar().currentMessage() == casenum.letters_refusal("X-42/26")
    assert w._case_number_text() == ""                  # panels and labels see no number
    w.f_pid.setText("HID-2")
    n = d.count()
    assert not w.save("draft") and d.count() == n and said[-1] == casenum.letters_refusal("X-42/26")
    w.f_case.setText("C-42/26")                          # C: the twin's number, so it is offered (as 42/26 is)
    w._recall_case()
    assert w.case_id == twin


def test_the_scan_field_refuses_other_letters(win, protocols):
    from sinoptik.ui import scan_open as U
    w, d, said = win
    d.save(None, {"case_number": "42/26", "patient_id": "HID-1"}, protocols["stomach"], {}, "t", "draft")
    w.scan_field.setText("X-42/26")
    w.scan_field.go()
    assert w.case_id is None and w.statusBar().currentMessage().startswith(casenum.letters_refusal("X-42/26"))
    U.deliver(w, "AB-42/26", ask=False)
    assert w.case_id is None


def test_a_case_saved_with_other_letters_still_opens_shows_and_saves(win, protocols):
    w, d, said = win
    old = d.save(None, {"case_number": "X-12/26", "patient_id": "HID-9"}, protocols["stomach"], {}, "t", "draft",
                 user=w.user)
    assert [tuple(r) for r in d.conn.execute("SELECT year, num FROM case_nums WHERE case_id=?", (old,))] == [(2026, 12)]
    assert old in {c["id"] for c in d.quick_search("12/26")}          # found by its digits in the list
    assert old in {c["id"] for c in d.quick_search("X-12/26")}        # and by the text it was saved with
    w.open_case(old)                                                    # opened from the list
    assert w.case_id == old and w.f_case.text() == "X-12/26"
    assert w._saved_number() and w._case_number_text() == "12/26"
    assert w.photo_panel.case_number == "12/26"
    w.f_pid.setText("HID-10")
    assert w.save("draft") and said == []                              # still saves under its own number
    row = d.get(old)
    assert row["case_number"] == "X-12/26" and row["patient_id"] == "HID-10"
    assert [tuple(r) for r in d.conn.execute("SELECT year, num FROM case_nums WHERE case_id=?", (old,))] == [(2026, 12)]
    w.f_case.setText("Y-12/26")                          # a NEW number with other letters is refused, also here
    assert not w.save("draft") and said[-1] == casenum.letters_refusal("Y-12/26")


def test_a_linked_ex_tempore_case_with_old_letters_shows_its_material_beside_the_regular_case(win, protocols):
    from sinoptik import frozen as F
    from sinoptik.ui import casecode as U
    from sinoptik.ui import photos as P
    w, d, said = win
    p = protocols["stomach"]
    et = d.save(None, {"case_number": "X-12/26", "patient_id": "HID-9", "et_stage": F.STAGE_FINDING}, p,
                {"_ex_tempore": {"active": True, "text": "Benigno."}}, "t", "final", user=w.user)
    main = d.create_linked_case(et, "13/26", p, user=w.user)
    assert d.et_link(main)[1]["case_number"] == "X-12/26"               # stored as it was
    w.open_case(main)
    assert w.case_id == main
    for panel in (w.photo_panel, w.slide_panel):
        assert (panel.case_number, panel.also) == ("13/26", "12/26")
    assert P.also_numbers(w.photo_panel.case_number, w.photo_panel.also) == ["12/26"]
    assert U.tag_numbers(w) == ["13/26", "12/26"]                       # one photo tag per number
    w.open_case(et)                                                     # the ex tempore case shows only its own
    assert (w.photo_panel.case_number, w.photo_panel.also) == ("12/26", "")


def test_an_order_is_linked_to_an_open_case_with_old_letters(win, protocols):
    from sinoptik import order_links as L
    from tests.test_imaging import PW
    from tests.test_order_links import _orders
    w, d, said = win
    rad = d.users.create("rad", "Rada Radiolog", "radiologist", PW, title="dr", must_change=False)
    _store, core, _node, _fna = _orders(d, {"rad": rad})
    old = d.save(None, {"case_number": "X-12/26", "patient_id": "104242"}, protocols["breast_invasive_bx"], {}, "t",
                 "draft", user=w.user)
    w.open_case(old)
    w.refresh_patient_cases()
    assert w.radiology.case_ref == (old, "12/26") == w.nuclear.case_ref
    assert w.radiology.link_order(core), said
    assert "povezano sa slučajem X-12/26" in w.radiology.orders.text()    # shown by the number it was saved with
    assert [r["order_id"] for r in L.links_of_case(d.conn, old)] == [core["id"]]
    w.new_case(ask=False)
    w.f_case.setText("Y-12/26")                                         # newly typed: no number for the panels
    w.refresh_patient_cases()
    assert w.radiology.case_ref == (None, "")


def test_the_archive_lookup_of_a_case_with_old_letters_gets_its_digits(win, protocols, monkeypatch):
    from sinoptik.ui import archive as UA
    w, d, _said = win
    old = d.save(None, {"case_number": "X-12/26", "patient_id": "HID-9"}, protocols["stomach"], {}, "t", "draft",
                 user=w.user)
    asked = []
    monkeypatch.setattr(UA, "open_archive", lambda *a, case_text="", **k: asked.append(case_text))
    UA.open_case_archive(w, old)
    assert asked == ["12/26"]


def test_photos_taken_while_a_case_with_old_letters_is_open_go_to_it(db):
    from sinoptik import photo_assign as PA
    from sinoptik import photo_store as PS
    own = PA.case_keys("12/26")
    assert own and PA.case_keys("X-12/26", saved=True) == PS.activity_keys("X-12/26", None) == own
    assert PA.case_keys("X-12/26") == ()                                # read from a photo: refused, as when typed
    assert PS.start(db.conn, "GROSS-1", "X-12/26", "pat", now=1000.0) is not None
    PS.create(db.conn)
    assert [iv.keys for iv in PS.intervals(db.conn, 0.0, now=1060.0)] == [own]
    with pytest.raises(ValueError):                                     # nobody can file a photo under a typed X-12/26
        PS.decide(db.conn, ["a.jpg"], PS.CHANGED, "X-12/26", "pat")


def test_an_old_ex_tempore_pair_with_other_letters_is_found_by_the_migration(db, protocols):
    from sinoptik import frozen as F
    old = db.save(None, {"case_number": "X-12/26", "patient_id": "HID-9"}, protocols["stomach"], {}, "t", "draft")
    assert F._owners(db.conn, "X-12/26", starts=False) == F._owners(db.conn, "12/26", starts=True) == [old]


# ---------------------------------------------------------------- GC1: dictation frees memory on the window's thread
def _models(tmp_path, monkeypatch):
    from sinoptik import dictation as d
    for name in (d.LIVE_MODEL, d.FINAL_MODEL):
        (tmp_path / name).mkdir()
        (tmp_path / name / "config.json").write_text("{}")
    monkeypatch.setattr(d, "load_whisper", lambda path, device=None, threads=None: (object(), "cpu"))
    monkeypatch.setattr(d, "IDLE_CHECK", 3600.0)
    now = [1000.0]
    m = d.Models(tmp_path, final_name=d.FINAL_MODEL, clock=lambda: now[0], idle_unload=d.IDLE_UNLOAD)
    return m, now


def _unload_in_worker(m, now):
    now[0] += m.idle_unload + 1
    got = []
    t = threading.Thread(target=lambda: got.append(m.unload_if_idle()), name="whisper-idle")
    t.start()
    t.join(10)
    return got


def test_the_idle_unload_never_collects_in_its_worker_thread(qapp, tmp_path, monkeypatch):
    import gc

    from sinoptik.ui import collector
    m, now = _models(tmp_path, monkeypatch)
    m.start()
    assert m.ready.wait(10)
    where = []
    real = gc.collect

    def spy(*a):
        where.append(threading.current_thread().name)
        return real(*a)
    monkeypatch.setattr(gc, "collect", spy)
    was = gc.isenabled()
    c = collector.Collector(qapp, tick_ms=60_000)
    monkeypatch.setitem(collector._STATE, "collector", c)              # the program with a window
    try:
        assert _unload_in_worker(m, now) == [True] and not m.loaded
        assert where == [] and c.full_wanted                          # asked, not collected in „whisper-idle”
        c.last_input = c.last_full = __import__("time").monotonic()   # busy user, full collection not due ...
        c.tick()                                                      # ... the asked one is made at the next tick
        assert where == ["MainThread"] and c.full == 1 and not c.full_wanted
        c.tick()
        assert where == ["MainThread"] and c.full == 1                # once
    finally:
        c.stop()
        c.deleteLater()
    assert gc.isenabled() == was


def test_without_a_window_the_unload_collects_in_place(tmp_path, monkeypatch):
    import gc

    from sinoptik.ui import collector
    monkeypatch.delitem(collector._STATE, "collector", raising=False)
    m, now = _models(tmp_path, monkeypatch)
    m.start()
    assert m.ready.wait(10)
    where = []
    real = gc.collect
    monkeypatch.setattr(gc, "collect", lambda *a: where.append(threading.current_thread().name) or real(*a))
    assert _unload_in_worker(m, now) == [True] and where == ["whisper-idle"]


def test_the_model_comparison_hands_its_collection_to_the_window(qapp, tmp_path, monkeypatch):
    import gc

    from sinoptik import dictation_compare as dc
    from sinoptik.ui import collector
    wav = tmp_path / "a.wav"
    import wave
    with wave.open(str(wav), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(16000)
        f.writeframes(b"\0\0" * 1600)
    sample = dc.Sample("a", wav, "tekst", 0.1)
    monkeypatch.setattr(dc, "load_audio", lambda p: [0.0] * 1600)
    where = []
    real = gc.collect
    monkeypatch.setattr(gc, "collect", lambda *a: where.append(threading.current_thread().name) or real(*a))
    c = collector.Collector(qapp, tick_ms=60_000)
    monkeypatch.setitem(collector._STATE, "collector", c)
    try:
        got = []
        t = threading.Thread(target=lambda: got.append(dc.compare(
            ["m1", "m2"], [sample], loader=lambda name: ((lambda audio, prompt: "tekst"), "cpu"), prompt="")),
            name="dictation-compare")
        t.start()
        t.join(30)
        assert got and len(got[0]) == 2 and where == [] and c.full_wanted
        c.tick()
        assert where == ["MainThread"]
    finally:
        c.stop()
        c.deleteLater()
