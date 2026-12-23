"""v0.62: Narudžbenice za skener – an order for every newly scanned slide the reading could not file (Bojan,
29 Nov 2026), deleted without a trace when the slide gets its number another way."""
import os
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from numcases import add_cases
from sinoptik import live, ocr3, workplace
from sinoptik import scanner_orders as O
from sinoptik import slides as S

NAMES = [f"slide-2026-11-30T08-0{i}-00-R1-S{i}" for i in range(1, 8)]
OLD = "slide-2026-11-01T08-00-00-R1-S1"


def _a(lines):
    return lambda jpeg, upside_down=False: lines


def _b(answers):
    return lambda line: answers.get(str(line), "")


@pytest.fixture
def setup(tmp_path):
    shared = sqlite3.connect(str(tmp_path / "baza.db"))
    shared.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    workplace.create(shared)
    live.create(shared)
    idx = S.SlideIndex(sqlite3.connect(str(tmp_path / "preparati.db")), shared=shared)
    workplace.set_role(shared, "SKENER-PC", workplace.SCANNER)
    workplace.set_current(None, "STORAGE-PC")
    add_cases(shared, "10/26", "12/26", "555/26", "10741/26")   # SB2 (v0.154.0): numbers given by hand must exist
    # switched on before the slides of the test were scanned
    shared.execute("INSERT INTO settings VALUES (?, ?)", (O.SINCE_KEY, "2026-11-29T00:00:00Z"))
    shared.commit()
    return idx, shared


def _read(idx, folder, a, b=None):
    second = _b(dict(zip(a, b))) if b is not None else str
    idx.record_read(folder, S.SlideRead(S.read_label(b"x", _a(a), second), mtime=1.0))


def _unread(idx, folder):
    """A label turned upright (by a person) on which no number was read: waits for the third reading."""
    idx.record_read(folder, S.SlideRead(S.read_label(b"x", _a(["hut"]), str, angle=0), mtime=1.0))


def _third(idx, shared, readings: dict):
    """The third reading of every queued label: folder -> (case, code)."""
    idx.sync_third()
    for _, item in ocr3.claim(shared, "STRONG-PC", 50):
        case, code = readings.get(item, (None, None))
        ocr3.finish(shared, item, "STRONG-PC", "CPU", case, code, f"{case or ''}\n{code or ''}")
    idx.sync_third()


def _counter(shared):
    return live.counters(shared)["scanner"]


def test_orders_only_after_the_whole_reading_with_the_reason(setup):
    idx, shared = setup
    _read(idx, NAMES[0], ["10926/26", "000002"], ["10926/26", "000002"])        # filed
    _unread(idx, NAMES[1])                                                       # upright, nothing read
    _read(idx, NAMES[2], ["6/26", "000001"], ["8/26", "000001"])                # the pair disagrees
    _read(idx, NAMES[3], ["555/26", "000001"], ["555/26", "000001"])            # filed, GLM will differ
    _read(idx, NAMES[4], ["hut"])                                                # no turn reads like a label
    idx.sync_third()
    ocr3.beat(shared, "STRONG-PC", "CPU", 0)                                     # a third reader is working
    before = _counter(shared)
    assert idx.sync_orders() == {"created": 1, "cancelled": 0}                  # only the one GLM-OCR never reads
    assert _counter(shared) > before                                            # the boards follow
    _third(idx, shared, {NAMES[2]: ("9/26", "000001"), NAMES[3]: ("565/26", "000001")})
    assert idx.sync_orders()["created"] == 2
    orders = {o["folder"]: o for o in O.open_orders(shared)}
    assert set(orders) == {NAMES[1], NAMES[2], NAMES[4]}                         # za proveru gets none
    assert orders[NAMES[1]]["reason"] == O.UNREADABLE
    assert orders[NAMES[4]]["reason"] == O.NOT_ORIENTED
    assert orders[NAMES[2]]["reason"] == O.DISAGREE
    assert orders[NAMES[2]]["readings"] == {"a": "6/26", "b": "8/26", "c": "9/26"}
    assert idx.sync_orders()["created"] == 0                                     # never twice


def test_not_oriented_label_and_no_third_reader_waits_for_the_grace(setup):
    idx, shared = setup
    _unread(idx, NAMES[0])                                                       # waits for GLM-OCR
    _read(idx, NAMES[1], ["hut"])                                                # not oriented: never read by it
    assert idx.sync_orders()["created"] == 1                                     # not oriented: no third reading
    assert O.open_orders(shared)[0]["reason"] == O.NOT_ORIENTED
    later = datetime.now(timezone.utc) + timedelta(minutes=O.GRACE_MINUTES + 1)
    assert O.sync(shared, idx.conn, now=later)["created"] == 1                   # the grace passed
    assert {o["folder"] for o in O.open_orders(shared)} == {NAMES[0], NAMES[1]}


def test_old_slides_and_no_skener_pc_make_no_orders(tmp_path):
    shared = sqlite3.connect(str(tmp_path / "baza.db"))
    shared.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    workplace.create(shared)
    idx = S.SlideIndex(sqlite3.connect(str(tmp_path / "preparati.db")), shared=shared)
    _read(idx, OLD, ["hut"])
    with idx.conn:
        idx.conn.execute("UPDATE slide_index SET ocr3_state = 'done'")
    assert idx.sync_orders()["created"] == 0 and O.switched_on(shared) is None   # no Skener on the network
    workplace.set_role(shared, "SKENER-PC", workplace.SCANNER)
    assert idx.sync_orders()["created"] == 0                                     # scanned before it was switched on
    assert O.switched_on(shared) is not None


def test_a_number_given_any_other_way_deletes_the_order_without_a_trace(setup):
    idx, shared = setup
    for n in NAMES[:4]:
        _read(idx, n, ["hut"])
    _third(idx, shared, {})
    assert idx.sync_orders()["created"] == 4
    idx.assign(NAMES[0], "10/26", "000001", "patolog")                           # here, in Preparati
    assert {o["folder"] for o in O.open_orders(shared)} == set(NAMES[1:4])
    # on another computer: only the shared table knows it yet
    other = S.SlideIndex(sqlite3.connect(":memory:"), shared=shared)
    other.assign(NAMES[1], "11/26", None, "specijalizant")
    assert {o["folder"] for o in O.open_orders(shared)} == set(NAMES[2:4])
    with shared:                                       # an assignment that reached only the shared table
        shared.execute("INSERT OR REPLACE INTO slide_index (folder, case_number, source, updated_at) "
                       "VALUES (?, '12/26', 'manual', '2026-11-30T10:00:00')", (NAMES[2],))
    with idx.conn:                                     # the scan of the last one was removed from the disk
        idx.conn.execute("UPDATE slide_index SET state = 'missing' WHERE folder = ?", (NAMES[3],))
    assert idx.sync_orders()["cancelled"] == 2
    assert O.open_orders(shared) == [] and O.finished(shared) == []               # not seen anywhere
    assert shared.execute("SELECT COUNT(*) FROM scanner_orders").fetchone()[0] == 0
    assert idx.sync_orders()["created"] == 0                                      # and not made again


def test_a_new_reading_that_files_the_slide_deletes_the_order(setup):
    idx, shared = setup
    _read(idx, NAMES[0], ["hut"])
    _third(idx, shared, {})
    idx.sync_orders()
    _read(idx, NAMES[0], ["10926/26", "000002"], ["10926/26", "000002"])        # read again (turned, rescanned)
    assert idx.sync_orders()["cancelled"] == 1 and O.open_orders(shared) == []


def test_operator_finishes_orders_and_they_stay_in_the_finished_list(setup):
    idx, shared = setup
    for n in NAMES[:3]:
        _read(idx, n, ["hut"])
    _third(idx, shared, {})
    idx.sync_orders()
    O.finish(shared, NAMES[0], "tehnicar", O.TYPED, "10/26")
    idx.assign(NAMES[0], "10/26", None, "tehnicar")                              # the card assigns after finishing
    with pytest.raises(ValueError):
        O.finish(shared, NAMES[1], "tehnicar", O.CANNOT)                         # a note is needed
    O.finish(shared, NAMES[1], "tehnicar", O.CANNOT, note="nalepnica oštećena")
    O.finish(shared, NAMES[2], "tehnicar", O.RESCANNED)
    with pytest.raises(O.OrderGone):
        O.finish(shared, NAMES[2], "drugi", O.RESCANNED)
    done = {o["folder"]: o for o in O.finished(shared)}
    assert done[NAMES[0]]["how"] == O.TYPED and done[NAMES[0]]["case_number"] == "10/26"
    assert done[NAMES[1]]["state"] == O.UNRESOLVED and done[NAMES[1]]["note"] == "nalepnica oštećena"
    assert O.counts(shared) == {"open": 0, "done": 2, "unresolved": 1}
    assert [s.folder for s in idx.unassigned()] == [NAMES[1], NAMES[2]]          # stays for a pathologist
    idx.sync_orders()
    assert len(O.finished(shared)) == 3                                           # finished ones are kept


def test_label_picture_is_kept_with_the_order(setup, tmp_path, monkeypatch):
    idx, shared = setup
    root = tmp_path / "skener"
    (root / NAMES[0]).mkdir(parents=True)
    monkeypatch.setattr(S, "read_image", lambda d, kind="LABEL": b"jpeg-bytes")
    _read(idx, NAMES[0], ["hut"])
    _third(idx, shared, {})
    idx.sync_orders(str(root))
    assert O.get(shared, NAMES[0])["label"] == b"jpeg-bytes"


def test_who_may_give_the_number_from_the_card():
    from sinoptik.auth import User, ui_visible

    def u(role):
        return User(1, role, role, "", role, "", True, False)
    workplace.set_current(workplace.SCANNER, "SKENER-PC")
    try:
        assert O.may_assign(u("technician")) and O.may_assign(u("pathologist")) and O.may_assign(u("resident"))
        assert ui_visible(u("technician"), "scanner_board")
        assert not ui_visible(u("technician"), "lab_board")                       # nothing else of the lab here
        assert workplace.opens_scanner_board(u("technician")) and workplace.opens_scanner_board(u("pathologist"))
        assert not workplace.opens_scanner_board(u("admin"))
        assert workplace.refusal(u("technician")) is None
        workplace.set_current(workplace.MAKROSKOP, "MAKRO-PC")
        assert not O.may_assign(u("technician"))                                  # only at the scanner
        assert O.may_assign(u("pathologist"))
        assert not ui_visible(u("technician"), "scanner_board")
    finally:
        workplace.set_current(None)


# ---------------------------------------------------------------- the board

class _DB:
    def __init__(self, conn):
        self.conn = conn

    def setting(self, key):
        r = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return r[0] if r else None


def _board(idx, shared, user=None, read=None):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from sinoptik.ui.scanner_board import ScannerBoard
    return ScannerBoard(_DB(shared), user, standalone=False, index=idx, read=read)


def test_board_shows_cards_and_follows_the_refresh(setup, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    idx, shared = setup
    for n in NAMES[:3]:
        _read(idx, n, ["hut"])
    idx.sync_orders()
    b = _board(idx, shared)
    assert set(b.cards) == set(NAMES[:3]) and "Otvorenih narudžbenica: <b>3</b>" in b.status.text()
    card = b.cards[NAMES[0]]
    assert any("Nalepnica nije orijentisana" in w.text() for w in card.findChildren(type(card.result)))
    card.case_edit.setText("10741 / 26")
    assert card.give_number()
    assert NAMES[0] not in b.cards and [s.folder for s in idx.for_case("10741/26")] == [NAMES[0]]
    assert b.done_view.count() == 1 and "upisan broj 10741/26" in b.done_view.item(0).text()
    card = b.cards[NAMES[1]]
    card.case_edit.setText("nije broj")
    assert not card.give_number() and NAMES[1] in b.cards
    # a pathologist assigns the third one elsewhere: the card goes at the next refresh, nothing is left of it
    S.SlideIndex(sqlite3.connect(":memory:"), shared=shared).assign(NAMES[2], "12/26", None, "patolog")
    assert NAMES[2] in b.cards
    b._tick()                                                     # the live counter of the area changed
    assert NAMES[2] not in b.cards and b.done_view.count() == 1


def test_board_turns_and_reads_the_label_again(setup, monkeypatch):
    idx, shared = setup
    _read(idx, NAMES[0], ["hut"])
    idx.sync_orders()
    with shared:
        import cv2
        import numpy as np
        shared.execute("UPDATE scanner_orders SET label = ?",
                       (cv2.imencode(".jpg", np.full((60, 200, 3), 255, np.uint8))[1].tobytes(),))
    seen = []

    def read(jpeg, angle):
        seen.append(angle)
        return S.read_label(jpeg, _a(["555/26", "000001"] if angle == 90 else ["hut"]), str, angle=angle)
    b = _board(idx, shared, read=read)
    card = b.cards[NAMES[0]]
    assert card.read_again() is None and seen == [0]
    card.turn_label()
    assert card.read_again() == "555/26" and card.case_edit.text() == "555/26"
    assert card.give_number()
    assert O.finished(shared)[0]["how"] == O.REREAD
    assert [(s.folder, s.code) for s in idx.for_case("555/26")] == [(NAMES[0], "000001")]


def test_technician_on_another_workplace_cannot_give_the_number(setup):
    from sinoptik.auth import User
    idx, shared = setup
    _read(idx, NAMES[0], ["hut"])
    idx.sync_orders()
    tech = User(2, "teh", "teh", "", "technician", "", True, False)
    workplace.set_current(workplace.MAKROSKOP, "MAKRO-PC")
    try:
        b = _board(idx, shared, user=tech)
        card = b.cards[NAMES[0]]
        assert card.case_edit.isHidden() and not b.finish(NAMES[0], O.TYPED, case="1/26")
        assert O.open_orders(shared) and not b.a_unassigned.isVisible()
        assert card.rescanned()                                     # what he may do at the scanner anyway
    finally:
        workplace.set_current(None)
